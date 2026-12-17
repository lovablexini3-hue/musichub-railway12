import asyncio
import html
import re

from app.config import settings
from app.sources.base import Source, SourceError, fetch_json, make_stream, make_track

YOUTUBE_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
SOUNDCLOUD_PREFIXES = ("https://soundcloud.com/", "https://api.soundcloud.com/", "https://on.soundcloud.com/")
AUDIO_FORMAT = "bestaudio[ext=m4a][protocol^=http]/bestaudio[protocol^=http]/bestaudio/best"
MIME = {
    "m4a": "audio/mp4",
    "mp4": "audio/mp4",
    "webm": "audio/webm",
    "opus": "audio/ogg",
    "ogg": "audio/ogg",
    "mp3": "audio/mpeg",
    "aac": "audio/aac",
}
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_sem = asyncio.Semaphore(4)
_ISO_DUR = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")
API = "https://www.googleapis.com/youtube/v3/"


def _iso_seconds(value):
    m = _ISO_DUR.match(value or "")
    if not m:
        return None
    h, mi, s = [int(x or 0) for x in m.groups()]
    return h * 3600 + mi * 60 + s


async def api_search(query, limit):
    """Búsqueda con YouTube Data API v3 (no pasa por yt-dlp, no la afecta el bloqueo de IP)."""
    key = settings.youtube_api_key
    found = await fetch_json(API + "search", {
        "part": "snippet", "type": "video", "q": query,
        "maxResults": limit, "videoCategoryId": "10", "key": key,
    })
    items = [i for i in found.get("items", []) if (i.get("id") or {}).get("videoId")]
    if not items:
        return []
    ids = [i["id"]["videoId"] for i in items]
    details = await fetch_json(API + "videos", {"part": "contentDetails", "id": ",".join(ids), "key": key})
    durations = {d["id"]: _iso_seconds(d["contentDetails"].get("duration")) for d in details.get("items", [])}
    out = []
    for i in items:
        vid = i["id"]["videoId"]
        sn = i.get("snippet") or {}
        thumbs = sn.get("thumbnails") or {}
        thumb = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url")
        out.append({
            "id": vid, "title": html.unescape(sn.get("title") or ""),
            "uploader": html.unescape(sn.get("channelTitle") or ""),
            "duration": durations.get(vid), "thumb": thumb,
        })
    return out


def _opts(extra=None):
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "socket_timeout": 15,
        "retries": 2,
        "extractor_retries": 2,
    }
    if settings.ytdlp_proxy:
        opts["proxy"] = settings.ytdlp_proxy
    if settings.cookie_file:
        opts["cookiefile"] = settings.cookie_file
    if extra:
        opts.update(extra)
    return opts


def _friendly(exc):
    text = _ANSI.sub("", str(exc)).strip().splitlines()
    text = text[-1] if text else "Error desconocido"
    low = text.lower()
    if "sign in to confirm" in low or "not a bot" in low:
        return "YouTube bloqueó la IP del servidor. Configura YTDLP_COOKIES o YTDLP_PROXY."
    if "unavailable" in low or "private" in low:
        return "El vídeo no está disponible."
    return text[:300]


def _search_sync(prefix, query, limit):
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError

    try:
        with YoutubeDL(_opts({"extract_flat": True, "playlistend": limit})) as ydl:
            info = ydl.extract_info("%s%d:%s" % (prefix, limit, query), download=False)
    except DownloadError as exc:
        raise SourceError(_friendly(exc))
    return [e for e in (info.get("entries") or []) if e]


def _resolve_sync(url):
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError

    try:
        with YoutubeDL(_opts({"format": AUDIO_FORMAT})) as ydl:
            info = ydl.extract_info(url, download=False)
    except DownloadError as exc:
        raise SourceError(_friendly(exc))
    if info.get("entries"):
        info = info["entries"][0]

    chosen = info
    direct = info.get("url")
    if not direct:
        formats = info.get("requested_formats") or info.get("formats") or []
        audio = [f for f in formats if f.get("url") and f.get("vcodec") in (None, "none")]
        pool = audio or [f for f in formats if f.get("url")]
        if not pool:
            raise SourceError("No se encontró ningún formato de audio")
        chosen = pool[-1]
        direct = chosen["url"]

    protocol = chosen.get("protocol") or ""
    ext = chosen.get("ext") or "m4a"
    headers = chosen.get("http_headers") or info.get("http_headers") or {}
    return make_stream(
        direct,
        mime=MIME.get(ext, "audio/mpeg"),
        proxy=True,
        headers=headers,
        hls=protocol.startswith("m3u8"),
    )


async def run_search(prefix, query, limit):
    async with _sem:
        return await asyncio.to_thread(_search_sync, prefix, query, limit)


async def run_resolve(url):
    async with _sem:
        return await asyncio.to_thread(_resolve_sync, url)


class YouTubeSource(Source):
    id = "youtube"
    name = "YouTube"
    description = "Audio completo vía yt-dlp."
    homepage = "https://github.com/yt-dlp/yt-dlp"

    async def search(self, query, limit):
        if settings.youtube_api_key:
            try:
                results = await api_search(query, limit)
                return [make_track(
                    self.id, r["id"], r["title"], r["uploader"], r["duration"],
                    r["thumb"] or "https://i.ytimg.com/vi/%s/mqdefault.jpg" % r["id"],
                    "https://www.youtube.com/watch?v=" + r["id"],
                ) for r in results]
            except SourceError:
                pass  # cuota agotada o clave inválida: cae a yt-dlp
        entries = await run_search("ytsearch", query, limit)
        out = []
        for e in entries:
            vid = e.get("id")
            if not vid or not YOUTUBE_ID.match(vid):
                continue
            out.append(make_track(
                self.id, vid, e.get("title"), e.get("uploader") or e.get("channel"),
                e.get("duration"), "https://i.ytimg.com/vi/%s/mqdefault.jpg" % vid,
                "https://www.youtube.com/watch?v=" + vid,
            ))
        return out

    async def resolve(self, track_id):
        if not YOUTUBE_ID.match(track_id):
            raise SourceError("ID de YouTube inválido", 400)
        return await run_resolve("https://www.youtube.com/watch?v=" + track_id)


class SoundCloudSource(Source):
    id = "soundcloud"
    name = "SoundCloud"
    description = "Audio completo vía yt-dlp, sin cuenta."
    homepage = "https://soundcloud.com"

    async def search(self, query, limit):
        entries = await run_search("scsearch", query, limit)
        out = []
        for e in entries:
            url = e.get("webpage_url") or e.get("url")
            if not url or not url.startswith(SOUNDCLOUD_PREFIXES):
                continue
            thumbs = e.get("thumbnails") or []
            thumb = thumbs[-1].get("url") if thumbs and isinstance(thumbs[-1], dict) else e.get("thumbnail")
            out.append(make_track(
                self.id, url, e.get("title"), e.get("uploader") or e.get("channel"),
                e.get("duration"), thumb, url,
            ))
        return out

    async def resolve(self, track_id):
        if not track_id.startswith(SOUNDCLOUD_PREFIXES):
            raise SourceError("URL de SoundCloud inválida", 400)
        return await run_resolve(track_id)


class YTMusicSource(Source):
    id = "ytmusic"
    name = "YouTube Music"
    description = "Búsqueda de canciones con ytmusicapi, audio con yt-dlp."
    homepage = "https://github.com/sigma67/ytmusicapi"

    def __init__(self):
        self._api = None

    def _client(self):
        if self._api is None:
            from ytmusicapi import YTMusic
            self._api = YTMusic()
        return self._api

    def _search_sync(self, query, limit):
        try:
            return self._client().search(query, filter="songs", limit=limit)
        except Exception as exc:
            raise SourceError("ytmusicapi falló: " + exc.__class__.__name__)

    async def search(self, query, limit):
        async with _sem:
            results = await asyncio.to_thread(self._search_sync, query, limit)
        out = []
        for r in results[:limit]:
            vid = r.get("videoId")
            if not vid or not YOUTUBE_ID.match(vid):
                continue
            artists = ", ".join(a.get("name", "") for a in (r.get("artists") or []) if a.get("name"))
            thumbs = r.get("thumbnails") or []
            out.append(make_track(
                self.id, vid, r.get("title"), artists, r.get("duration_seconds"),
                thumbs[-1].get("url") if thumbs else None,
                "https://music.youtube.com/watch?v=" + vid,
            ))
        return out

    async def resolve(self, track_id):
        if not YOUTUBE_ID.match(track_id):
            raise SourceError("ID inválido", 400)
        return await run_resolve("https://www.youtube.com/watch?v=" + track_id)

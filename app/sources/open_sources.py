import re
from urllib.parse import quote

from app.config import settings
from app.sources.base import Source, SourceError, fetch_json, make_stream, make_track

NUMERIC = re.compile(r"^[0-9]{1,20}$")
ARCHIVE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,200}$")
AUDIUS_ID = re.compile(r"^[A-Za-z0-9]{1,30}$")


class JamendoSource(Source):
    id = "jamendo"
    name = "Jamendo"
    description = "Música libre y legal, canción completa. Requiere JAMENDO_CLIENT_ID."
    homepage = "https://devportal.jamendo.com"
    API = "https://api.jamendo.com/v3.0/tracks/"

    def available(self):
        return bool(settings.jamendo_client_id)

    def unavailable_reason(self):
        return None if self.available() else "Define JAMENDO_CLIENT_ID en las variables de entorno."

    def _params(self, extra):
        base = {"client_id": settings.jamendo_client_id, "format": "json", "audioformat": "mp32"}
        base.update(extra)
        return base

    async def search(self, query, limit):
        data = await fetch_json(self.API, self._params({"search": query, "limit": limit, "order": "popularity_total"}))
        if data.get("headers", {}).get("status") == "failed":
            raise SourceError(data["headers"].get("error_message") or "Jamendo rechazó la petición")
        return [
            make_track(self.id, r["id"], r.get("name"), r.get("artist_name"), r.get("duration"),
                       r.get("image"), r.get("shareurl"))
            for r in data.get("results", []) if r.get("id")
        ]

    async def resolve(self, track_id):
        if not NUMERIC.match(track_id):
            raise SourceError("ID de Jamendo inválido", 400)
        data = await fetch_json(self.API, self._params({"id": track_id}))
        results = data.get("results") or []
        if not results or not results[0].get("audio"):
            raise SourceError("Pista no encontrada", 404)
        return make_stream(results[0]["audio"], "audio/mpeg")


class AudiusSource(Source):
    id = "audius"
    name = "Audius"
    description = "Plataforma descentralizada, canción completa, API pública."
    homepage = "https://audius.co"
    DIRECTORY = "https://api.audius.co"

    def __init__(self):
        self._hosts = []
        self._hosts_at = 0

    async def _get_hosts(self):
        import time
        if self._hosts and time.time() - self._hosts_at < 3600:
            return self._hosts
        data = await fetch_json(self.DIRECTORY)
        hosts = [h.rstrip("/") for h in data.get("data", []) if isinstance(h, str) and h.startswith("https://")]
        if not hosts:
            raise SourceError("Audius no devolvió servidores")
        self._hosts = hosts
        self._hosts_at = time.time()
        return hosts

    async def _call(self, path, params):
        last = None
        for host in (await self._get_hosts())[:3]:
            try:
                p = {"app_name": settings.app_name}
                p.update(params)
                return host, await fetch_json(host + path, p)
            except SourceError as exc:
                if exc.status == 404:
                    raise
                last = exc
        self._hosts = []
        raise last or SourceError("Audius no responde")

    async def search(self, query, limit):
        host, data = await self._call("/v1/tracks/search", {"query": query})
        out = []
        for r in data.get("data", [])[:limit]:
            art = r.get("artwork") or {}
            out.append(make_track(
                self.id, r.get("id"), r.get("title"), (r.get("user") or {}).get("name"),
                r.get("duration"), art.get("480x480") or art.get("150x150"),
                "https://audius.co" + r["permalink"] if r.get("permalink") else None,
            ))
        return out

    async def resolve(self, track_id):
        if not AUDIUS_ID.match(track_id):
            raise SourceError("ID de Audius inválido", 400)
        hosts = await self._get_hosts()
        url = "%s/v1/tracks/%s/stream?app_name=%s" % (hosts[0], track_id, settings.app_name)
        return make_stream(url, "audio/mpeg")


class ArchiveSource(Source):
    id = "archive"
    name = "Internet Archive"
    description = "Audio de dominio público y licencias abiertas, sin clave."
    homepage = "https://archive.org"
    SEARCH = "https://archive.org/advancedsearch.php"

    async def search(self, query, limit):
        q = "(%s) AND mediatype:audio" % query.replace('"', " ")
        params = [
            ("q", q), ("fl[]", "identifier"), ("fl[]", "title"), ("fl[]", "creator"),
            ("rows", str(limit)), ("page", "1"), ("output", "json"), ("sort[]", "downloads desc"),
        ]
        data = await fetch_json(self.SEARCH, params)
        docs = (data.get("response") or {}).get("docs", [])
        out = []
        for d in docs:
            ident = d.get("identifier")
            if not ident or not ARCHIVE_ID.match(ident):
                continue
            creator = d.get("creator")
            if isinstance(creator, list):
                creator = ", ".join(creator)
            title = d.get("title")
            if isinstance(title, list):
                title = title[0] if title else None
            out.append(make_track(self.id, ident, title, creator, None,
                                  "https://archive.org/services/img/" + ident,
                                  "https://archive.org/details/" + ident))
        return out

    async def resolve(self, track_id):
        if not ARCHIVE_ID.match(track_id):
            raise SourceError("ID de Internet Archive inválido", 400)
        data = await fetch_json("https://archive.org/metadata/" + track_id)
        files = data.get("files") or []
        wanted = ("VBR MP3", "MP3", "128Kbps MP3", "64Kbps MP3", "Ogg Vorbis")
        for fmt in wanted:
            for f in files:
                if f.get("format") == fmt and f.get("name"):
                    mime = "audio/ogg" if fmt == "Ogg Vorbis" else "audio/mpeg"
                    url = "https://archive.org/download/%s/%s" % (track_id, quote(f["name"]))
                    return make_stream(url, mime)
        raise SourceError("El elemento no tiene audio reproducible", 404)


class ITunesSource(Source):
    id = "itunes"
    name = "iTunes"
    description = "Catálogo de Apple Music, solo fragmentos de 30 segundos."
    kind = "preview"
    homepage = "https://performance-partners.apple.com/search-api"

    async def search(self, query, limit):
        data = await fetch_json("https://itunes.apple.com/search",
                                {"term": query, "media": "music", "entity": "song", "limit": limit})
        out = []
        for r in data.get("results", []):
            if not r.get("trackId") or not r.get("previewUrl"):
                continue
            ms = r.get("trackTimeMillis")
            out.append(make_track(self.id, r["trackId"], r.get("trackName"), r.get("artistName"),
                                  (ms // 1000) if ms else None,
                                  (r.get("artworkUrl100") or "").replace("100x100", "300x300") or None,
                                  r.get("trackViewUrl"), full=False))
        return out

    async def resolve(self, track_id):
        if not NUMERIC.match(track_id):
            raise SourceError("ID de iTunes inválido", 400)
        data = await fetch_json("https://itunes.apple.com/lookup", {"id": track_id})
        results = data.get("results") or []
        if not results or not results[0].get("previewUrl"):
            raise SourceError("Pista sin preview", 404)
        url = results[0]["previewUrl"]
        return make_stream(url, "audio/mp4" if url.endswith(".m4a") else "audio/mpeg")


class RadioBrowserSource(Source):
    id = "radio"
    name = "Radio Browser"
    description = "Emisoras de radio en directo de todo el mundo, sin clave."
    homepage = "https://www.radio-browser.info"
    HOSTS = ("fi1", "de1", "de2", "at1", "nl1")
    UUID = re.compile(r"^[0-9a-fA-F-]{36}$")
    MIME = {"MP3": "audio/mpeg", "AAC": "audio/aac", "AAC+": "audio/aac", "OGG": "audio/ogg"}

    async def _call(self, path, params=None):
        last = None
        for h in self.HOSTS:
            try:
                return await fetch_json("https://%s.api.radio-browser.info/json/%s" % (h, path), params)
            except SourceError as exc:
                if exc.status == 404:
                    raise
                last = exc
        raise last or SourceError("Radio Browser no responde")

    async def search(self, query, limit):
        data = await self._call("stations/search", {
            "name": query, "limit": limit * 2, "hidebroken": "true",
            "order": "clickcount", "reverse": "true",
        })
        out = []
        for r in data:
            if not r.get("stationuuid") or r.get("hls") or not r.get("url_resolved"):
                continue
            tags = ", ".join((r.get("tags") or "").split(",")[:3])
            artist = " · ".join(x for x in (r.get("country"), tags) if x)
            out.append(make_track(self.id, r["stationuuid"], (r.get("name") or "").strip(), artist,
                                  None, r.get("favicon") or None, r.get("homepage") or None))
            if len(out) >= limit:
                break
        return out

    async def resolve(self, track_id):
        if not self.UUID.match(track_id):
            raise SourceError("ID de emisora inválido", 400)
        data = await self._call("stations/byuuid/" + track_id)
        if not data or not data[0].get("url_resolved"):
            raise SourceError("Emisora no encontrada", 404)
        st = data[0]
        if st.get("hls"):
            return make_stream(st["url_resolved"], "application/vnd.apple.mpegurl", hls=True)
        return make_stream(st["url_resolved"], self.MIME.get((st.get("codec") or "").upper(), "audio/mpeg"),
                           proxy=True)


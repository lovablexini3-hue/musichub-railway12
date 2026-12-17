import re
from urllib.parse import quote

from app.config import settings
from app.sources.base import Source, SourceError, fetch_json, make_stream, make_track

NUMERIC = re.compile(r"^[0-9]{1,20}$")
ARCHIVE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,200}$")


class ArchiveSource(Source):
    id = "archive"
    name = "Internet Archive"
    description = "Música subida a archive.org (filtrada: sin podcasts, libros ni radio), sin clave."
    homepage = "https://archive.org"
    SEARCH = "https://archive.org/advancedsearch.php"

    # Colecciones que no son música (voz, radio, libros, religión, tecnología…).
    NOT_MUSIC = ("podcasts", "audio_podcast", "audio_bookspoetry", "librivoxaudio", "radioprograms",
                 "oldtimeradio", "audio_news", "audio_religion", "audio_tech", "radio", "sermons")
    NOISE = re.compile(r"(?i)(www\.|\.(com|net|org|co\.za)\b)|\b(podcast|episod|episode|audiolibro|audiobook|sermon|sermón|entrevista|interview|"
                       r"playlist|mix\s?tape|compilation|unsorted|collection|radio\s?show|programa)\b")

    @staticmethod
    def _text(value):
        if isinstance(value, list):
            value = ", ".join(str(v) for v in value)
        return value or ""

    async def search(self, query, limit):
        words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 1]
        q = '(%s) AND mediatype:audio AND (format:MP3 OR format:"VBR MP3" OR format:"Ogg Vorbis") AND NOT collection:(%s)' % (
            query.replace('"', " "), " OR ".join(self.NOT_MUSIC))
        params = [
            ("q", q), ("fl[]", "identifier"), ("fl[]", "title"), ("fl[]", "creator"),
            ("rows", str(max(limit * 4, 50))), ("page", "1"), ("output", "json"), ("sort[]", "downloads desc"),
        ]
        data = await fetch_json(self.SEARCH, params)
        docs = (data.get("response") or {}).get("docs", [])
        out = []
        for d in docs:
            ident = d.get("identifier")
            if not ident or not ARCHIVE_ID.match(ident):
                continue
            creator = self._text(d.get("creator")) or None
            title = self._text(d.get("title")).split(", ")[0] if isinstance(d.get("title"), list) else self._text(d.get("title"))
            # Solo música que de verdad habla de lo buscado: al menos la mitad de las palabras en título o artista.
            haystack = (title + " " + (creator or "") + " " + ident).lower()
            if words and sum(1 for w in words if w in haystack) * 2 < len(words):
                continue
            if self.NOISE.search(title):
                continue
            out.append(make_track(self.id, ident, title, creator, None,
                                  "https://archive.org/services/img/" + ident,
                                  "https://archive.org/details/" + ident))
            if len(out) >= limit:
                break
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


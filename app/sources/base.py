import httpx

from app.netclient import get_client


class SourceError(Exception):
    def __init__(self, message, status=502):
        Exception.__init__(self, message)
        self.status = status


class Source(object):
    id = ""
    name = ""
    description = ""
    kind = "full"  # "full" = canción completa, "preview" = fragmento de 30 s
    homepage = ""

    def available(self):
        return True

    def unavailable_reason(self):
        return None

    async def search(self, query, limit):
        raise NotImplementedError

    async def resolve(self, track_id):
        raise NotImplementedError

    def info(self):
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "kind": self.kind,
            "homepage": self.homepage,
            "available": self.available(),
            "reason": self.unavailable_reason(),
        }


def make_track(source, track_id, title, artist=None, duration=None, thumbnail=None, url=None, full=True):
    try:
        dur = int(duration) if duration else None
    except (TypeError, ValueError):
        dur = None
    return {
        "id": str(track_id),
        "source": source,
        "title": title or "Sin título",
        "artist": artist or "",
        "duration": dur,
        "thumbnail": thumbnail,
        "url": url,
        "full": full,
    }


def make_stream(url, mime="audio/mpeg", proxy=False, headers=None, hls=False):
    return {"url": url, "mime": mime, "proxy": proxy, "headers": headers or {}, "hls": hls}


async def fetch_json(url, params=None, headers=None):
    try:
        resp = await get_client().get(url, params=params, headers=headers)
    except httpx.HTTPError as exc:
        raise SourceError("Error de red: " + exc.__class__.__name__)
    if resp.status_code == 404:
        raise SourceError("No encontrado", 404)
    if resp.status_code >= 400:
        raise SourceError("El servicio respondió " + str(resp.status_code))
    try:
        return resp.json()
    except ValueError:
        raise SourceError("Respuesta inválida del servicio")

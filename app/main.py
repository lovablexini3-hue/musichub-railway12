import asyncio
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.cache import TTLCache
from app.config import settings
from app.netclient import close_client, get_client
from app.security import RateLimiter, client_ip, make_token, read_token
from app.sources import SOURCES, SourceError
from app.sources.base import fetch_json

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("musichub")

STATIC = Path(__file__).parent / "static"
STARTED = time.time()
cache = TTLCache()
limiter = RateLimiter(settings.rate_limit_per_min)


@asynccontextmanager
async def lifespan(app):
    if not settings.secret_from_env:
        log.warning("SECRET_KEY no definida: los enlaces de streaming se invalidan en cada reinicio.")
    if settings.api_keys:
        log.info("API protegida con %d clave(s).", len(settings.api_keys))
    yield
    await close_client()


app = FastAPI(
    title="MusicHub API",
    version="1.0.0",
    description="Una sola API para buscar y reproducir música desde varias fuentes.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET", "HEAD", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["Content-Length", "Content-Range", "Accept-Ranges"],
    max_age=86400,
)


@app.exception_handler(StarletteHTTPException)
async def on_http_error(request, exc):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
async def on_validation_error(request, exc):
    first = exc.errors()[0] if exc.errors() else {}
    where = ".".join(str(p) for p in first.get("loc", []) if p != "query")
    return JSONResponse({"error": "Parámetro inválido (%s): %s" % (where, first.get("msg", ""))}, status_code=422)


@app.exception_handler(Exception)
async def on_unhandled(request, exc):
    log.exception("Error no controlado")
    return JSONResponse({"error": "Error interno"}, status_code=500)


async def guard(request: Request):
    if settings.api_keys:
        key = request.headers.get("x-api-key") or request.query_params.get("key")
        if key not in settings.api_keys:
            raise HTTPException(401, "API key inválida o ausente")
    allowed, retry = limiter.hit(client_ip(request))
    if not allowed:
        raise HTTPException(429, "Demasiadas solicitudes", headers={"Retry-After": str(retry)})


def public_base(request):
    return settings.public_base_url or str(request.base_url).rstrip("/")


def pick_sources(spec):
    if spec.strip().lower() == "all":
        return [s for s in SOURCES.values() if s.available()]
    picked = []
    for sid in [x.strip().lower() for x in spec.split(",") if x.strip()]:
        src = SOURCES.get(sid)
        if src is None:
            raise HTTPException(400, "Fuente desconocida: " + sid)
        if not src.available():
            raise HTTPException(400, "Fuente no disponible (%s): %s" % (sid, src.unavailable_reason()))
        if src not in picked:
            picked.append(src)
    if not picked:
        raise HTTPException(400, "Indica al menos una fuente")
    return picked


def get_source(sid):
    src = SOURCES.get(sid.strip().lower())
    if src is None:
        raise HTTPException(404, "Fuente desconocida: " + sid)
    if not src.available():
        raise HTTPException(400, "Fuente no disponible: %s" % src.unavailable_reason())
    return src


async def search_one(src, query, limit):
    key = "s:%s:%d:%s" % (src.id, limit, query.lower())
    hit = cache.get(key)
    if hit is not None:
        return hit
    result = await asyncio.wait_for(src.search(query, limit), timeout=35)
    cache.set(key, result, settings.search_ttl)
    return result


def interleave(lists):
    lists = [list(x) for x in lists]
    out = []
    while any(lists):
        for lst in lists:
            if lst:
                out.append(lst.pop(0))
    return out


@app.get("/api/health", tags=["sistema"])
async def health():
    try:
        from yt_dlp.version import __version__ as ytdlp_version
    except Exception:
        ytdlp_version = None
    return {"status": "ok", "uptime_seconds": int(time.time() - STARTED), "yt_dlp": ytdlp_version}


@app.get("/api/sources", tags=["música"], dependencies=[Depends(guard)])
async def list_sources():
    return {"sources": [s.info() for s in SOURCES.values()]}


@app.get("/api/search", tags=["música"], dependencies=[Depends(guard)])
async def search(
    q: str = Query(..., min_length=1, max_length=200, description="Texto a buscar"),
    source: str = Query("all", description="all, o una lista separada por comas: youtube,soundcloud,..."),
    limit: int = Query(50, ge=1, le=settings.max_limit),
):
    query = q.strip()
    if not query:
        raise HTTPException(422, "La búsqueda está vacía")
    sources = pick_sources(source)
    outcomes = await asyncio.gather(*[search_one(s, query, limit) for s in sources], return_exceptions=True)

    by_source, errors = {}, {}
    for src, out in zip(sources, outcomes):
        if isinstance(out, SourceError):
            errors[src.id] = str(out)
        elif isinstance(out, asyncio.TimeoutError):
            errors[src.id] = "Tiempo de espera agotado"
        elif isinstance(out, Exception):
            log.error("Fallo en %s: %r", src.id, out)
            errors[src.id] = "Error interno"
        else:
            by_source[src.id] = out

    if not by_source and errors and len(sources) == 1:
        raise HTTPException(502, list(errors.values())[0])
    return {
        "query": query,
        "results": interleave(by_source.values()),
        "by_source": by_source,
        "errors": errors,
    }


@app.get("/api/related", tags=["música"], dependencies=[Depends(guard)])
async def related(
    source: str = Query("youtube"),
    track_id: str = Query(..., alias="id", min_length=1, max_length=2000,
                          description="Canción de partida. Varias separadas por coma mezclan sus radios (tus gustos)."),
    q: str = Query("", max_length=200, description="'artista título', para sembrar desde fuentes que no son de YouTube"),
    exclude: str = Query("", max_length=4000, description="IDs ya escuchados, separados por coma"),
    limit: int = Query(30, ge=1, le=settings.max_limit),
):
    """Qué reproducir después: canciones relacionadas, no los resultados de la búsqueda."""
    ytm = SOURCES["ytmusic"]
    seeds = [x.strip() for x in track_id.split(",") if x.strip()][:5]
    if source not in ("youtube", "ytmusic"):
        vid = await ytm.first_video_id(q.strip()) if q.strip() else None
        if not vid:
            raise HTTPException(404, "No se encontraron canciones relacionadas")
        seeds = [vid]
    key = "rel:%s:%d" % (",".join(seeds), limit)
    lists = cache.get(key)
    if lists is None:
        outcomes = await asyncio.gather(*[ytm.related(sd, limit, "youtube") for sd in seeds], return_exceptions=True)
        lists = [o for o in outcomes if not isinstance(o, Exception)]
        if not lists:
            first = [o for o in outcomes if isinstance(o, SourceError)]
            raise HTTPException(first[0].status if first else 502, str(first[0]) if first else "Error interno")
        cache.set(key, lists, 600)
    skip = set(seeds) | {x.strip() for x in exclude.split(",") if x.strip()}
    seen, results = set(), []
    for t in interleave(lists):
        if t["id"] in skip or t["id"] in seen:
            continue
        seen.add(t["id"])
        results.append(t)
    return {"seeds": seeds, "results": results[:limit]}


LRC_LINE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")


def parse_lrc(text):
    """Convierte LRC ('[01:23.45] letra') en [{time: segundos, text}] ordenado por tiempo."""
    lines = []
    for raw in (text or "").splitlines():
        stamps = list(LRC_LINE.finditer(raw))
        if not stamps:
            continue
        content = raw[stamps[-1].end():].strip()
        for m in stamps:
            frac = m.group(3) or "0"
            secs = int(m.group(1)) * 60 + int(m.group(2)) + int(frac) / (10 ** len(frac))
            lines.append({"time": round(secs, 2), "text": content})
    lines.sort(key=lambda x: x["time"])
    return lines


def _clean_title(title):
    t = re.sub(r"[\(\[][^\)\]]*[\)\]]", "", title or "")
    t = re.sub(r"(?i)\b(official|video|audio|lyrics?|letra|hd|4k)\b", "", t)
    return re.sub(r"\s+", " ", t).strip(" -|")


async def _lrclib(params):
    try:
        res = await asyncio.wait_for(fetch_json("https://lrclib.net/api/search", params), timeout=20)
    except SourceError as exc:
        if exc.status == 404:
            return []
        raise HTTPException(exc.status, str(exc))
    except asyncio.TimeoutError:
        raise HTTPException(504, "Tiempo de espera agotado")
    return [r for r in res if isinstance(r, dict) and (r.get("plainLyrics") or r.get("syncedLyrics"))]


async def find_lyrics(title, artist="", duration=0):
    key = "ly2:%s:%s:%d" % (title.lower().strip(), artist.lower().strip(), duration)
    data = cache.get(key)
    if data is not None:
        return data
    clean = _clean_title(title) or title.strip()
    attempts = [{"track_name": title.strip()}]
    if artist.strip():
        attempts[0]["artist_name"] = artist.strip()
    if clean != title.strip():
        attempts.append({"track_name": clean, **({"artist_name": artist.strip()} if artist.strip() else {})})
    attempts.append({"q": ("%s %s" % (artist, clean)).strip()})
    attempts.append({"q": clean})
    results = []
    for params in attempts:
        results = await _lrclib(params)
        if results:
            break
    if duration:
        near = [r for r in results if abs((r.get("duration") or 0) - duration) <= 5]
        results = near or results
    if not results:
        raise HTTPException(404, "No se encontró la letra")
    results.sort(key=lambda r: not r.get("syncedLyrics"))
    best = results[0]
    lines = parse_lrc(best.get("syncedLyrics"))
    data = {
        "title": best.get("trackName"),
        "artist": best.get("artistName"),
        "album": best.get("albumName"),
        "duration": best.get("duration"),
        "synced": bool(lines),
        "lines": lines,
        "lrc": best.get("syncedLyrics"),
        "plain": best.get("plainLyrics"),
        "source": "lrclib.net",
    }
    cache.set(key, data, 86400)
    return data


@app.get("/api/lyrics", tags=["música"], dependencies=[Depends(guard)])
async def lyrics(
    title: str = Query(..., min_length=1, max_length=200, description="Título de la canción"),
    artist: str = Query("", max_length=200),
    duration: int = Query(0, ge=0, le=7200, description="Duración en segundos (afina la coincidencia)"),
):
    """Letra vía LRCLIB. `lines` trae la letra sincronizada [{time, text}]; `plain` el texto sin tiempos."""
    return await find_lyrics(title, artist, duration)


FALLBACK_ORDER = tuple(SOURCES)  # misma prioridad que SOURCES: youtube, ytmusic, soundcloud, audius, archive
MIN_FULL_SECONDS = 60  # por debajo de esto se considera un fragmento, no una canción


def _words(text):
    return {w for w in re.findall(r"\w+", (text or "").lower()) if len(w) > 1}


def _relevant(track, query):
    """Al menos la mitad de las palabras buscadas deben aparecer en título o artista."""
    want = _words(query)
    have = _words(track.get("title")) | _words(track.get("artist"))
    return not want or len(want & have) * 2 >= len(want)


@app.get("/api/song", tags=["música"], dependencies=[Depends(guard)])
async def song(
    request: Request,
    q: str = Query(..., min_length=1, max_length=200, description="'artista título'"),
    source: str = Query("youtube", description="Fuente preferida; si falla se prueban las demás"),
    fallback: bool = Query(True, description="Probar otras fuentes si la preferida falla"),
):
    """Todo en un solo link: la mejor coincidencia con su audio (`stream_url`) y su letra sincronizada."""
    query = q.strip()
    if not query:
        raise HTTPException(422, "La búsqueda está vacía")
    first = pick_sources(source)[0]
    order = [first]
    if fallback:
        for sid in FALLBACK_ORDER:
            cand = SOURCES.get(sid)
            if cand and cand.available() and cand not in order:
                order.append(cand)

    tried = []
    for src in order:
        try:
            found = await search_one(src, query, 5)
            found = [t for t in found if t.get("full") and (_relevant(t, query) or (src is first and len(_words(query)) <= 2)) and not (t.get("duration") and t["duration"] < MIN_FULL_SECONDS)]
            if not found:
                tried.append({"source": src.id, "error": "Sin resultados de canción completa"})
                continue
            track = found[0]
            audio_info = await resolve(request, track["source"], track["id"], "auto")
        except SourceError as exc:
            tried.append({"source": src.id, "error": str(exc)})
            continue
        except HTTPException as exc:
            tried.append({"source": src.id, "error": str(exc.detail)})
            continue
        except asyncio.TimeoutError:
            tried.append({"source": src.id, "error": "Tiempo de espera agotado"})
            continue
        except Exception as exc:
            log.error("Fallo en %s: %r", src.id, exc)
            tried.append({"source": src.id, "error": "Error interno"})
            continue
        try:
            lyr = await find_lyrics(track["title"], track["artist"], track["duration"] or 0)
        except HTTPException:
            lyr = None
        return {
            "track": track,
            "source_used": src.id,
            "fell_back": src is not first,
            "tried": tried,
            "stream_url": audio_info["stream_url"],
            "audio": audio_info,
            "lyrics": lyr,
            "alternatives": found[1:],
        }
    raise HTTPException(502, "Ninguna fuente pudo darte la canción: " + "; ".join(
        "%s (%s)" % (t["source"], t["error"]) for t in tried))


@app.get("/api/resolve", tags=["música"], dependencies=[Depends(guard)])
async def resolve(
    request: Request,
    source: str = Query(...),
    track_id: str = Query(..., alias="id", min_length=1, max_length=2000),
    proxy: str = Query("auto", description="auto, 1 (forzar proxy) o 0 (enlace directo)"),
):
    src = get_source(source)
    key = "r:%s:%s" % (src.id, track_id)
    data = cache.get(key)
    if data is None:
        try:
            data = await asyncio.wait_for(src.resolve(track_id), timeout=45)
        except SourceError as exc:
            raise HTTPException(exc.status, str(exc))
        except asyncio.TimeoutError:
            raise HTTPException(504, "Tiempo de espera agotado")
        cache.set(key, data, settings.resolve_ttl)

    hls = bool(data.get("hls"))
    proxy_url = None
    if not hls:
        proxy_url = "%s/api/play?t=%s" % (public_base(request), make_token(data["url"], data.get("headers")))

    mode = proxy.strip().lower()
    if hls or mode in ("0", "false", "no"):
        use_proxy = False
    elif mode in ("1", "true", "yes"):
        use_proxy = True
    else:
        use_proxy = bool(data.get("proxy"))

    # Si hay que proxiar pero no se puede (HLS), el enlace directo es lo único disponible.
    stream_url = proxy_url if use_proxy and proxy_url else data["url"]
    return {
        "source": src.id,
        "id": track_id,
        "mime": data.get("mime"),
        "hls": hls,
        "stream_url": stream_url,
        "proxy_url": proxy_url,
        "direct_url": None if data.get("proxy") else data["url"],
        "expires_in": settings.token_ttl,
    }


@app.api_route("/api/play", methods=["GET", "HEAD"], tags=["música"])
async def play(request: Request, t: str = Query(..., min_length=10)):
    """Reenvía el audio con soporte de Range. Solo acepta tokens firmados por esta API."""
    data = read_token(t)
    if not data:
        raise HTTPException(403, "Token inválido o caducado")

    if str(data["u"]).startswith("file:"):
        from app.sources.ytdlp_sources import CACHE_DIR
        path = os.path.realpath(data["u"][5:])
        if not path.startswith(os.path.realpath(CACHE_DIR) + os.sep) or not os.path.isfile(path):
            raise HTTPException(404, "Audio no disponible, vuelve a reproducir")
        mime = {"m4a": "audio/mp4", "mp4": "audio/mp4", "webm": "audio/webm"}.get(path.rsplit(".", 1)[-1], "audio/mp4")
        return FileResponse(path, media_type=mime, headers={"Cache-Control": "private, max-age=300"})

    headers = dict(data.get("h") or {})
    headers["Accept-Encoding"] = "identity"
    if request.headers.get("range"):
        headers["Range"] = request.headers["range"]

    client = get_client()
    try:
        upstream = await client.send(client.build_request(request.method, data["u"], headers=headers), stream=True)
    except Exception as exc:
        log.warning("Proxy: error de red %s", exc.__class__.__name__)
        raise HTTPException(502, "No se pudo conectar con el origen")

    if upstream.status_code >= 400:
        code = upstream.status_code
        await upstream.aclose()
        raise HTTPException(502, "El origen respondió %d" % code)

    out = {"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=300"}
    for name in ("content-length", "content-range", "content-type", "etag", "last-modified"):
        if name in upstream.headers:
            out[name] = upstream.headers[name]

    if request.method == "HEAD":
        await upstream.aclose()
        return Response(status_code=upstream.status_code, headers=out)

    async def body():
        try:
            async for chunk in upstream.aiter_raw(65536):
                yield chunk
        finally:
            await upstream.aclose()

    return StreamingResponse(body(), status_code=upstream.status_code, headers=out)


@app.get("/sdk.js", include_in_schema=False)
async def sdk():
    return FileResponse(STATIC / "sdk.js", media_type="application/javascript",
                        headers={"Cache-Control": "public, max-age=300"})


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(STATIC / "index.html", media_type="text/html")

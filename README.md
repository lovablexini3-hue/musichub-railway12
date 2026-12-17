# MusicHub API

Una sola API pública para buscar y reproducir música desde varias fuentes, con web de pruebas,
SDK de JavaScript y ejemplos para copiar y pegar. Lista para Railway.

## Fuentes

| Fuente | Audio | Requiere |
|---|---|---|
| YouTube (yt-dlp) | completo | nada (ver aviso de bloqueos) |
| YouTube Music (ytmusicapi + yt-dlp) | completo | nada |
| SoundCloud (yt-dlp) | completo | nada |
| Radio Browser (emisoras en directo) | directo | nada |
| Audius | completo | nada |
| Internet Archive | completo | nada |
| Jamendo | completo | `JAMENDO_CLIENT_ID` (gratis) |
| iTunes | 30 s | nada |

## Desplegar en Railway

Railway no recibe ZIP directamente. Elige una de estas dos vías:

**A) Con GitHub**
1. Descomprime el ZIP y sube la carpeta a un repositorio.
2. En Railway: New Project, Deploy from GitHub repo, elige el repositorio.
3. En el servicio: Settings, Networking, Generate Domain.
4. Abre el dominio: verás la web con todo funcionando.

**B) Con la CLI**
```bash
npm i -g @railway/cli
railway login
cd music-api
railway init
railway up
railway domain
```

Railway detecta el `Dockerfile` y usa `/api/health` como healthcheck.

## Variables de entorno (todas opcionales)

Mira `.env.example`. Las importantes:

- `SECRET_KEY`: cadena larga fija. Sin ella los enlaces de streaming caducan en cada redeploy.
- `JAMENDO_CLIENT_ID`: activa Jamendo.
- `API_KEYS`: si la defines, la API exige `x-api-key` o `?key=`. Vacía = abierta a todos.
- `RATE_LIMIT_PER_MIN`: límite por IP (120 por defecto).
- `YTDLP_COOKIES` / `YTDLP_PROXY`: ver el aviso siguiente.

## Aviso importante sobre YouTube

YouTube bloquea con frecuencia las IPs de datacenter (Railway incluido) con el mensaje
"Sign in to confirm you're not a bot". Si pasa:

1. Exporta un `cookies.txt` de YouTube desde una cuenta secundaria y pega su contenido en `YTDLP_COOKIES`, o
2. usa un proxy residencial en `YTDLP_PROXY`.

SoundCloud, Audius, Archive, Jamendo e iTunes no sufren este problema.
Cada build instala la última versión de yt-dlp, así que redesplegar suele arreglar cambios de YouTube.

## Uso desde un HTML

```html
<div id="musica"></div>
<script src="https://TU-DOMINIO/sdk.js"></script>
<script>MusicAPI.widget("#musica", { source: "all" });</script>
```

La web principal (`/`) genera estos ejemplos con tu dominio ya puesto, además de versiones en
fetch, Python, Node, curl y discord.py.

## Endpoints

- `GET /api/sources`
- `GET /api/search?q=...&source=all|youtube,soundcloud&limit=10`
- `GET /api/resolve?source=...&id=...&proxy=auto|1|0` devuelve `stream_url`
- `GET /api/play?t=TOKEN` reenvía el audio con Range; solo acepta tokens firmados por la API
- `GET /api/lyrics?title=...&artist=...&duration=...` letra plana y sincronizada (LRCLIB)
- `GET /api/health`
- `/docs` documentación Swagger

## Local

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8080
```

## Notas de diseño

- El proxy `/api/play` no es un proxy abierto: solo reenvía URLs que la propia API resolvió y firmó con HMAC.
- Los enlaces de YouTube están ligados a la IP del servidor, por eso se sirven siempre por el proxy.
- HLS (algunos audios de SoundCloud) se devuelve como enlace directo; Safari lo reproduce, otros navegadores necesitan hls.js.
- La caché y el límite de peticiones viven en memoria: con varias réplicas cada una tiene los suyos.
- Free Music Archive no se incluye porque ya no ofrece una API pública estable.

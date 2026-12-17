import json
import os
import secrets
import tempfile


def _int(name, default):
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _proxy(raw):
    """Devuelve una URL de proxy válida o "" (ignora valores basura como "n")."""
    raw = raw.strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "http://" + raw
    rest = raw.split("://", 1)[1].rsplit("@", 1)[-1]
    host, _, port = rest.partition(":")
    if "." not in host or not port.split("/")[0].isdigit():
        return ""
    return raw


def _csv(name):
    return [x.strip() for x in os.getenv(name, "").split(",") if x.strip()]


def _cookies_to_netscape(raw):
    """Acepta cookies.txt (Netscape) o el JSON exportado por extensiones del navegador."""
    raw = raw.strip()
    if not raw.startswith(("[", "{")):
        return raw.replace("\\n", "\n")
    try:
        data = json.loads(raw)
    except ValueError:
        return raw
    if isinstance(data, dict):
        data = data.get("cookies") or []
    lines = ["# Netscape HTTP Cookie File"]
    for c in data:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        domain = c.get("domain") or ""
        sub = "FALSE" if c.get("hostOnly") else "TRUE"
        exp = int(c.get("expirationDate") or 0)
        lines.append("\t".join([
            domain, sub, c.get("path") or "/",
            "TRUE" if c.get("secure") else "FALSE", str(exp),
            c["name"], str(c.get("value", "")),
        ]))
    return "\n".join(lines) + "\n"


class Settings(object):
    def __init__(self):
        env_secret = os.getenv("SECRET_KEY", "").strip()
        self.secret_key = env_secret or secrets.token_urlsafe(48)
        self.secret_from_env = bool(env_secret)
        self.api_keys = set(_csv("API_KEYS"))
        self.rate_limit_per_min = _int("RATE_LIMIT_PER_MIN", 120)
        self.cors_origins = _csv("CORS_ORIGINS") or ["*"]
        self.jamendo_client_id = os.getenv("JAMENDO_CLIENT_ID", "").strip()
        self.ytdlp_proxy = _proxy(os.getenv("YTDLP_PROXY", ""))
        self.youtube_api_key = os.getenv("YOUTUBE_API_KEY", "").strip()
        self.youtube_region = os.getenv("YOUTUBE_REGION", "MX").strip() or "MX"
        self.youtube_lang = os.getenv("YOUTUBE_LANG", "es").strip() or "es"
        self.public_base_url = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
        self.search_ttl = _int("SEARCH_CACHE_TTL", 300)
        self.resolve_ttl = _int("RESOLVE_CACHE_TTL", 1200)
        self.token_ttl = _int("TOKEN_TTL", 3600)
        self.max_limit = 25
        self.app_name = "MusicHub"
        self.cookie_file = None

        cookies = os.getenv("YTDLP_COOKIES", "")
        if cookies.strip():
            path = os.path.join(tempfile.gettempdir(), "ytdlp_cookies.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(_cookies_to_netscape(cookies))
            self.cookie_file = path


settings = Settings()

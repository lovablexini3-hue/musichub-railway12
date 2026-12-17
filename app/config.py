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


def _csv(name):
    return [x.strip() for x in os.getenv(name, "").split(",") if x.strip()]


class Settings(object):
    def __init__(self):
        env_secret = os.getenv("SECRET_KEY", "").strip()
        self.secret_key = env_secret or secrets.token_urlsafe(48)
        self.secret_from_env = bool(env_secret)
        self.api_keys = set(_csv("API_KEYS"))
        self.rate_limit_per_min = _int("RATE_LIMIT_PER_MIN", 120)
        self.cors_origins = _csv("CORS_ORIGINS") or ["*"]
        self.jamendo_client_id = os.getenv("JAMENDO_CLIENT_ID", "").strip()
        self.ytdlp_proxy = os.getenv("YTDLP_PROXY", "").strip()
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
                fh.write(cookies.replace("\\n", "\n"))
            self.cookie_file = path


settings = Settings()

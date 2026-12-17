import base64
import collections
import hashlib
import hmac
import json
import threading
import time

from app.config import settings

_ALLOWED_HEADERS = ("user-agent", "referer", "origin", "accept", "accept-language")


def _b64e(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(raw):
    digest = hmac.new(settings.secret_key.encode("utf-8"), raw.encode("ascii"), hashlib.sha256).digest()
    return _b64e(digest)


def make_token(url, headers=None, ttl=None):
    """Token firmado: solo se pueden proxiar URLs que generó la propia API."""
    clean = {}
    for k, v in (headers or {}).items():
        if str(k).lower() in _ALLOWED_HEADERS and v:
            clean[str(k)] = str(v)
    payload = {"u": url, "h": clean, "e": int(time.time() + (ttl or settings.token_ttl))}
    raw = _b64e(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    return raw + "." + _sign(raw)


def read_token(token):
    try:
        raw, sig = token.split(".", 1)
        if not hmac.compare_digest(sig, _sign(raw)):
            return None
        data = json.loads(_b64d(raw).decode("utf-8"))
    except Exception:
        return None
    if data.get("e", 0) < time.time():
        return None
    return data


class RateLimiter(object):
    """Ventana deslizante por clave (IP)."""

    def __init__(self, limit, window=60):
        self.limit = limit
        self.window = window
        self._hits = {}
        self._lock = threading.Lock()
        self._last_clean = time.time()

    def hit(self, key):
        if self.limit <= 0:
            return True, 0
        now = time.time()
        with self._lock:
            if now - self._last_clean > 300:
                for k in [k for k, q in self._hits.items() if not q or q[-1] < now - self.window]:
                    del self._hits[k]
                self._last_clean = now
            q = self._hits.get(key)
            if q is None:
                q = collections.deque()
                self._hits[key] = q
            while q and q[0] <= now - self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False, int(q[0] + self.window - now) + 1
            q.append(now)
            return True, 0


def client_ip(request):
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"

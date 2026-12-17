import threading
import time


class TTLCache(object):
    """Caché en memoria con caducidad y tamaño máximo."""

    def __init__(self, maxsize=3000):
        self.maxsize = maxsize
        self._data = {}
        self._lock = threading.Lock()

    def get(self, key):
        with self._lock:
            item = self._data.get(key)
            if item is None:
                return None
            expires, value = item
            if expires < time.time():
                del self._data[key]
                return None
            return value

    def set(self, key, value, ttl):
        with self._lock:
            if len(self._data) >= self.maxsize:
                now = time.time()
                for k in [k for k, v in self._data.items() if v[0] < now]:
                    del self._data[k]
                if len(self._data) >= self.maxsize:
                    drop = max(1, self.maxsize // 10)
                    for k in list(self._data.keys())[:drop]:
                        del self._data[k]
            self._data[key] = (time.time() + ttl, value)

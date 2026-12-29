"""Cliente de la API pública de Deezer (sin key). Solo lectura."""

import logging
import time

import httpx

API = "https://api.deezer.com"
MAX_RETRIES = 3
MIN_INTERVAL_S = 0.11  # límite ~50 requests / 5 s
QUOTA_EXCEEDED = 4
NO_DATA = 800

log = logging.getLogger(__name__)


class DeezerError(Exception):
    pass


class DeezerClient:
    def __init__(self, http: httpx.Client | None = None) -> None:
        self._http = http or httpx.Client(timeout=20)
        self._last_call = 0.0

    def _throttle(self) -> None:
        wait = self._last_call + MIN_INTERVAL_S - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()

    def _get(self, path: str, **params: object) -> list[dict]:
        for attempt in range(MAX_RETRIES + 1):
            self._throttle()
            r = self._http.get(f"{API}{path}", params=params)
            try:
                body = r.json()
            except ValueError:
                body = {}
            # Deezer reporta errores con HTTP 200 y {"error": {"code": ...}}.
            code = (body.get("error") or {}).get("code")
            retryable = r.status_code == 429 or r.status_code >= 500 or code == QUOTA_EXCEEDED
            if retryable and attempt < MAX_RETRIES:
                log.info("Deezer %s (código %s), reintento", r.status_code, code)
                time.sleep(2**attempt)
                continue
            if code == NO_DATA:
                return []
            if r.is_error or code:
                raise DeezerError(f"{path}: HTTP {r.status_code}, código {code}")
            return body.get("data", [])
        raise AssertionError("inalcanzable")

    def search_artists(self, name: str) -> list[dict]:
        return self._get("/search/artist", q=name, limit=5)

    def related(self, artist_id: int, limit: int = 15) -> list[dict]:
        """Artistas similares, del más al menos parecido."""
        return self._get(f"/artist/{artist_id}/related", limit=limit)

    def top(self, artist_id: int, limit: int = 5) -> list[tuple[str, str]]:
        """(artista, título) de las canciones top."""
        return [
            (t["artist"]["name"], t["title"])
            for t in self._get(f"/artist/{artist_id}/top", limit=limit)
        ]

    def radio(self, artist_id: int, limit: int = 25) -> list[tuple[str, str]]:
        """(artista, título) de la mezcla algorítmica basada en el artista."""
        return [
            (t["artist"]["name"], t["title"])
            for t in self._get(f"/artist/{artist_id}/radio", limit=limit)
        ]

    def genres(self) -> list[dict]:
        """Géneros con chart propio ({id, name}); el 0 es "Todos"."""
        return [g for g in self._get("/genre") if g["id"] != 0]

    def chart(self, genre_id: int, limit: int = 50) -> list[tuple[str, str]]:
        """(artista, título) de las canciones más populares del género ahora."""
        return [
            (t["artist"]["name"], t["title"])
            for t in self._get(f"/chart/{genre_id}/tracks", limit=limit)
        ]

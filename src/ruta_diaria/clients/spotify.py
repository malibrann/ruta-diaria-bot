"""Cliente delgado de la Web API de Spotify (auth por refresh token + endpoints usados)."""

import logging
import time

import httpx

API = "https://api.spotify.com/v1"
TOKEN_URL = "https://accounts.spotify.com/api/token"
MAX_RETRIES = 3
MAX_ITEMS_PER_REQUEST = 100

log = logging.getLogger(__name__)


class SpotifyClient:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        http: httpx.Client | None = None,
    ) -> None:
        self._auth = (client_id, client_secret)
        self._refresh_token = refresh_token
        self._http = http or httpx.Client(timeout=20)
        self._access_token: str | None = None

    def _refresh(self) -> None:
        r = self._http.post(
            TOKEN_URL,
            auth=self._auth,
            data={"grant_type": "refresh_token", "refresh_token": self._refresh_token},
        )
        if r.status_code == 400 and r.json().get("error") == "invalid_grant":
            raise SystemExit(
                "El refresh token de Spotify caducó o fue revocado (dura 180 días). "
                "Re-autoriza con scripts/get_refresh_token.py y actualiza SPOTIFY_REFRESH_TOKEN."
            )
        r.raise_for_status()
        body = r.json()
        self._access_token = body["access_token"]
        if new := body.get("refresh_token"):
            # El viejo deja de servir; en Actions hay que actualizar el secret a mano.
            self._refresh_token = new
            log.warning("Spotify rotó el refresh token: actualiza SPOTIFY_REFRESH_TOKEN.")

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        if self._access_token is None:
            self._refresh()
        refreshed = False
        for attempt in range(MAX_RETRIES + 1):
            r = self._http.request(
                method,
                f"{API}{path}",
                headers={"Authorization": f"Bearer {self._access_token}"},
                **kwargs,
            )
            if r.status_code == 401 and not refreshed:
                self._refresh()
                refreshed = True
                continue
            # 5xx de Spotify suelen ser pasajeros (502/503): mismo backoff que el 429.
            if (r.status_code == 429 or r.status_code >= 500) and attempt < MAX_RETRIES:
                wait = max(float(r.headers.get("Retry-After", 0)), 2**attempt)
                log.info("%s de Spotify, reintento en %.0fs", r.status_code, wait)
                time.sleep(wait)
                continue
            r.raise_for_status()
            return r
        r.raise_for_status()
        return r

    def _get(self, path: str, **params: object) -> dict:
        return self._request("GET", path, params=params).json()

    def top(self, kind: str, time_range: str) -> list[dict]:
        """Top `artists` o `tracks` del usuario (máx. 50 por rango)."""
        return self._get(f"/me/top/{kind}", time_range=time_range, limit=50)["items"]

    def saved_tracks(self, max_items: int = 200) -> list[dict]:
        """Las canciones guardadas más recientes, ya desenvueltas de `track`."""
        items: list[dict] = []
        while len(items) < max_items:
            page = self._get("/me/tracks", limit=50, offset=len(items))
            items += [it["track"] for it in page["items"]]
            if not page.get("next"):
                break
        return items[:max_items]

    def recently_played(self) -> list[dict]:
        """Items crudos: `track`, `played_at` y `context` (playlist/álbum de origen o None)."""
        return self._get("/me/player/recently-played", limit=50)["items"]

    def playlist_tracks(self, playlist_id: str, max_items: int = 100) -> list[dict]:
        """Solo funciona con playlists propias; las ajenas responden 404 desde 2026."""
        items: list[dict] = []
        while len(items) < max_items:
            page = self._get(f"/playlists/{playlist_id}/items", limit=50, offset=len(items))
            items += [it["item"] for it in page["items"]]
            if not page.get("next"):
                break
        return items[:max_items]

    def saved_shows(self) -> list[dict]:
        return [it["show"] for it in self._get("/me/shows", limit=50)["items"]]

    def search_tracks(self, query: str, limit: int = 3) -> list[dict]:
        return [
            t
            for t in self._get("/search", q=query, type="track", limit=limit)["tracks"]["items"]
            if t
        ]

    def search_shows(self, query: str) -> list[dict]:
        r = self._get("/search", q=query, type="show", limit=10)  # 10 es el máximo
        return [s for s in r["shows"]["items"] if s]

    def show_episodes(self, show_id: str) -> list[dict]:
        # La doc no garantiza el orden; quien llama ordena por fecha.
        return self._get(f"/shows/{show_id}/episodes", limit=20)["items"]

    def create_playlist(self, name: str, description: str = "", public: bool = False) -> str:
        r = self._request(
            "POST",
            "/me/playlists",
            json={"name": name, "description": description, "public": public},
        )
        return r.json()["id"]

    def replace_items(self, playlist_id: str, uris: list[str]) -> None:
        """Reemplaza todo el contenido; más de 100 URIs se agregan en lotes."""
        chunks = [
            uris[i : i + MAX_ITEMS_PER_REQUEST] for i in range(0, len(uris), MAX_ITEMS_PER_REQUEST)
        ] or [[]]
        self._request("PUT", f"/playlists/{playlist_id}/items", json={"uris": chunks[0]})
        for chunk in chunks[1:]:
            self._request("POST", f"/playlists/{playlist_id}/items", json={"uris": chunk})

    def update_details(self, playlist_id: str, **fields: object) -> None:
        self._request("PUT", f"/playlists/{playlist_id}", json=fields)

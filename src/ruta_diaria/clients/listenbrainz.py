"""Cliente mínimo de ListenBrainz: solo LB Radio por tags (requiere token de usuario)."""

import httpx

API = "https://api.listenbrainz.org/1"


class ListenBrainzError(Exception):
    pass


class ListenBrainzClient:
    def __init__(self, token: str, http: httpx.Client | None = None) -> None:
        self._headers = {"Authorization": f"Token {token}"}
        self._http = http or httpx.Client(timeout=60)  # LB Radio genera la playlist al vuelo

    def tag_radio(self, tags: list[str], mode: str = "easy") -> list[tuple[str, str]]:
        """(artista, título) de una playlist LB Radio para los tags dados."""
        r = self._http.get(
            f"{API}/explore/lb-radio",
            params={"prompt": f"tag:({', '.join(tags)})", "mode": mode},
            headers=self._headers,
        )
        if r.is_error:
            # Sin headers en el mensaje: llevan el token.
            raise ListenBrainzError(f"lb-radio: HTTP {r.status_code}") from None
        # shortcut: formato JSPF estándar, no verificado en vivo (el endpoint exige token);
        # confirmar con una respuesta real al configurar LISTENBRAINZ_TOKEN.
        playlist = r.json().get("payload", {}).get("jspf", {}).get("playlist", {})
        return [
            (t["creator"], t["title"])
            for t in playlist.get("track", [])
            if t.get("creator") and t.get("title")
        ]

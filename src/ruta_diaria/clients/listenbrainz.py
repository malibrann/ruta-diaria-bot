"""Cliente mínimo de ListenBrainz: solo LB Radio por tags (requiere token de usuario)."""

import httpx

API = "https://api.listenbrainz.org/1"
MIN_TRACKS = 10  # menos que esto con todos los tags: relajar a cualquiera


class ListenBrainzError(Exception):
    pass


class ListenBrainzClient:
    def __init__(self, token: str, http: httpx.Client | None = None) -> None:
        # La API exige User-Agent con nombre de la app; sin él puede bloquear.
        self._headers = {
            "Authorization": f"Token {token}",
            "User-Agent": "ruta-diaria-bot/0.1 ( https://github.com/malibrann/ruta-diaria-bot )",
        }
        self._http = http or httpx.Client(timeout=60)  # LB Radio genera la playlist al vuelo

    def tag_radio(self, tags: list[str], mode: str = "easy") -> list[tuple[str, str]]:
        """(artista, título) de una playlist LB Radio para los tags dados.

        Primero exige todos los tags; con tags de nicho eso suele dar 0-1 pistas
        (LB responde 400), así que entonces se relaja a cualquiera de ellos (::or).
        """
        prompt = f"tag:({', '.join(tags)})"
        pairs = self._radio(prompt, mode, empty_ok=True)
        if len(pairs) < MIN_TRACKS and len(tags) > 1:
            pairs = self._radio(f"{prompt}::or", mode, empty_ok=False)
        return pairs

    def _radio(self, prompt: str, mode: str, empty_ok: bool) -> list[tuple[str, str]]:
        r = self._http.get(
            f"{API}/explore/lb-radio",
            params={"prompt": prompt, "mode": mode},
            headers=self._headers,
        )
        if r.status_code == 400 and empty_ok:  # "Playlist does not have at least 1 recordings"
            return []
        if r.is_error:
            # Sin headers en el mensaje: llevan el token.
            raise ListenBrainzError(f"lb-radio: HTTP {r.status_code}") from None
        # Formato verificado en vivo (dic 2026): payload.jspf.playlist.track[] con creator/title.
        playlist = r.json().get("payload", {}).get("jspf", {}).get("playlist", {})
        return [
            (t["creator"], t["title"])
            for t in playlist.get("track", [])
            if t.get("creator") and t.get("title")
        ]

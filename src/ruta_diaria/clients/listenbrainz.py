"""Cliente mínimo de ListenBrainz (requiere token de usuario): LB Radio por tags y géneros
de un artista (tags de MusicBrainz que son géneros)."""

import time

import httpx

API = "https://api.listenbrainz.org/1"
MIN_TRACKS = 10  # menos que esto con todos los tags: relajar a cualquiera
MIN_INTERVAL_S = 1.0  # la doc pide no pasar de una llamada por segundo
GENRES_PER_ARTIST = 3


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
        self._last_call = 0.0

    def _get_json(self, path: str, allow_400: bool = False, **params: object) -> dict | None:
        """Cuerpo JSON de la respuesta; None si es 400 y `allow_400`. Cualquier otra falla
        (red, HTTP, cuerpo vacío o no JSON: pasa de vez en cuando) → ListenBrainzError.
        Los mensajes nunca llevan headers: ahí va el token."""
        wait = self._last_call + MIN_INTERVAL_S - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()
        try:
            r = self._http.get(f"{API}{path}", params=params, headers=self._headers)
        except httpx.HTTPError as e:
            raise ListenBrainzError(f"{path}: {type(e).__name__}") from None
        if r.status_code == 400 and allow_400:
            return None
        if r.is_error:
            raise ListenBrainzError(f"{path}: HTTP {r.status_code}") from None
        try:
            body = r.json()
        except ValueError:
            raise ListenBrainzError(f"{path}: respuesta vacía o no JSON") from None
        if not isinstance(body, dict):
            raise ListenBrainzError(f"{path}: respuesta inesperada")
        return body

    def artist_genres(self, artist: str, title: str) -> list[str]:
        """Géneros principales del artista, ubicado por una de sus canciones.
        [] si LB no la encuentra o el artista no tiene géneros etiquetados."""
        body = self._get_json(
            "/metadata/lookup/",
            artist_name=artist,
            recording_name=title,
            metadata="true",
            inc="artist tag",
        )
        meta = (body or {}).get("metadata") or {}  # {} = no la encontró
        credited = (meta.get("artist") or {}).get("artists") or []
        # Solo los tags del artista pedido (la canción puede ser colaboración); si el
        # crédito es de un solo artista, es él aunque difiera un acento.
        named = [a for a in credited if a.get("name", "").casefold() == artist.casefold()]
        named = named or (credited if len(credited) == 1 else [])
        mbid = named[0].get("artist_mbid") if named else None
        tags = [
            t
            for t in (meta.get("tag") or {}).get("artist") or []
            if t.get("genre_mbid") and t.get("artist_mbid") == mbid
        ]
        tags.sort(key=lambda t: t.get("count", 0), reverse=True)
        return [t["tag"] for t in tags[:GENRES_PER_ARTIST]]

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
        # 400 = "Playlist does not have at least 1 recordings"
        body = self._get_json("/explore/lb-radio", allow_400=empty_ok, prompt=prompt, mode=mode)
        if body is None:
            return []
        # Formato verificado en vivo (dic 2026): payload.jspf.playlist.track[] con creator/title.
        playlist = body.get("payload", {}).get("jspf", {}).get("playlist", {})
        return [
            (t["creator"], t["title"])
            for t in playlist.get("track", [])
            if t.get("creator") and t.get("title")
        ]

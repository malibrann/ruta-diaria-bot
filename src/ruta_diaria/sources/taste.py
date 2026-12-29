"""Perfil de gusto y pool "seguras": top tracks, guardadas y recientes."""

import logging
from collections import defaultdict
from dataclasses import dataclass, field

import httpx

from ruta_diaria.clients.spotify import SpotifyClient
from ruta_diaria.models import Track

RANGE_WEIGHTS = {"short_term": 3.0, "medium_term": 2.0, "long_term": 1.0}
TRACK_ARTIST_WEIGHT = 0.5

log = logging.getLogger(__name__)


def parse_track(raw: dict | None) -> Track | None:
    """None para locales, no reproducibles o entradas vacías."""
    if not raw or raw.get("is_local") or raw.get("is_playable") is False or not raw.get("artists"):
        return None
    artist = raw["artists"][0]
    return Track(raw["uri"], raw["name"], artist["id"], artist["name"], raw["duration_ms"])


def build_profile(top_artists: dict[str, list[dict]], tracks: list[Track]) -> dict[str, float]:
    """artist_id → afinidad en [0, 1]. El rango corto y el ranking alto pesan más."""
    weights: dict[str, float] = defaultdict(float)
    for time_range, artists in top_artists.items():
        for rank, artist in enumerate(artists):
            weights[artist["id"]] += RANGE_WEIGHTS[time_range] * (1 - rank / (len(artists) + 1))
    for track in tracks:
        weights[track.artist_id] += TRACK_ARTIST_WEIGHT
    top = max(weights.values(), default=1.0)
    return {artist_id: w / top for artist_id, w in weights.items()}


def dedupe(tracks: list[Track]) -> list[Track]:
    """Quita repetidos por URI y por (artista, título): la misma canción en otro álbum."""
    seen: set[object] = set()
    out = []
    for t in tracks:
        keys = {t.uri, (t.artist_id, t.name.casefold())}
        if keys & seen:
            continue
        seen |= keys
        out.append(t)
    return out


def recent_playlist_ids(recent: list[dict], exclude: str | None) -> list[str]:
    """Playlists de donde salieron las reproducciones recientes, sin repetir ni `exclude`."""
    ids: list[str] = []
    for it in recent:
        uri = (it.get("context") or {}).get("uri", "")
        if uri.startswith("spotify:playlist:"):
            pid = uri.rsplit(":", 1)[1]
            if pid != exclude and pid not in ids:
                ids.append(pid)
    return ids


@dataclass(frozen=True)
class Taste:
    profile: dict[str, float]  # artist_id → afinidad [0, 1]
    tracks: list[Track]  # pool seguro
    names: dict[str, str]  # artist_id → nombre (las fuentes externas usan nombres)
    # artist_id → géneros; Spotify ya no los da, los llena blocks.with_genres.
    genres: dict[str, list[str]] = field(default_factory=dict)

    def top_artists(self, n: int) -> list[tuple[str, float]]:
        """(nombre, afinidad) de los n artistas más afines."""
        ranked = sorted(self.profile.items(), key=lambda kv: kv[1], reverse=True)[:n]
        return [(self.names[aid], w) for aid, w in ranked]


def fetch_taste(spotify: SpotifyClient, exclude_playlist: str | None = None) -> Taste:
    """`exclude_playlist`: la del bot, para no alimentarse de sí misma."""
    top_artists = {r: spotify.top("artists", r) for r in RANGE_WEIGHTS}
    recent = spotify.recently_played()
    raw = [t for r in RANGE_WEIGHTS for t in spotify.top("tracks", r)]
    raw += spotify.saved_tracks() + [it["track"] for it in recent]
    for pid in recent_playlist_ids(recent, exclude_playlist):
        try:
            raw += spotify.playlist_tracks(pid)
        except httpx.HTTPStatusError as e:
            if e.response.status_code not in (403, 404):
                raise
            log.info("Playlist %s no es tuya; Spotify no da su contenido.", pid)
    tracks = dedupe([t for t in map(parse_track, raw) if t])
    names = {t.artist_id: t.artist for t in tracks}
    names |= {a["id"]: a["name"] for artists in top_artists.values() for a in artists}
    genres = {a["id"]: a.get("genres") or [] for arts in top_artists.values() for a in arts}
    if not any(genres.values()):
        log.warning(
            "Spotify no devolvió géneros de artistas; solo habrá bloques populares y temas."
        )
    return Taste(build_profile(top_artists, tracks), tracks, names, genres)

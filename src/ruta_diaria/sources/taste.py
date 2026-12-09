"""Perfil de gusto y pool "seguras": top tracks, guardadas y recientes."""

from collections import defaultdict

from ruta_diaria.clients.spotify import SpotifyClient
from ruta_diaria.models import Track

RANGE_WEIGHTS = {"short_term": 3.0, "medium_term": 2.0, "long_term": 1.0}
TRACK_ARTIST_WEIGHT = 0.5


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


def fetch_taste(spotify: SpotifyClient) -> tuple[dict[str, float], list[Track]]:
    """Devuelve (perfil, pool seguro)."""
    top_artists = {r: spotify.top("artists", r) for r in RANGE_WEIGHTS}
    raw = [t for r in RANGE_WEIGHTS for t in spotify.top("tracks", r)]
    raw += spotify.saved_tracks() + spotify.recently_played()
    tracks = dedupe([t for t in map(parse_track, raw) if t])
    return build_profile(top_artists, tracks), tracks

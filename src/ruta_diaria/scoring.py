"""Scoring puro: afinidad + aleatoriedad controlada por seed. Historial llega en la fase 5."""

import random

from ruta_diaria.models import Candidate, Track

JITTER = 0.5  # cuánto puede mover el azar a una canción respecto a su afinidad (que va de 0 a 1)


def score(
    tracks: list[Track], source: str, profile: dict[str, float], rng: random.Random
) -> list[Candidate]:
    """Candidatos ordenados de mayor a menor score."""
    cands = [
        Candidate(t, source, profile.get(t.artist_id, 0.0) + rng.random() * JITTER) for t in tracks
    ]
    return sorted(cands, key=lambda c: c.score, reverse=True)


def cap_per_artist(cands: list[Candidate], max_per_artist: int) -> list[Candidate]:
    counts: dict[str, int] = {}
    out = []
    for c in cands:
        n = counts.get(c.track.artist_id, 0)
        if n < max_per_artist:
            counts[c.track.artist_id] = n + 1
            out.append(c)
    return out

"""Scoring puro: afinidad + aleatoriedad controlada por seed − penalización por repetición."""

import random

from ruta_diaria.models import Candidate, Track

JITTER = 0.5  # cuánto puede mover el azar a una canción respecto a su afinidad (que va de 0 a 1)
# Mayor que afinidad máx. + jitter: lo reciente solo entra si no alcanza lo demás.
REPEAT_PENALTY = 2.0


def score(
    tracks: list[Track],
    source: str,
    profile: dict[str, float],
    rng: random.Random,
    recent: set[str] = frozenset(),
) -> list[Candidate]:
    """Candidatos ordenados de mayor a menor score. `recent`: URIs que sonaron hace poco."""
    cands = []
    for t in tracks:
        s = profile.get(t.artist_id, 0.0) + rng.random() * JITTER
        if t.uri in recent:
            s -= REPEAT_PENALTY
        cands.append(Candidate(t, source, s))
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

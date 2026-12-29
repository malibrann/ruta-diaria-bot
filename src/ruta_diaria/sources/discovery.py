"""Pool de descubrimiento: canciones de artistas similares (Deezer) que no están en mi perfil."""

import random

from ruta_diaria.clients.deezer import DeezerClient
from ruta_diaria.models import Track
from ruta_diaria.sources.resolve import Resolver, deezer_artist_id, normalize
from ruta_diaria.sources.taste import Taste

SEEDS_PER_BLOCK = 2  # semillas sorteadas por bloque (cada una cuesta varias llamadas)
SIMILAR_PER_SEED = 3
TRACKS_PER_ARTIST = 2  # sorteadas entre su top 5


def fetch_discovery(
    deezer: DeezerClient,
    resolver: Resolver,
    artist_ids: dict[str, int | None],
    taste: Taste,
    rng: random.Random,
    seeds: list[tuple[str, float]],
    exclude_uris: set[str] = frozenset(),
) -> tuple[list[Track], dict[str, float]]:
    """Devuelve (tracks, afinidad por artist_id). Deezer no da un "match" numérico:
    la afinidad es la de la semilla, decreciente según el orden en /related.
    `seeds`: (nombre, afinidad) de mis artistas de donde partir; se sortean algunos.
    Excluye canciones de mi biblioteca y `exclude_uris` (historial reciente)."""
    known_artists = {normalize(n) for n in taste.names.values()}
    known_uris = {t.uri for t in taste.tracks} | exclude_uris
    seeds = rng.sample(seeds, min(SEEDS_PER_BLOCK, len(seeds)))

    tracks: list[Track] = []
    affinity: dict[str, float] = {}
    for seed, weight in seeds:
        seed_id = deezer_artist_id(deezer, artist_ids, seed)
        if seed_id is None:
            continue
        similar = [a for a in deezer.related(seed_id) if normalize(a["name"]) not in known_artists]
        for rank, artist in enumerate(similar[:SIMILAR_PER_SEED]):
            match = 1 - rank / (SIMILAR_PER_SEED + 1)
            top = deezer.top(artist["id"], limit=5)
            for name, title in rng.sample(top, min(TRACKS_PER_ARTIST, len(top))):
                t = resolver.resolve(name, title)
                if t and t.uri not in known_uris:
                    known_uris.add(t.uri)
                    tracks.append(t)
                    affinity[t.artist_id] = max(affinity.get(t.artist_id, 0.0), weight * match)
    return tracks, affinity

"""Bloques del día: cada bloque de canciones es un género o tema sorteado.

Tres familias de candidatos:
- taste: géneros de mis artistas top (tags de MusicBrainz vía ListenBrainz), por afinidad.
- popular: charts de Deezer por género con artistas míos (lo popular que me puede gustar).
- theme: los temas de config.yaml.
"""

import logging
import random
from collections import defaultdict
from dataclasses import dataclass, replace

from ruta_diaria.clients.deezer import DeezerClient, DeezerError
from ruta_diaria.clients.listenbrainz import ListenBrainzClient, ListenBrainzError
from ruta_diaria.models import Track
from ruta_diaria.sources.discovery import fetch_discovery
from ruta_diaria.sources.resolve import Resolver, normalize
from ruta_diaria.sources.taste import Taste
from ruta_diaria.sources.themes import fetch_theme

TOP_GENRES = 15  # géneros de mi perfil que entran al sorteo
GENRE_ARTISTS = 30  # mis artistas más afines a los que se les buscan géneros
PAIRS_TO_RESOLVE = 10  # por bloque, de LB Radio o del chart (cada uno puede costar una búsqueda)
THEME_SEED_WEIGHT = 0.5  # afinidad asumida para semillas de un tema que no están en mi perfil
FAVORITES = "tus favoritas"

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class BlockSpec:
    name: str
    kind: str  # taste | popular | theme | favorites
    weight: float = 1.0
    seeds: tuple[str, ...] = ()  # mis artistas del bloque (nombres): de ahí salen las seguras
    pairs: tuple[tuple[str, str], ...] = ()  # (artista, título) del chart, para popular


def with_genres(
    taste: Taste,
    listenbrainz: ListenBrainzClient | None,
    cache: dict[str, list[str]],
    top_n: int = GENRE_ARTISTS,
) -> Taste:
    """Taste con los géneros de mis artistas más afines. Spotify ya no los da (llegan
    vacíos), así que salen de LB ubicando al artista por una de mis canciones suyas.
    Cachea por artist_id, también vacíos: los géneros de un artista casi no cambian."""
    by_artist = {t.artist_id: t for t in reversed(taste.tracks)}  # una canción por artista
    ranked = sorted(taste.profile, key=lambda a: taste.profile[a], reverse=True)[:top_n]
    for aid in ranked:
        if aid in cache or aid not in by_artist or listenbrainz is None:
            continue
        t = by_artist[aid]
        try:
            cache[aid] = listenbrainz.artist_genres(t.artist, t.name)
        except ListenBrainzError as e:  # sin caché: se reintenta otro día
            log.warning("Géneros de %s no disponibles (%s).", t.artist, e)
    return replace(taste, genres={a: cache[a] for a in ranked if cache.get(a)})


def taste_specs(taste: Taste, top_n: int = TOP_GENRES) -> list[BlockSpec]:
    weights: dict[str, float] = defaultdict(float)
    artists: dict[str, list[str]] = defaultdict(list)
    for aid, genres in taste.genres.items():
        for g in genres:
            weights[g] += taste.profile.get(aid, 0.0)
            artists[g].append(taste.names[aid])
    ranked = sorted(weights, key=lambda g: weights[g], reverse=True)[:top_n]
    return [BlockSpec(g, "taste", weights[g], tuple(artists[g])) for g in ranked]


def popular_specs(deezer: DeezerClient, taste: Taste) -> list[BlockSpec]:
    """Un chart entra solo si tiene artistas míos; pesa según su afinidad sumada."""
    mine = {normalize(n): taste.profile.get(aid, 0.0) for aid, n in taste.names.items()}
    specs = []
    for genre in deezer.genres():
        try:
            pairs = deezer.chart(genre["id"])
        except DeezerError as e:  # un chart caído no tumba la corrida
            log.warning("Chart de %s no disponible (%s).", genre["name"], e)
            continue
        hits = {a for a, _ in pairs if normalize(a) in mine}
        weight = sum(mine[normalize(a)] for a in hits)
        if weight > 0:
            specs.append(BlockSpec(genre["name"], "popular", weight, tuple(hits), tuple(pairs)))
    return specs


def theme_specs(themes: dict[str, dict]) -> list[BlockSpec]:
    return [
        BlockSpec(name, "theme", 1.0, tuple(t.get("seeds") or [])) for name, t in themes.items()
    ]


def pick_blocks(
    families: dict[str, list[BlockSpec]],
    shares: dict[str, float],
    n: int,
    rng: random.Random,
    forced: BlockSpec | None = None,
) -> list[BlockSpec]:
    """n bloques sin repetir género: primero la familia (según `shares`), luego el género
    dentro de ella (según su peso). `forced` va primero. Si se agotan, "tus favoritas"."""
    pool = {f: list(specs) for f, specs in families.items() if specs and shares.get(f, 0) > 0}
    out = [forced] if forced else []
    seen = {normalize(b.name) for b in out}
    while len(out) < n and pool:
        fam = rng.choices(list(pool), weights=[shares[f] for f in pool])[0]
        specs = pool[fam]
        spec = specs.pop(rng.choices(range(len(specs)), weights=[s.weight for s in specs])[0])
        if not specs:
            del pool[fam]
        if normalize(spec.name) not in seen:  # "rock" de mi perfil y "Rock" del chart
            seen.add(normalize(spec.name))
            out.append(spec)
    out += [BlockSpec(FAVORITES, "favorites")] * (n - len(out))
    return out[:n]


def fetch_block(
    spec: BlockSpec,
    taste: Taste,
    deezer: DeezerClient,
    listenbrainz: ListenBrainzClient | None,
    resolver: Resolver,
    artist_ids: dict[str, int | None],
    themes: dict[str, dict],
    rng: random.Random,
    recent: set[str],
) -> tuple[list[Track], list[Track], dict[str, float]]:
    """(seguras, descubrimiento, afinidad extra por artist_id) del bloque."""
    seeds = {normalize(s) for s in spec.seeds}
    if spec.kind == "favorites":
        return list(taste.tracks), [], {}
    safe = [t for t in taste.tracks if normalize(t.artist) in seeds]

    by_name = {normalize(n): taste.profile.get(aid, 0.0) for aid, n in taste.names.items()}
    weighted = [(s, by_name.get(normalize(s), THEME_SEED_WEIGHT)) for s in spec.seeds]
    discovery: list[Track] = []
    affinity: dict[str, float] = {}
    pairs: list[tuple[str, str]] = list(spec.pairs)
    if spec.kind == "theme":
        discovery = fetch_theme(deezer, listenbrainz, resolver, artist_ids, themes[spec.name], rng)
    elif spec.kind == "taste":
        discovery, affinity = fetch_discovery(
            deezer, resolver, artist_ids, taste, rng, seeds=weighted, exclude_uris=recent
        )
        if listenbrainz:
            try:
                pairs += listenbrainz.tag_radio([spec.name])
            except ListenBrainzError as e:
                log.warning("LB Radio falló para %s (%s); sigue con Deezer.", spec.name, e)
    for artist, title in rng.sample(pairs, min(PAIRS_TO_RESOLVE, len(pairs))):
        if t := resolver.resolve(artist, title):
            discovery.append(t)
    return safe, discovery, affinity

"""Bloques del día: cada bloque de canciones es un género sorteado y solo lleva canciones
de su familia (ver genres.py), para que no se mezclen, p. ej., corridos con reggaetón.

Tres fuentes de candidatos:
- taste: géneros finos de mis artistas más afines, por afinidad.
- popular: charts de Deezer por género con artistas míos (lo popular que me puede gustar).
- themes: los temas de config.yaml.
"""

import logging
import random
from collections import Counter, defaultdict
from dataclasses import dataclass

from ruta_diaria.builder import spread
from ruta_diaria.clients.deezer import DeezerClient, DeezerError
from ruta_diaria.clients.listenbrainz import ListenBrainzClient, ListenBrainzError
from ruta_diaria.models import Track
from ruta_diaria.sources.discovery import fetch_discovery
from ruta_diaria.sources.genres import GenreIndex, family_of
from ruta_diaria.sources.resolve import Resolver, normalize
from ruta_diaria.sources.taste import Taste
from ruta_diaria.sources.themes import fetch_theme

TOP_ARTISTS = 60  # mis artistas más afines de donde salen los géneros finos
TOP_GENRES = 15  # géneros finos de mi perfil que entran al sorteo
MAX_PER_FAMILY = 2  # bloques de una misma familia por día (si alcanzan las demás)
PAIRS_TO_RESOLVE = 10  # por bloque, de LB Radio o del chart (cada uno puede costar una búsqueda)
THEME_SEED_WEIGHT = 0.5  # afinidad asumida para semillas de un tema que no están en mi perfil

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class BlockSpec:
    name: str
    kind: str  # taste | popular | theme
    family: str
    weight: float = 1.0
    seeds: tuple[str, ...] = ()  # artistas semilla (nombres) para descubrir similares
    pairs: tuple[tuple[str, str], ...] = ()  # (artista, título) del chart, para popular


def taste_specs(
    taste: Taste, families: dict[str, str | None], index: GenreIndex
) -> list[BlockSpec]:
    """Un candidato por género fino de mis artistas top, contando a cada artista solo en
    los géneros de su propia familia. `families`: uri → familia de mis canciones."""
    by_artist = {t.artist_id: t for t in reversed(taste.tracks)}  # una canción por artista
    ranked = sorted(taste.profile, key=lambda a: taste.profile[a], reverse=True)[:TOP_ARTISTS]
    weights: dict[str, float] = defaultdict(float)
    artists: dict[str, list[str]] = defaultdict(list)
    for aid in ranked:
        if (t := by_artist.get(aid)) is None or (fam := families.get(t.uri)) is None:
            continue
        for genre in index.tags(t.artist, t.name) or []:
            if family_of([genre]) == fam:
                weights[genre] += taste.profile[aid]
                artists[genre].append(t.artist)
    top = sorted(weights, key=lambda g: weights[g], reverse=True)[:TOP_GENRES]
    return [BlockSpec(g, "taste", family_of([g]) or "", weights[g], tuple(artists[g])) for g in top]


def popular_specs(
    deezer: DeezerClient, taste: Taste, families: dict[str, str | None]
) -> list[BlockSpec]:
    """Un chart entra si su género encaja en una familia y tiene artistas míos de esa
    familia; pesa según la afinidad sumada de ellos."""
    affinity = {normalize(n): taste.profile.get(aid, 0.0) for aid, n in taste.names.items()}
    family = {normalize(t.artist): families.get(t.uri) for t in taste.tracks}
    specs = []
    for genre in deezer.genres():
        if (fam := family_of([genre["name"]])) is None:  # "Latin Music", "Infantil"...
            continue
        try:
            pairs = deezer.chart(genre["id"])
        except DeezerError as e:  # un chart caído no tumba la corrida
            log.warning("Chart de %s no disponible (%s).", genre["name"], e)
            continue
        hits = {a for a, _ in pairs if family.get(normalize(a)) == fam}
        weight = sum(affinity.get(normalize(a), 0.0) for a in hits)
        if weight > 0:
            specs.append(
                BlockSpec(genre["name"], "popular", fam, weight, tuple(hits), tuple(pairs))
            )
    return specs


def theme_specs(themes: dict[str, dict]) -> list[BlockSpec]:
    specs = []
    for name, t in themes.items():
        fam = family_of([*(t.get("tags") or []), name.replace("_", " ")])
        if fam is None:
            log.warning("El tema %s no encaja en ninguna familia de género; se omite.", name)
            continue
        specs.append(BlockSpec(name, "theme", fam, 1.0, tuple(t.get("seeds") or [])))
    return specs


def pick_blocks(
    sources: dict[str, list[BlockSpec]],
    shares: dict[str, float],
    n: int,
    rng: random.Random,
    forced: BlockSpec | None = None,
) -> list[BlockSpec]:
    """Hasta n bloques sin repetir género: primero la fuente (según `shares`), luego el
    género dentro de ella (según su peso). Máx. MAX_PER_FAMILY por familia mientras haya
    otras; nunca dos seguidos de la misma familia si se puede. `forced` va primero."""
    pool = {s: list(specs) for s, specs in sources.items() if specs and shares.get(s, 0) > 0}
    out = [forced] if forced else []
    seen = {normalize(b.name) for b in out}
    for limit in (MAX_PER_FAMILY, n):
        while len(out) < n:
            counts = Counter(b.family for b in out)
            ok = {
                s: [b for b in specs if counts[b.family] < limit and normalize(b.name) not in seen]
                for s, specs in pool.items()
            }
            ok = {s: v for s, v in ok.items() if v}
            if not ok:
                break
            src = rng.choices(list(ok), weights=[shares[s] for s in ok])[0]
            spec = rng.choices(ok[src], weights=[b.weight for b in ok[src]])[0]
            pool[src].remove(spec)
            seen.add(normalize(spec.name))
            out.append(spec)
    return spread(out, key=lambda b: b.family)  # el primero (forced) se queda primero


def fetch_block(
    spec: BlockSpec,
    taste: Taste,
    families: dict[str, str | None],
    index: GenreIndex,
    deezer: DeezerClient,
    listenbrainz: ListenBrainzClient | None,
    resolver: Resolver,
    artist_ids: dict[str, int | None],
    themes: dict[str, dict],
    rng: random.Random,
    recent: set[str],
) -> tuple[list[Track], list[Track], dict[str, float]]:
    """(seguras, descubrimiento, afinidad extra por artist_id) del bloque, todo de su familia.

    Seguras: mis canciones de la familia. Descubrimiento: similares de las semillas (Deezer),
    LB Radio por el género y el tema; un artista sin géneros conocidos ahí se acepta porque
    viene de una fuente ya específica. Del chart (género amplio de Deezer) solo los que
    encajan seguro."""
    fam = spec.family
    safe = [t for t in taste.tracks if families.get(t.uri) == fam]

    def same_family(artist: str, title: str, strict: bool) -> bool:
        f = index.family(artist, title)
        return f == fam or (f is None and not strict)

    by_name = {normalize(n): taste.profile.get(aid, 0.0) for aid, n in taste.names.items()}
    seeds = [(s, by_name.get(normalize(s), THEME_SEED_WEIGHT)) for s in spec.seeds]
    found: list[Track] = []
    affinity: dict[str, float] = {}
    pairs: list[tuple[str, str]] = []
    if spec.kind == "theme":
        found = fetch_theme(deezer, listenbrainz, resolver, artist_ids, themes[spec.name], rng)
    elif spec.kind == "taste":
        found, affinity = fetch_discovery(
            deezer, resolver, artist_ids, taste, rng, seeds=seeds, exclude_uris=recent
        )
        if listenbrainz:
            try:
                pairs = listenbrainz.tag_radio([spec.name])
            except ListenBrainzError as e:
                log.warning("LB Radio falló para %s (%s); sigue con Deezer.", spec.name, e)
    discovery = [t for t in found if same_family(t.artist, t.name, strict=False)]

    strict = spec.kind == "popular"
    candidates = list(spec.pairs) if strict else pairs
    rng.shuffle(candidates)
    resolved = 0
    for artist, title in candidates:
        if resolved >= PAIRS_TO_RESOLVE:
            break
        if not same_family(artist, title, strict):
            continue
        resolved += 1
        if t := resolver.resolve(artist, title):
            discovery.append(t)
    return safe, discovery, affinity

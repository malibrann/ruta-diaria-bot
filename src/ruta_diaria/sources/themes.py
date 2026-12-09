"""Pool del tema del día: semillas vía Deezer (top + radio) y, si hay token, tags vía LB Radio."""

import logging
import random
from datetime import date

from ruta_diaria.clients.deezer import DeezerClient
from ruta_diaria.clients.listenbrainz import ListenBrainzClient, ListenBrainzError
from ruta_diaria.models import Track
from ruta_diaria.sources.resolve import Resolver, deezer_artist_id

MAX_TO_RESOLVE = 25  # cada uno puede costar una búsqueda en Spotify

log = logging.getLogger(__name__)


def pick_theme(
    names: list[str], rotation: str, forced: str | None, today: date, rng: random.Random
) -> str | None:
    if forced:
        if forced not in names:
            raise SystemExit(f"Tema desconocido: {forced}. Opciones: {', '.join(names)}")
        return forced
    if not names:
        return None
    if rotation == "sequential":
        return names[today.toordinal() % len(names)]
    return rng.choice(names)


def fetch_theme(
    deezer: DeezerClient,
    listenbrainz: ListenBrainzClient | None,
    resolver: Resolver,
    artist_ids: dict[str, int | None],
    theme: dict,
    rng: random.Random,
) -> list[Track]:
    pairs: list[tuple[str, str]] = []
    for seed in theme.get("seeds", []):
        if (seed_id := deezer_artist_id(deezer, artist_ids, seed)) is not None:
            pairs += deezer.top(seed_id, limit=10) + deezer.radio(seed_id)
    if listenbrainz and theme.get("tags"):
        try:
            pairs += listenbrainz.tag_radio(theme["tags"])
        except ListenBrainzError as e:
            log.warning("LB Radio falló (%s); el tema sigue solo con semillas.", e)
    pairs = list(dict.fromkeys(pairs))  # sin repetidos, conservando orden
    tracks = []
    for artist, title in rng.sample(pairs, min(MAX_TO_RESOLVE, len(pairs))):
        if t := resolver.resolve(artist, title):
            tracks.append(t)
    return tracks

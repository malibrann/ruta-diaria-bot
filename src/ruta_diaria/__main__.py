"""Entrypoint: python -m ruta_diaria [--dry-run]"""

import argparse
import datetime as dt
import logging
import os
import random
from dataclasses import replace
from zoneinfo import ZoneInfo

from ruta_diaria.builder import append_extras, assemble, fill_block, plan_layout
from ruta_diaria.clients.deezer import DeezerClient
from ruta_diaria.clients.listenbrainz import ListenBrainzClient
from ruta_diaria.clients.spotify import SpotifyClient
from ruta_diaria.history import load as load_history
from ruta_diaria.history import recent_uris
from ruta_diaria.history import record as record_history
from ruta_diaria.history import save as save_history
from ruta_diaria.models import Candidate, Episode
from ruta_diaria.scoring import score
from ruta_diaria.settings import STATE_DIR, load_config, require_env
from ruta_diaria.sources.blocks import (
    fetch_block,
    pick_blocks,
    popular_specs,
    taste_specs,
    theme_specs,
)
from ruta_diaria.sources.genres import GenreIndex
from ruta_diaria.sources.podcasts import fetch_discovered, fetch_pinned
from ruta_diaria.sources.resolve import Resolver, load_cache, save_cache
from ruta_diaria.sources.taste import fetch_taste

MIN = 60_000


def fmt_ms(ms: int) -> str:
    return f"{ms // 60000}:{ms // 1000 % 60:02d}"


def target_date(now: dt.datetime, scheduled: bool) -> dt.date:
    """Día para el que se arma la playlist.

    El cron corre de noche (GitHub lo retrasa horas): de mediodía en adelante arma la de
    mañana; si el retraso lo empuja a la madrugada, sigue siendo la de ese día.
    Las corridas manuales siempre son para hoy.
    """
    return (now + dt.timedelta(hours=12)).date() if scheduled else now.date()


def print_playlist(title: str, items: list[Candidate | Episode]) -> None:
    print(title)
    block = None
    for i, it in enumerate(items, 1):
        if isinstance(it, Candidate) and it.block != block:
            block = it.block
            print(f"  ── {block} ──")
        if isinstance(it, Episode):
            line = f"[podcast  ] {fmt_ms(it.duration_ms):>5}  {it.show} — {it.name}"
        else:
            t = it.track
            line = f"[{it.source:<9}] {fmt_ms(t.duration_ms):>5}  {t.artist} — {t.name}"
        print(f"  {i:>2}. {line}")
    print(f"  Total: {fmt_ms(sum(duration_ms(it) for it in items))}")


def duration_ms(item: Candidate | Episode) -> int:
    return item.duration_ms if isinstance(item, Episode) else item.track.duration_ms


DESCRIPTION_MAX = 300  # límite de Spotify


def uri(item: Candidate | Episode) -> str:
    return item.uri if isinstance(item, Episode) else item.track.uri


def main() -> None:
    parser = argparse.ArgumentParser(prog="ruta_diaria")
    parser.add_argument("--dry-run", action="store_true", help="no escribe en Spotify")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    config = load_config()
    now = dt.datetime.now(ZoneInfo(config["timezone"]))
    today = target_date(now, scheduled=os.environ.get("GITHUB_EVENT_NAME") == "schedule")

    def rng(stage: str) -> random.Random:
        # Mismo día → misma playlist. Un generador por etapa para que la variación de una
        # fuente (p. ej. /radio de Deezer cambia en cada llamada) no arrastre a las demás.
        return random.Random(f"{today.isoformat()}:{stage}")

    history_path = STATE_DIR / "history.json"
    history = load_history(history_path)
    recent = recent_uris(history, today, config["history"]["no_repeat_days"])
    themes = config.get("themes") or {}
    forced = config.get("theme_today")
    if forced and forced not in themes:
        raise SystemExit(f"Tema desconocido: {forced}. Opciones: {', '.join(themes)}")

    spotify = SpotifyClient(
        require_env("SPOTIFY_CLIENT_ID"),
        require_env("SPOTIFY_CLIENT_SECRET"),
        require_env("SPOTIFY_REFRESH_TOKEN"),
    )
    pods = config["podcasts"]
    pinned = fetch_pinned(spotify, pods.get("pinned") or [], today, pods["max_age_days"])
    episodes = fetch_discovered(spotify, pods, today, rng("podcasts"))
    taste = fetch_taste(spotify, exclude_playlist=config.get("playlist_id"))

    # Plan: cuántos episodios, bloques y canciones por bloque para quedar en el rango.
    durations = [t.duration_ms for t in taste.tracks] or [int(3.3 * MIN)]
    dur = config["duration"]
    plan = plan_layout(
        episodes,
        sum(durations) // len(durations),
        dur["min"] * MIN,
        dur["target"] * MIN,
        dur["max"] * MIN,
        tuple(config["layout"]["songs_per_block"]),
    )

    deezer = DeezerClient()
    lb_token = os.environ.get("LISTENBRAINZ_TOKEN")
    listenbrainz = ListenBrainzClient(lb_token) if lb_token else None
    uri_cache_path, ids_cache_path = STATE_DIR / "uri_cache.json", STATE_DIR / "deezer_ids.json"
    resolver = Resolver(spotify, load_cache(uri_cache_path))
    artist_ids = load_cache(ids_cache_path)
    tags_cache_path = STATE_DIR / "artist_tags.json"
    index = GenreIndex(listenbrainz, load_cache(tags_cache_path))
    # Familia de cada canción mía: un bloque solo lleva canciones de su familia.
    families = {t.uri: index.family(t.artist, t.name) for t in taste.tracks}
    save_cache(tags_cache_path, index.cache)  # ya, por si algo falla después: son minutos de LB
    if not any(families.values()):
        logging.warning("Sin géneros de mis artistas (¿falta LISTENBRAINZ_TOKEN?).")

    sources = {
        "taste": taste_specs(taste, families, index),
        "popular": popular_specs(deezer, taste, families),
        "themes": theme_specs(themes),
    }
    forced_spec = next((b for b in sources["themes"] if b.name == forced), None)
    if forced and forced_spec is None:
        raise SystemExit(f"El tema {forced} no encaja en ninguna familia de género.")
    specs = pick_blocks(sources, config["blocks"], plan.blocks, rng("blocks"), forced_spec)
    if len(specs) < plan.blocks:
        logging.warning("Solo hubo géneros para %d de %d bloques.", len(specs), plan.blocks)

    max_per_artist = config["history"]["max_per_artist"]
    blocks: list[list[Candidate]] = []
    taken: list[Candidate] = []
    for i, spec in enumerate(specs):
        safe, disc, extra_affinity = fetch_block(
            spec,
            taste,
            families,
            index,
            deezer,
            listenbrainz,
            resolver,
            artist_ids,
            themes,
            rng(f"b{i}"),
            recent,
        )
        affinity = extra_affinity | taste.profile
        block = fill_block(
            score(safe, "safe", affinity, rng(f"b{i}:safe"), recent),
            score(disc, "discovery", affinity, rng(f"b{i}:disc"), recent),
            plan.songs_per_block,
            config["mix"]["safe"],
            taken,
            max_per_artist,
        )
        block = [replace(c, block=spec.name) for c in block]
        taken += block
        blocks.append(block)
    save_cache(uri_cache_path, resolver.cache)
    save_cache(ids_cache_path, artist_ids)
    save_cache(tags_cache_path, index.cache)

    playlist = assemble(blocks, plan.episodes)
    with_extras = append_extras(playlist, pinned)
    if len(with_extras) - len(playlist) < len(pinned):
        logging.warning("Algún podcast fijo quedó fuera: no había canción para separarlo.")
    playlist = with_extras
    names = " · ".join(dict.fromkeys(b[0].block for b in blocks if b))
    description = f"Ruta del {today.isoformat()} · {names}"[:DESCRIPTION_MAX]

    if args.dry_run:
        print_playlist(f"[dry-run] {config['playlist_name']} — {description}", playlist)
        return

    playlist_id = config.get("playlist_id")
    if not playlist_id:
        playlist_id = spotify.create_playlist(config["playlist_name"], description)
        print(f"Playlist creada: {playlist_id} — fíjala en config.yaml como playlist_id")
    else:
        spotify.update_details(playlist_id, description=description)
    uris = [uri(it) for it in playlist]
    spotify.replace_items(playlist_id, uris)
    save_history(history_path, record_history(history, today, uris))
    print_playlist(f"{config['playlist_name']} — {description}", playlist)


if __name__ == "__main__":
    main()

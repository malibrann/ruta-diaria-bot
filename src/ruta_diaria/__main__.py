"""Entrypoint: python -m ruta_diaria [--dry-run]"""

import argparse
import datetime as dt
import logging
import os
import random
from zoneinfo import ZoneInfo

from ruta_diaria.builder import append_extras, fill_mix, interleave, music_window, podcast_cap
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
from ruta_diaria.sources.discovery import fetch_discovery
from ruta_diaria.sources.podcasts import fetch_discovered, fetch_pinned, pick_episodes
from ruta_diaria.sources.resolve import Resolver, load_cache, save_cache
from ruta_diaria.sources.taste import fetch_taste
from ruta_diaria.sources.themes import fetch_theme, pick_theme

MIN = 60_000


def fmt_ms(ms: int) -> str:
    return f"{ms // 60000}:{ms // 1000 % 60:02d}"


def target_date(now: dt.datetime, scheduled: bool) -> dt.date:
    """Día para el que se arma la playlist.

    El cron corre de noche (GitHub lo retrasa horas): de mediodía en adelante arma la de
    mañana; si el retraso lo empuja a la madrugada, sigue siendo la de ese día.
    Las corridas manuales ("solo por hoy") siempre son para hoy.
    """
    return (now + dt.timedelta(hours=12)).date() if scheduled else now.date()


def print_playlist(title: str, items: list[Candidate | Episode]) -> None:
    print(title)
    for i, it in enumerate(items, 1):
        if isinstance(it, Episode):
            line = f"[podcast  ] {fmt_ms(it.duration_ms):>5}  {it.show} — {it.name}"
        else:
            t = it.track
            line = f"[{it.source:<9}] {fmt_ms(t.duration_ms):>5}  {t.artist} — {t.name}"
        print(f"  {i:>2}. {line}")
    print(f"  Total: {fmt_ms(sum(duration_ms(it) for it in items))}")


def duration_ms(item: Candidate | Episode) -> int:
    return item.duration_ms if isinstance(item, Episode) else item.track.duration_ms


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
    theme = pick_theme(
        list(themes),
        config.get("theme_rotation", "random"),
        config.get("theme_today"),
        today,
        rng("theme_pick"),
    )
    description = f"Ruta del {today.isoformat()}" + (f" · tema: {theme}" if theme else "")
    tolerance = config["tolerance_min"] * MIN

    spotify = SpotifyClient(
        require_env("SPOTIFY_CLIENT_ID"),
        require_env("SPOTIFY_CLIENT_SECRET"),
        require_env("SPOTIFY_REFRESH_TOKEN"),
    )
    duration_min, duration_max = config["duration_min"] * MIN, config["duration_max"] * MIN
    pods = config["podcasts"]
    pinned = fetch_pinned(spotify, pods.get("pinned") or [], today, pods["max_age_days"])
    cap = podcast_cap(duration_max, tolerance)
    episodes = pick_episodes(
        fetch_discovered(spotify, pods, today, cap, rng("podcasts")),
        config["podcast_min"] * MIN,
        cap,
    )
    music_min, music_max = music_window(
        sum(e.duration_ms for e in episodes), duration_min, duration_max, tolerance
    )

    taste = fetch_taste(spotify, exclude_playlist=config.get("playlist_id"))
    mix = config["mix"]
    pools = []
    deezer = DeezerClient()
    lb_token = os.environ.get("LISTENBRAINZ_TOKEN")
    listenbrainz = ListenBrainzClient(lb_token) if lb_token else None
    uri_cache_path, ids_cache_path = STATE_DIR / "uri_cache.json", STATE_DIR / "deezer_ids.json"
    resolver = Resolver(spotify, load_cache(uri_cache_path))
    artist_ids = load_cache(ids_cache_path)
    if theme:
        theme_tracks = fetch_theme(
            deezer, listenbrainz, resolver, artist_ids, themes[theme], rng("theme")
        )
        theme_cands = score(theme_tracks, "theme", taste.profile, rng("theme_score"), recent)
        pools.append((theme_cands, mix["theme"]))
    disc_tracks, disc_affinity = fetch_discovery(
        deezer, resolver, artist_ids, taste, rng("discovery"), exclude_uris=recent
    )
    affinity = disc_affinity | taste.profile
    disc_cands = score(disc_tracks, "discovery", affinity, rng("discovery_score"), recent)
    pools.append((disc_cands, mix["discovery"]))
    save_cache(uri_cache_path, resolver.cache)
    save_cache(ids_cache_path, artist_ids)
    safe_cands = score(taste.tracks, "safe", taste.profile, rng("safe_score"), recent)
    pools.append((safe_cands, mix["safe"]))
    songs = fill_mix(pools, music_min, music_max, config["history"]["max_per_artist"])
    rng("order").shuffle(songs)  # mezclar orígenes; spread_artists luego evita artistas seguidos
    playlist = interleave(songs, episodes, config["layout"]["songs_per_block"])
    with_extras = append_extras(playlist, pinned)
    if len(with_extras) - len(playlist) < len(pinned):
        logging.warning("Algún podcast fijo quedó fuera: no había canción para separarlo.")
    playlist = with_extras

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

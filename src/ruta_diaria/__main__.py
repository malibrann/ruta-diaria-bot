"""Entrypoint: python -m ruta_diaria [--dry-run]"""

import argparse
import datetime as dt
import logging
import random
from zoneinfo import ZoneInfo

from ruta_diaria.builder import (
    append_extras,
    fill_duration,
    interleave,
    music_window,
    podcast_cap,
)
from ruta_diaria.clients.spotify import SpotifyClient
from ruta_diaria.models import Candidate, Episode
from ruta_diaria.scoring import cap_per_artist, score
from ruta_diaria.settings import load_config, require_env
from ruta_diaria.sources.podcasts import fetch_discovered, fetch_pinned, pick_episodes
from ruta_diaria.sources.taste import fetch_taste

MIN = 60_000


def fmt_ms(ms: int) -> str:
    return f"{ms // 60000}:{ms // 1000 % 60:02d}"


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
    today = dt.datetime.now(ZoneInfo(config["timezone"])).date()
    description = f"Ruta del {today.isoformat()}"
    rng = random.Random(today.isoformat())  # mismo día → misma playlist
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
        fetch_discovered(spotify, pods, today, cap, rng), config["podcast_min"] * MIN, cap
    )
    music_min, music_max = music_window(
        sum(e.duration_ms for e in episodes), duration_min, duration_max, tolerance
    )

    profile, safe = fetch_taste(spotify, exclude_playlist=config.get("playlist_id"))
    cands = cap_per_artist(score(safe, "safe", profile, rng), config["history"]["max_per_artist"])
    songs = fill_duration(cands, music_min, music_max)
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
    spotify.replace_items(playlist_id, [uri(it) for it in playlist])
    print_playlist(f"{config['playlist_name']} — {description}", playlist)


if __name__ == "__main__":
    main()

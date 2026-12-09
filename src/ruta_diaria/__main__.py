"""Entrypoint: python -m ruta_diaria [--dry-run]"""

import argparse
import datetime as dt
import logging
import random
from zoneinfo import ZoneInfo

from ruta_diaria.builder import fill_duration
from ruta_diaria.clients.spotify import SpotifyClient
from ruta_diaria.models import Candidate
from ruta_diaria.scoring import cap_per_artist, score
from ruta_diaria.settings import load_config, require_env
from ruta_diaria.sources.taste import fetch_taste


def fmt_ms(ms: int) -> str:
    return f"{ms // 60000}:{ms // 1000 % 60:02d}"


def print_playlist(title: str, items: list[Candidate]) -> None:
    print(title)
    for i, c in enumerate(items, 1):
        t = c.track
        print(f"  {i:>2}. [{c.source:<9}] {fmt_ms(t.duration_ms):>5}  {t.artist} — {t.name}")
    print(f"  Total: {fmt_ms(sum(c.track.duration_ms for c in items))}")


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

    spotify = SpotifyClient(
        require_env("SPOTIFY_CLIENT_ID"),
        require_env("SPOTIFY_CLIENT_SECRET"),
        require_env("SPOTIFY_REFRESH_TOKEN"),
    )
    profile, safe = fetch_taste(spotify)
    cands = cap_per_artist(score(safe, "safe", profile, rng), config["history"]["max_per_artist"])
    playlist = fill_duration(
        cands, config["duration_min"] * 60_000, config["tolerance_min"] * 60_000
    )

    if args.dry_run:
        print_playlist(f"[dry-run] {config['playlist_name']} — {description}", playlist)
        return

    playlist_id = config.get("playlist_id")
    if not playlist_id:
        playlist_id = spotify.create_playlist(config["playlist_name"], description)
        print(f"Playlist creada: {playlist_id} — fíjala en config.yaml como playlist_id")
    else:
        spotify.update_details(playlist_id, description=description)
    spotify.replace_items(playlist_id, [c.track.uri for c in playlist])
    print_playlist(f"{config['playlist_name']} — {description}", playlist)


if __name__ == "__main__":
    main()

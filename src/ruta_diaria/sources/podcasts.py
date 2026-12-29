"""Podcasts: fijos (al final, fuera de la duración) y descubiertos cortos (entre bloques)."""

import logging
import random
from datetime import date

from ruta_diaria.clients.spotify import SpotifyClient
from ruta_diaria.models import Episode

log = logging.getLogger(__name__)

MAX_DISCOVERED_SHOWS = 25  # shows a revisar por día (una llamada a la API cada uno)


def parse_episode(raw: dict | None, show: str) -> Episode | None:
    # shortcut: descarta fechas con precisión "month"/"year"; son raras en podcasts activos.
    if not raw or raw.get("is_playable") is False or raw.get("release_date_precision") != "day":
        return None
    return Episode(
        raw["uri"],
        raw["name"],
        show,
        raw["duration_ms"],
        date.fromisoformat(raw["release_date"]),
        bool((raw.get("resume_point") or {}).get("fully_played")),
    )


def latest_unplayed(episodes: list[Episode], today: date, max_age_days: int) -> Episode | None:
    fresh = [
        e for e in episodes if not e.fully_played and (today - e.release_date).days <= max_age_days
    ]
    return max(fresh, key=lambda e: e.release_date, default=None)


def newest_unplayed_fitting(episodes: list[Episode], min_ms: int, max_ms: int) -> Episode | None:
    """Shows atemporales: el episodio no escuchado más reciente que quepa, de cualquier fecha."""
    ok = [e for e in episodes if not e.fully_played and fits(e, min_ms, max_ms)]
    return max(ok, key=lambda e: e.release_date, default=None)


def fits(ep: Episode | None, min_ms: int, max_ms: int) -> bool:
    return ep is not None and min_ms <= ep.duration_ms <= max_ms


def filter_shows(
    shows: list[dict], language: str, exclude_ids: set[str], blocklist: list[str]
) -> list[dict]:
    """Shows del idioma pedido, sin repetidos, sin los excluidos ni palabras bloqueadas."""
    seen = set(exclude_ids)
    out: list[dict] = []
    for show in shows:
        name = show["name"].casefold()
        if show["id"] in seen or any(word.casefold() in name for word in blocklist):
            continue
        if not any(lang.startswith(language) for lang in show.get("languages", [])):
            continue
        seen.add(show["id"])
        out.append(show)
    return out


def fetch_pinned(
    spotify: SpotifyClient, shows: list[dict], today: date, max_age_days: int
) -> list[Episode]:
    """Episodio nuevo no escuchado de cada show fijo, sin límite de duración."""
    out = []
    for show in shows:
        eps = [
            e
            for raw in spotify.show_episodes(show["id"])
            if (e := parse_episode(raw, show["name"]))
        ]
        if ep := latest_unplayed(eps, today, max_age_days):
            out.append(ep)
    return out


def fetch_discovered(
    spotify: SpotifyClient,
    cfg: dict,
    today: date,
    rng: random.Random,
) -> list[Episode]:
    """Busca shows, sortea algunos y toma un episodio de entre `episode_min` y `episode_max`
    minutos de cada uno. De los de `news_queries` solo sirve el último y reciente (nada de
    noticias atrasadas); de los de `queries`, cualquiera no escuchado. En orden sorteado."""
    news = [s for q in cfg.get("news_queries") or [] for s in spotify.search_shows(q)]
    news_ids = {s["id"] for s in news}
    found = news + [s for q in cfg.get("queries") or [] for s in spotify.search_shows(q)]
    pinned_ids = {s["id"] for s in cfg.get("pinned") or []}
    shows = filter_shows(found, cfg["language"], pinned_ids, cfg.get("blocklist") or [])
    rng.shuffle(shows)
    lo, hi = cfg["episode_min"] * 60_000, cfg["episode_max"] * 60_000
    out = []
    for show in shows[:MAX_DISCOVERED_SHOWS]:
        eps = [
            e
            for raw in spotify.show_episodes(show["id"])
            if (e := parse_episode(raw, show["name"]))
        ]
        if show["id"] in news_ids:
            ep = latest_unplayed(eps, today, cfg["max_age_days"])
            ep = ep if fits(ep, lo, hi) else None
        else:
            ep = newest_unplayed_fitting(eps, lo, hi)
        if ep:
            out.append(ep)
    log.info("Podcasts: %d shows encontrados, %d revisados, %d episodios caben.",
             len(shows), min(len(shows), MAX_DISCOVERED_SHOWS), len(out))  # fmt: skip
    return out

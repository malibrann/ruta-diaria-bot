"""Podcasts: fijos (van aparte, sin contar en la duración) y descubiertos por búsqueda."""

import random
from datetime import date

from ruta_diaria.clients.spotify import SpotifyClient
from ruta_diaria.models import Episode

MIN_EPISODE_MS = 3 * 60_000  # debajo de esto suelen ser trailers o avisos
MAX_DISCOVERED_SHOWS = 8  # shows a revisar por día (una llamada a la API cada uno)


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


def fits(ep: Episode | None, max_ms: int) -> bool:
    return ep is not None and MIN_EPISODE_MS <= ep.duration_ms <= max_ms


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


def pick_episodes(candidates: list[Episode], min_ms: int, max_ms: int) -> list[Episode]:
    """Greedy en el orden dado: hasta alcanzar min_ms sin pasarse de max_ms."""
    chosen: list[Episode] = []
    total = 0
    for ep in candidates:
        if total >= min_ms:
            break
        if total + ep.duration_ms <= max_ms:
            chosen.append(ep)
            total += ep.duration_ms
    return chosen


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
    max_ms: int,
    rng: random.Random,
) -> list[Episode]:
    """Busca shows por `queries`, sortea algunos y toma su último episodio si cabe."""
    found = [s for q in cfg["queries"] for s in spotify.search_shows(q)]
    pinned_ids = {s["id"] for s in cfg.get("pinned") or []}
    shows = filter_shows(found, cfg["language"], pinned_ids, cfg.get("blocklist") or [])
    rng.shuffle(shows)
    out = []
    for show in shows[:MAX_DISCOVERED_SHOWS]:
        eps = [
            e
            for raw in spotify.show_episodes(show["id"])
            if (e := parse_episode(raw, show["name"]))
        ]
        # Solo el último: si no cabe no se busca uno más viejo (noticias atrasadas).
        ep = latest_unplayed(eps, today, cfg["max_age_days"])
        if fits(ep, max_ms):
            out.append(ep)
    return out

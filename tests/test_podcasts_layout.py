from datetime import date

from ruta_diaria.builder import append_extras, interleave
from ruta_diaria.models import Candidate, Episode, Track
from ruta_diaria.sources.podcasts import (
    filter_shows,
    fits,
    latest_unplayed,
    parse_episode,
    pick_episodes,
)

MIN = 60_000
TODAY = date(2026, 12, 9)


def ep(name: str, minutes: float = 10, day: int = 9, played: bool = False) -> Episode:
    return Episode(f"spotify:episode:{name}", name, "show", int(minutes * MIN),
                   date(2026, 12, day), played)  # fmt: skip


def song(uri: str, artist: str) -> Candidate:
    return Candidate(Track(uri, uri, artist, artist, 3 * MIN), "safe", 0.0)


# --- podcasts ---


def test_parse_episode_reads_fully_played_and_skips_imprecise_dates() -> None:
    raw = {"uri": "u", "name": "n", "duration_ms": 1, "release_date": "2026-12-08",
           "release_date_precision": "day", "resume_point": {"fully_played": True}}  # fmt: skip
    assert parse_episode(raw, "s") == Episode("u", "n", "s", 1, date(2026, 12, 8), True)
    assert parse_episode({**raw, "release_date_precision": "month"}, "s") is None
    assert parse_episode({**raw, "resume_point": None}, "s").fully_played is False


def test_latest_unplayed_skips_played_and_old() -> None:
    eps = [ep("new", played=True), ep("mid", day=8), ep("old", day=1)]
    assert latest_unplayed(eps, TODAY, 3).name == "mid"
    assert latest_unplayed([ep("old", day=1)], TODAY, 3) is None


def test_pick_episodes_fills_budget_in_order() -> None:
    chosen = pick_episodes([ep("a", 12), ep("b", 35), ep("c", 8)], 20 * MIN, 42 * MIN)
    assert [e.name for e in chosen] == ["a", "c"]


def test_pick_episodes_never_exceeds_budget() -> None:
    assert pick_episodes([ep("long", 90)], 20 * MIN, 42 * MIN) == []


def test_fits_duration_window() -> None:
    assert fits(ep("ok", 15), 23 * MIN)
    assert not fits(ep("long", 90), 23 * MIN)
    assert not fits(ep("trailer", 1), 23 * MIN)
    assert not fits(None, 23 * MIN)


def test_filter_shows_language_blocklist_dedupe_and_exclusions() -> None:
    shows = [
        {"id": "1", "name": "Noticias", "languages": ["es-MX"]},
        {"id": "1", "name": "Noticias", "languages": ["es-MX"]},
        {"id": "2", "name": "ASMR Datos", "languages": ["es"]},
        {"id": "3", "name": "News", "languages": ["en"]},
        {"id": "4", "name": "Fijo", "languages": ["es"]},
    ]
    assert [s["id"] for s in filter_shows(shows, "es", {"4"}, ["asmr"])] == ["1"]


# --- intercalado ---


def kinds(items: list) -> str:
    return "".join("E" if isinstance(i, Episode) else "S" for i in items)


def test_interleave_blocks() -> None:
    songs = [song(f"s{i}", f"a{i}") for i in range(10)]
    out = interleave(songs, [ep("x"), ep("y")], 4)
    assert kinds(out) == "SSSSESSSSESS"


def test_interleave_never_two_episodes_in_a_row() -> None:
    songs = [song(f"s{i}", f"a{i}") for i in range(3)]
    assert "EE" not in kinds(interleave(songs, [ep("x"), ep("y"), ep("z")], 4))
    assert kinds(interleave([], [ep("x"), ep("y")], 4)) == "E"


def test_interleave_avoids_same_artist_consecutive() -> None:
    songs = [song("1", "a"), song("2", "a"), song("3", "b"), song("4", "c")]
    artists = [c.track.artist_id for c in interleave(songs, [], 4)]
    assert all(x != y for x, y in zip(artists, artists[1:], strict=False))


def test_append_extras_goes_last_without_two_episodes_in_a_row() -> None:
    a, b = song("a", "a"), song("b", "b")
    assert kinds(append_extras([a, b], [ep("x")])) == "SSE"
    assert kinds(append_extras([a, b, ep("n")], [ep("x")])) == "SESE"
    assert kinds(append_extras([a, b, ep("n")], [ep("x"), ep("y")])) == "SESE"  # y no cabe

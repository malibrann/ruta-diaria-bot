from datetime import date

import pytest

from ruta_diaria.builder import append_extras, assemble, fill_block, plan_layout
from ruta_diaria.models import Candidate, Episode, Track
from ruta_diaria.sources.podcasts import (
    filter_shows,
    fits,
    latest_unplayed,
    newest_unplayed_fitting,
    parse_episode,
)

MIN = 60_000
TODAY = date(2026, 12, 9)


def ep(name: str, minutes: float = 10, day: int = 9, played: bool = False) -> Episode:
    return Episode(f"spotify:episode:{name}", name, "show", int(minutes * MIN),
                   date(2026, 12, day), played)  # fmt: skip


def song(uri: str, artist: str, source: str = "safe") -> Candidate:
    return Candidate(Track(uri, uri, artist, artist, 3 * MIN), source, 0.0)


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


def test_newest_unplayed_fitting_ignores_age_but_not_length_or_played() -> None:
    older = Episode("u", "older-ok", "show", 10 * MIN, date(2025, 1, 1), False)
    eps = [ep("new-long", 45), ep("new-played", 10, day=8, played=True), ep("old-ok", day=1), older]
    assert newest_unplayed_fitting(eps, 4 * MIN, 20 * MIN).name == "old-ok"
    assert newest_unplayed_fitting([ep("long", 45)], 4 * MIN, 20 * MIN) is None


def test_fits_duration_window() -> None:
    assert fits(ep("ok", 15), 4 * MIN, 20 * MIN)
    assert not fits(ep("long", 45), 4 * MIN, 20 * MIN)
    assert not fits(ep("trailer", 2), 4 * MIN, 20 * MIN)
    assert not fits(None, 4 * MIN, 20 * MIN)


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


def blocks_of(sizes: list[int]) -> list[list[Candidate]]:
    n = iter(range(100))
    return [[song(f"s{i}", f"a{i}") for i in (next(n) for _ in range(k))] for k in sizes]


def test_assemble_alternates_and_starts_and_ends_with_songs() -> None:
    out = assemble(blocks_of([2, 2, 2]), [ep("x"), ep("y")])
    assert kinds(out) == "SSESSESS"


def test_assemble_spreads_episodes_when_there_are_extra_blocks() -> None:
    out = assemble(blocks_of([1, 1, 1, 1, 1]), [ep("x"), ep("y")])
    assert kinds(out)[0] == kinds(out)[-1] == "S"
    assert "EE" not in kinds(out) and kinds(out).count("E") == 2


def test_assemble_never_more_episodes_than_gaps() -> None:
    assert kinds(assemble(blocks_of([2]), [ep("x")])) == "SS"
    assert kinds(assemble(blocks_of([2, 0, 2]), [ep("x"), ep("y")])) == "SSESS"  # vacío no cuenta


def test_assemble_avoids_same_artist_consecutive_within_block() -> None:
    block = [song("1", "a"), song("2", "a"), song("3", "b"), song("4", "c")]
    artists = [c.track.artist_id for c in assemble([block], [])]
    assert all(x != y for x, y in zip(artists, artists[1:], strict=False))


# --- plan del día ---


@pytest.mark.parametrize("n_eps", [0, 2, 6, 15])
def test_plan_stays_in_range_and_alternates_when_possible(n_eps: int) -> None:
    eps = [ep(f"e{i}", 10) for i in range(n_eps)]
    plan = plan_layout(eps, int(3.3 * MIN), 120 * MIN, 180 * MIN, 240 * MIN, (4, 6))
    total = sum(e.duration_ms for e in plan.episodes)
    total += plan.blocks * plan.songs_per_block * int(3.3 * MIN)
    assert 120 * MIN <= total <= 240 * MIN
    assert 4 <= plan.songs_per_block <= 6
    assert plan.blocks >= len(plan.episodes) + 1
    if n_eps >= 6:  # con podcasts de sobra: alternancia perfecta y cerca de 3 h
        assert plan.blocks == len(plan.episodes) + 1
        assert abs(total - 180 * MIN) <= 15 * MIN


# --- llenado de bloque ---


def test_fill_block_mixes_safe_and_discovery() -> None:
    safe = [song(f"s{i}", f"sa{i}") for i in range(10)]
    disc = [song(f"d{i}", f"da{i}", "discovery") for i in range(10)]
    out = fill_block(safe, disc, [], 5, 0.6, [], 3)
    assert [c.source for c in out].count("safe") == 3 and len(out) == 5


def test_fill_block_falls_back_and_respects_playlist_wide_rules() -> None:
    taken = [song("s0", "x"), song("t", "x")]
    safe = [song("s0", "a"), song("s1", "x")]  # s0 ya está; x ya llegó a su tope de 2
    disc: list[Candidate] = []
    fallback = [song(f"f{i}", f"fa{i}") for i in range(5)]
    out = fill_block(safe, disc, fallback, 4, 0.6, taken, 2)
    assert [c.track.uri for c in out] == ["f0", "f1", "f2", "f3"]


def test_append_extras_goes_last_without_two_episodes_in_a_row() -> None:
    a, b = song("a", "a"), song("b", "b")
    assert kinds(append_extras([a, b], [ep("x")])) == "SSE"
    assert kinds(append_extras([a, b, ep("n")], [ep("x")])) == "SESE"
    assert kinds(append_extras([a, b, ep("n")], [ep("x"), ep("y")])) == "SESE"  # y no cabe

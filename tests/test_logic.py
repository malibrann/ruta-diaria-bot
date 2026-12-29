import random

from ruta_diaria.models import Candidate, Track
from ruta_diaria.scoring import cap_per_artist, score
from ruta_diaria.sources.taste import build_profile, dedupe, parse_track, recent_playlist_ids

MIN = 60_000


def track(uri: str, artist: str = "a1", minutes: float = 3.0, name: str | None = None) -> Track:
    return Track(uri, name or uri, artist, artist.upper(), int(minutes * MIN))


def cand(t: Track, s: float = 0.0) -> Candidate:
    return Candidate(t, "safe", s)


# --- scoring ---


def test_score_is_reproducible_with_same_seed() -> None:
    tracks = [track(f"u{i}", artist=f"a{i}") for i in range(20)]
    a = score(tracks, "safe", {}, random.Random("2026-12-09"))
    b = score(tracks, "safe", {}, random.Random("2026-12-09"))
    c = score(tracks, "safe", {}, random.Random("2026-12-10"))
    assert a == b
    assert [x.track.uri for x in a] != [x.track.uri for x in c]


def test_score_favors_affinity() -> None:
    liked, other = track("liked", artist="fav"), track("other", artist="x")
    ranked = score([other, liked], "safe", {"fav": 1.0}, random.Random(0))
    assert ranked[0].track is liked  # afinidad 1.0 > jitter máximo 0.5


def test_cap_per_artist() -> None:
    cands = [cand(track(f"u{i}", artist="same")) for i in range(5)] + [cand(track("x", "b"))]
    assert [c.track.uri for c in cap_per_artist(cands, 2)] == ["u0", "u1", "x"]


# --- taste ---


def test_parse_track_skips_local_and_unplayable() -> None:
    base = {"uri": "spotify:track:1", "name": "N", "duration_ms": 1000,
            "artists": [{"id": "a", "name": "A"}]}  # fmt: skip
    assert parse_track(base) == Track("spotify:track:1", "N", "a", "A", 1000)
    assert parse_track({**base, "is_local": True}) is None
    assert parse_track({**base, "is_playable": False}) is None
    assert parse_track(None) is None


def test_profile_weights_short_term_and_rank_higher() -> None:
    profile = build_profile(
        {"short_term": [{"id": "s"}], "long_term": [{"id": "l1"}, {"id": "l2"}]}, []
    )
    assert profile["s"] == 1.0
    assert profile["s"] > profile["l1"] > profile["l2"]


def test_dedupe_by_uri_and_by_artist_title() -> None:
    tracks = [track("u1", name="Song"), track("u1"), track("u2", name="song")]
    assert [t.uri for t in dedupe(tracks)] == ["u1"]


def test_recent_playlist_ids_unique_and_excludes_bot_playlist() -> None:
    recent = [
        {"context": {"uri": "spotify:playlist:p1"}},
        {"context": {"uri": "spotify:album:a1"}},
        {"context": None},
        {"context": {"uri": "spotify:playlist:bot"}},
        {"context": {"uri": "spotify:playlist:p1"}},
        {"context": {"uri": "spotify:playlist:p2"}},
    ]
    assert recent_playlist_ids(recent, exclude="bot") == ["p1", "p2"]

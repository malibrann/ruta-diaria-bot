import random
from datetime import date

from ruta_diaria.history import recent_uris, record
from ruta_diaria.models import Track
from ruta_diaria.scoring import score

TODAY = date(2026, 12, 9)


def test_recent_uris_window_excludes_today_and_old() -> None:
    history = {
        "2026-12-09": ["hoy"],
        "2026-12-08": ["ayer"],
        "2026-12-02": ["hace7"],
        "2026-12-01": ["hace8"],
    }
    assert recent_uris(history, TODAY, 7) == {"ayer", "hace7"}


def test_record_replaces_today_and_prunes_after_30_days() -> None:
    history = {"2026-12-09": ["vieja corrida"], "2026-11-09": ["30d"], "2026-11-08": ["31d"]}
    out = record(history, TODAY, ["nueva"])
    assert out == {"2026-12-09": ["nueva"], "2026-11-09": ["30d"]}


def test_recent_tracks_sink_below_everything_else() -> None:
    fav = Track("u:fav", "t", "fav", "Fav", 1)
    other = Track("u:other", "t", "nobody", "Nobody", 1)
    ranked = score([fav, other], "safe", {"fav": 1.0}, random.Random(0), recent={"u:fav"})
    assert [c.track.uri for c in ranked] == ["u:other", "u:fav"]


def test_penalty_keeps_rng_stream_stable() -> None:
    tracks = [Track(f"u{i}", "t", f"a{i}", "A", 1) for i in range(5)]
    plain = score(tracks, "safe", {}, random.Random(1))
    penalized = score(tracks, "safe", {}, random.Random(1), recent={"u0"})
    assert [c.track.uri for c in penalized if c.track.uri != "u0"] == [
        c.track.uri for c in plain if c.track.uri != "u0"
    ]

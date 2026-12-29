import datetime as dt

import pytest

from ruta_diaria.__main__ import target_date


@pytest.mark.parametrize(
    "now",
    [
        dt.datetime(2026, 12, 28, 22, 17),  # a tiempo
        dt.datetime(2026, 12, 28, 23, 59),
        dt.datetime(2026, 12, 29, 0, 30),  # retrasada pasada la medianoche
        dt.datetime(2026, 12, 29, 9, 0),  # retrasada hasta la mañana
        dt.datetime(2026, 12, 29, 11, 59),
    ],
)
def test_scheduled_run_builds_the_next_morning(now: dt.datetime) -> None:
    assert target_date(now, scheduled=True) == dt.date(2026, 12, 29)


def test_manual_run_is_always_today() -> None:
    assert target_date(dt.datetime(2026, 12, 28, 22), scheduled=False) == dt.date(2026, 12, 28)

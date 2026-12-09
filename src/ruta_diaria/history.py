"""Historial de lo que ya sonó: {"AAAA-MM-DD": [uris]} en state/history.json."""

import json
from datetime import date, timedelta
from pathlib import Path

KEEP_DAYS = 30


def load(path: Path) -> dict[str, list[str]]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def save(path: Path, history: dict[str, list[str]]) -> None:
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(history, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def recent_uris(history: dict[str, list[str]], today: date, days: int) -> set[str]:
    """URIs que sonaron en los `days` días anteriores. Hoy no cuenta: re-correr el mismo día
    debe dar la misma playlist, no penalizar la que acaba de generarse."""
    since = today - timedelta(days=days)
    return {
        uri
        for day, uris in history.items()
        if since <= date.fromisoformat(day) < today
        for uri in uris
    }


def record(history: dict[str, list[str]], today: date, uris: list[str]) -> dict[str, list[str]]:
    """Agrega (o reemplaza) el día de hoy y poda lo de más de KEEP_DAYS."""
    oldest = today - timedelta(days=KEEP_DAYS)
    kept = {d: u for d, u in history.items() if date.fromisoformat(d) >= oldest}
    return kept | {today.isoformat(): uris}

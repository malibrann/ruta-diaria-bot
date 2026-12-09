"""Llenado por duración (puro)."""

from ruta_diaria.models import Candidate


def fill_duration(cands: list[Candidate], target_ms: int, tolerance_ms: int) -> list[Candidate]:
    """Greedy en el orden dado: toma cada canción que quepa sin pasarse de target + tolerancia,
    y para en cuanto alcanza target − tolerancia. Si no hay material suficiente, queda corta."""
    chosen: list[Candidate] = []
    total = 0
    for c in cands:
        if total >= target_ms - tolerance_ms:
            break
        if total + c.track.duration_ms <= target_ms + tolerance_ms:
            chosen.append(c)
            total += c.track.duration_ms
    return chosen

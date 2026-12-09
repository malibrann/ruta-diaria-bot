"""Llenado por duración e intercalado (puros)."""

from ruta_diaria.models import Candidate, Episode
from ruta_diaria.scoring import cap_per_artist


def fill_mix(
    pools: list[tuple[list[Candidate], float]], min_ms: int, max_ms: int, max_per_artist: int
) -> list[Candidate]:
    """Llena cada pool con su proporción de [min_ms, max_ms]; el último pool (el seguro,
    el más grande) completa lo que falte. Tope por artista y sin repetir URI entre pools."""
    chosen: list[Candidate] = []
    for i, (cands, share) in enumerate(pools):
        used_ms = sum(c.track.duration_ms for c in chosen)
        if i == len(pools) - 1:
            lo, hi = min_ms - used_ms, max_ms - used_ms
        else:
            lo, hi = int(min_ms * share), int(max_ms * share)
        uris = {c.track.uri for c in chosen}
        fresh = [c for c in cands if c.track.uri not in uris]
        # cap_per_artist conserva el orden: lo ya elegido entra primero y cuenta para el tope.
        allowed = cap_per_artist(chosen + fresh, max_per_artist)[len(chosen) :]
        chosen += fill_duration(allowed, lo, hi)
    return chosen


def spread_artists(songs: list[Candidate]) -> list[Candidate]:
    """Reordena lo mínimo para no repetir artista seguido (si es posible)."""
    pending, out = list(songs), []
    while pending:
        prev = out[-1].track.artist_id if out else None
        i = next((i for i, c in enumerate(pending) if c.track.artist_id != prev), 0)
        out.append(pending.pop(i))
    return out


def interleave(
    songs: list[Candidate], episodes: list[Episode], songs_per_block: int
) -> list[Candidate | Episode]:
    """Bloques de canciones separados por un episodio; nunca dos episodios seguidos.
    Si hay pocas canciones, los bloques se achican para que todos los episodios queden separados."""
    songs = spread_artists(songs)
    episodes = episodes[: max(len(songs), 1)]  # sin canciones que los separen, sobra el resto
    if episodes:
        songs_per_block = max(1, min(songs_per_block, len(songs) // len(episodes)))
    out: list[Candidate | Episode] = []
    for i, ep in enumerate(episodes):
        out += songs[i * songs_per_block : (i + 1) * songs_per_block]
        out.append(ep)
    out += songs[len(episodes) * songs_per_block :]
    return out


def append_extras(
    playlist: list[Candidate | Episode], extras: list[Episode]
) -> list[Candidate | Episode]:
    """Agrega episodios extra al final sin dejar dos episodios seguidos
    (si la lista termina en episodio, la última canción pasa detrás de él).
    Un extra que no se puede separar con una canción se omite."""
    out = list(playlist)
    for ep in extras:
        if out and isinstance(out[-1], Episode):
            # El swap deja out[-1] junto a out[-3]: ninguno de los dos puede ser episodio.
            if len(out) < 2 or isinstance(out[-2], Episode):
                continue
            if len(out) >= 3 and isinstance(out[-3], Episode):
                continue
            out[-2], out[-1] = out[-1], out[-2]
        out.append(ep)
    return out


def podcast_cap(duration_max_ms: int, tolerance_ms: int) -> int:
    """Tope de podcasts descubiertos: la música debe poder igualarlos sin pasar duration_max."""
    return (duration_max_ms - 2 * tolerance_ms) // 2


def music_window(
    podcast_ms: int, duration_min_ms: int, duration_max_ms: int, tolerance_ms: int
) -> tuple[int, int]:
    """(mín, máx) de música: completar duration_min y nunca menos música que podcast."""
    lo = max(duration_min_ms - podcast_ms, podcast_ms)
    return lo, min(lo + 2 * tolerance_ms, duration_max_ms - podcast_ms)


def fill_duration(cands: list[Candidate], min_ms: int, max_ms: int) -> list[Candidate]:
    """Greedy en el orden dado: toma cada canción que quepa sin pasarse de max_ms,
    y para en cuanto alcanza min_ms. Si no hay material suficiente, queda corta."""
    chosen: list[Candidate] = []
    total = 0
    for c in cands:
        if total >= min_ms:
            break
        if total + c.track.duration_ms <= max_ms:
            chosen.append(c)
            total += c.track.duration_ms
    return chosen

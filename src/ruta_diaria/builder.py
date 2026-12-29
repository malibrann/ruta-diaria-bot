"""Plan del día, llenado de bloques y armado final (puros)."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from ruta_diaria.models import Candidate, Episode

MAX_BLOCKS = 16


@dataclass(frozen=True)
class Plan:
    episodes: list[Episode]  # los que entran, en orden
    blocks: int  # bloques de canciones (siempre uno más que episodios, o más si faltan)
    songs_per_block: int


def plan_layout(
    episodes: list[Episode],
    avg_song_ms: int,
    lo_ms: int,
    target_ms: int,
    hi_ms: int,
    songs_range: tuple[int, int],
) -> Plan:
    """Elige cuántos episodios (en el orden dado), bloques y canciones por bloque.

    Prioridad: quedar en [lo, hi]; luego alternancia perfecta (bloques = episodios + 1,
    los bloques de más van seguidos sin podcast); luego acercarse al objetivo.
    """
    best: tuple[tuple, Plan] | None = None
    podcast_ms = 0
    for k in range(len(episodes) + 1):
        if k:
            podcast_ms += episodes[k - 1].duration_ms
        for n in range(k + 1, MAX_BLOCKS + 1):
            for s in range(songs_range[0], songs_range[1] + 1):
                total = podcast_ms + n * s * avg_song_ms
                key = (not lo_ms <= total <= hi_ms, n - k - 1, abs(total - target_ms))
                if best is None or key < best[0]:
                    best = (key, Plan(episodes[:k], n, s))
    assert best is not None
    return best[1]


def fill_block(
    safe: list[Candidate],
    discovery: list[Candidate],
    n: int,
    safe_share: float,
    taken: list[Candidate],
    max_per_artist: int,
) -> list[Candidate]:
    """n canciones: la parte segura según `safe_share`, el resto de descubrimiento; si un
    pool no alcanza, completa el otro (puede quedar corto). Sin repetir URI de `taken`
    y con tope por artista contando lo ya elegido en toda la playlist."""
    used = {c.track.uri for c in taken}
    counts = Counter(c.track.artist_id for c in taken)
    out: list[Candidate] = []

    def take(cands: list[Candidate], limit: int) -> None:
        for c in cands:
            if len(out) >= limit:
                return
            if c.track.uri in used or counts[c.track.artist_id] >= max_per_artist:
                continue
            out.append(c)
            used.add(c.track.uri)
            counts[c.track.artist_id] += 1

    take(safe, round(n * safe_share))
    take(discovery, n)
    take(safe, n)
    return out


def spread[T](items: list[T], key: Callable[[T], object]) -> list[T]:
    """Reordena lo mínimo para no repetir `key` seguido (si es posible); el primero se queda."""
    pending, out = list(items), []
    while pending:
        prev = key(out[-1]) if out else None
        i = next((i for i, x in enumerate(pending) if key(x) != prev), 0)
        out.append(pending.pop(i))
    return out


def spread_artists(songs: list[Candidate]) -> list[Candidate]:
    return spread(songs, key=lambda c: c.track.artist_id)


def assemble(blocks: list[list[Candidate]], episodes: list[Episode]) -> list[Candidate | Episode]:
    """Bloques con los episodios repartidos en los huecos entre ellos: empieza y termina
    con canciones y nunca hay dos episodios seguidos. Bloques vacíos se ignoran."""
    blocks = [b for b in blocks if b]
    gaps = len(blocks) - 1
    episodes = episodes[: max(gaps, 0)]
    # Hueco i (tras el bloque i) lleva episodio si cae en el reparto uniforme.
    slots = {round((j + 1) * len(blocks) / (len(episodes) + 1)) - 1 for j in range(len(episodes))}
    out: list[Candidate | Episode] = []
    pending = iter(episodes)
    for i, block in enumerate(blocks):
        out += spread_artists(block)
        if i in slots:
            out.append(next(pending))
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

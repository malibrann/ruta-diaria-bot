from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Track:
    uri: str
    name: str
    artist_id: str  # artista principal
    artist: str
    duration_ms: int


@dataclass(frozen=True)
class Episode:
    uri: str
    name: str
    show: str
    duration_ms: int
    release_date: date
    fully_played: bool


@dataclass(frozen=True)
class Candidate:
    track: Track
    source: str  # safe | discovery
    score: float
    block: str = ""  # género o tema del bloque al que va

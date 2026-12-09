from dataclasses import dataclass


@dataclass(frozen=True)
class Track:
    uri: str
    name: str
    artist_id: str  # artista principal
    artist: str
    duration_ms: int


@dataclass(frozen=True)
class Candidate:
    track: Track
    source: str  # safe | discovery | theme
    score: float

"""Resolución (artista, título) externo → Track de Spotify, e IDs de Deezer; con caché."""

import json
import re
import unicodedata
from dataclasses import asdict
from pathlib import Path

from ruta_diaria.clients.deezer import DeezerClient
from ruta_diaria.clients.spotify import SpotifyClient
from ruta_diaria.models import Track
from ruta_diaria.sources.taste import parse_track

_BRACKETS = re.compile(r"[\(\[].*?[\)\]]")
_DASH_SUFFIX = re.compile(r"\s+-\s+.*$")  # "Song - Remastered 2011"
_FEAT = re.compile(r"\s+(feat\.?|ft\.?|featuring|with)\s.*$")
_NON_WORD = re.compile(r"[^\w]+")


def normalize(s: str) -> str:
    """Minúsculas, sin acentos, sin (paréntesis), sufijos " - ..." ni "feat."."""
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    s = s.casefold()
    s = _DASH_SUFFIX.sub("", _BRACKETS.sub("", s))
    s = _FEAT.sub("", s)
    return _NON_WORD.sub(" ", s).strip()


def matches(raw: dict, artist: str, title: str) -> bool:
    return normalize(raw.get("name", "")) == normalize(title) and any(
        normalize(a["name"]) == normalize(artist) for a in raw.get("artists", [])
    )


class Resolver:
    def __init__(self, spotify: SpotifyClient, cache: dict[str, dict | None]) -> None:
        self._spotify = spotify
        self.cache = cache

    def resolve(self, artist: str, title: str) -> Track | None:
        key = f"{normalize(artist)}|{normalize(title)}"
        if key in self.cache:
            hit = self.cache[key]
            return Track(**hit) if hit else None
        query = 'track:"{}" artist:"{}"'.format(title.replace('"', ""), artist.replace('"', ""))
        found = None
        for raw in self._spotify.search_tracks(query):
            if matches(raw, artist, title) and (found := parse_track(raw)):
                break
        # Los negativos también se cachean: ahorran la misma búsqueda fallida cada día.
        self.cache[key] = asdict(found) if found else None
        return found


def load_cache(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def save_cache(path: Path, cache: dict) -> None:
    path.parent.mkdir(exist_ok=True)
    text = json.dumps(cache, ensure_ascii=False, indent=1, sort_keys=True)
    path.write_text(text + "\n", encoding="utf-8")


def deezer_artist_id(deezer: DeezerClient, cache: dict[str, int | None], name: str) -> int | None:
    """ID de Deezer por coincidencia exacta normalizada del nombre (cacheado, también negativos)."""
    key = normalize(name)
    if key not in cache:
        cache[key] = next(
            (a["id"] for a in deezer.search_artists(name) if normalize(a["name"]) == key), None
        )
    return cache[key]

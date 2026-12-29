"""Familias de género: agrupan géneros parecidos para que cada bloque suene a una sola cosa.

Los géneros finos (tags de MusicBrainz vía ListenBrainz, o nombres de géneros de Deezer)
se asignan a una familia por palabras clave. Cada artista toma la familia de su género
principal; un bloque solo acepta canciones de su familia.
"""

import logging

from ruta_diaria.clients.listenbrainz import ListenBrainzClient, ListenBrainzError
from ruta_diaria.sources.resolve import normalize

# El orden importa: gana la primera familia con una palabra que aparezca en el género
# ("trap latino" → urbano antes que hip hop; "alternative metal" → metal antes que rock;
# "jazz rap" → hip hop antes que jazz).
FAMILIES: list[tuple[str, tuple[str, ...]]] = [
    ("regional mexicano", ("corrido", "regional mex", "banda", "norten", "sierren", "mariachi",
                           "ranchera", "grupero", "duranguense", "tejano", "musica mexicana",
                           "traditional mexicano")),
    ("urbano latino", ("reggaet", "trap latino", "latin trap", "dembow", "perreo", "urbano",
                       "latin urban")),
    ("cumbia y tropical", ("cumbia", "salsa", "bachata", "merengue", "tropical", "vallenato")),
    ("reggae", ("reggae", "dancehall", "ska")),
    ("hip hop", ("hip hop", "rap", "trap", "drill", "grime", "boom bap")),
    ("metal", ("metal", "deathcore", "djent")),
    ("rock", ("rock", "punk", "grunge", "indie", "shoegaze", "psychedeli", "emo", "garage",
              "alternativ", "new wave", "post punk")),
    ("electrónica", ("electro", "house", "techno", "edm", "dance", "trance", "dubstep", "synth",
                     "ambient", "drum and bass")),
    ("r&b y soul", ("r b", "rnb", "soul", "funk", "neo soul")),
    ("jazz y blues", ("jazz", "blues")),
    ("folk y country", ("folk", "country", "singer songwriter", "bluegrass")),
    ("pop", ("pop",)),
]  # fmt: skip
LOOKUP_BUDGET = 400  # consultas nuevas a LB por corrida (~1/s); lo demás queda en caché

log = logging.getLogger(__name__)


def family_of(genres: list[str]) -> str | None:
    """Familia del primer género (en orden de importancia) que encaje en alguna."""
    for genre in genres:
        g = f" {normalize(genre).replace('-', ' ')} "
        for family, words in FAMILIES:
            if any(w in g for w in words):
                return family
    return None


class GenreIndex:
    """Géneros por artista (nombre normalizado), con caché persistente y presupuesto
    de consultas. Sin token de LB o sin presupuesto, el artista queda desconocido."""

    def __init__(
        self,
        listenbrainz: ListenBrainzClient | None,
        cache: dict[str, list[str]],
        budget: int = LOOKUP_BUDGET,
    ) -> None:
        self._lb = listenbrainz
        self.cache = cache
        self._budget = budget

    def tags(self, artist: str, title: str) -> list[str] | None:
        """None = desconocido (no se pudo consultar); [] = LB no le conoce géneros."""
        key = normalize(artist)
        if key in self.cache:
            return self.cache[key]
        if self._lb is None or self._budget <= 0:
            return None
        self._budget -= 1
        try:
            self.cache[key] = self._lb.artist_genres(artist, title)
        except ListenBrainzError as e:  # sin caché: se reintenta otro día
            log.warning("Géneros de %s no disponibles (%s).", artist, e)
            return None
        return self.cache[key]

    def family(self, artist: str, title: str) -> str | None:
        return family_of(self.tags(artist, title) or [])

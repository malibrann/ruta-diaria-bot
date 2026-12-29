import random

import httpx
import pytest
import respx

from ruta_diaria.clients import deezer as deezer_mod
from ruta_diaria.clients.deezer import API as DEEZER
from ruta_diaria.clients.deezer import DeezerClient, DeezerError
from ruta_diaria.clients.listenbrainz import API as LB
from ruta_diaria.clients.listenbrainz import ListenBrainzClient, ListenBrainzError
from ruta_diaria.models import Track
from ruta_diaria.sources.blocks import (
    BlockSpec,
    pick_blocks,
    popular_specs,
    taste_specs,
    with_genres,
)
from ruta_diaria.sources.discovery import fetch_discovery
from ruta_diaria.sources.resolve import Resolver, deezer_artist_id, normalize
from ruta_diaria.sources.taste import Taste

MIN = 60_000


def raw_track(uri: str, title: str, artist: str) -> dict:
    return {"uri": uri, "name": title, "duration_ms": 3 * MIN,
            "artists": [{"id": f"id-{artist}", "name": artist}]}  # fmt: skip


class FakeSpotify:
    def __init__(self, results: dict[str, list[dict]]) -> None:
        self.results, self.queries = results, []

    def search_tracks(self, query: str) -> list[dict]:
        self.queries.append(query)
        return self.results.get(query, [])


class FakeDeezer:
    """artists: nombre → id; related: id → [nombres]; top: id → [títulos]."""

    def __init__(self, artists: dict, related: dict, top: dict) -> None:
        self.artists, self.rel, self.tops, self.searches = artists, related, top, 0
        self.names = {v: k for k, v in artists.items()}

    def search_artists(self, name: str) -> list[dict]:
        self.searches += 1
        return [{"id": i, "name": n} for n, i in self.artists.items() if n.lower() == name.lower()]

    def related(self, artist_id: int, limit: int = 15) -> list[dict]:
        return [{"id": self.artists[n], "name": n} for n in self.rel.get(artist_id, [])]

    def top(self, artist_id: int, limit: int = 5) -> list[tuple[str, str]]:
        return [(self.names[artist_id], t) for t in self.tops.get(artist_id, [])][:limit]


# --- cliente Deezer ---


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(deezer_mod.time, "sleep", lambda s: None)


@respx.mock
def test_deezer_top_parses_and_retries_quota_error() -> None:
    respx.get(f"{DEEZER}/artist/1/top").mock(
        side_effect=[
            httpx.Response(200, json={"error": {"type": "Exception", "code": 4}}),
            httpx.Response(200, json={"data": [{"title": "S", "artist": {"name": "A"}}]}),
        ]
    )
    assert DeezerClient().top(1) == [("A", "S")]


@respx.mock
def test_deezer_no_data_is_empty_and_other_errors_raise() -> None:
    respx.get(f"{DEEZER}/artist/1/related").respond(json={"error": {"code": 800}})
    respx.get(f"{DEEZER}/artist/2/related").respond(json={"error": {"code": 100}})
    assert DeezerClient().related(1) == []
    with pytest.raises(DeezerError):
        DeezerClient().related(2)


def test_deezer_artist_id_exact_match_and_cache() -> None:
    deezer = FakeDeezer({"Junior H": 10}, {}, {})
    cache: dict = {}
    assert deezer_artist_id(deezer, cache, "Junior H") == 10
    assert deezer_artist_id(deezer, cache, "junior h") == 10
    assert deezer_artist_id(deezer, cache, "Nadie") is None
    assert deezer_artist_id(deezer, cache, "Nadie") is None
    assert deezer.searches == 2


# --- cliente ListenBrainz ---


@respx.mock
def test_lb_radio_parses_jspf_and_sends_token() -> None:
    route = respx.get(f"{LB}/explore/lb-radio").respond(
        json={"payload": {"jspf": {"playlist": {"track": [
            {"creator": "The Strokes", "title": "Reptilia"}, {"title": "sin artista"}]}}}}
    )  # fmt: skip
    assert ListenBrainzClient("tok").tag_radio(["rock", "2000s"]) == [("The Strokes", "Reptilia")]
    req = route.calls[0].request
    assert req.headers["Authorization"] == "Token tok"
    assert req.url.params["prompt"] == "tag:(rock, 2000s)"


@respx.mock
def test_lb_radio_relaxes_to_or_when_all_tags_give_too_few() -> None:
    def reply(request):  # AND sin pistas → 400 (así responde LB); OR sí trae
        if request.url.params["prompt"].endswith("::or"):
            return httpx.Response(200, json={"payload": {"jspf": {"playlist": {"track": [
                {"creator": "Junior H", "title": "Y Lloro"}]}}}})  # fmt: skip
        return httpx.Response(400, json={"error": "no recordings"})

    route = respx.get(f"{LB}/explore/lb-radio").mock(side_effect=reply)
    assert ListenBrainzClient("tok").tag_radio(["corridos tumbados", "regional mexicano"]) == [
        ("Junior H", "Y Lloro")
    ]
    assert route.calls[1].request.url.params["prompt"] == (
        "tag:(corridos tumbados, regional mexicano)::or"
    )


def lookup_reply(artists: list[tuple[str, str]], tags: list[tuple[str, str, int, bool]]) -> dict:
    """artists: (nombre, mbid); tags: (mbid, tag, count, es_género)."""
    return {"metadata": {
        "artist": {"artists": [{"name": n, "artist_mbid": m} for n, m in artists]},
        "tag": {"artist": [{"artist_mbid": m, "tag": t, "count": c,
                            **({"genre_mbid": "g"} if g else {})} for m, t, c, g in tags]},
    }}  # fmt: skip


@respx.mock
def test_lb_artist_genres_only_genres_of_that_artist_by_count() -> None:
    route = respx.get(f"{LB}/metadata/lookup/").respond(json=lookup_reply(
        [("Junior H", "jh"), ("Snow", "sn")],
        [("jh", "regional mexicano", 2, True), ("jh", "corrido tumbado", 5, True),
         ("jh", "mexican", 9, False), ("sn", "hip hop", 20, True), ("jh", "sierreño", 1, True),
         ("jh", "trap", 1, True)],
    ))  # fmt: skip
    genres = ListenBrainzClient("tok").artist_genres("Junior H", "Te Alejaste")
    assert genres == ["corrido tumbado", "regional mexicano", "sierreño"]  # top 3, sin "mexican"
    assert route.calls[0].request.url.params["recording_name"] == "Te Alejaste"


@respx.mock
def test_lb_artist_genres_single_credit_tolerates_accents() -> None:
    respx.get(f"{LB}/metadata/lookup/").respond(
        json=lookup_reply([("Carín León", "cl")], [("cl", "regional mexicano", 3, True)])
    )
    assert ListenBrainzClient("tok").artist_genres("Carin Leon", "X") == ["regional mexicano"]


class GenresLB:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def artist_genres(self, artist: str, title: str) -> list[str]:
        self.calls.append(artist)
        if artist == "Down":
            raise ListenBrainzError("HTTP 503")
        return {"A": ["rock"], "B": []}[artist]


def test_with_genres_uses_cache_and_skips_failures() -> None:
    taste = Taste(
        {"a": 1.0, "b": 0.9, "c": 0.8, "d": 0.7},
        [
            Track("u1", "s", "a", "A", 1),
            Track("u2", "s", "b", "B", 1),
            Track("u3", "s", "d", "Down", 1),
        ],
        {"a": "A", "b": "B", "c": "C", "d": "Down"},
    )  # c no tiene canciones mías: no se puede ubicar
    cache = {"a": ["cached"]}
    lb = GenresLB()
    out = with_genres(taste, lb, cache)
    assert lb.calls == ["B", "Down"]
    assert out.genres == {"a": ["cached"]}
    assert cache == {"a": ["cached"], "b": []}  # vacío se cachea; la falla no


@respx.mock
def test_lb_errors_never_leak_token() -> None:
    respx.get(f"{LB}/explore/lb-radio").respond(401, json={"error": "auth"})
    with pytest.raises(ListenBrainzError) as exc:
        ListenBrainzClient("SECRETTOKEN").tag_radio(["rock"])
    assert "SECRETTOKEN" not in str(exc.value)


# --- resolución ---


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Canción (Remastered 2011)", "cancion"),
        ("Song - Live at Wembley", "song"),
        ("Tempest feat. Someone", "tempest"),
        ("Beyoncé", "beyonce"),
        ("¿Qué Tan Cerca Es Cerca?", "que tan cerca es cerca"),
    ],
)
def test_normalize(a: str, b: str) -> None:
    assert normalize(a) == b


def test_resolver_validates_match_and_caches_hits_and_misses() -> None:
    q_ok = 'track:"Song" artist:"Band"'
    q_bad = 'track:"Nope" artist:"Band"'
    spotify = FakeSpotify({
        q_ok: [raw_track("u:wrong", "Song", "Other"), raw_track("u:ok", "Song (Live)", "Band")],
        q_bad: [raw_track("u:x", "Different", "Band")],
    })  # fmt: skip
    resolver = Resolver(spotify, {})
    assert resolver.resolve("Band", "Song").uri == "u:ok"
    assert resolver.resolve("Band", "Nope") is None
    assert resolver.resolve("band", "SONG").uri == "u:ok"  # de caché
    assert resolver.resolve("Band", "Nope") is None  # negativo de caché
    assert len(spotify.queries) == 2


# --- descubrimiento ---


def test_discovery_skips_known_artists_and_known_songs() -> None:
    known = Track("u:known", "Hit", "id-New", "New", 3 * MIN)
    taste = Taste({"id-Mine": 1.0}, [known], {"id-Mine": "Mine", "id-Also": "Also Mine"})
    deezer = FakeDeezer(
        artists={"Mine": 1, "Also Mine": 2, "New": 3},
        related={1: ["Also Mine", "New"]},
        top={3: ["Hit", "Fresh"], 2: ["X"]},
    )
    spotify = FakeSpotify({
        'track:"Hit" artist:"New"': [raw_track("u:known", "Hit", "New")],
        'track:"Fresh" artist:"New"': [raw_track("u:fresh", "Fresh", "New")],
    })  # fmt: skip
    tracks, affinity = fetch_discovery(
        deezer, Resolver(spotify, {}), {}, taste, random.Random(0), seeds=[("Mine", 1.0)]
    )
    assert [t.uri for t in tracks] == ["u:fresh"]
    assert affinity == {"id-New": 1.0}  # primer similar no conocido: match 1.0 × semilla 1.0


# --- bloques ---


def test_taste_specs_rank_genres_by_affinity_and_keep_their_artists() -> None:
    taste = Taste(
        {"a": 1.0, "b": 0.5, "c": 0.2},
        [],
        {"a": "A", "b": "B", "c": "C"},
        {"a": ["sierreno", "corridos"], "b": ["corridos"], "c": ["pop"]},
    )
    specs = taste_specs(taste)
    assert [s.name for s in specs] == ["corridos", "sierreno", "pop"]
    assert specs[0].seeds == ("A", "B") and specs[0].weight == 1.5


class ChartDeezer:
    def genres(self) -> list[dict]:
        return [{"id": 1, "name": "Rock"}, {"id": 2, "name": "Infantil"}]

    def chart(self, genre_id: int, limit: int = 50) -> list[tuple[str, str]]:
        return {1: [("Mine", "Hit"), ("Other", "X")], 2: [("Kids", "Y")]}[genre_id]


def test_popular_specs_only_charts_with_my_artists() -> None:
    taste = Taste({"m": 0.8}, [], {"m": "Mine"})
    [spec] = popular_specs(ChartDeezer(), taste)
    assert (spec.name, spec.weight, spec.seeds) == ("Rock", 0.8, ("Mine",))
    assert ("Other", "X") in spec.pairs


def test_pick_blocks_no_repeats_forced_first_and_pads_with_favorites() -> None:
    families = {
        "taste": [BlockSpec("rock", "taste"), BlockSpec("pop", "taste")],
        "popular": [BlockSpec("Rock", "popular")],  # mismo género que "rock": no se repite
        "themes": [BlockSpec("t", "theme")],
    }
    shares = {"taste": 0.5, "popular": 0.3, "themes": 0.2}
    forced = families["themes"][0]
    out = pick_blocks(families, shares, 5, random.Random(1), forced)
    names = [b.name.lower() for b in out]
    assert out[0] is forced and len(out) == 5
    assert names.count("rock") == 1 and names.count("t") == 1
    assert names[-1] == "tus favoritas"
    assert pick_blocks(families, shares, 5, random.Random(1), forced) == out  # reproducible


def test_pick_blocks_skips_families_with_zero_share() -> None:
    families = {"taste": [BlockSpec("rock", "taste")], "themes": [BlockSpec("t", "theme")]}
    out = pick_blocks(families, {"taste": 1.0, "themes": 0}, 2, random.Random(0))
    assert [b.name for b in out] == ["rock", "tus favoritas"]

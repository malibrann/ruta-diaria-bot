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
    fetch_block,
    pick_blocks,
    popular_specs,
    taste_specs,
)
from ruta_diaria.sources.discovery import fetch_discovery
from ruta_diaria.sources.genres import GenreIndex, family_of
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


# --- familias de género ---


@pytest.mark.parametrize(
    ("genres", "family"),
    [
        (["corrido tumbado"], "regional mexicano"),
        (["Sierreño"], "regional mexicano"),
        (["Traditional Mexicano"], "regional mexicano"),
        (["trap latino", "hip hop"], "urbano latino"),  # el primero manda
        (["Reggaetón"], "urbano latino"),
        (["jazz rap"], "hip hop"),
        (["Rap/Hip Hop"], "hip hop"),
        (["alternative metal", "nu metal"], "metal"),
        (["neo-psychedelia"], "rock"),
        (["R&B"], "r&b y soul"),
        (["dancehall"], "reggae"),
        (["british", "indie rock"], "rock"),  # lo que no es género se salta
        (["Latin Music"], None),
        ([], None),
    ],
)
def test_family_of(genres: list[str], family: str | None) -> None:
    assert family_of(genres) == family


class TagsLB:
    def __init__(self, tags: dict[str, list[str]]) -> None:
        self.tags, self.calls = tags, []

    def artist_genres(self, artist: str, title: str) -> list[str]:
        self.calls.append(artist)
        if artist == "Down":
            raise ListenBrainzError("HTTP 503")
        return self.tags.get(artist, [])


def test_genre_index_caches_by_name_skips_failures_and_respects_budget() -> None:
    lb = TagsLB({"Peso Pluma": ["corrido tumbado"]})
    index = GenreIndex(lb, {"deftones": ["nu metal"]}, budget=3)
    assert index.family("Deftones", "x") == "metal"  # de caché
    assert index.family("Peso Pluma", "x") == "regional mexicano"
    assert index.family("PESO PLUMA", "y") == "regional mexicano"  # misma clave
    assert index.tags("Down", "x") is None  # la falla no se cachea...
    assert index.tags("Nobody", "x") == []  # ...lo vacío sí
    assert index.tags("Other", "x") is None  # sin presupuesto: desconocido
    assert lb.calls == ["Peso Pluma", "Down", "Nobody"]
    assert "down" not in index.cache and index.cache["nobody"] == []
    assert GenreIndex(None, {}).tags("A", "x") is None


@respx.mock
@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(200, content=b""),
        httpx.Response(200, text="<html>"),
        httpx.ConnectTimeout("t"),
    ],
)
def test_lb_flaky_responses_raise_lb_error(reply: object) -> None:
    respx.get(f"{LB}/metadata/lookup/").mock(side_effect=[reply])
    with pytest.raises(ListenBrainzError):
        ListenBrainzClient("tok").artist_genres("A", "B")


@respx.mock
def test_lb_lookup_not_found_is_empty() -> None:
    respx.get(f"{LB}/metadata/lookup/").respond(json={})
    assert ListenBrainzClient("tok").artist_genres("Nadie", "Nada") == []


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


def test_taste_specs_count_artists_only_in_their_own_family() -> None:
    tracks = [Track("u1", "s", "a", "A", 1), Track("u2", "s", "b", "B", 1),
              Track("u3", "s", "c", "C", 1)]  # fmt: skip
    taste = Taste({"a": 1.0, "b": 0.5, "c": 0.2}, tracks, {"a": "A", "b": "B", "c": "C"})
    index = GenreIndex(None, {
        "a": ["corrido tumbado", "trap latino"],  # familia regional: "trap latino" no cuenta
        "b": ["corrido tumbado", "sierreno"],
        "c": ["pop"],
    })  # fmt: skip
    families = {t.uri: index.family(t.artist, t.name) for t in tracks}
    specs = taste_specs(taste, families, index)
    assert [s.name for s in specs] == ["corrido tumbado", "sierreno", "pop"]
    assert specs[0].seeds == ("A", "B") and specs[0].weight == 1.5
    assert specs[0].family == "regional mexicano"


class ChartDeezer:
    def genres(self) -> list[dict]:
        return [{"id": 1, "name": "Rap/Hip Hop"}, {"id": 2, "name": "Latin Music"},
                {"id": 3, "name": "Rock"}]  # fmt: skip

    def chart(self, genre_id: int, limit: int = 50) -> list[tuple[str, str]]:
        return {
            1: [("Rapper", "Hit"), ("Corridero", "Corrido"), ("Other", "X")],
            2: [("Rapper", "Y")],
            3: [("Corridero", "Z")],
        }[genre_id]


def test_popular_specs_only_my_artists_of_the_chart_family() -> None:
    tracks = [Track("u1", "s", "r", "Rapper", 1), Track("u2", "s", "c", "Corridero", 1)]
    taste = Taste({"r": 0.8, "c": 0.9}, tracks, {"r": "Rapper", "c": "Corridero"})
    families = {"u1": "hip hop", "u2": "regional mexicano"}
    [spec] = popular_specs(ChartDeezer(), taste, families)  # Latin Music no encaja; Rock sin míos
    assert (spec.name, spec.family, spec.weight, spec.seeds) == ("Rap/Hip Hop", "hip hop", 0.8,
                                                                ("Rapper",))  # fmt: skip
    assert ("Other", "X") in spec.pairs


def spec(name: str, family: str, kind: str = "taste") -> BlockSpec:
    return BlockSpec(name, kind, family)


def test_pick_blocks_limits_and_spreads_families() -> None:
    sources = {
        "taste": [spec("corrido", "reg"), spec("sierreno", "reg"), spec("banda", "reg"),
                  spec("trap", "hh"), spec("rock", "rk")],
        "popular": [spec("Rock", "rk", "popular")],  # mismo nombre que "rock": no se repite
        "themes": [spec("t", "mt", "theme")],
    }  # fmt: skip
    shares = {"taste": 0.5, "popular": 0.3, "themes": 0.2}
    forced = sources["themes"][0]
    out = pick_blocks(sources, shares, 5, random.Random(1), forced)
    fams = [b.family for b in out]
    assert out[0] is forced and len(out) == 5
    assert fams.count("reg") == 2  # tope por familia mientras alcanzan las demás
    assert all(x != y for x, y in zip(fams, fams[1:], strict=False))
    assert [b.name.lower() for b in out].count("rock") == 1
    assert pick_blocks(sources, shares, 5, random.Random(1), forced) == out  # reproducible


def test_pick_blocks_relaxes_family_cap_when_needed_and_stops_when_exhausted() -> None:
    sources = {"taste": [spec("a", "reg"), spec("b", "reg"), spec("c", "reg"), spec("d", "hh")]}
    out = pick_blocks(sources, {"taste": 1.0}, 6, random.Random(0))
    assert sorted(b.name for b in out) == ["a", "b", "c", "d"]  # 4 < 6: no hay más géneros


def test_pick_blocks_skips_sources_with_zero_share() -> None:
    sources = {"taste": [spec("rock", "rk")], "themes": [spec("t", "mt", "theme")]}
    out = pick_blocks(sources, {"taste": 1.0, "themes": 0}, 2, random.Random(0))
    assert [b.name for b in out] == ["rock"]


def test_fetch_block_keeps_only_its_family_and_charts_are_strict() -> None:
    mine = [Track("m1", "El Gerry", "nv", "Neton Vega", 1), Track("m2", "Alakran", "fe", "Feid", 1)]
    taste = Taste({"nv": 1.0, "fe": 1.0}, mine, {"nv": "Neton Vega", "fe": "Feid"})
    corrido, reggaeton = ["corrido tumbado"], ["reggaeton"]
    index = GenreIndex(None, {"neton vega": corrido, "feid": reggaeton,
                              "peso pluma": corrido, "bad bunny": reggaeton})  # fmt: skip
    families = {t.uri: index.family(t.artist, t.name) for t in mine}
    chart = (("Peso Pluma", "Daño"), ("Bad Bunny", "Dakiti"), ("Desconocido", "Z"))
    block = BlockSpec("Música Mexicana", "popular", "regional mexicano", pairs=chart)
    spotify = FakeSpotify({
        'track:"Daño" artist:"Peso Pluma"': [raw_track("u:dano", "Daño", "Peso Pluma")],
        'track:"Dakiti" artist:"Bad Bunny"': [raw_track("u:dakiti", "Dakiti", "Bad Bunny")],
        'track:"Z" artist:"Desconocido"': [raw_track("u:z", "Z", "Desconocido")],
    })  # fmt: skip
    safe, disc, _ = fetch_block(block, taste, families, index, None, None,
                                Resolver(spotify, {}), {}, {}, random.Random(0), set())  # fmt: skip
    assert [t.name for t in safe] == ["El Gerry"]  # "Alakran" (reggaetón) no entra
    assert [t.uri for t in disc] == ["u:dano"]  # ni reggaetón ni desconocido del chart

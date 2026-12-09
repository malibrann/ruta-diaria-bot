import json

import httpx
import pytest
import respx

from ruta_diaria.clients import spotify
from ruta_diaria.clients.spotify import API, TOKEN_URL, SpotifyClient


@pytest.fixture
def client() -> SpotifyClient:
    return SpotifyClient("id", "secret", "refresh")


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    waits: list[float] = []
    monkeypatch.setattr(spotify.time, "sleep", waits.append)
    return waits


def token_route(router: respx.MockRouter) -> respx.Route:
    return router.post(TOKEN_URL).respond(json={"access_token": "tok", "expires_in": 3600})


@respx.mock
def test_create_playlist_refreshes_token_and_returns_id(client: SpotifyClient) -> None:
    token = token_route(respx)
    create = respx.post(f"{API}/me/playlists").respond(201, json={"id": "pl1"})

    assert client.create_playlist("Mi Ruta", "desc") == "pl1"
    assert token.call_count == 1
    assert token.calls[0].request.headers["Authorization"].startswith("Basic ")
    req = create.calls[0].request
    assert req.headers["Authorization"] == "Bearer tok"
    assert json.loads(req.content) == {"name": "Mi Ruta", "description": "desc", "public": False}


@respx.mock
def test_replace_items_chunks_over_100(client: SpotifyClient) -> None:
    token_route(respx)
    put = respx.put(f"{API}/playlists/pl1/items").respond(json={"snapshot_id": "s"})
    post = respx.post(f"{API}/playlists/pl1/items").respond(201, json={"snapshot_id": "s"})
    uris = [f"spotify:track:{i}" for i in range(150)]

    client.replace_items("pl1", uris)

    assert json.loads(put.calls[0].request.content)["uris"] == uris[:100]
    assert json.loads(post.calls[0].request.content)["uris"] == uris[100:]


@respx.mock
def test_429_respects_retry_after(client: SpotifyClient, no_sleep: list[float]) -> None:
    token_route(respx)
    respx.put(f"{API}/playlists/pl1/items").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "5"}),
            httpx.Response(200, json={"snapshot_id": "s"}),
        ]
    )
    client.replace_items("pl1", ["spotify:track:a"])
    assert no_sleep == [5.0]


@respx.mock
def test_429_gives_up_after_3_retries(client: SpotifyClient, no_sleep: list[float]) -> None:
    token_route(respx)
    respx.put(f"{API}/playlists/pl1/items").respond(429)
    with pytest.raises(httpx.HTTPStatusError):
        client.replace_items("pl1", ["spotify:track:a"])
    assert no_sleep == [1, 2, 4]


@respx.mock
def test_401_refreshes_once_and_retries(client: SpotifyClient) -> None:
    token = token_route(respx)
    respx.put(f"{API}/playlists/pl1").mock(side_effect=[httpx.Response(401), httpx.Response(200)])
    client.update_details("pl1", description="hoy")
    assert token.call_count == 2


@respx.mock
def test_saved_tracks_paginates_and_unwraps(client: SpotifyClient) -> None:
    token_route(respx)
    page1 = {"items": [{"track": {"id": i}} for i in range(50)], "next": "x"}
    page2 = {"items": [{"track": {"id": 50}}], "next": None}
    route = respx.get(f"{API}/me/tracks").mock(
        side_effect=[httpx.Response(200, json=page1), httpx.Response(200, json=page2)]
    )
    tracks = client.saved_tracks()
    assert [t["id"] for t in tracks] == list(range(51))
    assert route.calls[1].request.url.params["offset"] == "50"


@respx.mock
def test_5xx_is_retried(client: SpotifyClient, no_sleep: list[float]) -> None:
    token_route(respx)
    respx.get(f"{API}/me/shows").mock(
        side_effect=[httpx.Response(502), httpx.Response(200, json={"items": []})]
    )
    assert client.saved_shows() == []
    assert no_sleep == [1]


@respx.mock
def test_invalid_grant_fails_with_clear_message(client: SpotifyClient) -> None:
    respx.post(TOKEN_URL).respond(400, json={"error": "invalid_grant"})
    with pytest.raises(SystemExit, match="get_refresh_token.py"):
        client.saved_shows()

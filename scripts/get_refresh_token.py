"""Obtiene el refresh token de Spotify. Se corre UNA vez en local.

Uso:
    $env:SPOTIFY_CLIENT_ID = "..."; python scripts/get_refresh_token.py
El client secret se pide por consola (no queda en el historial de la terminal).
"""

import getpass
import os
import secrets
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx

REDIRECT_URI = "http://127.0.0.1:8888/callback"
SCOPES = (
    "user-top-read user-read-recently-played user-library-read "
    "playlist-modify-private playlist-modify-public user-read-playback-position"
)


def wait_for_code(expected_state: str) -> str:
    result: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if query.get("state", [""])[0] != expected_state:
                result["error"] = "state no coincide"
            elif "error" in query:
                result["error"] = query["error"][0]
            elif "code" in query:
                result["code"] = query["code"][0]
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write("Listo, ya puedes cerrar esta pestaña.".encode())

        def log_message(self, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 8888), Handler)
    while not result:
        server.handle_request()
    server.server_close()
    if "error" in result:
        raise SystemExit(f"Autorización fallida: {result['error']}")
    return result["code"]


def main() -> None:
    client_id = os.environ.get("SPOTIFY_CLIENT_ID") or input("Client ID: ").strip()
    client_secret = os.environ.get("SPOTIFY_CLIENT_SECRET") or getpass.getpass("Client secret: ")
    state = secrets.token_urlsafe(16)
    url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
            "scope": SCOPES,
            "state": state,
        }
    )
    print(f"Abriendo el navegador. Si no se abre, visita:\n{url}\n")
    webbrowser.open(url)
    code = wait_for_code(state)

    r = httpx.post(
        "https://accounts.spotify.com/api/token",
        auth=(client_id, client_secret),
        data={"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI},
    )
    r.raise_for_status()
    print("Refresh token (guárdalo como secret SPOTIFY_REFRESH_TOKEN, no lo compartas):")
    print(r.json()["refresh_token"])


if __name__ == "__main__":
    main()

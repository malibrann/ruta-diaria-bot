# Ruta Diaria Bot

Bot personal que cada mañana arma una playlist en Spotify estilo radio de 2–4 h: bloques de 4–6 canciones, cada uno de un género sorteado (de mis gustos, populares afines o mis temas) y con canciones de una sola familia de género y mezclando mis canciones con descubrimientos, separados por episodios cortos de podcast. Corre en GitHub Actions; no depende de que mi laptop esté encendida. Repo público como pieza de portafolio.

## Objetivo del producto
- **Modo radio por defecto:** no elijo canciones; defino una vez la "estación" (duración, proporciones, temas, podcasts) y el bot decide cada día.
- **Certeza de que me gustará:** todo candidato pasa por un filtro de afinidad con mi perfil.
- Sin LLM. Todo determinista y barato.

## Stack y convenciones
- Python 3.12, `httpx` para HTTP, `pyyaml`, `pytest`. Sin `spotipy`: cliente propio delgado (varias rutas de la librería quedaron obsoletas con los cambios de 2026 y el cliente propio luce mejor en portafolio).
- Identificadores, nombres de módulos y claves de config en inglés. README, comentarios de cara al usuario y mensajes de commit en español.
- Funciones de lógica (scoring, llenado por duración, intercalado) **puras** y testeadas; I/O aislado en `clients/`.
- Type hints en todo; `ruff` para lint/format.

## Restricciones de la API de Spotify (estado dic 2026 — verificar contra la documentación oficial antes de implementar cada endpoint)
- App en **Development Mode**: requiere que el dueño tenga Premium, máx. 5 usuarios autorizados (solo yo).
- **No existen** para apps nuevas: `/recommendations`, `/artists/{id}/related-artists`, `/artists/{id}/top-tracks`, audio features.
- Campo `popularity` de tracks y artistas **eliminado**. `duration_ms` sigue disponible.
- `GET /search`: `limit` máximo 10.
- Playlists que no son mías devuelven solo metadatos, **no su contenido**. No minar playlists públicas.
- Rutas vigentes que usaremos:
  - `POST /me/playlists` (crear playlist; `POST /users/{id}/playlists` ya no existe)
  - `PUT /playlists/{id}/items` (reemplazar contenido, máx. 100 URIs) y `POST /playlists/{id}/items` (`/tracks` ya no existe)
  - `GET /me/top/{tracks|artists}?time_range=short_term|medium_term|long_term`
  - `GET /me/player/recently-played`
  - `GET /me/tracks` (canciones guardadas — confirmar que sigue disponible)
  - `GET /me/shows`, `GET /shows/{id}/episodes`
  - `GET /search?type=track`
- Redirect URI para OAuth: `http://127.0.0.1:8888/callback` (Spotify no acepta `localhost`).
- Scopes: `user-top-read user-read-recently-played user-library-read playlist-modify-private playlist-modify-public user-read-playback-position`.
- **El refresh token caduca a los 180 días** (tier Personal). Si Spotify devuelve un refresh token nuevo al refrescar, guardarlo y avisar en el log que hay que actualizar el secret. Si el refresh falla con `invalid_grant`, el workflow debe fallar con un mensaje claro: "Re-autoriza con scripts/get_refresh_token.py y actualiza SPOTIFY_REFRESH_TOKEN". En el README, documentar la re-autorización cada ~6 meses.
- Manejar `429` respetando `Retry-After`, con backoff exponencial y máximo 3 reintentos.

## Fuentes de descubrimiento
Last.fm queda descartado: desde el 1 de diciembre de 2026 sus API keys exigen suscripción Pro.

**Deezer (principal, sin key ni cuenta):** API pública en `https://api.deezer.com`.
- `GET /search/artist?q=` → ID de Deezer del artista (cachear nombre→ID).
- `GET /artist/{id}/related` → artistas similares.
- `GET /artist/{id}/top?limit=` → canciones top del artista (reemplaza al `top-tracks` que Spotify quitó).
- `GET /artist/{id}/radio` → mezcla algorítmica basada en el artista, útil para temas.
- Respetar el límite de ~50 requests por 5 s; throttle simple en el cliente.

**ListenBrainz (géneros de mis artistas y radio por tag):** cuenta gratuita y token de usuario (secret `LISTENBRAINZ_TOKEN`); LB Radio exige token (verificado dic 2026). Máx. 1 request/s y `User-Agent` con nombre de la app.
- `GET /1/explore/lb-radio?prompt=tag:(rock, 2000s)&mode=easy|medium|hard` con header `Authorization: Token <token>`. Devuelve una playlist JSPF con título y artista por pista.
- `tag:(a, b)` exige todos los tags; si da menos de 10 pistas se relaja a `tag:(a, b)::or`.
- Si no hay token configurado, no hay bloques de mis géneros y los temas funcionan solo con semillas vía Deezer.

**Resolución a Spotify:** las fuentes externas devuelven nombres; se resuelven a URIs de Spotify con `search` (`track:"X" artist:"Y"`, limit 3) y se valida coincidencia normalizada de artista y título.
- Cachear resoluciones nombre→URI en `state/uri_cache.json` para ahorrar llamadas.

## Estructura del repo
```
ruta-diaria-bot/
├── CLAUDE.md
├── README.md
├── config.yaml                  # config base (la "estación")
├── pyproject.toml
├── src/ruta_diaria/
│   ├── __main__.py              # entrypoint: python -m ruta_diaria [--dry-run]
│   ├── settings.py              # carga config.yaml
│   ├── clients/
│   │   ├── spotify.py           # auth (refresh token) + endpoints usados
│   │   ├── deezer.py
│   │   └── listenbrainz.py      # opcional
│   ├── sources/
│   │   ├── taste.py             # pool "seguras": top tracks, guardadas, recientes
│   │   ├── discovery.py         # pool "descubrimiento": similares vía Deezer
│   │   ├── blocks.py            # géneros candidatos, sorteo de bloques y contenido de cada uno
│   │   ├── genres.py            # familias de género y géneros por artista (con caché)
│   │   ├── themes.py            # contenido de un tema: semillas (Deezer) + tags (ListenBrainz)
│   │   ├── resolve.py           # (artista, título) externo → Track de Spotify + IDs de Deezer, con caché
│   │   └── podcasts.py          # episodios recientes no escuchados
│   ├── scoring.py               # afinidad + penalización por repetición
│   ├── builder.py               # plan del día, llenado de bloques y armado
│   ├── history.py               # lee/escribe state/history.json
│   └── models.py                # dataclasses Track, Episode, Candidate
├── scripts/
│   └── get_refresh_token.py     # se corre UNA vez en local para obtener el refresh token
├── state/
│   ├── history.json             # lo que ya sonó (lo commitea el workflow)
│   ├── uri_cache.json
│   ├── deezer_ids.json          # caché nombre → ID de artista en Deezer
│   └── artist_tags.json         # caché artista → géneros (ListenBrainz)
├── tests/
└── .github/workflows/daily.yml
```

## config.yaml (esquema)
```yaml
timezone: America/Mexico_City
playlist_name: "Mi Ruta Diaria"
playlist_id: null              # si es null, el bot la crea y loguea el ID para fijarlo aquí

duration:                      # minutos, sin contar los podcasts fijos
  min: 120
  target: 180                  # se acerca a esto según lo que encuentre
  max: 240

mix:                           # proporciones dentro de cada bloque de canciones
  safe: 0.6                    # de mis gustos
  discovery: 0.4               # similares / populares / del tema

blocks:                        # familia de donde se sortea el género de cada bloque
  taste: 0.5                   # géneros de mis artistas top (ListenBrainz)
  popular: 0.3                 # charts de Deezer por género con artistas míos
  themes: 0.2                  # los temas de abajo

layout:
  songs_per_block: [4, 6]

podcasts:
  max_age_days: 7              # ignorar episodios más viejos
  episode_min: 4               # descubiertos: cortos, van entre bloques
  episode_max: 20
  pinned:                      # si hay episodio nuevo, va al final, SIN contar en la duración
    - id: <spotify_show_id>
      name: CREATIVO
  language: es
  news_queries: [noticias, resumen de noticias]   # solo el último episodio y reciente
  queries: [ciencia, historia, datos curiosos]    # atemporales: cualquier episodio no escuchado que quepa
  blocklist: [asmr, dormir]    # palabras en el nombre del show que lo descartan

themes:                        # tema = artistas semilla (Deezer) + tags opcionales (ListenBrainz)
  reggaeton_mexa:
    tags: [reggaeton, mexican]
    seeds: [Artista1, Artista2, Artista3]
  rock_2000s:
    tags: [rock, 2000s]
    seeds: [Artista1, Artista2]
theme_today: null              # forzar un tema como primer bloque

history:
  no_repeat_days: 7            # no repetir canción en N días
  max_per_artist: 3            # máx. canciones del mismo artista por playlist
```

## Algoritmo diario
1. **Perfil de gusto:** top artists (3 rangos de tiempo) + top tracks + guardadas → conjunto de artistas "afines" con peso (short_term pesa más).
2. **Podcasts:** dos tipos.
   - `pinned`: el episodio más reciente no `fully_played` y de menos de `max_age_days` va al final, sin importar su duración ni contar en `duration` (ej. 3 h + CREATIVO).
   - Descubiertos: `GET /search?type=show` con cada query, filtrar por idioma y `blocklist`, sortear con la seed del día, y tomar un episodio por show de entre `episode_min` y `episode_max`. Shows de `news_queries`: solo el último no escuchado y de menos de `max_age_days` (si no cabe, el show se salta: nada de noticias atrasadas). Shows de `queries` (atemporales): el no escuchado más reciente que quepa, de cualquier fecha.
3. **Plan** (función pura): elegir cuántos episodios (en el orden sorteado), cuántos bloques y cuántas canciones por bloque (`songs_per_block`). Prioridad: quedar en [`min`, `max`]; luego alternancia perfecta (bloques = episodios + 1); luego acercarse a `target`. Si faltan podcasts, sobran bloques y van seguidos.
4. **Sorteo de bloques:** por bloque se sortea una familia según `blocks` y dentro de ella un género según su peso, sin repetir género. Familias:
   - `taste`: géneros finos de mis artistas top, pesados por afinidad; cada artista cuenta solo en los géneros de su familia. Spotify devuelve `genres` vacío (verificado dic 2026), así que salen de ListenBrainz `GET /1/metadata/lookup/?artist_name&recording_name&metadata=true&inc=artist tag` con una canción del artista: tags con `genre_mbid` de ese artista, top 3 por `count`. Sin token de LB no hay familias ni bloques.
   - `popular`: Deezer `/genre` + `/chart/{id}/tracks`; un chart entra solo si su género encaja en una familia y tiene artistas míos de esa familia; pesa por su afinidad.
   - `themes`: los de config; `theme_today` va forzado como primer bloque.
   - Máx. 2 bloques por familia mientras alcancen las demás; nunca dos seguidos de la misma familia si se puede. Si se acaban los géneros, hay menos bloques (y la playlist queda más corta).
   - **Familias** (`sources/genres.py`): tabla fija de palabras clave que agrupa géneros finos (regional mexicano, urbano latino, hip hop, rock, metal…). Cada artista toma la familia de su género principal según ListenBrainz (`/1/metadata/lookup/`, tags con `genre_mbid`, caché por nombre en `state/artist_tags.json`, máx. 400 consultas nuevas por corrida). Un chart de Deezer con nombre ambiguo ("Latin Music") no entra.
5. **Contenido de cada bloque** (solo canciones de la familia del bloque): seguras = mis canciones de esa familia; descubrimiento = Deezer `/related` + `/top` de esos artistas (`taste`), LB Radio por el tag (`taste`, si hay token), el chart (`popular`) o semillas + tags (`themes`), todo resuelto a URIs. Un artista sin géneros conocidos se acepta si viene de similares, LB Radio o un tema (fuentes ya específicas), pero no del chart (género amplio de Deezer).
   **Scoring** (función pura): +afinidad si el artista está en mi perfil o es similar a uno de él; −penalización si sonó en los últimos `no_repeat_days`. Aleatoriedad con seed = fecha.
   **Llenado:** `round(n · safe)` seguras y el resto descubrimiento; si un pool no alcanza completa el otro (el bloque puede quedar corto). Sin repetir URI y con `max_per_artist` en toda la playlist.
6. **Armado:** bloques con los episodios repartidos en los huecos: empieza y termina con canciones, nunca dos episodios seguidos, nunca el mismo artista consecutivo dentro de un bloque. Los fijos al final.
7. **Escritura:** `PUT /playlists/{id}/items` (más de 100 URIs: resto con `POST`). Descripción: fecha + géneros de los bloques.
8. **Historial:** agregar las URIs a `state/history.json` con la fecha; podar las entradas de más de 30 días.
9. **`--dry-run`:** imprime la playlist (orden, duración, origen de cada item) sin escribir en Spotify ni en el historial.

## GitHub Actions (`.github/workflows/daily.yml`)
- Triggers: `schedule: - cron: "17 4 * * *"` (22:17 CDMX, arma la playlist del día siguiente; GitHub retrasa el cron horas, así que de noche queda lista igual) + `workflow_dispatch` (sin inputs; para correrlo a mano).
- `permissions: contents: write`, para commitear `state/`.
- Pasos: checkout → setup-python con cache de pip → install → `python -m ruta_diaria` → commit de `state/` si hubo cambios (autor `github-actions[bot]`). El commit diario además evita que GitHub desactive el cron por 60 días sin actividad.
- Secrets: `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET`, `SPOTIFY_REFRESH_TOKEN`, `LISTENBRAINZ_TOKEN` (opcional).
- Nunca imprimir tokens en los logs.

## Fases
1. **Auth + escritura:** `get_refresh_token.py`, cliente Spotify con refresh y crear/reemplazar una playlist con 3 URIs fijas.
2. **Pool seguro + duración:** perfil de gusto, llenado por duración, `--dry-run`.
3. **Podcasts + intercalado.**
4. **Deezer + ListenBrainz:** pool de descubrimiento, temas, caché de URIs.
5. **Historial + Actions:** anti-repetición, workflow con cron y commit de estado.
6. **README:** diagrama, badge del workflow, capturas y re-autorización de Spotify cada ~6 meses.

## Tests mínimos
- `builder`: el plan queda en el rango y alterna cuando hay podcasts; el armado empieza/acaba con canciones y nunca pone dos episodios seguidos; el llenado de bloque respeta mezcla, tope por artista y fallback.
- `blocks`: sorteo sin repetir género, `theme_today` primero, reproducible con la seed.
- `scoring`: penalización por historial, tope por artista, reproducibilidad con la misma seed.
- `genres`: asignación de familias (casos ambiguos) y caché/presupuesto del índice.
- Clientes probados con respuestas mockeadas (`respx`); nada de llamadas reales en CI.

## Fuera de alcance (por ahora)
- LLM como DJ o para interpretar peticiones libres.
- Audio propio (TTS); Spotify no permite subirlo a playlists.
- UI web propia y ajustes "solo por hoy" desde el teléfono: es una radio, se configura una vez en `config.yaml`.

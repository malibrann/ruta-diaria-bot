# Ruta Diaria Bot

Bot personal que cada mañana arma una playlist en Spotify estilo radio: música (de mis gustos + descubrimientos + un tema del día) intercalada con episodios de podcast, con una duración objetivo. Corre en GitHub Actions; no depende de que mi laptop esté encendida. Repo público como pieza de portafolio.

## Objetivo del producto
- **Modo radio por defecto:** no elijo canciones; defino una vez la "estación" (duración, proporciones, temas, podcasts) y el bot decide cada día.
- **Certeza de que me gustará:** todo candidato pasa por un filtro de afinidad con mi perfil.
- **Ajuste puntual desde el teléfono:** lanzar el workflow manualmente con parámetros "solo por hoy".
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

**ListenBrainz (opcional, para temas por tag):** cuenta gratuita y token de usuario (secret `LISTENBRAINZ_TOKEN`).
- `GET /1/explore/lb-radio?prompt=tag:(rock, 2000s)&mode=easy|medium|hard` con header `Authorization: Token <token>`. Devuelve una playlist JSPF con título y artista por pista.
- Si no hay token configurado, los temas funcionan solo con semillas vía Deezer.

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
│   ├── settings.py              # carga config.yaml + overrides por env vars
│   ├── clients/
│   │   ├── spotify.py           # auth (refresh token) + endpoints usados
│   │   ├── deezer.py
│   │   └── listenbrainz.py      # opcional
│   ├── sources/
│   │   ├── taste.py             # pool "seguras": top tracks, guardadas, recientes
│   │   ├── discovery.py         # pool "descubrimiento": similares vía Deezer
│   │   ├── themes.py            # pool del tema del día: semillas (Deezer) + tags (ListenBrainz)
│   │   ├── resolve.py           # (artista, título) externo → Track de Spotify + IDs de Deezer, con caché
│   │   └── podcasts.py          # episodios recientes no escuchados
│   ├── scoring.py               # afinidad + penalización por repetición
│   ├── builder.py               # llenado por duración + intercalado
│   ├── history.py               # lee/escribe state/history.json
│   └── models.py                # dataclasses Track, Episode, Candidate
├── scripts/
│   └── get_refresh_token.py     # se corre UNA vez en local para obtener el refresh token
├── state/
│   ├── history.json             # lo que ya sonó (lo commitea el workflow)
│   ├── uri_cache.json
│   └── deezer_ids.json          # caché nombre → ID de artista en Deezer
├── tests/
└── .github/workflows/daily.yml
```

## config.yaml (esquema)
```yaml
timezone: America/Mexico_City
playlist_name: "Mi Ruta Diaria"
playlist_id: null              # si es null, el bot la crea y loguea el ID para fijarlo aquí

duration_min: 50               # música + podcasts descubiertos (los fijos van aparte)
duration_max: 90
podcast_min: 20                # podcasts descubiertos: al menos esto, hasta (max − 2·tol)/2
tolerance_min: 3

mix:                           # proporciones dentro del bloque de música
  safe: 0.6                    # de mis gustos
  discovery: 0.25              # similares que no he escuchado
  theme: 0.15                  # tema del día

layout:
  songs_per_block: 4           # canciones entre episodios

podcasts:
  max_age_days: 7              # ignorar episodios más viejos
  pinned:                      # si hay episodio nuevo, va al final, SIN contar en duration_min
    - id: <spotify_show_id>
      name: CREATIVO
  language: es
  queries: [noticias, ciencia, historia, biología, datos curiosos]   # descubrimiento por búsqueda
  blocklist: [asmr, dormir]    # palabras en el nombre del show que lo descartan

themes:                        # tema = artistas semilla (Deezer) + tags opcionales (ListenBrainz)
  reggaeton_mexa:
    tags: [reggaeton, mexican]
    seeds: [Artista1, Artista2, Artista3]
  rock_2000s:
    tags: [rock, 2000s]
    seeds: [Artista1, Artista2]
theme_rotation: random         # random | sequential
theme_today: null              # forzar un tema

history:
  no_repeat_days: 7            # no repetir canción en N días
  max_per_artist: 2            # máx. canciones del mismo artista por playlist
```

## Overrides "solo por hoy"
- `workflow_dispatch` con inputs: `theme`, `duration_min`, `podcast_min`, `mode` (`balanced` | `discover` | `comfort`), `dry_run`.
- El workflow los pasa como env vars `RD_THEME`, `RD_DURATION_MIN`, etc.; `settings.py` los aplica sobre `config.yaml`.
- `mode=discover` → safe 0.3 / discovery 0.55 / theme 0.15. `mode=comfort` → safe 0.85 / discovery 0.05 / theme 0.10.

## Algoritmo diario
1. **Perfil de gusto:** top artists (3 rangos de tiempo) + top tracks + guardadas → conjunto de artistas "afines" con peso (short_term pesa más).
2. **Pools de candidatos:**
   - `safe`: top tracks, guardadas, recientes y el contenido de mis playlists propias reproducidas recientemente (las ajenas dan 404; se excluye la del bot).
   - `discovery`: mis top artists → Deezer `/artist/{id}/related` → `/artist/{id}/top` de cada similar → resolver a URI → excluir canciones ya en mi biblioteca o en el historial.
   - `theme`: semillas → Deezer `/related` + `/top` (o `/radio`); si hay tags y token, sumar las pistas de LB Radio → resolver a URI.
3. **Scoring** (función pura): +afinidad si el artista está en mi perfil o es similar a uno de él (según `/related` de Deezer); −penalización si sonó en los últimos `no_repeat_days`; descartar si excede `max_per_artist`. Aleatoriedad controlada con seed = fecha, para que un mismo día sea reproducible.
4. **Podcasts:** dos tipos.
   - `pinned`: el episodio más reciente no `fully_played` y de menos de `max_age_days` se agrega al final, sin importar su duración ni contar en `duration_min` (ej. 50 min + CREATIVO).
   - Descubiertos: `GET /search?type=show` con cada query, filtrar por idioma y `blocklist`, sortear con la seed del día, y tomar solo el último episodio no escuchado de cada show si dura entre 3 min y el tope (si no cabe, el show se salta: nada de noticias atrasadas). Llenar `podcast_min` greedy sin exceder el tope. Nunca se aceptan episodios que excedan el presupuesto.
5. **Llenado de música:** con P = podcasts descubiertos, música ∈ [max(`duration_min` − P, P), +2·tol] y nunca más de `duration_max` − P; así el total queda en 50–90 min y nunca hay más podcast que música. Repartir por `mix` y llenar cada pool en forma greedy por score hasta el tiempo objetivo ± tolerancia.
6. **Intercalado:** `songs_per_block` canciones → 1 episodio → … ; nunca dos episodios seguidos; nunca el mismo artista consecutivo.
7. **Escritura:** `PUT /playlists/{id}/items` con todas las URIs (reemplaza). Actualizar la descripción con fecha y tema del día.
8. **Historial:** agregar las URIs a `state/history.json` con la fecha; podar las entradas de más de 30 días.
9. **`--dry-run`:** imprime la playlist (orden, duración, origen de cada item) sin escribir en Spotify ni en el historial.

## GitHub Actions (`.github/workflows/daily.yml`)
- Triggers: `schedule: - cron: "17 4 * * *"` (22:17 CDMX, arma la playlist del día siguiente; GitHub retrasa el cron horas, así que de noche queda lista igual) + `workflow_dispatch` con los inputs de arriba.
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
6. **Overrides + pulido:** inputs de `workflow_dispatch`, README con diagrama, badge del workflow y capturas.

## Tests mínimos
- `builder`: el llenado respeta la duración ± tolerancia; el intercalado cumple sus reglas; caso de episodio más largo que el presupuesto.
- `scoring`: penalización por historial, tope por artista, reproducibilidad con la misma seed.
- `settings`: los overrides por env vars pisan al config.
- Clientes probados con respuestas mockeadas (`respx`); nada de llamadas reales en CI.

## Fuera de alcance (por ahora)
- LLM como DJ o para interpretar peticiones libres.
- Audio propio (TTS); Spotify no permite subirlo a playlists.
- UI web propia; el control desde el teléfono se hace con GitHub Mobile.

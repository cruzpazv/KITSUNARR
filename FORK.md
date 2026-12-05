# Fork cruzpazv de KITSUNARR

Basado en la rama `develop` de [Kaizy48/KITSUNARR](https://github.com/Kaizy48/KITSUNARR) (0.6.0), GPLv3.
Objetivo: buscar en Union Fansub con el **título en español** y con **pocas peticiones**.

## Cambios

| Qué | Dónde | Por qué |
|---|---|---|
| Título en español por serie (`titulos_es.json` y/o Seerr) | `services/metadata/spanish_titles.py`, `resolve_search` | UF titula en español; Sonarr solo tiene títulos TheTVDB (inglés, japonés, francés…). Con título ES se busca **solo** con él. |
| Título en español también como alias al **identificar** la ficha | `with_spanish_aliases` en `identity_runner._resolve` | Sin él, «Los diarios de la boticaria» no llega al 80 % contra los nombres de Sonarr y se publica sin `[tvdb-…]` ni temporada → Sonarr: «Unable to parse release». |
| tmdbId desde Sonarr si la serie no está en el catálogo local | `_sonarr_tmdb` | Las series que pide Sonarr no siempre están guardadas en Kitsunarr. |
| Parar de paginar cuando una página es ruido (≥ 50 % descartadas) | `_search_internal` | UF une las palabras con OR y ordena por relevancia: tras los buenos, miles de fichas sin relación. |
| Pack sin marcador de temporada que encaja completo en la T1 → T1 | `resolve_season` | En UF la 1.ª temporada va sin marcador y las demás con «Temporada N». Si T1 y T2 tienen los mismos episodios (24/24), upstream lo dejaba ambiguo y Sonarr no podía usarlo. |
| Tope de nombres por búsqueda (3) | `search_context_indexer` | Upstream probaba todos los alias (10+ en series con traducciones). |
| Tope de páginas por consulta (3) | `UnionFansubIndexer._search_internal` | Upstream recorría hasta 23 páginas por alias (>100 peticiones por búsqueda). |
| Caché de páginas `browse.php` (10 min) | `core/app/indexers/pacing.py` | Sonarr repite la búsqueda; la segunda no vuelve a UF. |

Sin título en español la búsqueda funciona como upstream, pero con los topes.
La suite upstream se ejecuta con los topes desactivados (`tests/run_isolated.py`) y
`tests/test_fork_cruzpazv.py` prueba los cambios.

## Variables de entorno

| Variable | Por defecto | Uso |
|---|---|---|
| `KITSUNARR_SEERR_URL` | (vacío) | p. ej. `http://192.168.1.221:5055`. Vacío = sin Seerr. |
| `KITSUNARR_SEERR_KEY` | (vacío) | API key de Seerr. |
| `KITSUNARR_TITULOS_ES` | `<DATA_DIR>/titulos_es.json` | Títulos manuales (tienen prioridad sobre Seerr). |
| `KITSUNARR_MAX_ALIASES` | `3` | Nombres por búsqueda. |
| `KITSUNARR_MAX_PAGES` | `3` | Páginas de `browse.php` por nombre. |
| `KITSUNARR_PAGE_CACHE_SECONDS` | `600` | Caché de páginas de resultados (0 = sin caché). |
| `KITSUNARR_NOISE_STOP` | `1` | Parar al encontrar una página de ruido (0 = desactivado). |
| `KITSUNARR_FIRST_SEASON_DEFAULT` | `1` | Pack sin marcador de temporada → T1 si encaja completo (0 = como upstream). |

## `titulos_es.json`

En la carpeta de datos (`/app/data`, volumen `./kitsunarr/data`). Clave = TVDB id (lo muestra Sonarr en la ficha):

```json
{
  "431162": "Los diarios de la boticaria",
  "81797": ["One Piece"]
}
```

Se relee solo al cambiar el archivo; no hace falta reiniciar. Útil cuando Seerr/TMDB no tiene
el título en español o UF usa otro distinto.

## Traer cambios de upstream

```
git fetch upstream
git merge upstream/develop
python tests/run_isolated.py
```

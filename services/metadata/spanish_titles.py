"""Títulos en español para buscar en Union Fansub (fork cruzpazv).

Union Fansub titula en español y Sonarr solo conoce títulos de TheTVDB (inglés,
japonés, francés…). Para cada serie se obtiene el título en español así:

1. Archivo manual ``<DATA_DIR>/titulos_es.json`` (tiene prioridad):
       {"<tvdb_id>": ["Los diarios de la boticaria", "Otro título"]}
   Se relee solo si cambia su fecha de modificación.
2. Seerr (opcional): ``KITSUNARR_SEERR_URL`` + ``KITSUNARR_SEERR_KEY``. Con el
   ``tmdb_id`` que ya guarda el catálogo local pide ``/api/v1/tv/{tmdb}?language=es``.
   Resultado en memoria 7 días (también los vacíos, 1 día) para no repetir llamadas.

Sin título en español devuelve ``()`` y la búsqueda sigue como en upstream,
pero recortada a ``KITSUNARR_MAX_ALIASES`` nombres.
"""

import json
import os
import time
import unicodedata

import httpx
from sqlmodel import select

from core.app.catalog_io import catalog_session
from core.app.logger import logger
from core.database.models import Series

DATA_DIR = os.getenv("KITSUNARR_DATA_DIR", "data")
MANUAL_FILE = os.getenv("KITSUNARR_TITULOS_ES", os.path.join(DATA_DIR, "titulos_es.json"))
SEERR_URL = os.getenv("KITSUNARR_SEERR_URL", "").rstrip("/")
SEERR_KEY = os.getenv("KITSUNARR_SEERR_KEY", "")
MAX_ALIASES = max(1, int(os.getenv("KITSUNARR_MAX_ALIASES", "3")))
CACHE_OK_SECONDS = 7 * 24 * 3600
CACHE_EMPTY_SECONDS = 24 * 3600

_manual = {"mtime": None, "data": {}}
_seerr_cache = {}


def _clean(names):
    out, seen = [], set()
    for name in names:
        if not isinstance(name, str):
            continue
        name = " ".join(name.split())
        key = unicodedata.normalize("NFKC", name).casefold()
        if name and len(name) <= 200 and key not in seen:
            out.append(name)
            seen.add(key)
    return tuple(out)


def _manual_titles(tvdb_id):
    try:
        mtime = os.path.getmtime(MANUAL_FILE)
    except OSError:
        return ()
    if mtime != _manual["mtime"]:
        try:
            with open(MANUAL_FILE, encoding="utf-8") as fh:
                raw = json.load(fh)
            _manual["data"] = {str(k): ([v] if isinstance(v, str) else list(v)) for k, v in raw.items()} if isinstance(raw, dict) else {}
        except (OSError, ValueError, TypeError) as error:
            logger.warning("titulos_es.json no válido | motivo=%s", type(error).__name__, extra={"category": "INDEXER"})
            _manual["data"] = {}
        _manual["mtime"] = mtime
    return _clean(_manual["data"].get(str(tvdb_id), ()))


def _tmdb_id(engine, tvdb_id):
    with catalog_session(engine) as session:
        row = session.exec(select(Series.tmdb_id).where(Series.tvdb_id == tvdb_id)).first()
    return row if isinstance(row, int) else (row[0] if row else None)


def _sonarr_credentials(engine):
    from services.metadata.catalog_store import credentials
    with catalog_session(engine) as session:
        return credentials(session)


async def _sonarr_tmdb(client, url, key, tvdb_id):
    """Las series que Sonarr pide no siempre están en el catálogo local: tmdbId desde Sonarr."""
    headers = {"X-Api-Key": key, "Accept": "application/json"}
    for path, params in (("/api/v3/series", {"tvdbId": tvdb_id}),
                         ("/api/v3/series/lookup", {"term": f"tvdb:{tvdb_id}"})):
        resp = await client.get(f"{url}{path}", params=params, headers=headers)
        if resp.status_code == 200:
            rows = resp.json()
            for row in rows if isinstance(rows, list) else ():
                if isinstance(row, dict) and row.get("tvdbId") == tvdb_id and isinstance(row.get("tmdbId"), int) and row["tmdbId"] > 0:
                    return row["tmdbId"]
    return None


async def _seerr_titles(engine, tvdb_id):
    if not (SEERR_URL and SEERR_KEY):
        return ()
    cached = _seerr_cache.get(tvdb_id)
    if cached and time.monotonic() < cached[1]:
        return cached[0]
    titles = ()
    try:
        from services.metadata.catalog import database_call
        tmdb = await database_call(_tmdb_id, engine, tvdb_id)
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=False) as client:
            if not tmdb:
                url, key = await database_call(_sonarr_credentials, engine)
                tmdb = await _sonarr_tmdb(client, url, key, tvdb_id)
            if not tmdb:
                logger.info("Sin tmdb_id para buscar título ES | tvdb=%s", tvdb_id, extra={"category": "INDEXER"})
                resp = None
            else:
                resp = await client.get(f"{SEERR_URL}/api/v1/tv/{tmdb}", params={"language": "es"},
                                        headers={"X-Api-Key": SEERR_KEY, "Accept": "application/json"})
            if resp is not None and resp.status_code == 200:
                data = resp.json()
                original = (data.get("originalName") or "").casefold()
                name = data.get("name") or ""
                # Si TMDB no tiene traducción devuelve el original: no aporta nada.
                if name and name.casefold() != original:
                    titles = _clean([name])
    except Exception as error:  # nunca romper la búsqueda por esto
        logger.info("Seerr sin título ES | tvdb=%s | motivo=%s", tvdb_id, type(error).__name__, extra={"category": "INDEXER"})
        titles = ()
    _seerr_cache[tvdb_id] = (titles, time.monotonic() + (CACHE_OK_SECONDS if titles else CACHE_EMPTY_SECONDS))
    return titles


async def spanish_titles(engine, tvdb_id):
    if not tvdb_id:
        return ()
    return _manual_titles(tvdb_id) or await _seerr_titles(engine, tvdb_id)


async def apply_spanish_titles(context, engine):
    """Con título ES: se busca solo con él (máx. MAX_ALIASES). Sin él: aliases recortados."""
    from dataclasses import replace
    if context.interactive:
        return context
    candidates = context.query_candidates
    tvdb_id = context.tvdb_id or getattr(candidates, "obvious_id", None)
    titles = await spanish_titles(engine, tvdb_id)
    if titles:
        titles = titles[:MAX_ALIASES]
        logger.info("Título ES para Union Fansub | tvdb=%s | nombres=%s", tvdb_id, " | ".join(titles), extra={"category": "INDEXER"})
        return replace(context, tracker_query=titles[0], tracker_aliases=titles,
                       filter_aliases=_clean([*titles, *context.filter_aliases]))
    if len(context.tracker_aliases) > MAX_ALIASES:
        return replace(context, tracker_aliases=context.tracker_aliases[:MAX_ALIASES])
    return context


async def with_spanish_aliases(found, engine, *, limit=10):
    """Fork cruzpazv: añade el título ES a los alias de los candidatos antes de comparar.

    Sin esto, una ficha «Los diarios de la boticaria» no llega al 80 % contra los
    nombres de Sonarr (inglés/japonés) y se publica sin identidad ni temporada, y
    Sonarr la rechaza («Unable to parse release»). Solo los primeros ``limit``
    candidatos (los recomendados van primero) para no consultar Seerr de más.
    """
    from dataclasses import replace
    candidates, changed = [], False
    ordered = sorted(enumerate(found.candidates), key=lambda pair: (not pair[1].query_recommended, pair[0]))
    lookup = {index for index, _ in ordered[:limit]}
    for index, candidate in enumerate(found.candidates):
        titles = await spanish_titles(engine, candidate.tvdb_id) if index in lookup else ()
        known = {unicodedata.normalize("NFKC", n).casefold() for n in (candidate.title, *candidate.aliases)}
        extra = [t for t in titles if unicodedata.normalize("NFKC", t).casefold() not in known]
        if extra and len(candidate.aliases) + len(extra) <= 200:
            candidate = candidate.model_copy(update={"aliases": [*candidate.aliases, *extra]})
            changed = True
        candidates.append(candidate)
    return replace(found, candidates=tuple(candidates)) if changed else found

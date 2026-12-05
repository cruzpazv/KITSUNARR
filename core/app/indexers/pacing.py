"""Ritmo compartido del raspado Union Fansub, un proceso/event loop."""

import asyncio
import os
import time

import httpx


class ScrapePacer:
    # ------------------------------------------------------------
    # Un lock y un reloj por tracker; no abre red ni crea tareas. Reloj/espera
    # inyectables permiten comprobar concurrencia sin pausas reales en tests.
    # Máximo32 peticiones esperando; el cliente conserva propiedad de HTTP.
    # ------------------------------------------------------------
    def __init__(self, interval=0.75, *, clock=time.monotonic, sleep=asyncio.sleep):
        self.interval, self.clock, self.sleep = interval, clock, sleep
        self.lock = asyncio.Lock()
        self.next_at = 0.0
        self.pending = 0

    # ------------------------------------------------------------
    # Serializa GET y deja0,75s tras terminar (también fallo/cancelación). La
    # espera entra en el deadline del caller y no mantiene sesiones SQLite.
    # 429 comparte cooldown1..60s, sin retry inmediato. Cola llena falla cerrado
    # con HTTPError local; finally libera contador/lock, no cliente del caller.
    # ------------------------------------------------------------
    async def get(self, client, url, **kwargs):
        if self.pending >= 32:
            raise httpx.PoolTimeout('Raspado ocupado; reintenta más tarde.')
        self.pending += 1
        try:
            async with self.lock:
                delay = self.next_at - self.clock()
                if delay > 0:
                    await self.sleep(delay)
                cooldown = self.interval
                try:
                    response = await client.get(url, **kwargs)
                    if response.status_code == 429:
                        try:
                            cooldown = max(self.interval, min(60, max(1, int(response.headers.get('retry-after', '30')))))
                        except (ValueError, TypeError):
                            cooldown = 30
                    return response
                finally:
                    self.next_at = self.clock() + cooldown
        finally:
            self.pending -= 1


_loop = None
_pacer = None
PAGE_CACHE_SECONDS = max(0, int(os.getenv('KITSUNARR_PAGE_CACHE_SECONDS', '600')))
_page_cache = {}


# ------------------------------------------------------------
# Única puerta de páginas para todos los clientes/instancias del adaptador.
# Memoria O(1), sin tabla por URL/credencial. Al cerrar un event loop se puede
# crear otro (tests/lifespan); dos loops concurrentes no están soportados.
# No captura cancelación ni crea tasks fuera del lifecycle de la petición.
# ------------------------------------------------------------
async def paced_get(client, url, **kwargs):
    # Fork cruzpazv: las páginas de resultados (browse.php) se guardan 10 min
    # (KITSUNARR_PAGE_CACHE_SECONDS); una búsqueda repetida no vuelve a UF.
    cacheable = '/browse.php?' in str(url)
    if cacheable:
        hit = _page_cache.get(str(url))
        if hit and time.monotonic() < hit[0]:
            return hit[1]
    response = await _paced_get(client, url, **kwargs)
    if cacheable and response.status_code == 200 and PAGE_CACHE_SECONDS > 0:
        if len(_page_cache) >= 200:
            now = time.monotonic()
            for key in [k for k, v in _page_cache.items() if v[0] <= now] or list(_page_cache)[:50]:
                _page_cache.pop(key, None)
        _page_cache[str(url)] = (time.monotonic() + PAGE_CACHE_SECONDS, response)
    return response


async def _paced_get(client, url, **kwargs):
    global _loop, _pacer
    loop = asyncio.get_running_loop()
    if loop is not _loop:
        if _loop is not None and _loop.is_running():
            raise RuntimeError('El raspado requiere un único event loop.')
        _loop, _pacer = loop, ScrapePacer()
    return await _pacer.get(client, url, **kwargs)

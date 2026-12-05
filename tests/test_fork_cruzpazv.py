"""Pruebas de los cambios del fork cruzpazv: título ES, topes y caché de páginas."""

import asyncio
import json
import os
import unittest
from unittest.mock import AsyncMock, patch

import httpx

import core.app.indexers.pacing as pacing
import core.app.indexers.unionfansub as union
import services.metadata.spanish_titles as es
from services.metadata.search import SearchContext, search_context_indexer
from test_complete_search import CompletePaginationTests


class SpanishTitleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.addCleanup(lambda: os.path.exists(es.MANUAL_FILE) and os.remove(es.MANUAL_FILE))
        es._manual.update(mtime=None, data={})
        es._seerr_cache.clear()
        os.makedirs(os.path.dirname(es.MANUAL_FILE) or '.', exist_ok=True)

    async def test_manual_title_replaces_aliases_and_feeds_prefilter(self):
        with open(es.MANUAL_FILE, 'w', encoding='utf-8') as fh:
            json.dump({'355966': 'Los diarios de la boticaria'}, fh)
        ctx = SearchContext(tvdb_id=355966, tracker_query='The Apothecary Diaries',
                            tracker_aliases=('The Apothecary Diaries', 'Kusuriya no Hitorigoto',
                                             "Les Carnets de l'apothicaire"),
                            filter_aliases=('The Apothecary Diaries',))
        out = await es.apply_spanish_titles(ctx, engine=None)
        self.assertEqual(out.tracker_query, 'Los diarios de la boticaria')
        self.assertEqual(out.tracker_aliases, ('Los diarios de la boticaria',))
        self.assertIn('Los diarios de la boticaria', out.filter_aliases)
        self.assertIn('The Apothecary Diaries', out.filter_aliases)

    async def test_without_title_aliases_are_capped(self):
        ctx = SearchContext(tvdb_id=1, tracker_query='A', tracker_aliases=('A', 'B', 'C', 'D', 'E'))
        with patch.object(es, 'MAX_ALIASES', 3):
            out = await es.apply_spanish_titles(ctx, engine=None)
        self.assertEqual(out.tracker_aliases, ('A', 'B', 'C'))

    async def test_interactive_is_untouched(self):
        ctx = SearchContext(tvdb_id=None, tracker_query='literal', interactive=True)
        self.assertIs(await es.apply_spanish_titles(ctx, engine=None), ctx)

    async def test_seerr_title_and_untranslated_name_ignored(self):
        original = httpx.AsyncClient

        def handler(request):
            self.assertEqual(request.headers['X-Api-Key'], 'k')
            self.assertEqual(request.url.params['language'], 'es')
            tmdb = request.url.path.rsplit('/', 1)[-1]
            name = 'Los diarios de la boticaria' if tmdb == '10' else 'Kusuriya no Hitorigoto'
            return httpx.Response(200, json={'name': name, 'originalName': 'Kusuriya no Hitorigoto'})

        def client(**kwargs):
            return original(transport=httpx.MockTransport(handler), **kwargs)

        with patch.object(es, 'SEERR_URL', 'http://seerr'), patch.object(es, 'SEERR_KEY', 'k'), \
                patch.object(es.httpx, 'AsyncClient', side_effect=client), \
                patch.object(es, '_tmdb_id', side_effect=lambda engine, tvdb: {1: 10, 2: 20}[tvdb]):
            self.assertEqual(await es.spanish_titles(None, 1), ('Los diarios de la boticaria',))
            self.assertEqual(await es.spanish_titles(None, 2), ())

    async def test_tmdb_from_sonarr_when_not_in_local_catalog(self):
        original = httpx.AsyncClient

        def handler(request):
            if request.url.host == 'sonarr':
                self.assertEqual(request.headers['X-Api-Key'], 's')
                if request.url.path == '/api/v3/series':
                    return httpx.Response(200, json=[])
                return httpx.Response(200, json=[{'tvdbId': 7, 'tmdbId': 70}])
            self.assertTrue(request.url.path.endswith('/70'))
            return httpx.Response(200, json={'name': 'Título ES', 'originalName': 'Original'})

        def client(**kwargs):
            return original(transport=httpx.MockTransport(handler), **kwargs)

        with patch.object(es, 'SEERR_URL', 'http://seerr'), patch.object(es, 'SEERR_KEY', 'k'), \
                patch.object(es.httpx, 'AsyncClient', side_effect=client), \
                patch.object(es, '_tmdb_id', return_value=None), \
                patch.object(es, '_sonarr_credentials', return_value=('http://sonarr', 's')):
            self.assertEqual(await es.spanish_titles(None, 7), ('Título ES',))

    async def test_spanish_alias_makes_tracker_title_match(self):
        from services.metadata.identity import CandidateSet, IdentityCandidate, progressive_identity
        with open(es.MANUAL_FILE, 'w', encoding='utf-8') as fh:
            json.dump({'431162': 'Los diarios de la boticaria'}, fh)
        candidate = IdentityCandidate(tvdb_id=431162, title='The Apothecary Diaries',
                                      aliases=['Kusuriya no Hitorigoto'], query_recommended=True)
        found = CandidateSet((candidate,), (), None, False, b'x')
        title = 'Los diarios de la boticaria'
        self.assertIsNone(progressive_identity(title, found.candidates).tvdb_id)
        found = await es.with_spanish_aliases(found, engine=None)
        self.assertIn('Los diarios de la boticaria', found.candidates[0].aliases)
        self.assertEqual(progressive_identity(title, found.candidates).tvdb_id, 431162)

    async def test_search_context_indexer_caps_names(self):
        calls = []

        async def fake_search(indexer, name, cookie, deadline, **kwargs):
            calls.append(name)
            from core.app.indexers.base import SearchResults
            return SearchResults()

        ctx = SearchContext(tracker_query='A', tracker_aliases=('B', 'C', 'D', 'E'))
        with patch.object(es, 'MAX_ALIASES', 2), \
                patch('services.metadata.search.search_indexer', side_effect=fake_search):
            await search_context_indexer(object(), ctx, '', asyncio.get_running_loop().time() + 5)
        self.assertEqual(calls, ['A', 'B'])


class FirstSeasonTests(unittest.TestCase):
    def setUp(self):
        import services.metadata.season_resolution as sr
        self.sr = sr
        self.enterContext(patch.object(sr, 'FIRST_SEASON_DEFAULT', True))
        self.episodes = ([{'season_number': 1, 'episode_number': n, 'absolute_number': n} for n in range(1, 25)] +
                         [{'season_number': 2, 'episode_number': n, 'absolute_number': 24 + n} for n in range(1, 25)])
        self.files = [{'path': f'Kusuriya no Hitorigoto - {n:02d} [1080p].mkv'} for n in range(1, 25)]

    def resolve(self, title):
        return self.sr.resolve_season(title, '', seasons=[1, 2], episodes=self.episodes, files=self.files)

    def test_unmarked_pack_is_first_season(self):
        result = self.resolve('Los diarios de la boticaria')
        self.assertEqual(result.number, 1)

    def test_marked_pack_keeps_declared_season(self):
        self.assertEqual(self.resolve('Los diarios de la boticaria Temporada 2').number, 2)

    def test_disabled_keeps_upstream_ambiguity(self):
        with patch.object(self.sr, 'FIRST_SEASON_DEFAULT', False):
            self.assertEqual(self.resolve('Los diarios de la boticaria').number, -1)


class PageCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_browse_pages_are_cached_other_urls_not(self):
        pacing._page_cache.clear()
        self.addCleanup(pacing._page_cache.clear)
        fake = AsyncMock(return_value=httpx.Response(200, text='ok'))
        with patch.object(pacing, 'PAGE_CACHE_SECONDS', 600), patch.object(pacing, '_paced_get', fake):
            browse = 'https://torrent.unionfansub.com/browse.php?search=x&page=0'
            await pacing.paced_get(None, browse)
            await pacing.paced_get(None, browse)
            self.assertEqual(fake.await_count, 1)
            await pacing.paced_get(None, 'https://torrent.unionfansub.com/details.php?id=1')
            await pacing.paced_get(None, 'https://torrent.unionfansub.com/details.php?id=1')
            self.assertEqual(fake.await_count, 3)

    async def test_errors_are_not_cached(self):
        pacing._page_cache.clear()
        self.addCleanup(pacing._page_cache.clear)
        fake = AsyncMock(return_value=httpx.Response(502))
        with patch.object(pacing, 'PAGE_CACHE_SECONDS', 600), patch.object(pacing, '_paced_get', fake):
            url = 'https://torrent.unionfansub.com/browse.php?search=x&page=0'
            await pacing.paced_get(None, url)
            await pacing.paced_get(None, url)
        self.assertEqual(fake.await_count, 2)


class MaxPagesTests(CompletePaginationTests):
    async def test_max_pages_stops_pagination(self):
        delivered = []

        async def consume(row):
            delivered.append(row['guid'])

        with patch.object(union, 'MAX_PAGES', 3):
            rows = await search_context_indexer(self.indexer, SearchContext(tracker_query='Anime'), '',
                asyncio.get_running_loop().time() + 30, on_result=consume)
        self.assertEqual(self.calls, [0, 1, 2])
        self.assertTrue(rows.partial)
        self.assertEqual(self.engine.pool.checkedout(), 0)


class NoiseStopTests(CompletePaginationTests):
    async def test_noise_page_stops_pagination(self):
        self.noise = True  # fixture: páginas enteras descartadas por el prefiltro
        with patch.object(union, 'NOISE_STOP', True), patch.object(union, 'MAX_PAGES', 100):
            await self.indexer.search_for_context('Anime', '', budget_seconds=30)
        self.assertEqual(self.calls, [0])


def load_tests(loader, tests, pattern):
    # Solo las pruebas nuevas: MaxPagesTests hereda el fixture, no sus tests.
    suite = unittest.TestSuite()
    for case in (SpanishTitleTests, PageCacheTests, FirstSeasonTests):
        suite.addTests(loader.loadTestsFromTestCase(case))
    suite.addTest(MaxPagesTests('test_max_pages_stops_pagination'))
    suite.addTest(NoiseStopTests('test_noise_page_stops_pagination'))
    return suite

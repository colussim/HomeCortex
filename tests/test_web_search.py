# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Exercise search evidence, transport bounds and provider failure handling."""

import contextlib
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests
import yaml

from services import web_search as search


class WebSearchTests(unittest.TestCase):
    def test_invalid_instant_response_does_not_hide_available_html_evidence(self):
        page = b'<a class="result__a" href="https://example.org/product">Product</a><a class="result__snippet" href="https://example.org/product">Synthetic charging specifications.</a>'
        for invalid in (b'', b'<html>Unavailable</html>', b'[]'):
            with self.subTest(invalid=invalid), patch.object(search, '_download', side_effect=[invalid, page]) as download:
                result = search.run('Synthetic product specifications')
            self.assertEqual(result['status'], 'found')
            self.assertEqual(result['sources'][0]['url'], 'https://example.org/product')
            self.assertEqual(download.call_count, 2)
            self.assertEqual(download.call_args.args[0], search.SEARCH_URL)
            self.assertEqual(download.call_args_list[0].args[2], download.call_args.args[2])

    def test_detail_query_respects_the_configured_search_locale_and_primary_host(self):
        resources = yaml.safe_load((Path(__file__).parents[1] / 'config/lang/fr.yaml').read_text())
        sources = [{'title': '', 'url': url, 'excerpt': ''} for url in ('https://www.example.ch/car', 'https://partner.example.fr/car', 'https://www.example.fr/car')]
        with patch.object(search, '_LANG', SimpleNamespace(_d=resources)):
            query = search._detail_query('Quelles sont les temps de charges de la batterie de Example E ?', sources)
        self.assertEqual(query, 'site:example.fr Example E recharge 10-80 0-100')

    def test_charging_lookup_refines_a_named_source_and_retains_initial_evidence_on_failure(self):
        original = b'<a class="result__a" href="https://www.example.org/car">Example</a><a class="result__snippet" href="https://www.example.org/car">Discover the Example E.</a>'
        detailed = b'<a class="result__a" href="https://www.example.org/car">Example</a><a class="result__snippet" href="https://www.example.org/car">Charging takes 30 minutes from 10 to 80 percent.</a><a class="result__a" href="https://other.org/car">Other</a><a class="result__snippet" href="https://other.org/car">An unrelated result.</a>'
        with patch.object(search, '_download', side_effect=[b'{}', original, detailed]) as download:
            result = search.run('What are the charging times of the Example E battery?')
        self.assertEqual(result['status'], 'found')
        self.assertIn('30 minutes', result['sources'][0]['excerpt'])
        self.assertEqual(len(result['sources']), 1)
        self.assertEqual(download.call_args.args[1]['q'], 'site:example.org Example E charging 10-80 0-100')
        for final in (requests.Timeout('private detail'), b'<html></html>'):
            with patch.object(search, '_download', side_effect=[b'{}', original, final]):
                if isinstance(final, Exception):
                    with self.assertLogs(search.__name__, level='WARNING') as captured:
                        result = search.run('What are the charging times of Example E?')
                    self.assertNotIn('private detail', str(captured.output))
                else:
                    result = search.run('What are the charging times of Example E?')
            self.assertEqual(result['sources'][0]['excerpt'], 'Discover the Example E.')
        self.assertEqual(search._detail_query('What are the charging times of Other?', [{'title': '', 'url': 'https://example.org/', 'excerpt': ''}]), '')
        with patch.object(search, '_LANG', None):
            self.assertEqual(search._detail_query('Synthetic', []), '')

    def setUp(self):
        resources = yaml.safe_load((Path(__file__).parents[1] / 'config/lang/en.yaml').read_text())
        self.language = patch.object(search, '_LANG', SimpleNamespace(_d=resources))
        self.language.start()
        self.addCleanup(self.language.stop)

    def test_instant_answer_priority_and_sources(self):
        for field in ('Answer', 'AbstractText', 'Definition'):
            with self.subTest(field=field), patch.object(search, '_download', return_value=json.dumps({
                field: '<b>Synthetic answer</b> [1]', 'AbstractURL': 'https://example.org/topic',
                'Heading': 'Synthetic topic',
            }).encode()) as download:
                result = search.run('Synthetic topic')
                self.assertEqual(result['status'], 'found')
                self.assertIn('Synthetic answer', result['answer'])
                self.assertEqual(result['sources'][0]['url'], 'https://example.org/topic')
                self.assertEqual(download.call_count, 1)
        self.assertEqual(search._instant({'Answer': 'Synthetic'})[1], [])
        with self.assertRaises(TypeError):
            search._instant([])

    def test_empty_instant_answer_falls_back_to_cited_web_excerpts(self):
        page = '''<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fcharging">Battery &amp; charging</a>
        <a class="result__snippet" href="https://example.org/charging">The example E takes <b>4 hours</b> at 11 kW.</a>
        <a class="result__a" href="http://127.0.0.1/private">Private result</a>
        <a class="result__snippet" href="http://127.0.0.1/private">Must not become evidence.</a>
        <a class="result__a" href="https://example.org/charging">Duplicate</a>
        <a class="result__snippet" href="https://example.org/charging">Duplicate excerpt</a>'''
        with patch.object(search, '_download', side_effect=[b'{}', page.encode()]) as download:
            result = search.run('Example battery information')
        self.assertEqual(result['status'], 'found')
        self.assertEqual(result['answer'], '')
        self.assertEqual(result['sources'], [{'title': 'Battery & charging', 'url': 'https://example.org/charging', 'excerpt': 'The example E takes 4 hours at 11 kW.'}])
        self.assertEqual(download.call_args.args[0], search.SEARCH_URL)
        self.assertEqual(download.call_args.args[1]['kl'], 'en-us')

    def test_html_scope_limits_and_mismatched_snippets(self):
        page = ''.join(f'<a class="result__a" href="https://example.org/{i}"><b>Title</b></a><a class="result__snippet" href="https://example.org/{i}">{"x" * 700}</a>' for i in range(12))
        with patch.object(search, '_download', side_effect=[b'{}', page.encode()]):
            result = search.run('Synthetic')
        self.assertEqual(len(result['sources']), 3)
        self.assertTrue(all(len(source['excerpt']) == 600 for source in result['sources']))
        parser = search._ResultsParser()
        parser.feed('<a class="result__snippet" href="https://example.org/missing">Orphan</a><a class="result__a" href="https://example.org/one">One</a><a class="result__snippet" href="https://example.org/two">Wrong</a>')
        self.assertEqual(parser.results[0]['excerpt'], '')

    def test_no_results_challenge_errors_and_language_switch(self):
        for language in ('en', 'fr'):
            resources = yaml.safe_load((Path(__file__).parents[1] / 'config/lang' / (language + '.yaml')).read_text())
            with patch.object(search, '_LANG', SimpleNamespace(_d=resources)):
                for body, status, key in ((b'<html></html>', 'not_found', 'search_not_found'), (b'<form id="challenge-form">', 'error', 'search_unavailable'), (b'anomaly.js', 'error', 'search_unavailable')):
                    with patch.object(search, '_download', side_effect=[b'{}', body]):
                        result = search.run('Synthetic')
                    self.assertEqual(result['status'], status)
                    self.assertEqual(result['message'], resources[key].format(query='Synthetic'))
                for error, status, key in ((requests.Timeout('private detail'), 'timeout', 'search_timeout'), (requests.ConnectionError('private detail'), 'error', 'search_unavailable'), (ValueError('private detail'), 'error', 'search_unavailable')):
                    with patch.object(search, '_download', side_effect=error):
                        result = search.run('Synthetic')
                    self.assertEqual(result['status'], status)
                    self.assertEqual(result['message'], resources[key])
                    self.assertNotIn('private detail', json.dumps(result))
        with patch.object(search, '_LANG', None), patch.object(search, '_download', side_effect=[b'{}', b'']):
            self.assertEqual(search.run('Synthetic')['message'], 'search_not_found')

    def test_invalid_queries_never_reach_network(self):
        with patch.object(search.requests, 'get') as get:
            for query in (None, 17, '', ' ', 'x' * 501, 'private\ntext', '\x00'):
                with self.subTest(query=query), self.assertRaises(ValueError):
                    search.run(query)
            get.assert_not_called()

    def test_only_safe_https_citations_are_retained(self):
        for url in ('http://example.org/x', 'https://user:secret@example.org/x', 'https://example.org:8443/x', 'https://127.0.0.1/x', 'https://192.168.0.1/x', 'https://house.local/x', 'https://localhost/x', 'https://example.org/white space', 'https://example.org:bad/x', 'https://[::1]/x', 'https://example.org/\\x'):
            with self.subTest(url=url):
                self.assertEqual(search._source_url(url), '')
        self.assertEqual(search._source_url('https://example.org/a(b)'), 'https://example.org/a%28b%29')
        self.assertEqual(search._source_url('https://1.1.1.1/topic'), 'https://1.1.1.1/topic')
        self.assertEqual(search._source_url('//duckduckgo.com/l/'), '')

    def test_transport_verifies_tls_closes_and_rejects_redirects(self):
        response = Mock(status_code=200)
        response.iter_content.return_value = [b'{', b'}']
        with patch.object(search.requests, 'get', return_value=contextlib.nullcontext(response)) as get:
            self.assertEqual(search._download(search.DDGO_URL, {'q': 'Synthetic'}, search.time.monotonic() + 12), b'{}')
        self.assertTrue(get.call_args.kwargs['verify'])
        self.assertFalse(get.call_args.kwargs['allow_redirects'])
        self.assertTrue(get.call_args.kwargs['stream'])
        self.assertLessEqual(get.call_args.kwargs['timeout'][1], 6)
        response = Mock(status_code=302)
        manager = Mock()
        manager.__enter__ = Mock(return_value=response)
        manager.__exit__ = Mock(return_value=False)
        with patch.object(search.requests, 'get', return_value=manager), self.assertRaises(ValueError):
            search._download(search.DDGO_URL, {}, search.time.monotonic() + 12)
        manager.__exit__.assert_called_once()

    def test_download_bounds_and_deadlines(self):
        response = Mock(status_code=200)
        response.iter_content.return_value = [b'x' * (search.MAX_BODY + 1)]
        with patch.object(search.requests, 'get', return_value=contextlib.nullcontext(response)), self.assertRaises(ValueError):
            search._download(search.DDGO_URL, {}, search.time.monotonic() + 12)
        with patch.object(search.requests, 'get') as get, self.assertRaises(requests.Timeout):
            search._download(search.DDGO_URL, {}, search.time.monotonic() - 1)
        get.assert_not_called()
        response.iter_content.return_value = [b'{}']
        with patch.object(search.requests, 'get', return_value=contextlib.nullcontext(response)), patch.object(search.time, 'monotonic', side_effect=[0, 20]), self.assertRaises(requests.Timeout):
            search._download(search.DDGO_URL, {}, 12)


if __name__ == '__main__':
    unittest.main()

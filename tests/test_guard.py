"""Pure policy checks; no importing Hermes, no access to the caller's profile."""
import json
import unittest
from types import SimpleNamespace
from team_runtime import guard


class Endpoint(unittest.TestCase):
    def test_https_normalization(self):
        self.assertTrue(hasattr(guard, 'endpoint'), 'missing safe endpoint policy')
        self.assertEqual('https://example.invalid/V1', guard.endpoint('HTTPS://Example.invalid:443/V1/'))
        self.assertEqual('https://example.invalid:8443/v1', guard.endpoint('https://example.invalid:8443/v1'))

    def test_reject_unsafe(self):
        self.assertTrue(hasattr(guard, 'endpoint'), 'missing safe endpoint policy')
        for url in ('https://host:/', 'https://x@y/', 'https://example.invalid/v1#',
                    'https://host/../v1', 'https://host/%2f', 'http://example.invalid',
                    'https://host/a//b', 'https://host:0/', 'https://host/?x', 'https://host\n'):
            with self.subTest(url=url), self.assertRaises(guard.Denied):
                guard.endpoint(url)

    def test_local_fixture_is_separate(self):
        self.assertTrue(hasattr(guard, 'endpoint'), 'missing safe endpoint policy')
        local = 'http://127.0.0.1:3210/v1'
        self.assertEqual(local, guard.endpoint(local, True))
        with self.assertRaises(guard.Denied):
            guard.endpoint(local)
        with self.assertRaises(guard.Denied):
            guard.endpoint('https://example.invalid', True)


class Wire(unittest.TestCase):
    def test_no_temperature(self):
        route = dict(base_url='https://example.invalid/v1', model='plain')
        request = SimpleNamespace(method='POST', url=route['base_url'] + '/chat/completions',
                                  headers={'host': 'example.invalid', 'authorization': 'Bearer synthetic'})
        body = dict(model='plain', messages=[dict(role='user', content='hello')], max_tokens=4096)
        gate = object.__new__(guard.Guard)  # Don't install a permanent audit hook in the test runner.
        gate.inherit = False
        request.content = json.dumps(body).encode()
        self.assertTrue(gate.check(request, route, 'hello', 'synthetic'))
        for value in ('0', '1.0', '0.5', 'false', 'true', 'null', '"1"', '{}', '[]', '1e999', 'NaN', 'Infinity'):
            with self.subTest(value=value):
                request.content = (json.dumps(body)[:-1] + ', "temperature":' + value + '}').encode()
                try:
                    accepted = gate.check(request, route, 'hello', 'synthetic')
                except ValueError:  # Strict JSON parser rejects nonstandard constants.
                    continue
                self.assertFalse(accepted)


class Response(unittest.TestCase):
    def test_limit_closes_before_reading_excess(self):
        try:
            import httpx
        except ImportError:
            self.skipTest('HTTPX is supplied by the Hermes interpreter')

        class Stream(httpx.SyncByteStream):
            closed = False
            blocks = 0

            def __iter__(self):
                for block in (b'a' * 65540, b'b', b'never read'):
                    self.blocks += 1
                    yield block

            def close(self):
                self.closed = True

        for headers, blocks in (({'content-length': '65541'}, 0), ({'content-encoding': 'gzip'}, 0),
                                ({'content-length': '1'}, 2), ({}, 2)):
            with self.subTest(headers=headers):
                source = Stream()
                response = httpx.Response(200, stream=source, headers=headers)
                with self.assertRaises(guard.Denied):
                    guard._bound_response(response, 1, SimpleNamespace()).read()
                self.assertEqual(source.blocks, blocks)
                self.assertTrue(source.closed)
                self.assertTrue(response.is_closed)

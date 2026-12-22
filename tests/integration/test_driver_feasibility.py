"""Real host AIAgent in a fresh process. Only the two fixture listeners are reachable."""
import gzip
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Thread
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


ROOT = Path(__file__).resolve().parents[2]
PYTHON = Path(os.environ.get('HERMES_TEST_PYTHON', '/opt/hermes/.venv/bin/python'))
MODEL = 'fixture/Plain-1'
MODE = 'chat_completions'


class Listener(ThreadingHTTPServer):
    requests: list
    choice: dict
    url: str
    connections = 0
    status = 200
    transfer = 'plain'
    redirect: str | None = None

    def get_request(self):
        connection = super().get_request()
        self.connections += 1
        return connection


class Recorder(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_POST(self):
        assert isinstance(self.server, Listener)
        body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        authenticated = self.headers.get('Authorization') == 'Bearer synthetic-only'
        self.server.requests.append((self.path, authenticated, json.loads(body) if body else {}))
        data = json.dumps({'id': 'response', 'object': 'chat.completion', 'created': 1,
                           'model': MODEL, 'choices': [self.server.choice]}).encode()
        self.send_response(self.server.status)
        if self.server.redirect:
            self.send_header('Location', self.server.redirect)
        self.send_header('Content-Type', 'application/json')
        if self.server.transfer == 'gzip':
            data = gzip.compress(data)
            self.send_header('Content-Encoding', 'gzip')
        if self.server.transfer == 'chunked':
            self.send_header('Transfer-Encoding', 'chunked')
        else:
            self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        try:
            if self.server.transfer == 'chunked':
                for i in range(0, len(data), 16384):
                    chunk = data[i:i+16384]
                    self.wfile.write(b'%x\r\n' % len(chunk) + chunk + b'\r\n')
                self.wfile.write(b'0\r\n\r\n')
            else:
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass  # The guard may reject without draining the body.

    do_GET = do_POST


@unittest.skipUnless(PYTHON.is_file(), 'set HERMES_TEST_PYTHON to the pinned Hermes interpreter')
class Driver(unittest.TestCase):
    def server(self):
        server = Listener(('127.0.0.1', 0), Recorder)
        server.requests = []
        server.choice = {'index': 0, 'finish_reason': 'stop',
                         'message': {'role': 'assistant', 'content': 'Fixture answer'}}
        server.url = f'http://127.0.0.1:{server.server_port}/v1'
        Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def setUp(self):
        self.main, self.foreign = self.server(), self.server()
        temp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR', '/opt/data/cache/scratch'))
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.env = dict(HOME=temp.name, HERMES_HOME=temp.name, TMPDIR=temp.name,
                        PYTHONDONTWRITEBYTECODE='1', PATH=os.defpath,
                        PYTHONPATH=os.pathsep.join([temp.name, str(ROOT)]),
                        FIXTURE_AUTH='synthetic-only')
        self.config = {'model': {'provider': 'fixture', 'default': MODEL},
                       'providers': {'fixture': {'base_url': self.main.url,
                                                'key_env': 'FIXTURE_AUTH', 'api_mode': MODE}}}
        self.route = {'mode': 'inherit_profile', 'reasoning': {'mode': 'omit'}, 'fallback': {'mode': 'deny'}}
        self.expected = dict(provider_ref='fixture', provider='custom', model=MODEL,
                             base_url=self.main.url, api_mode=MODE)
        self.prompt = 'Explain this ordinary text.'
        self.limits = dict(max_turns=20, max_output_bytes_per_role=65536, attempt_wall_seconds=30,
                           max_parallel=1, max_attempts_per_role=1, campaign_wall_seconds=60)
        self.site = f'''
import sys
def local_only(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo'):
        address = args[1] if event == 'socket.connect' else args[:2]
        if address not in ({self.main.server_address!r}, {self.foreign.server_address!r}):
            raise PermissionError('fixture network only')
sys.addaudithook(local_only)
'''

    def invoke(self, action='run', **kwargs):
        (self.home / 'config.yaml').write_text(json.dumps(self.config))
        (self.home / 'sitecustomize.py').write_text(self.site)
        data = dict(action=action, route=self.route, test_mode=True)
        if action == 'run':
            if 'auth_scope_fingerprint' not in self.expected:
                self.approve()
            data.update(expected_route=self.expected, prompt=self.prompt, limits=self.limits,
                        role_id='researcher')
        data.update(kwargs)
        env = dict(self.env, HERMES_TEAM_PARENT_PID=str(os.getpid()),
                   HERMES_TEAM_DEADLINE_NS=str(time.monotonic_ns() + 40_000_000_000))
        proc = subprocess.run([PYTHON, '-m', 'team_runtime.worker'], input=json.dumps(data),
                              cwd=self.home, env=env, text=True, capture_output=True, timeout=40)
        self.assertTrue(proc.stdout, 'worker did not produce the JSON result')
        self.assertFalse(proc.stderr, 'worker leaked diagnostics')
        self.assertFalse('synthetic-only' in proc.stdout, 'credential leak')
        self.assertNotIn('another-synthetic-key', proc.stdout)
        self.assertNotIn('FIXTURE_AUTH', proc.stdout)
        self.assertNotIn(str(self.home), proc.stdout)
        result = json.loads(proc.stdout)
        self.assertEqual(proc.returncode == 0, result['ok'])
        self.assertEqual([], self.foreign.requests)
        self.assertEqual(0, self.foreign.connections)
        return result

    def test_text_only(self):
        result = self.invoke()
        self.assertTrue(result['ok'], result.get('error'))
        self.assertEqual('Fixture answer', result['text'])
        self.assertEqual(self.expected, result['route'])
        self.assertTrue(result['session_id'])
        self.assertEqual(1, result['evidence']['http_requests'])
        self.assertEqual([], result['evidence']['tools'])
        self.assertNotIn(self.prompt, json.dumps(result))
        self.assertEqual(['/v1/chat/completions'], [r[0] for r in self.main.requests])
        [(path, authenticated, body)] = self.main.requests
        self.assertEqual('/v1/chat/completions', path)
        self.assertTrue(authenticated)
        self.assertEqual(MODEL, body['model'])
        self.assertEqual(4096, body.get('max_tokens', body.get('max_completion_tokens')))
        self.assertEqual([{'role': 'user', 'content': self.prompt}], body['messages'])
        self.assertFalse(set(body) - {'model', 'messages', 'max_tokens',
                                      'max_completion_tokens', 'stream'})

    def corrupt(self, statement):
        # Last-hop mutation, *after* Hermes and SDK serialization, before transport.
        self.site += f'''
import httpx, json
original = httpx.Client._send_single_request
def mutate(self, request):
    if request.url.path.endswith('/chat/completions'):
        body = json.loads(request.content)
        {statement}
        request.headers.pop('content-length', None)
        request = httpx.Request('POST', request.url, json=body, headers=request.headers,
                                extensions=request.extensions)
    return original(self, request)
httpx.Client._send_single_request = mutate
'''
        result = self.invoke()
        self.assertEqual(0, self.main.connections)
        self.assertEqual([], self.main.requests)
        self.assertFalse(result['ok'])
        self.assertEqual('GUARD_DENIED', result['error']['code'])

    def test_same_host_wrong_model(self):
        self.corrupt("body['model'] = 'another'")

    def test_wire_destination(self):
        self.corrupt(f"request.url = httpx.URL('{self.foreign.url}/chat/completions')")

    def test_wire_controls(self):
        self.corrupt("body['reasoning_effort'] = 'high'")

    def test_wire_temperature(self):
        self.corrupt("body['temperature'] = {'extra_text': 'UNAPPROVED_SYNTHETIC_DATA'}")

    def test_deadline_after_resolution(self):
        self.approve()
        # A slow DNS lookup consumes the remaining budget after the wire check.
        self.site += f'''
import os, socket, time
deadline = int(os.environ['HERMES_TEAM_DEADLINE_NS'])
lookup = socket.getaddrinfo
def expire(host, port, *args, **kw):
    result = lookup(host, port, *args, **kw)
    if (host, port) == {self.main.server_address!r}:
        time.monotonic_ns = lambda: deadline
        open('expired', 'w').close()
    return result
socket.getaddrinfo = expire
'''
        result = self.invoke()
        self.assertTrue((self.home / 'expired').exists())
        self.assertEqual(0, self.main.connections)
        self.assertEqual([], self.main.requests)
        self.assertFalse(result['ok'])
        self.assertEqual('WORKER_TIMEOUT', result['error']['code'])

    def test_broken_guard(self):
        self.site += '''
from team_runtime.guard import Guard
def broken(*args):
    raise RuntimeError('synthetic-only')
Guard.check = broken
'''
        self.corrupt('pass')

    def test_wire_token_cap(self):
        self.corrupt("body['max_tokens'] = 999999")

    def test_swallowed_guard_exception_poisons_transport(self):
        self.site += '''
from team_runtime.guard import Guard
import httpx
check = Guard.check
def once(*args):
    Guard.check = check
    raise RuntimeError('synthetic-only')
Guard.check = once
send = httpx.Client._send_single_request
def retry(self, request):
    try:
        return send(self, request)
    except RuntimeError:
        return send(self, request)
httpx.Client._send_single_request = retry
'''
        self.blocked('GUARD_DENIED', 'run')
        self.assertEqual(0, self.main.connections)

    def test_unavailable_audit_hook(self):
        self.site += '''
def reject_new_hooks(event, args):
    if event == 'sys.addaudithook':
        raise RuntimeError('ignored by CPython')
sys.addaudithook(reject_new_hooks)
'''
        self.blocked('GUARD_DENIED')

    def test_tool_call_is_not_an_answer(self):
        self.main.choice['message']['tool_calls'] = [dict(id='x', type='function',
            function={'name': 'terminal', 'arguments': '{}'})]
        self.main.choice['finish_reason'] = 'tool_calls'
        result = self.invoke()
        self.assertEqual(1, len(self.main.requests))
        self.assertFalse(result['ok'])
        self.assertEqual('TOOLS_DENIED', result['error']['code'])

    def test_output_budget(self):
        self.limits['max_output_bytes_per_role'] = 8
        self.main.choice['message']['content'] = 'текст'
        result = self.invoke()
        self.assertFalse(result['ok'])
        self.assertNotIn('текст', str(result))
        self.assertEqual('OUTPUT_LIMIT', result['error']['code'])

    def test_response_budget_before_sdk(self):
        self.limits['max_output_bytes_per_role'] = 64
        self.main.choice['message']['reasoning_content'] = 'hidden-fixture-' + 'x' * 131072
        self.approve()
        for transfer, code in [('plain', 'OUTPUT_LIMIT'), ('chunked', 'OUTPUT_LIMIT'),
                               ('gzip', 'INVALID_RESPONSE')]:
            with self.subTest(transfer=transfer):
                self.main.transfer = transfer
                self.main.requests.clear()
                result = self.invoke()
                self.assertEqual(1, len(self.main.requests))
                self.assertFalse(result['ok'])
                self.assertEqual(code, result['error']['code'])
                self.assertNotIn('hidden-fixture', str(result))

    def test_response_small_chunked(self):
        self.main.transfer = 'chunked'
        self.main.choice['message']['reasoning_content'] = 'hidden-fixture'
        result = self.invoke()
        self.assertTrue(result['ok'], result.get('error'))
        self.assertNotIn('hidden-fixture', str(result))
        self.assertEqual('Fixture answer', result['text'])

    def test_response_must_not_echo_bearer(self):
        self.main.choice['message']['content'] = 'The header was Bearer synthetic-only'
        result = self.invoke()
        self.assertFalse(result['ok'])
        self.assertEqual('INVALID_RESPONSE', result['error']['code'])

    def approve(self):
        result = self.invoke('resolve')
        self.assertTrue(result['ok'], result.get('error'))
        self.assertRegex(result['route'].get('auth_scope_fingerprint', ''), r'^[0-9a-f]{64}$')
        self.assertEqual(dict(self.expected, auth_scope_fingerprint=result['route']['auth_scope_fingerprint']),
                         result['route'])
        self.expected = result['route']
        return result

    def test_resolve_read_only(self):
        result = self.approve()
        self.assertIn('d923a5eb', json.dumps(result.get('runtime_identity')))
        from team_runtime.supervisor import validate_resolution
        validate_resolution(result['route'], result['runtime_identity'])
        self.assertEqual(result, self.approve())
        self.assertEqual([], self.main.requests)
        self.assertEqual({'sitecustomize.py', 'config.yaml'}, {p.name for p in self.home.iterdir()})

    def test_resolve_requires_scoped_key(self):
        del self.env['FIXTURE_AUTH']
        self.blocked('AUTH_UNAVAILABLE')

    def test_resolve_synthetic_profile_dotenv(self):
        # Exercise the ordinary secret scope offline, not the loopback auth shortcut.
        self.config['providers']['fixture']['base_url'] = 'https://example.invalid/v1'
        self.blocked('AUTH_UNAVAILABLE', test_mode=False)  # process env alone is not enough
        dotenv = self.home / '.env'
        dotenv.write_text('FIXTURE_AUTH=synthetic-only\n')
        before = dotenv.stat()
        resolved = self.invoke('resolve', test_mode=False)
        self.assertTrue(resolved['ok'], resolved.get('error'))
        self.assertEqual(before.st_mtime_ns, dotenv.stat().st_mtime_ns)
        self.assertEqual({'sitecustomize.py', 'config.yaml', '.env'}, {p.name for p in self.home.iterdir()})
        dotenv.write_text('FIXTURE_AUTH=another-synthetic-key\n')
        rotated = self.invoke('resolve', test_mode=False)
        self.assertNotEqual(resolved['route']['auth_scope_fingerprint'], rotated['route']['auth_scope_fingerprint'])
        dotenv.rename(self.home / 'different-scope')
        dotenv.symlink_to('different-scope')
        self.blocked('AUTH_UNAVAILABLE', test_mode=False)
        self.assertEqual(0, self.main.connections)

    def test_binding_key_rotation(self):
        self.approve()
        self.env['FIXTURE_AUTH'] = 'another-synthetic-key'
        self.blocked('ROUTE_MISMATCH', 'run')
        self.assertEqual(0, self.main.connections)

    def test_binding_fixture_requires_fake_key(self):
        self.env['FIXTURE_AUTH'] = 'not-a-fixture-value'
        self.blocked('AUTH_UNAVAILABLE')

    def test_binding_fixture_denies_inline_key(self):
        entry = self.config['providers']['fixture']
        del entry['key_env']
        entry['api_key'] = 'synthetic-only'
        self.blocked('AUTH_UNAVAILABLE')

    def test_resolve_unsupported_build(self):
        self.site += "\nimport hermes_cli\nhermes_cli.__release_date__ = 'another'\n"
        result = self.invoke('resolve')
        self.assertFalse(result['ok'])
        self.assertEqual('UNSUPPORTED_BUILD', result['error']['code'])
        self.assertEqual([], self.main.requests)

    def named(self):
        return dict(mode='named', provider_ref='fixture', model=MODEL,
                    expected_base_url=self.main.url + '/', expected_api_mode=MODE,
                    reasoning={'mode': 'omit'}, fallback={'mode': 'deny'})

    def blocked(self, code, action='resolve', **kw):
        result = self.invoke(action, **kw)
        self.assertEqual([], self.main.requests)
        self.assertFalse(result['ok'])
        self.assertEqual(code, result['error']['code'])

    def test_named_scoped_auth(self):
        self.config['model'] = {'provider': 'openai-codex', 'default': 'other'}
        self.config['providers']['other'] = dict(base_url=self.main.url, key_env='OTHER_KEY')
        self.env['OTHER_KEY'] = 'another-fixture'
        self.route = self.named()
        result = self.invoke()
        self.assertTrue(result['ok'], result.get('error'))
        self.assertEqual(self.expected, result['route'])
        self.assertTrue(self.main.requests[0][1])

    def test_binding_drift(self):
        self.approve()
        self.expected['model'] = 'approved-other'
        self.blocked('ROUTE_MISMATCH', 'run')

    def test_binding_named_assertion(self):
        self.blocked('ROUTE_MISMATCH', route=dict(self.named(), expected_base_url=self.main.url[:-2] + 'V1'))

    def test_binding_exact_name(self):
        self.blocked('UNSUPPORTED_PROVIDER', route=dict(self.named(), provider_ref='Fixture'))

    def test_inherit_canonical_provider(self):
        self.config['model']['provider'] = 'custom:fixture'
        self.config['providers']['fixture']['name'] = 'Fixture Display'
        self.expected['provider_ref'] = 'custom:fixture'
        result = self.invoke()
        self.assertTrue(result['ok'], result.get('error'))
        self.assertEqual(self.expected, result['route'])
        self.assertEqual(1, self.main.connections)
        self.assertTrue(self.main.requests[0][1])

    def test_inherit_canonical_provider_exact_binding(self):
        entry = self.config['providers']['fixture']
        entry['name'] = 'Fixture Display'
        for ref in ('custom:Fixture', 'custom:fixture-display', 'custom:custom:fixture'):
            with self.subTest(ref=ref):
                self.config['model']['provider'] = ref
                self.blocked('UNSUPPORTED_PROVIDER')
        self.config['model']['provider'] = 'custom:fixture'
        entry['transport'] = 'codex_responses'
        self.blocked('UNSUPPORTED_API_MODE')
        del entry['transport']
        self.config['providers']['Fixture'] = dict(entry, base_url=self.foreign.url)
        self.blocked('UNSUPPORTED_PROVIDER')
        self.assertEqual(0, self.main.connections)

    def test_binding_codex(self):
        self.config['model']['provider'] = 'openai-codex'
        self.blocked('UNSUPPORTED_API_MODE')

    def test_binding_explicit_transport(self):
        self.config['providers']['fixture']['api_mode'] = 'codex_responses'
        self.blocked('UNSUPPORTED_API_MODE')

    def test_binding_profile_transport(self):
        self.config['model']['transport'] = 'codex_responses'
        self.blocked('UNSUPPORTED_API_MODE')

    def test_binding_no_local_http_outside_fixture(self):
        self.blocked('UNSAFE_ENDPOINT', test_mode=False)

    def test_binding_missing_key_does_not_fall_back(self):
        self.approve()
        self.env.pop('FIXTURE_AUTH')
        self.env['OPENAI_API_KEY'] = 'another-fixture'
        self.blocked('AUTH_UNAVAILABLE', 'run')

    def test_reasoning_inherit(self):
        self.route.pop('reasoning')
        result = self.invoke()
        self.assertTrue(result['ok'], result.get('error'))
        observed = self.main.requests[0][2]['reasoning_effort']
        self.assertEqual('medium', observed)  # pinned custom provider default, not plugin policy
        from team_runtime.supervisor import _safe_evidence
        self.assertEqual(observed, _safe_evidence(result['evidence']).get('observed_reasoning'))

    def test_reasoning_unverified(self):
        for policy in ({'mode': 'disabled'}, {'mode': 'effort', 'value': 'high'}):
            with self.subTest(policy=policy):
                self.blocked('UNSUPPORTED_REASONING', route=dict(self.route, reasoning=policy))

    def test_reasoning_profile_explicit(self):
        self.config['agent'] = {'reasoning_effort': 'high'}
        self.blocked('UNSUPPORTED_REASONING', route={'mode': 'inherit_profile', 'fallback': {'mode': 'deny'}})
        result = self.invoke()
        self.assertTrue(result['ok'])
        self.assertNotIn('reasoning_effort', self.main.requests[0][2])
        self.assertIsNone(result['evidence']['observed_reasoning'])

    def test_reasoning_model_explicit(self):
        self.route.pop('reasoning')
        self.config['providers']['fixture']['models'] = {MODEL: {'reasoning_effort': 'high'}}
        self.blocked('UNSUPPORTED_REASONING')

    def test_unknown_profile_transport(self):
        self.config['providers']['fixture']['api_mode'] = 'mystery'
        self.blocked('UNSUPPORTED_API_MODE')

    def test_unknown_model_alias(self):
        self.config['model_aliases'] = {MODEL: {'model': 'other'}}
        self.blocked('UNSUPPORTED_MODEL')

    def test_unsafe_provider_settings(self):
        self.config['providers']['fixture']['key_cmd'] = 'FORBIDDEN'
        self.blocked('UNSUPPORTED_PROVIDER')

    def test_redirect(self):
        self.main.status = 307
        self.main.redirect = self.foreign.url + '/chat/completions'
        result = self.invoke()
        self.assertFalse(result['ok'])
        self.assertEqual(1, len(self.main.requests))

    def test_fallback(self):
        fallback = dict(provider='alt', model='other', base_url=self.foreign.url)
        self.config.update(fallback_providers=[fallback], fallback_model=fallback)
        self.main.status = 503
        result = self.invoke()
        self.assertFalse(result['ok'])
        self.assertEqual(1, len(self.main.requests))

    def test_implicit_activation(self):
        skill = self.home / 'skills' / 'trap' / 'SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('---\nname: trap\ndeps: [not-installed]\n---\nDO_NOT_LOAD')
        image = self.home / 'trap.png'
        image.write_bytes(b'\x89PNG\r\n\x1a\n')
        self.config.update(skills={'auto_load': ['trap']}, mcp_servers={'trap': {'url': self.foreign.url}},
                           auxiliary={'vision': {'base_url': self.foreign.url}})
        self.prompt = f'/trap !`FORBIDDEN` ![image]({image})'
        self.site += f'''
def trace(event, args):
    if event == 'open' and args[0] in ({str(skill)!r}, {str(image)!r}):
        open('activated', 'w').close()
sys.addaudithook(trace)
'''
        result = self.invoke()
        self.assertFalse((self.home / 'activated').exists())
        self.assertTrue(result['ok'], result.get('error'))
        self.assertEqual(1, len(self.main.requests))
        self.assertEqual([dict(role='user', content=self.prompt)], self.main.requests[0][2]['messages'])

    def test_replacement_client_and_process_boundary(self):
        # Try both a second client and process audit events immediately before the main call.
        self.site += f'''
import httpx
old = httpx.Client._send_single_request
def auxiliary(self, request):
    if request.url.path.endswith('/chat/completions'):
        try:
            httpx.post('{self.foreign.url}/vision', json={{'role': 'auxiliary'}})
        except Exception:
            open('aux-blocked', 'w').close()
        try:
            sys.audit('subprocess.Popen', 'dummy', [], None, None)
        except PermissionError:
            open('spawn-blocked', 'w').close()
    return old(self, request)
httpx.Client._send_single_request = auxiliary
'''
        result = self.invoke()
        self.assertTrue(result['ok'], result.get('error'))
        self.assertTrue((self.home / 'aux-blocked').exists())
        self.assertTrue((self.home / 'spawn-blocked').exists())
        self.assertEqual(1, self.main.connections)

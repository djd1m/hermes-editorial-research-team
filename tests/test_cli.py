import contextlib
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import signal
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TEAM = ROOT / 'team.json'
ROUTE = dict(provider_ref='fixture', provider='custom', model='fixture/Plain-1',
             base_url='https://example.invalid/v1', api_mode='chat_completions', auth_scope_fingerprint='a' * 64)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue((ROOT / 'team_runtime/cli.py').is_file(), 'public coordinator commands are missing')
        from team_runtime.cli import main
        self.main = main
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.output = Path(self.tmp.name) / 'new-run'
        self.route = ROUTE.copy()
        self.identity = 'fixture-build'
        self.calls = []

    def invoke(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = self.main(list(map(str, args)), resolver=self.resolve, worker=self.work)
        self.assertEqual(stderr.getvalue(), '')
        self.assertNotIn('private fixture output', stdout.getvalue())
        return rc, json.loads(stdout.getvalue())

    def resolve(self, payload, **kwargs):
        self.assertEqual(set(payload), {'action', 'route'})
        self.assertEqual(payload['action'], 'resolve')
        self.calls.append('resolve')
        return {'ok': True, 'route': self.route.copy(), 'runtime_identity': self.identity}

    def work(self, payload, **kwargs):
        self.assertNotIn('test_mode', payload)
        self.assertEqual(payload['expected_route'], self.route)
        self.calls.append(payload['role_id'])
        return {'ok': True, 'route': self.route.copy(), 'text': 'private fixture output',
                'session_id': 'fixture-session', 'evidence': {'http_requests': 1, 'tools': []}}

    def doctor(self):
        rc, result = self.invoke('doctor', '--team', TEAM, '--hermes-python', '/fixture/python')
        self.assertEqual(rc, 0)
        self.assertEqual(result['resolved_route'], self.route)
        self.assertEqual(result['runtime_identity'], self.identity)
        self.assertNotIn('task_text', json.dumps(result))
        return result['approval_digest']

    def test_plan_is_offline_and_does_not_render_tasks(self):
        rc, result = self.invoke('plan', '--team', TEAM)
        self.assertEqual(rc, 0)
        self.assertEqual(self.calls, [])
        self.assertNotIn('task_text', json.dumps(result))
        self.assertNotIn('approval_digest', result)
        self.assertEqual(result['role_order'], ['researcher', 'reviewer'])

    def test_coordinator_interrupts_on_signals_and_restores_handlers(self):
        seen = []

        def previous(sig, _frame):
            seen.append(sig)

        for sig in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(signal=sig):
                original = signal.signal(sig, previous)
                resolve = self.resolve
                try:
                    def interrupt(payload, **kwargs):
                        signal.raise_signal(sig)
                        return resolve(payload, **kwargs)

                    self.resolve = interrupt
                    rc, result = self.invoke('doctor', '--team', TEAM)
                    self.assertIs(signal.getsignal(sig), previous)
                    self.assertEqual((rc, result.get('error', {}).get('code')), (1, 'INTERRUPTED'))
                    self.assertEqual(seen, [])
                finally:
                    self.resolve = resolve
                    signal.signal(sig, original)

    def test_background_invocation_does_not_replace_process_signal_handlers(self):
        previous = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
        resolve = self.resolve

        def inspect(payload, **kwargs):
            self.assertEqual({sig: signal.getsignal(sig) for sig in previous}, previous)
            return resolve(payload, **kwargs)

        self.resolve = inspect
        with ThreadPoolExecutor(max_workers=1) as executor:
            self.assertEqual(executor.submit(self.invoke, 'doctor', '--team', TEAM).result(timeout=5)[0], 0)
        self.assertEqual({sig: signal.getsignal(sig) for sig in previous}, previous)

    def test_auth_route_and_build_drift_prevent_start_and_leave_no_directory(self):
        for field in ('auth', 'build', 'model'):
            with self.subTest(field=field):
                approved = self.doctor()
                if field == 'auth':
                    self.route['auth_scope_fingerprint'] = 'b' * 64
                elif field == 'build':
                    self.identity = 'changed-build'
                else:
                    self.route['model'] = 'other/model'
                rc, result = self.invoke('run', '--team', TEAM, '--output', self.output, '--approve-plan', approved)
                self.assertNotEqual(rc, 0)
                self.assertEqual(result['error']['code'], 'APPROVAL_MISMATCH')
                self.assertFalse(self.output.exists())
                self.assertTrue(all(call == 'resolve' for call in self.calls))

    def test_resume_re_resolves_before_reviewer_and_status_is_offline(self):
        approved = self.doctor()
        rc, result = self.invoke('run', '--team', TEAM, '--output', self.output, '--approve-plan', approved)
        self.assertEqual(rc, 0)
        self.assertEqual(result['status'], 'awaiting_acceptance')
        rc, result = self.invoke('status', '--run', self.output)
        self.assertEqual(rc, 0)
        self.assertEqual(self.calls, ['resolve', 'resolve', 'researcher'])
        digest = result['roles']['researcher']['artifact_sha256']
        rc, _ = self.invoke('accept', '--run', self.output, '--role', 'researcher', '--sha256', digest)
        self.assertEqual(rc, 0)
        self.route['auth_scope_fingerprint'] = 'c' * 64
        rc, result = self.invoke('resume', '--run', self.output)
        self.assertNotEqual(rc, 0)
        self.assertEqual(result['error']['code'], 'APPROVAL_DRIFT')
        self.assertNotIn('reviewer', self.calls)
        self.route = ROUTE.copy()
        rc, result = self.invoke('resume', '--run', self.output)
        self.assertEqual(rc, 0)
        self.assertEqual(self.calls[-2:], ['resolve', 'reviewer'])
        self.assertEqual(result['status'], 'awaiting_acceptance')

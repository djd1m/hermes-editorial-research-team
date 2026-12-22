"""Public CLI parser + coordinator + pinned Hermes AIAgent, loopback only."""
import contextlib
import io
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import time
import unittest

from team_runtime.cli import main
from team_runtime.process import call_worker
from tests.integration import test_driver_feasibility as driver

MODEL, PYTHON, ROOT = driver.MODEL, driver.PYTHON, driver.ROOT


def run_fixture_cli():
    # Keep the public argv parser; only the internal worker seam enables loopback.
    def fixture_worker(payload, **kwargs):
        return call_worker({**payload, 'test_mode': True}, **kwargs)

    raise SystemExit(main(resolver=fixture_worker, worker=fixture_worker))


@unittest.skipUnless(PYTHON.is_file(), 'set HERMES_TEST_PYTHON to the pinned Hermes interpreter')
class TeamE2E(unittest.TestCase):
    server = driver.Driver.server
    home: Path
    env: dict[str, str]
    site: str
    main: driver.Listener
    foreign: driver.Listener

    def setUp(self):
        driver.Driver.setUp(self)
        team = json.loads((ROOT / 'presets/inherit.json').read_text())
        team['routes']['working']['reasoning'] = {'mode': 'omit'}
        team['limits'].update(campaign_wall_seconds=180, attempt_wall_seconds=30)
        self.team = self.home / 'team.json'
        self.team.write_text(json.dumps(team))
        (self.home / 'tasks').mkdir()
        (self.home / 'tasks/research.md').write_text('PRIVATE_RESEARCH_TASK\nDetails for researcher only.')
        (self.home / 'tasks/review.md').write_text('PRIVATE_REVIEW_TASK\nReview the accepted fixture artifact.')
        self.run_dir = self.home / 'campaign'
        (self.home / 'sitecustomize.py').write_text(self.site)

    def real_fixture_worker(self, payload, **kwargs):
        self.assertNotIn('test_mode', payload)
        self.assertEqual(self.env['HOME'], self.env['HERMES_HOME'])
        (self.home / 'config.yaml').write_text(json.dumps(self.config))
        return call_worker({**payload, 'test_mode': True}, env=self.env, **kwargs)

    def invoke(self, command, *args, expected=0):
        argv = [command, *map(str, args)]
        if command in ('doctor', 'run', 'resume'):
            argv += ['--hermes-python', str(PYTHON)]
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = main(argv, resolver=self.real_fixture_worker, worker=self.real_fixture_worker)
        self.assertEqual(rc, expected, stdout.getvalue())
        self.assertEqual(stderr.getvalue(), '')
        for private in ('PRIVATE_RESEARCH_TASK', 'PRIVATE_REVIEW_TASK', 'synthetic-only', 'PRIVATE_HIDDEN_TRACE'):
            self.assertNotIn(private, stdout.getvalue())
        return json.loads(stdout.getvalue())

    def assert_receipt(self, role, approved):
        path = self.run_dir / 'artifacts' / role / 'receipt.json'
        contents = path.read_text()
        self.assertNotIn('PRIVATE_HIDDEN_TRACE', contents)
        self.assertNotIn('synthetic-only', contents)
        receipt = json.loads(contents)
        self.assertEqual(receipt['route']['auth_scope_fingerprint'], approved['resolved_route']['auth_scope_fingerprint'])
        self.assertEqual(receipt['approval_digest'], approved['approval_digest'])
        self.assertEqual(receipt['evidence']['http_requests'], 1)
        self.assertEqual(receipt['evidence']['tools'], [])
        self.assertEqual(receipt['usage'], 'unknown')

    def test_two_real_hermes_roles_run_only_across_manual_acceptance(self):
        dry = self.invoke('plan', '--team', self.team)
        approved = self.invoke('doctor', '--team', self.team)
        self.assertEqual(dry['plan_digest'], approved['plan_digest'])
        self.assertEqual(len(approved['resolved_route']['auth_scope_fingerprint']), 64)
        self.assertEqual(self.main.connections, 0)
        self.main.choice['message'].update(content='OWNER_CHECKED_RESEARCH_FIXTURE', reasoning_content='PRIVATE_HIDDEN_TRACE')
        started = self.invoke('run', '--team', self.team, '--output', self.run_dir, '--approve-plan', approved['approval_digest'])
        self.assertEqual(started['status'], 'awaiting_acceptance')
        self.assert_receipt('researcher', approved)
        self.assertEqual(len(self.main.requests), 1)
        attempted = self.invoke('resume', '--run', self.run_dir)
        self.assertEqual(attempted['roles']['reviewer']['status'], 'pending')
        research = attempted['roles']['researcher']['artifact_sha256']
        self.assertEqual(len(self.main.requests), 1)
        self.invoke('accept', '--run', self.run_dir, '--role', 'researcher', '--sha256', research)

        self.env['FIXTURE_AUTH'] = 'another-synthetic-key'
        drifted = self.invoke('resume', '--run', self.run_dir, expected=1)
        self.assertEqual(drifted['error']['code'], 'APPROVAL_DRIFT')
        self.assertEqual(len(self.main.requests), 1)
        self.env['FIXTURE_AUTH'] = 'synthetic-only'

        self.main.choice['message']['content'] = 'OWNER_CHECKED_REVIEW_FIXTURE'
        reviewed = self.invoke('resume', '--run', self.run_dir)
        self.assertEqual(reviewed['status'], 'awaiting_acceptance')
        self.assert_receipt('reviewer', approved)
        digest = reviewed['roles']['reviewer']['artifact_sha256']
        self.invoke('accept', '--run', self.run_dir, '--role', 'reviewer', '--sha256', digest)
        final = self.invoke('status', '--run', self.run_dir)
        self.assertEqual(final['status'], 'accepted')
        self.assertEqual([r['attempts'] for r in final['roles'].values()], [1, 1])
        self.assertEqual(len(self.main.requests), 2)
        for path, authenticated, body in self.main.requests:
            self.assertEqual(path, '/v1/chat/completions')
            self.assertTrue(authenticated)
            self.assertEqual(body['model'], MODEL)
            self.assertNotIn('tools', body)
            self.assertFalse(body.get('stream'))
            self.assertNotIn('reasoning_effort', body)
            self.assertEqual(len(body['messages']), 1)
            self.assertEqual(body['messages'][0]['role'], 'user')
        research_wire = self.main.requests[0][2]['messages'][0]['content']
        review_wire = self.main.requests[1][2]['messages'][0]['content']
        self.assertIn('PRIVATE_RESEARCH_TASK', research_wire)
        self.assertNotIn('PRIVATE_REVIEW_TASK', research_wire)
        self.assertIn('PRIVATE_REVIEW_TASK', review_wire)
        self.assertIn('OWNER_CHECKED_RESEARCH_FIXTURE', review_wire)
        self.assertNotIn('PRIVATE_RESEARCH_TASK', review_wire)
        self.assertNotIn('PRIVATE_HIDDEN_TRACE', review_wire)
        self.assertEqual(self.foreign.connections, 0)

    def test_resolved_endpoint_drift_refuses_start_with_zero_connections(self):
        approved = self.invoke('doctor', '--team', self.team)
        self.config['providers']['fixture']['base_url'] = self.foreign.url
        blocked = self.invoke('run', '--team', self.team, '--output', self.run_dir,
                              '--approve-plan', approved['approval_digest'], expected=1)
        self.assertEqual(blocked['error']['code'], 'APPROVAL_MISMATCH')
        self.assertFalse(self.run_dir.exists())
        self.assertEqual((self.main.connections, self.foreign.connections), (0, 0))

    def check_coordinator_death(self, sig):
        budget, stall = 8, 9
        team = json.loads(self.team.read_text())
        team['limits'].update(campaign_wall_seconds=budget, attempt_wall_seconds=budget)
        self.team.write_text(json.dumps(team))
        approved = self.invoke('doctor', '--team', self.team)
        # Stop the real SDK just before the transport and record that the worker
        # reached this point. Signalling on state alone could precede worker spawn.
        marker = self.home / 'before-transport'
        self.site += f'''
import httpx, os, time
from pathlib import Path
send = httpx.Client._send_single_request
def delayed(self, request):
    if request.url.path.endswith('/chat/completions'):
        marker = Path({str(marker)!r})
        marker.with_suffix('.tmp').write_text(str(os.getpid()))
        marker.with_suffix('.tmp').replace(marker)
        time.sleep({stall})
    return send(self, request)
httpx.Client._send_single_request = delayed
'''
        (self.home / 'sitecustomize.py').write_text(self.site)
        argv = [str(PYTHON), '-c',
                'from tests.integration.test_team_e2e import run_fixture_cli; run_fixture_cli()',
                'run', '--team', str(self.team), '--output', str(self.run_dir),
                '--approve-plan', approved['approval_digest'], '--hermes-python', str(PYTHON)]
        with subprocess.Popen(argv, cwd=ROOT, env=self.env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as coordinator:
            try:
                wait_until = time.monotonic() + 30
                while not marker.exists() and coordinator.poll() is None and time.monotonic() < wait_until:
                    time.sleep(0.01)
                self.assertTrue(marker.exists(), 'real worker never reached transport barrier')
                state = json.loads((self.run_dir / 'state.json').read_text())
                self.assertEqual(state['status'], 'running')
                self.assertEqual((self.main.connections, self.foreign.connections), (0, 0))
                time_of_signal = time.monotonic()
                # The pidfd only observes the child identified by the private
                # fixture. Deliver the signal to our coordinator, never its group.
                pidfd = os.pidfd_open(int(marker.read_text()))
                try:
                    with selectors.DefaultSelector() as selector:
                        selector.register(pidfd, selectors.EVENT_READ)
                        coordinator.send_signal(sig)
                        stdout, stderr = coordinator.communicate(timeout=5)
                        worker_exited = bool(selector.select(timeout=1))
                finally:
                    os.close(pidfd)
            finally:
                if coordinator.poll() is None:
                    coordinator.kill()
                    coordinator.wait(timeout=5)

        # Outwait both deadlines and the fixture delay, not just coordinator exit.
        time.sleep(max(0, time_of_signal + stall + 0.25 - time.monotonic()))
        stopped = self.invoke('status', '--run', self.run_dir)
        self.assertEqual(stopped['status'], 'running')
        self.assertEqual(stopped['roles']['researcher']['attempts'], 1)
        replay = self.invoke('resume', '--run', self.run_dir, expected=1)
        self.assertEqual(replay['error']['code'], 'ATTEMPT_INTERRUPTED')
        self.assertEqual((self.main.connections, self.foreign.connections), (0, 0))
        self.assertEqual((self.main.requests, self.foreign.requests), ([], []))
        self.assertTrue(worker_exited, 'worker did not exit promptly after coordinator death')
        self.assertEqual(stderr, '')
        if sig == signal.SIGTERM:
            self.assertEqual(coordinator.returncode, 1)
            self.assertEqual(json.loads(stdout)['error']['code'], 'INTERRUPTED')
        else:
            self.assertEqual(coordinator.returncode, -sig)
            self.assertEqual(stdout, '')

    def test_sigterm_coordinator_does_not_leave_late_transport_or_replay(self):
        self.check_coordinator_death(signal.SIGTERM)

    def test_sigkill_coordinator_still_stops_the_real_worker(self):
        self.check_coordinator_death(signal.SIGKILL)

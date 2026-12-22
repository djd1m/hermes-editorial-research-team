"""Worker boundary checks, runnable with Python stdlib only."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from threading import Thread
import time
import unittest

from team_runtime import worker


ROOT = Path(__file__).resolve().parents[1]
RESOLVE = b'{"action":"resolve","route":{"mode":"inherit_profile","fallback":{"mode":"deny"}}}'


def worker_env(home):
    return dict(HOME=home, HERMES_HOME=home, TMPDIR=home, PATH=os.defpath,
                PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=os.pathsep.join((home, str(ROOT))),
                HERMES_TEAM_PARENT_PID=str(os.getpid()),
                HERMES_TEAM_DEADLINE_NS=str(time.monotonic_ns() + 10_000_000_000))


class Protocol(unittest.TestCase):
    def reject(self, payload, code='INVALID_REQUEST', *, overrides=None, site=''):
        with tempfile.TemporaryDirectory() as home:
            marker = Path(home) / 'touched'
            # Detect any attempt to import the host before rejecting the input.
            (Path(home) / 'hermes_cli.py').write_text("open('touched', 'w').close()\n")
            (Path(home) / 'sitecustomize.py').write_text(site)
            env = worker_env(home)
            for name, value in (overrides or {}).items():
                if value is None:
                    del env[name]
                else:
                    env[name] = value
            proc = subprocess.run([sys.executable, '-m', 'team_runtime.worker'], input=payload,
                                  cwd=home, env=env, capture_output=True, timeout=10)
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(proc.stderr, b'')
            self.assertNotIn(b'sensitive', proc.stdout)
            self.assertFalse(marker.exists(), 'invalid input reached host import')
            result = json.loads(proc.stdout)
            self.assertIs(result['ok'], False)
            self.assertEqual(code, result['error']['code'])

    def test_lifecycle_required_before_host_import(self):
        for changes in (dict(HERMES_TEAM_PARENT_PID=None), dict(HERMES_TEAM_PARENT_PID='99999999'),
                        dict(HERMES_TEAM_DEADLINE_NS=None), dict(HERMES_TEAM_DEADLINE_NS='NaN')):
            with self.subTest(changes=changes):
                self.reject(RESOLVE, 'GUARD_DENIED', overrides=changes)
        self.reject(RESOLVE, 'WORKER_TIMEOUT', overrides=dict(HERMES_TEAM_DEADLINE_NS='1'))

    def test_parent_death_setup_denied_or_raced(self):
        self.reject(RESOLVE, 'GUARD_DENIED', site='''
import ctypes
ctypes.CDLL.prctl = lambda *args: -1
''')
        self.reject(RESOLVE, 'GUARD_DENIED', site='''
import os
parent = os.getppid()
def changed():
    os.getppid = lambda: parent + 1
    return parent
os.getppid = changed
''')

    def test_kernel_kills_worker_when_spawning_thread_exits(self):
        # Linux ties PDEATHSIG to the creating thread. Keep this process alive to reap the child.
        with tempfile.TemporaryDirectory() as home:
            marker = Path(home) / 'ready'
            (Path(home) / 'hermes_cli.py').write_text("import time\nopen('ready', 'w').close()\ntime.sleep(10)\n")
            children = []

            def launch():
                proc = subprocess.Popen([sys.executable, '-m', 'team_runtime.worker'], cwd=home,
                                        env=worker_env(home), start_new_session=True,
                                        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
                children.append(proc)
                assert proc.stdin is not None
                proc.stdin.write(RESOLVE)
                proc.stdin.close()
                until = time.monotonic() + 5
                while not marker.exists() and proc.poll() is None and time.monotonic() < until:
                    time.sleep(0.01)

            thread = Thread(target=launch)
            thread.start()
            thread.join()
            proc, = children
            try:
                self.assertTrue(marker.exists())
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.fail('worker survived the spawning thread')
                self.assertEqual(-signal.SIGKILL, proc.returncode)
            finally:
                proc.kill()
                proc.wait()

    def test_input_limit_even_for_valid_json(self):
        self.reject(RESOLVE.ljust(4 * 1024 * 1024 + 1), 'INPUT_LIMIT')

    def test_strict_json(self):
        for data in (b'{"action":"sensitive","action":"resolve"}', b'{"route":{"mode":1,"mode":2}}',
                     b'{"x":NaN}', b'{"x":-Infinity}', b'{}{}', b'\xff', b'[' * 5000):
            with self.subTest(data=data[:30]):
                self.reject(data)

    def test_bad_envelope_before_host_import(self):
        spec = dict(mode='inherit_profile', fallback=dict(mode='deny'))
        for change in (dict(prompt='sensitive'), dict(action='run'), dict(action='probe'),
                       dict(test_mode=1), dict(route=dict(spec, api_key='sensitive'))):
            data = dict(action='resolve', route=spec)
            self.reject(json.dumps({**data, **change}).encode())


class Schema(unittest.TestCase):
    def setUp(self):
        self.spec = dict(mode='inherit_profile', fallback=dict(mode='deny'))
        self.expected = dict(provider_ref='fixture', model='plain', provider='custom',
                             base_url='https://example.invalid/v1', api_mode='chat_completions',
                             auth_scope_fingerprint='a' * 64)
        self.limits = dict(max_parallel=1, max_turns=1, max_attempts_per_role=1,
                           max_output_bytes_per_role=65536, attempt_wall_seconds=30, campaign_wall_seconds=60)
        self.payload = dict(action='run', role_id='r_1', prompt='Hello\nмир', route=self.spec,
                        expected_route=self.expected, limits=self.limits)

    def invalid(self, **change):
        with self.assertRaises(worker.Denied):
            worker._validate_input({**self.payload, **change})

    def test_closed_run(self):
        worker._validate_input(self.payload)
        for key in self.payload:
            with self.subTest(key=key), self.assertRaises(worker.Denied):
                worker._validate_input({k: v for k, v in self.payload.items() if k != key})
        self.invalid(extra=True)
        for role in (False, '../r', 'a' * 65, 'r\n'):
            self.invalid(role_id=role)
        for prompt in ([], '', ' ', 'a\0', '\udfff', 'ю' * (2**20 + 1)):
            self.invalid(prompt=prompt)
        for k in self.limits:
            self.invalid(limits={name: v for name, v in self.limits.items() if name != k})
            for value in (True, 1.0, '1', 0, 2**21):
                self.invalid(limits={**self.limits, k: value})
        self.invalid(limits=dict(self.limits, extra=1))
        self.invalid(limits=dict(self.limits, campaign_wall_seconds=29))

    def test_closed_routes(self):
        for changes in (dict(auth_scope_fingerprint=None), dict(auth_scope_fingerprint='A' * 64),
                        dict(model='auto'), dict(provider_ref='../file'), dict(provider='other'),
                        dict(api_mode='responses'), dict(base_url='http://127.0.0.1:1234'), dict(headers={})):
            self.invalid(expected_route={**self.expected, **changes})
        for spec in (None, {}, dict(mode='inherit_profile'), dict(self.spec, mode='named'),
                     dict(self.spec, fallback={'mode': 'allow'}), dict(self.spec, reasoning=None),
                     dict(self.spec, reasoning={'mode': 'omit', 'value': 'high'}),
                     dict(self.spec, model='injected'), dict(self.spec, test_mode=True)):
            self.invalid(route=spec)
        self.invalid(test_mode=True)  # HTTPS is never a fixture route
        self.invalid(test_mode='false')

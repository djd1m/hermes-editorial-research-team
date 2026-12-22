import importlib, os, sys, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
ROOT = Path(__file__).resolve().parents[1]
class ProcessTests(unittest.TestCase):
    def engine(self):
        self.assertTrue((ROOT / "team_runtime/process.py").is_file(), "bounded worker process protocol not implemented")
        return importlib.import_module("team_runtime.process")
    def test_subprocess_uses_json_stdin_and_requires_successful_exit(self):
        m=self.engine()
        result=m.call_worker({"expected_route":{"model":"fixture"}},runtime_python=sys.executable,module_name="tests.fixtures.protocol_worker",timeout=3,max_stdout_bytes=65536)
        self.assertEqual(result["text"],"fixture")
        self.assertEqual(result["_process"]["exit_code"],0)
        self.assertEqual(result["_process"]["timed_out"],False)
    def test_worker_stdout_is_bounded_before_parsing_json(self):
        m=self.engine()
        with self.assertRaisesRegex(m.WorkerError, "OUTPUT_LIMIT"):
            m.call_worker({"fixture_mode":"large_stdout"},runtime_python=sys.executable,module_name="tests.fixtures.protocol_worker",timeout=3,max_stdout_bytes=4096)

    def script(self, source):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        program = Path(tmp.name) / "fixture"
        program.write_text(f"#!{sys.executable}\n" + source)
        program.chmod(0o700)
        return program

    def test_child_lifecycle_environment_is_set_by_parent_not_payload_or_env(self):
        m = self.engine()
        names = ('HERMES_TEAM_PARENT_PID', 'HERMES_TEAM_DEADLINE_NS')
        program = self.script(f'''import json, os, sys
payload = json.load(sys.stdin)
print(json.dumps(dict(ok=True, payload=payload, lifecycle=[os.environ[name] for name in {names!r}])))
''')
        payload = dict.fromkeys(names, 'untrusted-payload')
        env = dict.fromkeys(names, 'untrusted-inherited-value')
        with patch.object(m.time, 'monotonic_ns', return_value=42_000_000_000):
            result = m.call_worker(payload, runtime_python=program, timeout=1.5, env=env)
        self.assertEqual(result['payload'], payload)
        self.assertEqual(result['lifecycle'], [str(os.getpid()), '43500000000'])

    def test_bad_protocol_and_inconsistent_exit_fail_without_diagnostics(self):
        m = self.engine()
        cases = [
            ('print("{not JSON}")', 'WORKER_PROTOCOL'),
            ('print(\'{"ok":true,"ok":false}\')', 'PROTOCOL_DUPLICATE_KEY'),
            ('print(\'{"ok":true,"text":NaN}\')', 'WORKER_PROTOCOL'),
            ('print(\'{"ok":false,"error":{"code":"AUTH_UNAVAILABLE"}}\')', 'WORKER_PROTOCOL'),
            ('print(\'{"ok":true}\'); sys.exit(7)', 'WORKER_EXIT'),
            ('print(\'{"ok":false,"error":{"code":"AUTH_UNAVAILABLE","message":"synthetic-only"}}\'); sys.exit(7)', 'AUTH_UNAVAILABLE'),
            ('print(\'{"ok":false,"error":{"code":"INVALID_REQUEST"}}\'); sys.exit(7)', 'INVALID_REQUEST'),
            ('print(\'{"ok":false,"error":{"code":"SYNTHETIC_SECRET_MARKER"}}\'); sys.exit(7)', 'WORKER_EXIT'),
        ]
        for source, code in cases:
            with self.subTest(source=source):
                program = self.script('import sys\nprint("synthetic-only", file=sys.stderr)\n' + source)
                with self.assertRaises(m.WorkerError) as raised:
                    m.call_worker({}, runtime_python=program, timeout=3)
                self.assertEqual(str(raised.exception), code)

    def test_timeout_remains_failure_if_term_handler_exits_zero(self):
        m = self.engine()
        program = self.script('import signal, sys, time\nsignal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\ntime.sleep(10)')
        with self.assertRaisesRegex(m.WorkerError, "WORKER_TIMEOUT"):
            m.call_worker({}, runtime_python=program, timeout=0.25)

    @unittest.skipUnless(sys.platform == "linux", "checks Linux process states")
    def test_closed_pipes_do_not_hide_a_surviving_grandchild(self):
        m = self.engine()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        marker = Path(tmp.name) / 'pid'
        program = self.script(f'''import os, signal, time
child = os.fork()
if child == 0:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    for fd in (0, 1, 2):
        os.close(fd)
    with open({str(marker)!r}, "w") as f:
        f.write(str(os.getpid()))
    time.sleep(10)
    os._exit(0)
while not os.path.exists({str(marker)!r}):
    time.sleep(0.01)
print('{{"ok":true}}', flush=True)
''')
        with self.assertRaisesRegex(m.WorkerError, "WORKER_DESCENDANTS"):
            m.call_worker({}, runtime_python=program, timeout=3)
        pid = int(marker.read_text())
        for _ in range(50):
            try:
                if Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                    break
            except FileNotFoundError:
                break
            time.sleep(0.02)
        else:
            self.fail("worker grandchild still executing")
if __name__ == "__main__": unittest.main()

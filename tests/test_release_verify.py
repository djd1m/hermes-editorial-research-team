"""Verification result parser tests; no provider/network calls."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]

class ReleaseVerificationTests(unittest.TestCase):
    def module(self):
        path = ROOT / "scripts/release_verify.py"
        self.assertTrue(path.is_file(), "deterministic release evidence collector is not implemented")
        spec = importlib.util.spec_from_file_location("release_verify", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_only_a_successful_unskipped_real_test_summary_counts_as_verified(self):
        module = self.module()
        report = module.unittest_summary("Ran 73 tests in 104.213s\n\nOK\n", 0)
        self.assertEqual(report, {"tests_run": 73, "skipped": 0, "passed": True})

    def test_command_evidence_comes_from_actual_process_output(self):
        import sys
        module = self.module()
        self.assertTrue(callable(getattr(module, "run_command", None)), "command evidence collection is not implemented")
        report = module.run_command([sys.executable, "-c", "print('verification-fixture')"], ROOT)
        self.assertEqual(report["exit_code"], 0)
        self.assertIn("verification-fixture", report["output"])

    def test_skipped_failed_empty_or_mixed_summaries_do_not_count(self):
        module = self.module()
        for output, code in [("Ran 1 test in 0.1s\nOK (skipped=1)\n", 0), ("Ran 1 test in 0.1s\nFAILED (failures=1)\n", 1), ("OK\n", 0), ("Ran 1 test in 0.1s\nOK\n", 2), ("Ran 2 tests in 0.1s\nFAILED (failures=1)\nRan 1 test in 0.1s\nOK\n", 0)]:
            with self.subTest(output=output):
                self.assertFalse(module.unittest_summary(output, code)["passed"])

    def test_verifier_exposes_an_explicit_report_path(self):
        import subprocess, sys
        self.module()
        result = subprocess.run([sys.executable, str(ROOT / "scripts/release_verify.py"), "--help"], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0)
        self.assertIn("--report", result.stdout)
        self.assertIn("--hermes-python", result.stdout)

    def test_source_snapshot_covers_docs_and_ignores_private_goal_state(self):
        import tempfile
        module = self.module()
        self.assertTrue(callable(getattr(module, "source_hashes", None)), "complete source snapshot collection is not implemented")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "README.md").write_text("public")
            (root / ".gitignore").write_text(".hermes/\n")
            (root / "docs").mkdir()
            (root / "docs/index.html").write_text("diagram")
            (root / ".hermes").mkdir()
            (root / ".hermes/private.md").write_text("private")
            before = module.source_hashes(root)
            self.assertIn("docs/index.html", before)
            self.assertIn(".gitignore", before)
            self.assertNotIn(".hermes/private.md", before)
            (root / "docs/index.html").write_text("changed")
            self.assertNotEqual(before, module.source_hashes(root))

    def test_collection_writes_a_report_after_all_checks(self):
        import contextlib, io, json, tempfile
        from unittest.mock import patch
        module = self.module()
        fixture = {"exit_code": 0, "output": "Ran 1 test in 0.1s\n\nOK\n", "elapsed_seconds": 0.1}
        with tempfile.TemporaryDirectory() as temporary:
            report = Path(temporary) / "report.json"
            with patch.object(module, "run_command", return_value=fixture), contextlib.redirect_stdout(io.StringIO()):
                try:
                    code = module.main(["--report", str(report)])
                except TypeError as exc:
                    self.fail("verification collection cannot finish: " + str(exc))
            self.assertEqual(code, 0)
            observed = json.loads(report.read_text())
            self.assertTrue(observed["passed"])
            self.assertTrue(observed["source_unchanged_during_checks"])
            self.assertFalse(observed["cloudru_live_verified"])

    def test_later_nonzero_skip_or_duplicate_ok_is_not_hidden_by_zero_skip(self):
        module = self.module()
        for output in ("skipped=0\nRan 1 test in 0.1s\nOK (skipped=1)\nOK\n", "Ran 1 test in 0.1s\nOK\nOK\n"):
            with self.subTest(output=output):
                self.assertFalse(module.unittest_summary(output, 0)["passed"])

if __name__ == "__main__": unittest.main()

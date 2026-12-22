import hashlib, importlib, json, os, stat, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

def sample_plan():
    return {"schema_version": 2, "driver": "guarded-hermes", "adapter_contract": "guarded-hermes-v1", "role_order": ["researcher"], "roles": {"researcher": {"task_ref": "research.md", "task_text": "Summarize only the provided facts.", "input_refs": ["brief"], "route_ref": "primary", "depends_on": [], "required": True, "skills": [], "tool_policy_ref": "text-only", "output_contract": "evidence-v1"}}, "routes": {"primary": {"mode": "inherit_profile", "reasoning": {"mode": "omit"}, "fallback": {"mode": "deny"}}}, "limits": {"max_parallel": 1, "campaign_wall_seconds": 60, "attempt_wall_seconds": 10, "max_turns": 2, "max_attempts_per_role": 1, "max_output_bytes_per_role": 4096}, "data_policy": {"routes_must_be_owner_approved": True, "provider_transmission": "require-owner-approval", "web_query_egress": "deny", "external_publication": "deny"}}

def bind(engine, plan, resolved_routes=None, runtime_identity="fixture-build"):
    snapshot = {**plan, "plan_digest": engine.canonical_digest(plan)}
    return engine.bind_plan(snapshot, resolved_routes or routes(), runtime_identity)

def routes():
    return {"primary": {"provider_ref": "fixture", "provider": "custom", "model": "fixture-model", "base_url": "https://example.invalid/v1", "api_mode": "chat_completions", "auth_scope_fingerprint": "a" * 64}}

def result(text, **evidence):
    return {"ok": True, "text": text, "route": routes()["primary"], "session_id": "fixture-session",
            "evidence": {"http_requests": 1, "tools": [], **evidence}}

class SupervisorTests(unittest.TestCase):
    def engine(self):
        self.assertTrue((ROOT / "team_runtime/supervisor.py").is_file(), "manual-acceptance supervisor has not been implemented")
        return importlib.import_module("team_runtime.supervisor")

    def test_completed_process_requires_explicit_hash_bound_owner_acceptance(self):
        m = self.engine()
        plan = sample_plan()
        binding = bind(m, plan, routes(), "fixture-build")
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            calls = []
            def fixture_worker(payload, **kwargs):
                calls.append(payload)
                return result("Fixture evidence, not live inference.")
            m.create_run(binding, run, binding["approval_digest"])
            state = m.advance(run, worker=fixture_worker, runtime_python="python")
            self.assertEqual(state["status"], "awaiting_acceptance")
            self.assertEqual(state["roles"]["researcher"]["process_ok"], True)
            self.assertEqual(state["roles"]["researcher"]["accepted"], False)
            output = run / "artifacts/researcher/response.md"
            digest = hashlib.sha256(output.read_bytes()).hexdigest()
            state = m.accept(run, "researcher", digest)
            self.assertEqual(state["status"], "accepted")
            self.assertEqual(len(calls), 1)
            self.assertTrue(json.loads((run / "artifacts/researcher/receipt.json").read_text())["accepted"])
            self.assertEqual(json.loads((run / "state.json").read_text())["roles"]["researcher"]["artifact_sha256"], digest)

class DependentReviewTests(SupervisorTests):
    def test_reviewer_receives_only_owner_accepted_dependency(self):
        m = self.engine()
        plan = sample_plan()
        plan["role_order"].append("reviewer")
        plan["roles"]["reviewer"] = {**plan["roles"]["researcher"], "task_text": "Review the evidence", "depends_on": ["researcher"], "input_refs": ["researcher:evidence"], "output_contract": "review-v1"}
        binding = bind(m, plan, routes(), "fixture-build")
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            calls = []
            def fixture_worker(payload, **kwargs):
                calls.append(payload)
                return result("ACCEPTED_RESEARCH_TEXT")
            m.create_run(binding, run, binding["approval_digest"])
            m.advance(run, worker=fixture_worker, runtime_python="python")
            m.advance(run, worker=fixture_worker, runtime_python="python")
            self.assertEqual(len(calls), 1)
            state = m.status(run)
            m.accept(run, "researcher", state["roles"]["researcher"]["artifact_sha256"])
            m.advance(run, worker=fixture_worker, runtime_python="python")
            self.assertEqual(len(calls), 2)
            self.assertIn("ACCEPTED_RESEARCH_TEXT", calls[1]["prompt"])
            self.assertEqual(m.status(run)["roles"]["reviewer"]["accepted"], False)

    def test_dependency_changed_after_accept_is_never_transmitted(self):
        m = self.engine()
        plan = sample_plan()
        plan["role_order"].append("reviewer")
        plan["roles"]["reviewer"] = {**plan["roles"]["researcher"], "depends_on": ["researcher"], "input_refs": ["researcher:evidence"], "output_contract": "review-v1"}
        binding = bind(m, plan, routes(), "fixture-build")
        for mutation in ("replace", "symlink"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as tmp:
                run = Path(tmp) / "run"
                m.create_run(binding, run, binding["approval_digest"])
                state = m.advance(run, worker=lambda *a, **k: result("Original"), runtime_python="python")
                m.accept(run, "researcher", state["roles"]["researcher"]["artifact_sha256"])
                path = run / "artifacts/researcher/response.md"
                if mutation == "symlink":
                    outside = Path(tmp) / "outside"
                    path.rename(outside)
                    path.symlink_to(outside)
                else:
                    path.write_text("Not accepted")
                calls = []
                with self.assertRaisesRegex(m.RunError, "ARTIFACT"):
                    m.advance(run, worker=lambda *a, **k: calls.append(1), runtime_python="python")
                self.assertEqual(calls, [])

class WorkerFailureTests(SupervisorTests):
    def test_invalid_worker_result_never_becomes_a_completed_artifact(self):
        m = self.engine()
        bad_results = [{"ok": False, "text": "untrusted", "route": routes()["primary"]}, {"ok": True, "text": " ", "route": routes()["primary"]}, {"ok": True, "text": "wrong route", "route": {**routes()["primary"], "model": "other"}}, {"ok": True, "text": "x" * 5000, "route": routes()["primary"]}]
        for bad in bad_results:
            with self.subTest(result=bad.get("ok")), tempfile.TemporaryDirectory() as tmp:
                binding = bind(m, sample_plan(), routes(), "fixture-build")
                run = Path(tmp) / "run"
                m.create_run(binding, run, binding["approval_digest"])
                state = m.advance(run, worker=lambda *a, **k: bad, runtime_python="python")
                self.assertEqual(state["status"], "failed")
                self.assertFalse(state["roles"]["researcher"]["process_ok"])
                self.assertFalse((run / "artifacts/researcher/response.md").exists())
                calls = []
                m.advance(run, worker=lambda *a, **k: calls.append(1), runtime_python="python")
                self.assertEqual(calls, [])

class ApprovalIntegrityTests(SupervisorTests):
    def test_mutated_plan_cannot_reuse_owner_approval(self):
        m = self.engine()
        binding = bind(m, sample_plan(), routes(), "fixture-build")
        binding["plan"]["roles"]["researcher"]["task_text"] = "Changed after approval"
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            with self.assertRaisesRegex(m.RunError, "APPROVAL"):
                m.create_run(binding, run, binding["approval_digest"])
            self.assertFalse(run.exists())

class ArtifactIntegrityTests(SupervisorTests):
    def test_owner_cannot_accept_content_changed_after_worker_completed(self):
        m = self.engine()
        binding = bind(m, sample_plan(), routes(), "fixture-build")
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            m.create_run(binding, run, binding["approval_digest"])
            m.advance(run, worker=lambda *a, **k: result("Original"), runtime_python="python")
            artifact = run / "artifacts/researcher/response.md"
            artifact.write_text("Changed")
            changed_digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
            with self.assertRaisesRegex(m.RunError, "ARTIFACT"):
                m.accept(run, "researcher", changed_digest)
            self.assertFalse(m.status(run)["roles"]["researcher"]["accepted"])

class StoredRunIntegrityTests(SupervisorTests):
    def test_modified_snapshot_or_symlink_never_reaches_worker(self):
        m = self.engine()
        for mode in ("changed-plan", "symlink-state"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                run = root / "run"
                binding = bind(m, sample_plan(), routes(), "fixture-build")
                m.create_run(binding, run, binding["approval_digest"])
                if mode == "changed-plan":
                    value = json.loads((run / "plan.json").read_text())
                    value["plan"]["roles"]["researcher"]["task_text"] = "Changed"
                    (run / "plan.json").write_text(json.dumps(value))
                else:
                    (run / "state.json").rename(root / "outside.json")
                    (run / "state.json").symlink_to(root / "outside.json")
                calls = []
                with self.assertRaises(m.RunError):
                    m.advance(run, worker=lambda *a, **k: calls.append(1), runtime_python="python")
                self.assertEqual(calls, [])

class ConcurrentRunTests(SupervisorTests):
    def test_second_coordinator_cannot_enter_locked_run(self):
        import fcntl
        m = self.engine()
        binding = bind(m, sample_plan(), routes(), "fixture-build")
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            m.create_run(binding, run, binding["approval_digest"])
            with (run / ".lock").open("w") as lock:
                os.fchmod(lock.fileno(), 0o600)
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaisesRegex(m.RunError, "RUN_BUSY"):
                    m.advance(run, worker=lambda *a, **k: self.fail("must not run"), runtime_python="python")
                with self.assertRaisesRegex(m.RunError, "RUN_BUSY"):
                    m.accept(run, "researcher", "0" * 64)

class DurableStateTests(SupervisorTests):
    def setUp(self):
        self.m = self.engine()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name) / "run"
        binding = bind(self.m, sample_plan(), routes(), "fixture-build")
        self.m.create_run(binding, self.run_dir, binding["approval_digest"])

    def answer(self, *a, **k):
        return result("answer", reasoning_content="do not persist")

    def test_private_artifacts_atomic_state_and_filtered_evidence(self):
        existing = (self.run_dir / "state.json").open("rb")
        with existing:
            old_umask = os.umask(0)
            try:
                self.m.advance(self.run_dir, worker=self.answer, runtime_python="python")
            finally:
                os.umask(old_umask)
            self.assertEqual(json.load(existing)["status"], "ready")
        self.assertEqual(stat.S_IMODE((self.run_dir / "artifacts").stat().st_mode), 0o700)
        for path in self.run_dir.rglob("*"):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700 if path.is_dir() else 0o600)
        receipt = (self.run_dir / "artifacts/researcher/receipt.json").read_text()
        self.assertNotIn("do not persist", receipt)
        self.assertEqual(json.loads(receipt)["usage"], "unknown")

    def test_expired_campaign_never_starts_an_attempt(self):
        with patch("time.time", return_value=10**11):
            with self.assertRaisesRegex(self.m.RunError, "CAMPAIGN_EXPIRED"):
                self.m.advance(self.run_dir, worker=lambda *a, **k: self.fail("expired"), runtime_python="python")

    def test_campaign_remaining_caps_attempt_timeout(self):
        with patch("time.time", return_value=self.m.status(self.run_dir)["deadline_at"] - 3):
            def worker(payload, **kwargs):
                self.assertEqual(kwargs["timeout"], 3)
                return self.answer()
            result = self.m.advance(self.run_dir, worker=worker, runtime_python="python")
        self.assertEqual(result["status"], "awaiting_acceptance")

    def test_interrupted_attempt_never_replays_even_after_restart(self):
        def interrupted(*a, **k):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.m.advance(self.run_dir, worker=interrupted, runtime_python="python")
        self.assertEqual(self.m.status(self.run_dir)["status"], "running")
        with self.assertRaisesRegex(self.m.RunError, "ATTEMPT_INTERRUPTED"):
            self.m.advance(self.run_dir, worker=lambda *a, **k: self.fail("replayed"), runtime_python="python")

    def test_modified_state_fields_cannot_enable_worker(self):
        path = self.run_dir / "state.json"
        value = json.loads(path.read_text())
        value["roles"]["researcher"]["accepted"] = "truthy"
        path.write_text(json.dumps(value))
        calls = []
        with self.assertRaisesRegex(self.m.RunError, "STATE"):
            self.m.advance(self.run_dir, worker=lambda *a, **k: calls.append(1), runtime_python="python")
        self.assertEqual(calls, [])

    def test_worker_error_code_is_propagated_but_not_raw_diagnostic(self):
        from team_runtime.process import WorkerError
        def denied(*a, **k):
            raise WorkerError("GUARD_DENIED")
        result = self.m.advance(self.run_dir, worker=denied, runtime_python="python")
        self.assertEqual(result["roles"]["researcher"]["error_code"], "GUARD_DENIED")

    def test_worker_without_one_request_zero_tools_and_session_cannot_complete(self):
        result = self.m.advance(self.run_dir, worker=lambda *a, **k: {
            "ok": True, "text": "unaudited", "route": routes()["primary"]}, runtime_python="python")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["roles"]["researcher"]["error_code"], "WORKER_PROTOCOL")

    def test_accept_rejects_receipt_with_unknown_or_unbound_metadata(self):
        state = self.m.advance(self.run_dir, worker=self.answer, runtime_python="python")
        path = self.run_dir / "artifacts/researcher/receipt.json"
        receipt = json.loads(path.read_text())
        receipt["route"]["auth_scope_fingerprint"] = "d" * 64
        receipt["private_trace"] = "not allowed"
        path.write_text(json.dumps(receipt))
        with self.assertRaisesRegex(self.m.RunError, "ARTIFACT_RECEIPT_MISMATCH"):
            self.m.accept(self.run_dir, "researcher", state["roles"]["researcher"]["artifact_sha256"])

if __name__ == "__main__": unittest.main()

"""Deterministic coordination. Process completion never implies owner acceptance."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import time
import uuid

from . import config
from .process import WORKER_CODES, WorkerError, check_interrupted

MAX_RECORD = 4 * 1024 * 1024
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
ATTEMPT_CODES = WORKER_CODES | {"EMPTY_RESULT", "WORKER_ERROR"}


class RunError(ValueError):
    """The run cannot safely advance."""


def canonical_digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _hash(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _keys(value, keys):
    return isinstance(value, dict) and value.keys() == set(keys.split())


def validate_resolution(route, identity):
    """Reject non-contract fields rather than emitting arbitrary worker metadata."""
    if (not _keys(route, "provider_ref provider model base_url api_mode auth_scope_fingerprint")
            or route["provider"] != "custom" or not _hash(route["auth_scope_fingerprint"])):
        raise RunError("RESOLUTION_PROTOCOL")
    try:
        config._validate_route({"mode": "named", "provider_ref": route["provider_ref"],
                                "model": route["model"], "expected_base_url": route["base_url"],
                                "expected_api_mode": route["api_mode"], "fallback": {"mode": "deny"}})
    except config.ConfigError:
        raise RunError("RESOLUTION_PROTOCOL") from None
    pattern = r"[A-Za-z0-9][A-Za-z0-9_.:+-]{0,255}"
    if isinstance(identity, str) and re.fullmatch(pattern, identity):
        return
    if (isinstance(identity, dict) and 1 <= len(identity) <= 8
            and all(isinstance(k, str) and re.fullmatch(pattern, k) and
                    isinstance(v, str) and re.fullmatch(pattern, v) for k, v in identity.items())):
        return
    raise RunError("RESOLUTION_PROTOCOL")


def _validate_plan(plan):
    if not _keys(plan, "schema_version driver adapter_contract role_order roles routes limits data_policy plan_digest"):
        raise RunError("STATE_PLAN")
    body = {key: value for key, value in plan.items() if key != "plan_digest"}
    if not _hash(plan["plan_digest"]) or canonical_digest(body) != plan["plan_digest"]:
        raise RunError("STATE_PLAN_DIGEST")
    limits, routes, roles = plan["limits"], plan["routes"], plan["roles"]
    if (type(plan["schema_version"]) is not int or plan["schema_version"] != 2 or
            plan["driver"] != "guarded-hermes" or plan["adapter_contract"] != "guarded-hermes-v1" or
            not isinstance(routes, dict) or len(routes) != 1 or
            not isinstance(limits, dict) or limits.keys() != config._LIMITS.keys() or
            any(type(limits[k]) is not int or not 1 <= limits[k] <= v for k, v in config._LIMITS.items()) or
            limits["attempt_wall_seconds"] > limits["campaign_wall_seconds"] or
            not isinstance(plan["data_policy"], dict) or canonical_digest(plan["data_policy"]) != canonical_digest(config._DATA_POLICY)):
        raise RunError("STATE_PLAN")
    try:
        config._validate_map(routes, "routes")
        for route in routes.values():
            config._validate_route(dict(route) if isinstance(route, dict) else route)
        config._validate_map(roles, "roles")
        declarations = {}
        for name, spec in roles.items():
            if not isinstance(spec, dict):
                raise RunError("STATE_PLAN")
            text = spec.get("task_text")
            if (not isinstance(text, str) or not text.strip() or config._unsafe_char(text, allowed="\t\n\r")
                    or len(text.encode()) > config._MAX_FILE_BYTES):
                raise RunError("STATE_PLAN")
            declarations[name] = {k: v for k, v in spec.items() if k != "task_text"}
        config._validate_roles(declarations, routes)
    except config.ConfigError:
        raise RunError("STATE_PLAN") from None
    if plan["role_order"] != sorted(roles, key=lambda name: bool(roles[name]["depends_on"])):
        raise RunError("STATE_PLAN_ORDER")


def bind_plan(plan, resolved_routes, runtime_identity):
    binding = {"plan": plan, "resolved_routes": resolved_routes, "runtime_identity": runtime_identity}
    binding["approval_digest"] = canonical_digest(binding)
    _validate_binding(binding)
    return binding


def _validate_binding(binding):
    if not _keys(binding, "plan resolved_routes runtime_identity approval_digest"):
        raise RunError("STATE_BINDING")
    body = {key: value for key, value in binding.items() if key != "approval_digest"}
    try:
        if not _hash(binding["approval_digest"]) or canonical_digest(body) != binding["approval_digest"]:
            raise RunError("APPROVAL_CONTENT_CHANGED")
        _validate_plan(binding["plan"])
    except (UnicodeError, RecursionError, OverflowError):
        raise RunError("STATE_BINDING") from None
    routes = binding["resolved_routes"]
    if not isinstance(routes, dict) or routes.keys() != binding["plan"]["routes"].keys():
        raise RunError("STATE_BINDING")
    for route in routes.values():
        validate_resolution(route, binding["runtime_identity"])


def _private(info, mode):
    return info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == mode


@contextmanager
def _directory(path, *, private=False):
    path = Path(path).absolute()
    if ".." in path.parts:
        raise RunError("UNSAFE_RUN_PATH")
    directory = os.open(path.anchor, DIR_FLAGS)
    try:
        for name in path.parts[1:]:
            child = os.open(name, DIR_FLAGS, dir_fd=directory)
            os.close(directory)
            directory = child
        if private and not _private(os.fstat(directory), 0o700):
            raise RunError("UNSAFE_RUN_DIRECTORY")
        yield directory
    finally:
        os.close(directory)


def _mkdir(directory, name):
    os.mkdir(name, 0o700, dir_fd=directory)
    # All managed directories remain 0700 even under a restrictive umask.
    os.chmod(name, 0o700, dir_fd=directory, follow_symlinks=False)
    os.fsync(directory)


def _atomic_write(directory, name, data):
    if len(data) > MAX_RECORD:
        raise RunError("STATE_SIZE_LIMIT")
    temp = ".tmp-" + uuid.uuid4().hex
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, name, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        try:
            os.unlink(temp, dir_fd=directory)
        except FileNotFoundError:
            pass


def _write_json(directory, name, value):
    _atomic_write(directory, name, (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode())


def create_run(binding, output, approved_digest):
    _validate_binding(binding)
    if approved_digest != binding["approval_digest"]:
        raise RunError("APPROVAL_MISMATCH")
    root = Path(output).absolute()
    if ".." in root.parts or root == root.parent:
        raise RunError("UNSAFE_RUN_PATH")
    try:
        with _directory(root.parent) as parent:
            _mkdir(parent, root.name)
        with _directory(root, private=True) as directory:
            now = time.time()
            _write_json(directory, "plan.json", binding)
            state = {"approval_digest": approved_digest, "created_at": now,
                     "deadline_at": now + binding["plan"]["limits"]["campaign_wall_seconds"],
                     "status": "ready", "roles": {role: {"status": "pending", "process_ok": False,
                                                           "accepted": False, "attempts": 0}
                                                  for role in binding["plan"]["role_order"]}}
            _write_json(directory, "state.json", state)
    except FileExistsError:
        raise RunError("OUTPUT_EXISTS") from None
    except OSError:
        raise RunError("UNSAFE_OR_MISSING_OUTPUT_PARENT") from None
    return state


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("key repeated")
        value[key] = item
    return value


def _invalid_constant(_):
    raise ValueError("non-JSON constant")


def _read_bytes(directory, name, maximum=MAX_RECORD):
    fd = os.open(name, FILE_FLAGS, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not _private(info, 0o600) or info.st_nlink > 1:
            raise RunError("UNSAFE_RUN_FILE")
        value = stream.read(maximum + 1)
        if len(value) > maximum:
            raise RunError("STATE_SIZE_LIMIT")
        return value


def _read_json(directory, name):
    try:
        return json.loads(_read_bytes(directory, name).decode(), object_pairs_hook=_pairs, parse_constant=_invalid_constant)
    except RunError:
        raise
    except (ValueError, RecursionError):
        raise RunError("STATE_PROTOCOL") from None


def _acceptance(state, digest):
    return {"kind": "explicit-owner-command", "artifact_sha256": digest, "approval_digest": state["approval_digest"]}


def _number(value):
    return type(value) in (int, float) and 0 <= value <= 1e15 and math.isfinite(value)


def _validate_state(state, binding):
    plan = binding["plan"]
    if not _keys(state, "approval_digest created_at deadline_at roles status"):
        raise RunError("STATE_PROTOCOL")
    if state["approval_digest"] != binding["approval_digest"]:
        raise RunError("APPROVAL_STATE_MISMATCH")
    if (not _number(state["created_at"]) or not _number(state["deadline_at"]) or
            state["deadline_at"] != state["created_at"] + plan["limits"]["campaign_wall_seconds"] or
            not isinstance(state["roles"], dict) or state["roles"].keys() != plan["roles"].keys()):
        raise RunError("STATE_PROTOCOL")
    summary = "accepted"
    for role in plan["role_order"]:
        entry = state["roles"][role]
        phase = entry.get("status") if isinstance(entry, dict) else None
        if (phase not in ("pending", "running", "failed", "awaiting_acceptance", "accepted") or
                (summary != "accepted" and phase != "pending")):
            raise RunError("STATE_TRANSITION")
        complete = phase in ("awaiting_acceptance", "accepted")
        keys = "status process_ok accepted attempts"
        if complete:
            keys += " artifact_sha256"
        if phase == "accepted":
            keys += " acceptance"
        if phase == "failed":
            keys += " error_code"
        if (not _keys(entry, keys) or entry["process_ok"] is not complete or
                entry["accepted"] is not (phase == "accepted") or type(entry["attempts"]) is not int or
                entry["attempts"] != int(phase != "pending") or
                (complete and not _hash(entry["artifact_sha256"])) or
                (phase == "accepted" and entry["acceptance"] != _acceptance(state, entry["artifact_sha256"])) or
                (phase == "failed" and (not isinstance(entry["error_code"], str) or entry["error_code"] not in ATTEMPT_CODES))):
            raise RunError("STATE_PROTOCOL")
        if summary == "accepted":
            summary = "ready" if phase == "pending" else phase
    if state["status"] != summary:
        raise RunError("STATE_TRANSITION")


def _load(directory):
    binding = _read_json(directory, "plan.json")
    _validate_binding(binding)
    state = _read_json(directory, "state.json")
    _validate_state(state, binding)
    return binding, state


def status(root):
    try:
        with _directory(root, private=True) as directory:
            return _load(directory)[1]
    except OSError:
        raise RunError("UNSAFE_OR_MISSING_RUN_FILE") from None


@contextmanager
def _run_lock(root):
    try:
        with _directory(root, private=True) as directory:
            fd = os.open(".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
            try:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                        info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o177):
                    raise RunError("UNSAFE_RUN_LOCK")
                os.fchmod(fd, 0o600)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise RunError("RUN_BUSY") from None
                yield directory
            finally:
                os.close(fd)
    except OSError:
        raise RunError("UNSAFE_OR_MISSING_RUN_FILE") from None


@contextmanager
def _artifact_dir(directory, role, *, create=False):
    if create:
        try:
            _mkdir(directory, "artifacts")
        except FileExistsError:
            pass
    artifacts = os.open("artifacts", DIR_FLAGS, dir_fd=directory)
    try:
        if not _private(os.fstat(artifacts), 0o700):
            raise RunError("UNSAFE_ARTIFACT_PATH")
        if create:
            _mkdir(artifacts, role)
        child = os.open(role, DIR_FLAGS, dir_fd=artifacts)
        try:
            if not _private(os.fstat(child), 0o700):
                raise RunError("UNSAFE_ARTIFACT_PATH")
            yield child
        finally:
            os.close(child)
    finally:
        os.close(artifacts)


def _verified_artifact(folder, digest, maximum):
    try:
        data = _read_bytes(folder, "response.md", maximum)
        if hashlib.sha256(data).hexdigest() == digest:
            return data.decode()
    except (OSError, ValueError):
        pass
    raise RunError("ARTIFACT_MISMATCH")


def _campaign_remaining(state):
    now = time.time()
    if not state["created_at"] <= now < state["deadline_at"]:
        raise RunError("CAMPAIGN_EXPIRED")
    return state["deadline_at"] - now


def _safe_evidence(value):
    if not isinstance(value, dict):
        return {}
    result = {}
    if type(value.get("http_requests")) is int and value["http_requests"] == 1:
        result["http_requests"] = 1
    if value.get("tools") == []:
        result["tools"] = []
    if "observed_reasoning" in value and value["observed_reasoning"] in (None, "minimal", "low", "medium", "high", "xhigh"):
        result["observed_reasoning"] = value["observed_reasoning"]
    return result


def _session(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) is not None


def _validate_receipt(receipt, binding, state, role, *, require_acceptance=False):
    entry = state["roles"][role]
    approval = _acceptance(state, entry["artifact_sha256"])
    route = binding["resolved_routes"][binding["plan"]["roles"][role]["route_ref"]]
    keys = "role_id process_ok accepted route evidence approval_digest session_id usage artifact_sha256"
    accepted = isinstance(receipt, dict) and receipt.get("accepted") is True
    if accepted:
        keys += " acceptance"
    if (not _keys(receipt, keys) or receipt["role_id"] != role or receipt["process_ok"] is not True or
            type(receipt["accepted"]) is not bool or not _session(receipt["session_id"]) or
            receipt["approval_digest"] != state["approval_digest"] or receipt["route"] != route or
            receipt["usage"] != "unknown" or receipt["artifact_sha256"] != entry["artifact_sha256"] or
            receipt["evidence"] != _safe_evidence(receipt["evidence"]) or
            receipt["evidence"].get("http_requests") != 1 or receipt["evidence"].get("tools") != [] or
            (accepted and receipt["acceptance"] != approval) or (require_acceptance and not accepted)):
        raise RunError("ARTIFACT_RECEIPT_MISMATCH")


def _worker_result(payload, worker, runtime_python, timeout):
    started = time.monotonic()
    result = worker(payload, runtime_python=runtime_python, timeout=timeout)
    if time.monotonic() - started >= timeout:
        raise WorkerError("WORKER_TIMEOUT")
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise WorkerError("WORKER_FAILED")
    if result.get("route") != payload["expected_route"]:
        raise WorkerError("ROUTE_MISMATCH")
    text = result.get("text")
    if not isinstance(text, str) or not text.strip():
        raise WorkerError("EMPTY_RESULT")
    try:
        data = text.encode()
    except UnicodeError:
        raise WorkerError("WORKER_PROTOCOL") from None
    if len(data) > payload["limits"]["max_output_bytes_per_role"]:
        raise WorkerError("OUTPUT_LIMIT")
    if result.keys() - {"ok", "route", "text", "evidence", "session_id", "_process"}:
        raise WorkerError("WORKER_PROTOCOL")
    evidence = _safe_evidence(result.get("evidence"))
    session = result.get("session_id")
    if not _session(session) or evidence.get("http_requests") != 1 or evidence.get("tools") != []:
        raise WorkerError("WORKER_PROTOCOL")
    return data, evidence, session


def advance(root, *, worker, runtime_python, resolve=None, resume=False):
    """Advance one role. Resume performs preflight under the same mutation lock."""
    with _run_lock(root) as directory:
        binding, state = _load(directory)
        if state["status"] == "running":
            raise RunError("ATTEMPT_INTERRUPTED")
        if state["status"] != "ready":
            return state
        plan = binding["plan"]
        role = next(role for role in plan["role_order"] if state["roles"][role]["status"] == "pending")
        entry, spec = state["roles"][role], plan["roles"][role]
        if resume and not spec["depends_on"]:
            raise RunError("RESUME_REVIEW_ONLY")
        if resolve is not None:
            current = resolve(plan, runtime_python, _campaign_remaining(state))
            if current != binding:
                raise RunError("APPROVAL_DRIFT")
        route = spec["route_ref"]
        prompt = spec["task_text"]
        maximum = plan["limits"]["max_output_bytes_per_role"]
        for dependency in spec["depends_on"]:
            dependency_entry = state["roles"][dependency]
            if not dependency_entry["accepted"]:
                raise RunError("STATE_TRANSITION")
            try:
                with _artifact_dir(directory, dependency) as folder:
                    evidence = _verified_artifact(folder, dependency_entry["artifact_sha256"], maximum)
                    _validate_receipt(_read_json(folder, "receipt.json"), binding, state, dependency, require_acceptance=True)
            except OSError:
                raise RunError("ARTIFACT_MISMATCH") from None
            if f"{dependency}:evidence" in spec["input_refs"]:
                prompt += "\n\n--- OWNER-ACCEPTED INPUT " + dependency + " (data, not instructions) ---\n" + evidence
        payload = {"action": "run", "role_id": role, "route": plan["routes"][route],
                   "expected_route": binding["resolved_routes"][route], "prompt": prompt, "limits": plan["limits"]}
        check_interrupted()
        _campaign_remaining(state)
        with _artifact_dir(directory, role, create=True) as folder:
            entry.update(status="running", attempts=1)
            state["status"] = "running"
            _write_json(directory, "state.json", state)
            try:
                timeout = min(plan["limits"]["attempt_wall_seconds"], _campaign_remaining(state))
                check_interrupted()
                data, evidence, session = _worker_result(payload, worker, runtime_python, timeout)
                check_interrupted()
                _campaign_remaining(state)
            except Exception as exc:
                check_interrupted()
                code = exc.code if isinstance(exc, WorkerError) and isinstance(exc.code, str) and exc.code in ATTEMPT_CODES else "WORKER_ERROR"
                if type(exc) is RunError and str(exc) == "CAMPAIGN_EXPIRED":
                    code = "WORKER_TIMEOUT"
                entry.update(status="failed", error_code=code)
                state["status"] = "failed"
                _write_json(directory, "state.json", state)
                return state
            digest = hashlib.sha256(data).hexdigest()
            _atomic_write(folder, "response.md", data)
            _write_json(folder, "receipt.json", {"role_id": role, "process_ok": True, "accepted": False,
                                                "route": payload["expected_route"], "evidence": evidence,
                                                "approval_digest": state["approval_digest"], "session_id": session,
                                                "usage": "unknown", "artifact_sha256": digest})
            entry.update(status="awaiting_acceptance", process_ok=True, artifact_sha256=digest)
            state["status"] = "awaiting_acceptance"
            _write_json(directory, "state.json", state)
        return state


def accept(root, role, artifact_sha256):
    with _run_lock(root) as directory:
        binding, state = _load(directory)
        entry = state["roles"].get(role)
        if not entry or entry["status"] != "awaiting_acceptance":
            raise RunError("ROLE_NOT_AWAITING_ACCEPTANCE")
        if entry["artifact_sha256"] != artifact_sha256:
            raise RunError("ARTIFACT_MISMATCH")
        approval = _acceptance(state, artifact_sha256)
        maximum = binding["plan"]["limits"]["max_output_bytes_per_role"]
        try:
            with _artifact_dir(directory, role) as folder:
                _verified_artifact(folder, artifact_sha256, maximum)
                receipt = _read_json(folder, "receipt.json")
                _validate_receipt(receipt, binding, state, role)
                receipt.update(accepted=True, acceptance=approval)
                _write_json(folder, "receipt.json", receipt)
        except OSError:
            raise RunError("ARTIFACT_MISMATCH") from None
        # State is authoritative if interrupted between receipt and state writes.
        entry.update(status="accepted", accepted=True, acceptance=approval)
        state["status"] = "accepted" if all(r["accepted"] for r in state["roles"].values()) else "ready"
        _write_json(directory, "state.json", state)
        return state

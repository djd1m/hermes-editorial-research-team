"""Bounded JSON/stdin subprocess interface. Prompts never appear in argv or raw logs."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
WORKER_CODES = frozenset({
    "AUTH_UNAVAILABLE", "GUARD_DENIED", "INVALID_RESPONSE", "INPUT_LIMIT", "OUTPUT_LIMIT",
    "ROUTE_MISMATCH", "TOOLS_DENIED", "UNSAFE_ENDPOINT", "UNSUPPORTED_API_MODE",
    "UNSUPPORTED_BUILD", "UNSUPPORTED_MODEL", "UNSUPPORTED_PROVIDER", "UNSUPPORTED_REASONING",
    "WORKER_FAILED", "WORKER_PROTOCOL", "WORKER_TIMEOUT", "WORKER_EXIT", "WORKER_OUTPUT_LIMIT",
    "WORKER_DESCENDANTS", "WORKER_START", "PROTOCOL_DUPLICATE_KEY", "INVALID_REQUEST",
})
_pending_interrupt: ContextVar[Callable[[], bool] | None] = ContextVar('coordinator_pending_interrupt', default=None)


class WorkerError(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


@contextmanager
def coordinator_signals():
    """Record normal stop signals; never unwind halfway through spawn or cleanup."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    interrupted = False

    def interrupt(_signum, _frame):
        nonlocal interrupted
        interrupted = True

    # None denotes an opaque native handler that Python cannot restore.
    previous = {sig: handler for sig in (signal.SIGTERM, signal.SIGINT)
                if (handler := signal.getsignal(sig)) is not None}
    token = _pending_interrupt.set(lambda: interrupted)
    try:
        for sig in previous:
            signal.signal(sig, interrupt)
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        _pending_interrupt.reset(token)


def check_interrupted():
    pending = _pending_interrupt.get()
    if pending is not None and pending():
        raise KeyboardInterrupt


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise WorkerError("PROTOCOL_DUPLICATE_KEY")
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError("non-JSON constant")


def _signal_group(pid, sig):
    try:
        os.killpg(pid, sig)
    except ProcessLookupError:
        return False
    return True


def call_worker(payload, *, runtime_python, module_name="team_runtime.worker", timeout=None, max_stdout_bytes=None, env=None):
    start = time.monotonic()
    timeout = timeout if timeout is not None else payload.get("limits", {}).get("attempt_wall_seconds", 60)
    cap = max_stdout_bytes or (8 * payload.get("limits", {}).get("max_output_bytes_per_role", 65536) + 65536)
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
    if len(encoded) > 4 * 1024 * 1024:
        raise WorkerError("INPUT_LIMIT")
    env = dict(os.environ if env is None else env)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(ROOT), env.get("PYTHONPATH"))))
    check_interrupted()
    env["HERMES_TEAM_PARENT_PID"] = str(os.getpid())
    env["HERMES_TEAM_DEADLINE_NS"] = str(time.monotonic_ns() + int(timeout * 1_000_000_000))
    try:
        proc = subprocess.Popen([str(runtime_python), "-m", module_name], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=ROOT, env=env, start_new_session=True, bufsize=0)
    except OSError:
        raise WorkerError("WORKER_START") from None
    output = bytearray()
    stderr_bytes, offset = 0, 0
    selector = selectors.DefaultSelector()
    streams = (proc.stdin, proc.stdout, proc.stderr)
    try:
        for stream in streams:
            os.set_blocking(stream.fileno(), False)
        selector.register(proc.stdin, selectors.EVENT_WRITE, "input")
        selector.register(proc.stdout, selectors.EVENT_READ, "output")
        selector.register(proc.stderr, selectors.EVENT_READ, "error")
        deadline = start + timeout
        while selector.get_map():
            check_interrupted()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WorkerError("WORKER_TIMEOUT")
            for key, _ in selector.select(min(remaining, 0.1)):
                check_interrupted()
                if key.data == "input":
                    try:
                        written = os.write(key.fd, encoded[offset:offset + 4096])
                        offset += written
                    except BrokenPipeError:
                        offset = len(encoded)
                    if offset == len(encoded):
                        selector.unregister(key.fileobj)
                        key.fileobj.close()
                else:
                    chunk = os.read(key.fd, 4096)
                    if not chunk:
                        selector.unregister(key.fileobj)
                    elif key.data == "output":
                        if len(output) + len(chunk) > cap:
                            raise WorkerError("WORKER_OUTPUT_LIMIT")
                        output.extend(chunk)
                    else:
                        stderr_bytes += len(chunk)
                        if stderr_bytes > 65536:
                            raise WorkerError("WORKER_OUTPUT_LIMIT")
        while True:
            check_interrupted()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WorkerError("WORKER_TIMEOUT")
            try:
                proc.wait(timeout=min(remaining, 0.1))
                break
            except subprocess.TimeoutExpired:
                continue
        check_interrupted()
        if time.monotonic() >= deadline:
            raise WorkerError("WORKER_TIMEOUT")
        if _signal_group(proc.pid, 0):
            raise WorkerError("WORKER_DESCENDANTS")
        try:
            data = json.loads(output.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_invalid_constant)
        except (ValueError, RecursionError):
            raise WorkerError("WORKER_EXIT" if proc.returncode else "WORKER_PROTOCOL") from None
        if not isinstance(data, dict) or type(data.get("ok")) is not bool:
            raise WorkerError("WORKER_PROTOCOL")
        if proc.returncode != 0:
            error = data.get("error")
            code = error.get("code") if data["ok"] is False and isinstance(error, dict) else None
            if not isinstance(code, str) or code not in WORKER_CODES:
                code = "WORKER_EXIT"
            raise WorkerError(code)
        if data["ok"] is not True or "error" in data or "_process" in data:
            raise WorkerError("WORKER_PROTOCOL")
        data["_process"] = {"exit_code": proc.returncode, "timed_out": False, "elapsed_seconds": round(time.monotonic() - start, 3)}
        return data
    finally:
        selector.close()
        if _signal_group(proc.pid, signal.SIGTERM):
            until = time.monotonic() + 0.2
            while time.monotonic() < until:
                proc.poll()
                if not _signal_group(proc.pid, 0):
                    break
                time.sleep(0.01)
            _signal_group(proc.pid, signal.SIGKILL)
        try:
            proc.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            raise WorkerError("WORKER_DESCENDANTS") from None
        for stream in streams:
            if not stream.closed:
                stream.close()

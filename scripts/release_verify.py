"""Deterministic local verification evidence; never a live-provider compatibility probe."""
import re
import os
import subprocess
import time


def run_command(argv, cwd, *, env=None, timeout=600):
    start = time.monotonic()
    result = subprocess.run(argv, cwd=cwd, env=env or {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout, check=False)
    return {"exit_code": result.returncode, "output": result.stdout, "elapsed_seconds": round(time.monotonic() - start, 3)}


def unittest_summary(output, returncode):
    matches = re.findall(r"^Ran (\d+) tests? in ", output, re.M)
    skipped = [int(value) for value in re.findall(r"skipped=(\d+)", output)]
    count = int(matches[0]) if len(matches) == 1 else 0
    skips = max(skipped, default=0)
    success_lines = re.findall(r"^OK[^\n]*$", output, re.M)
    success = len(success_lines) == 1 and success_lines[0].strip() == "OK"
    return {"tests_run": count, "skipped": skips, "passed": returncode == 0 and count > 0 and skips == 0 and not re.search(r"^FAILED", output, re.M) and success}


def source_hashes(root):
    import hashlib
    from pathlib import Path
    root = Path(root)
    paths = [root / name for name in ("README.md", "LICENSE", ".gitignore", "plugin.json", "team.json", "test_runner.py")]
    for name in ("team_runtime", "scripts", "tests", "presets", "schemas", "docs", "skills"):
        paths.extend(p for p in (root / name).rglob("*") if p.suffix in (".py", ".json", ".md", ".svg", ".html"))
    result = {}
    for path in sorted(set(paths)):
        if path.is_symlink():
            raise ValueError("symlink in verification inputs")
        if path.is_file():
            result[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def main(argv=None):
    import argparse
    from datetime import datetime, timezone
    import hashlib
    import json
    from pathlib import Path
    import shutil
    import sys
    import tempfile

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes-python", default=sys.executable)
    parser.add_argument("--stdlib-python", default=shutil.which("python3") or sys.executable)
    parser.add_argument("--hermes-cli", default=shutil.which("hermes") or "hermes")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]

    before = source_hashes(root)
    report = {"scope": "local recording fixtures through the real Hermes host, not live provider evidence", "cloudru_live_verified": False, "created_at": datetime.now(timezone.utc).isoformat(), "checks": {}}
    tests = ["full_unittest_suite", [args.hermes_python, "-m", "unittest", "discover", "-s", "tests", "-v"]]
    commands = [tests]
    if (root / "test_runner.py").is_file():
        commands.append(["root_regression_suite", [args.hermes_python, "-m", "unittest", "discover", "-s", ".", "-p", "test_runner.py", "-v"]])
    commands.extend([
        ["stdlib_cli_help", [args.stdlib_python, "scripts/team_runner.py", "--help"]],
        ["stdlib_offline_plan", [args.stdlib_python, "scripts/team_runner.py", "plan", "--team", "team.json"]],
        ["plugin_validate", [args.hermes_cli, "plugins", "validate", str(root), "--json"]],
        ["plugin_doctor", [args.hermes_cli, "plugins", "doctor", str(root), "--ci"]],
    ])
    with tempfile.TemporaryDirectory(prefix="hermes-team-verification-") as temporary:
        env = {**os.environ, "HERMES_HOME": temporary, "HOME": temporary, "PYTHONDONTWRITEBYTECODE": "1"}
        # Integration fixtures manage their own synthetic HOME and HERMES_HOME.
        for name, command in commands:
            try:
                observed = run_command(command, root, env=env)
            except (OSError, subprocess.TimeoutExpired) as exc:
                observed = {"exit_code": -1, "output": type(exc).__name__, "elapsed_seconds": None}
            result = {k: v for k, v in observed.items() if k != "output"}
            result["passed"] = observed["exit_code"] == 0
            if name in ("full_unittest_suite", "root_regression_suite"):
                result.update(unittest_summary(observed["output"], observed["exit_code"]))
            if not result["passed"]:
                result["failure_output_tail"] = observed["output"][-6000:]
            report["checks"][name] = result
            print(json.dumps({"check": name, **result}, ensure_ascii=False), flush=True)
    report["source_file_sha256"] = before
    report["source_unchanged_during_checks"] = source_hashes(root) == before
    report["passed"] = report["source_unchanged_during_checks"] and all(c["passed"] for c in report["checks"].values())
    args.report.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(args.report, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

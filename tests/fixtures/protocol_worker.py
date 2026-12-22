"""Synthetic IPC fixture, never a provider implementation."""
import json, sys, time
payload = json.load(sys.stdin)
if payload.get("fixture_mode") == "large_stdout":
    print(json.dumps({"ok": True, "text": "X" * 1048576, "route": {}}))
else:
    print(json.dumps({"ok": True, "text": "fixture", "route": payload.get("expected_route", {})}))

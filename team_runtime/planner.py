"""Compile an offline plan. Route declarations are not runtime resolutions."""

import hashlib
import json
from pathlib import Path

from .config import ConfigError, _read_local_text, _unsafe_char, load_team


def compile_plan(path) -> dict:
    """Snapshot task text and declarations without resolving a profile or activating skills.

    Input refs are symbolic; actual briefs and accepted evidence are runtime
    inputs, not local file references and not part of this offline digest.
    """
    path = Path(path)
    plan = load_team(path)
    plan["adapter_contract"] = "guarded-hermes-v1"
    plan["role_order"] = sorted(plan["roles"], key=lambda name: bool(plan["roles"][name]["depends_on"]))
    for name in plan["role_order"]:
        role = plan["roles"][name]
        text = _read_local_text(path.parent / role["task_ref"], "role.task_ref")
        if _unsafe_char(text, allowed="\t\n\r"):
            raise ConfigError("role.task_ref: task text contains control characters")
        if not text.strip():
            raise ConfigError("role.task_ref: task text is empty")
        role["task_text"] = text
    canonical = json.dumps(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    plan["plan_digest"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return plan

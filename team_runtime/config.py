"""Closed public team v2 configuration; does not resolve a Hermes profile."""

import json
import os
from pathlib import Path
import re
import stat
from unicodedata import category
from urllib.parse import urlsplit


class ConfigError(ValueError):
    """Invalid or unsupported team configuration."""


_LIMITS = {
    "max_parallel": 1,
    "campaign_wall_seconds": 3600,
    "attempt_wall_seconds": 3600,
    "max_turns": 100,
    "max_attempts_per_role": 1,
    "max_output_bytes_per_role": 1 << 20,
}
_DATA_POLICY = {
    "routes_must_be_owner_approved": True,
    "provider_transmission": "require-owner-approval",
    "web_query_egress": "deny",
    "external_publication": "deny",
}
_ROLE_FIELDS = {"route_ref", "task_ref", "required", "input_refs", "skills",
                "tool_policy_ref", "output_contract", "depends_on"}
_MAX_FILE_BYTES = 256 * 1024


def _read_local_text(path, label):
    """Read bounded UTF-8 from a regular file, without following symlinks."""
    path = Path(path).absolute()  # Unlike resolve(), this preserves symlinks and '..'.
    if ".." in path.parts or _unsafe_char(str(path)):
        raise ConfigError(f"{label}: path traversal or invalid path")
    if len(path.parts) < 2:
        raise ConfigError(f"{label}: expected a regular file")
    try:
        directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        directory = os.open(path.anchor, directory_flags)
        try:
            for component in path.parts[1:-1]:
                child = os.open(component, directory_flags, dir_fd=directory)
                os.close(directory)
                directory = child
            fd = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode):
                    raise ConfigError(f"{label}: expected a regular file")
                if info.st_size > _MAX_FILE_BYTES:
                    raise ConfigError(f"{label}: file exceeds 256 KiB")
                with os.fdopen(fd, "rb", closefd=False) as stream:
                    data = stream.read(_MAX_FILE_BYTES + 1)
            finally:
                os.close(fd)
        finally:
            os.close(directory)
    except OSError:
        raise ConfigError(f"{label}: cannot open local file (missing, inaccessible or symlink component)") from None
    if len(data) > _MAX_FILE_BYTES:
        raise ConfigError(f"{label}: file exceeds 256 KiB")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise ConfigError(f"{label}: expected UTF-8 text") from None


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ConfigError("duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError("non-JSON constant")


def _keys(obj, required, section, optional=()):
    if not isinstance(obj, dict):
        raise ConfigError(f"{section}: expected an object")
    if obj.keys() - (set(required) | set(optional)):
        raise ConfigError(f"{section}: unknown field")
    missing = set(required) - obj.keys()
    if missing:
        raise ConfigError(f"{section}: missing required field(s): {', '.join(sorted(missing))}")


def _validate_route(route):
    named = {"provider_ref", "model", "expected_base_url", "expected_api_mode"}
    mode = route.get("mode") if isinstance(route, dict) else None
    _keys(route, {"mode", "fallback"} | (named if mode == "named" else set()),
          "route", {"reasoning"})
    if mode == "named":
        provider, model = route["provider_ref"], route["model"]
        if (not isinstance(provider, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.: -]{0,127}", provider)
                or provider.endswith(" ") or provider.lower() in {"auto", "custom"}):
            raise ConfigError("route.provider_ref: supply the exact configured provider name")
        if (not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/@+\-]{0,255}", model)
                or model.lower() == "auto" or model.lower().startswith("moa:")):
            raise ConfigError("route.model: supply an exact model ID")
        if route["expected_api_mode"] != "chat_completions":
            raise ConfigError("route.expected_api_mode: expected chat_completions")
        url = route["expected_base_url"]
        try:
            if (not isinstance(url, str) or not 1 <= len(url) <= 2048
                    or not re.fullmatch(r"[A-Za-z0-9._~:/!$&'()*+,;=%\[\]@\-]+", url)):
                raise ValueError
            endpoint = urlsplit(url)
            if (endpoint.scheme not in ("http", "https") or not endpoint.hostname
                    or not re.fullmatch(r"(?:[A-Za-z0-9._-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]+)?", endpoint.netloc)
                    or endpoint.port == 0):
                raise ValueError
        except ValueError:
            raise ConfigError("route.expected_base_url: expected an HTTP(S) URL without userinfo, query or fragment") from None
    elif mode != "inherit_profile":
        raise ConfigError("route.mode: expected inherit_profile or named")

    fallback = route["fallback"]
    _keys(fallback, {"mode"}, "route.fallback")
    if fallback["mode"] != "deny":
        raise ConfigError("route.fallback.mode: only deny is supported")

    reasoning = route.setdefault("reasoning", {"mode": "inherit"})
    reasoning_mode = reasoning.get("mode") if isinstance(reasoning, dict) else None
    _keys(reasoning, {"mode", "value"} if reasoning_mode == "effort" else {"mode"}, "route.reasoning")
    if reasoning_mode not in ("inherit", "omit", "disabled", "effort"):
        raise ConfigError("route.reasoning.mode: expected inherit, omit, disabled or effort")
    if reasoning_mode == "effort" and reasoning["value"] not in ("minimal", "low", "medium", "high", "xhigh"):
        raise ConfigError("route.reasoning.value: expected minimal, low, medium, high or xhigh")


def _validate_map(obj, section):
    if not isinstance(obj, dict) or not 1 <= len(obj) <= 2:
        raise ConfigError(f"{section}: expected an object with 1 or 2 entries")
    if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name) for name in obj):
        raise ConfigError(f"{section}: invalid identifier")


def _unsafe_char(text, allowed=""):
    return any(c not in allowed and category(c) in {"Cc", "Cs", "Cf"} for c in text)


def _validate_roles(roles, routes):
    _validate_map(roles, "roles")
    researcher = []
    for name, role in roles.items():
        _keys(role, _ROLE_FIELDS, "role")
        ref = role["route_ref"]
        if not isinstance(ref, str) or ref not in routes:
            raise ConfigError("role.route_ref: expected a declared route")
        task = role["task_ref"]
        if (not isinstance(task, str) or not 1 <= len(task) <= 1024 or _unsafe_char(task)
                or any(c in task for c in "\\:<>")
                or any(part in ("", ".", "..") for part in task.split("/"))):
            raise ConfigError("role.task_ref: use a local relative file path without traversal")
        if role["required"] is not True:
            raise ConfigError("role.required: must be true")
        if role["skills"] != []:
            raise ConfigError("role.skills: skill activation and dependencies are unsupported; use []")
        if role["tool_policy_ref"] != "text-only":
            raise ConfigError("role.tool_policy_ref: only text-only is supported")
        if role["output_contract"] == "evidence-v1":
            researcher.append(name)
        elif role["output_contract"] != "review-v1":
            raise ConfigError("role.output_contract: expected evidence-v1 or review-v1")

    if len(researcher) != 1:
        raise ConfigError("role.output_contract: exactly one evidence-v1 researcher is required")
    for name, role in roles.items():
        deps = [] if name == researcher[0] else researcher
        if role["depends_on"] != deps:
            raise ConfigError("role.depends_on: only the reviewer may depend on the researcher")
        refs = role["input_refs"]
        allowed = {"brief"} | {f"{dep}:evidence" for dep in deps}
        if (not isinstance(refs, list) or len(refs) > len(allowed)
                or any(not isinstance(ref, str) or ref not in allowed for ref in refs)
                or len(set(refs)) != len(refs)):
            raise ConfigError("role.input_refs: use unique refs to brief or declared dependency evidence")


def load_team(path) -> dict:
    """Read and validate a public team configuration."""
    text = _read_local_text(path, "team configuration (UTF-8 JSON)")
    try:
        team = json.loads(text, object_pairs_hook=_pairs, parse_constant=_invalid_constant)
    except ConfigError:
        raise
    except (ValueError, RecursionError):
        raise ConfigError("team configuration: expected a valid UTF-8 JSON document") from None
    _keys(team, {"schema_version", "driver", "routes", "roles", "limits", "data_policy"}, "team")
    if type(team["schema_version"]) is not int or team["schema_version"] != 2:
        raise ConfigError("schema_version: expected integer 2")
    if team["driver"] != "guarded-hermes":
        raise ConfigError("driver: expected guarded-hermes")

    limits = team["limits"]
    _keys(limits, _LIMITS, "limits")
    for key, maximum in _LIMITS.items():
        if type(limits[key]) is not int or not 1 <= limits[key] <= maximum:
            raise ConfigError(f"limits.{key}: expected an integer in 1..{maximum}")
    if limits["attempt_wall_seconds"] > limits["campaign_wall_seconds"]:
        raise ConfigError("limits.attempt_wall_seconds must not exceed campaign_wall_seconds")

    policy = team["data_policy"]
    _keys(policy, _DATA_POLICY, "data_policy")
    for key, expected in _DATA_POLICY.items():
        if type(policy[key]) is not type(expected) or policy[key] != expected:
            raise ConfigError(f"data_policy.{key}: must be {expected!r}")

    routes = team["routes"]
    if not isinstance(routes, dict) or len(routes) != 1:
        raise ConfigError("routes: the text-only MVP requires one shared route")
    _validate_map(routes, "routes")
    for route in routes.values():
        _validate_route(route)
    _validate_roles(team["roles"], routes)
    return team

import json
from pathlib import Path
import tempfile
import unittest

from team_runtime.config import ConfigError, load_team


def team():
    return {
        "schema_version": 2,
        "driver": "guarded-hermes",
        "routes": {"working": {"mode": "inherit_profile", "fallback": {"mode": "deny"}}},
        "roles": {"researcher": {
            "route_ref": "working", "task_ref": "tasks/research.md", "required": True,
            "input_refs": ["brief"], "skills": [], "tool_policy_ref": "text-only",
            "output_contract": "evidence-v1", "depends_on": [],
        }},
        "limits": {
            "max_parallel": 1, "campaign_wall_seconds": 900, "attempt_wall_seconds": 300,
            "max_turns": 20, "max_attempts_per_role": 1, "max_output_bytes_per_role": 65536,
        },
        "data_policy": {
            "routes_must_be_owner_approved": True,
            "provider_transmission": "require-owner-approval",
            "web_query_egress": "deny", "external_publication": "deny",
        },
    }


def named_route():
    return {"mode": "named", "provider_ref": "Fixture Provider", "model": "vendor/Model-1.0",
            "expected_base_url": "http://127.0.0.1:8080/V1/", "expected_api_mode": "chat_completions",
            "fallback": {"mode": "deny"}, "reasoning": {"mode": "effort", "value": "medium"}}


def two_roles():
    data = team()
    researcher = data["roles"]["researcher"]
    data["roles"] = {"reviewer": dict(researcher, task_ref="tasks/review.md",
                                     input_refs=["brief", "researcher:evidence"],
                                     output_contract="review-v1", depends_on=["researcher"]),
                     "researcher": researcher}
    return data


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "team.json"

    def load(self, config):
        self.path.write_text(json.dumps(config), encoding="utf-8")
        return load_team(self.path)

    def test_inherited_route_defaults_reasoning_without_loading_a_profile(self):
        loaded = self.load(team())
        self.assertEqual(loaded["routes"]["working"], {
            "mode": "inherit_profile", "reasoning": {"mode": "inherit"},
            "fallback": {"mode": "deny"},
        })

    def test_unknown_fields_are_rejected_without_echoing_them(self):
        for section in (None, "roles", "routes", "limits", "data_policy"):
            data = team()
            target = {None: data, "roles": data["roles"]["researcher"],
                      "routes": data["routes"]["working"], "limits": data["limits"],
                      "data_policy": data["data_policy"]}[section]
            target["sensitive-fixture-marker"] = 1
            with self.subTest(section=section):
                with self.assertRaisesRegex(ConfigError, "unknown") as ctx:
                    self.load(data)
                self.assertNotIn("sensitive-fixture-marker", str(ctx.exception))

    def test_duplicate_keys_are_rejected_at_every_depth(self):
        for key in ('"driver":', '"mode":'):
            self.path.write_text(json.dumps(team()).replace(key, key + '"duplicate", ' + key, 1))
            with self.subTest(key=key), self.assertRaisesRegex(ConfigError, "duplicate"):
                load_team(self.path)

    def test_version_and_driver_are_exact(self):
        for key, value in (("schema_version", True), ("schema_version", 2.0),
                           ("schema_version", 1), ("driver", "native")):
            data = team()
            data[key] = value
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ConfigError, key):
                self.load(data)

    def test_limits_are_required_bounded_integers(self):
        for key, value in (("max_parallel", True), ("max_parallel", 2),
                           ("max_attempts_per_role", 2), ("campaign_wall_seconds", 3601),
                           ("attempt_wall_seconds", 901), ("max_turns", 101),
                           ("max_turns", 0), ("max_output_bytes_per_role", (1 << 20) + 1)):
            data = team()
            data["limits"][key] = value
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ConfigError, key):
                self.load(data)

    def test_data_policy_cannot_allow_web_or_publication_without_owner(self):
        for key, value in (("routes_must_be_owner_approved", 1),
                           ("provider_transmission", "allow"), ("web_query_egress", "allow"),
                           ("external_publication", "allow")):
            data = team()
            data["data_policy"][key] = value
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ConfigError, key):
                self.load(data)

    def test_exact_named_bundle_is_preserved(self):
        data = team()
        data["routes"]["working"] = named_route()
        self.assertEqual(self.load(data)["routes"]["working"], named_route())

    def test_named_route_rejects_nonexact_identity_mode_and_unsafe_urls(self):
        for key, value in (("provider_ref", "<EXACT_CONFIGURED_PROVIDER_NAME>"),
                           ("provider_ref", "auto"), ("provider_ref", "custom"),
                           ("provider_ref", "Fixture\nProvider"), ("model", "moa:example"),
                           ("model", "<EXACT_MODEL_ID>"), ("model", "x\x00"),
                           ("model", "x\ud800"), ("model", " x"),
                           ("expected_api_mode", "responses"),
                           ("expected_base_url", "https://user@localhost/v1"),
                           ("expected_base_url", "https://localhost/v1?"),
                           ("expected_base_url", "https://localhost/v1#"),
                           ("expected_base_url", "https://localhost:999999/v1"),
                           ("expected_base_url", " https://localhost/v1"),
                           ("expected_base_url", "https://[::1]suffix/v1"),
                           ("expected_base_url", "https://localhost;bad/v1"),
                           ("expected_base_url", "https://localhost\\wrong/v1")):
            data = team()
            data["routes"]["working"] = named_route() | {key: value}
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ConfigError, key):
                self.load(data)

    def test_inheritance_cannot_supply_a_partial_route_override(self):
        for override in ({"model": "override"}, {"mode": "inherit_session"}):
            data = team()
            data["routes"]["working"].update(override)
            with self.subTest(override=override), self.assertRaisesRegex(ConfigError, "route"):
                self.load(data)

    def test_mixed_routes_are_not_supported_in_one_campaign(self):
        data = two_roles()
        data["routes"]["second"] = named_route()
        data["roles"]["reviewer"]["route_ref"] = "second"
        with self.assertRaisesRegex(ConfigError, "one shared route"):
            self.load(data)

    def test_reasoning_is_tagged_and_fallback_cannot_be_enabled(self):
        for key, value in (("reasoning", None), ("reasoning", {"mode": "effort"}),
                           ("reasoning", {"mode": "effort", "value": "maximum"}),
                           ("reasoning", {"mode": "omit", "value": "low"}),
                           ("fallback", {"mode": "allow"}),
                           ("fallback", {"mode": "deny", "routes": []})):
            data = team()
            data["routes"]["working"][key] = value
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ConfigError, key):
                self.load(data)
        for mode in ("inherit", "omit", "disabled"):
            data = team()
            data["routes"]["working"]["reasoning"] = {"mode": mode}
            self.assertEqual(self.load(data)["routes"]["working"]["reasoning"], {"mode": mode})

    def test_role_fields_are_closed_to_text_only_required_roles(self):
        for key, value in (("route_ref", "missing"), ("route_ref", []), ("required", 1),
                           ("required", False), ("skills", ["local/SKILL.md"]),
                           ("tool_policy_ref", "research-web"), ("output_contract", "synthesis-v1"),
                           ("input_refs", ["brief", "brief"]), ("input_refs", "brief"),
                           ("input_refs", ["other:evidence"]), ("input_refs", [{}])):
            data = team()
            data["roles"]["researcher"][key] = value
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ConfigError, key):
                self.load(data)

    def test_bounded_role_graph_rejects_cycles_unknown_and_wrong_dependencies(self):
        for ident, deps in (("researcher", ["researcher"]), ("researcher", ["reviewer"]),
                            ("reviewer", []), ("reviewer", ["missing"]), ("reviewer", ["reviewer"]),
                            ("reviewer", "researcher"), ("reviewer", ["researcher", "researcher"])):
            data = two_roles()
            data["roles"][ident]["depends_on"] = deps
            with self.subTest(ident=ident, deps=deps), self.assertRaisesRegex(ConfigError, "depends_on"):
                self.load(data)
        for roles in ([], {}, {"bad/id": team()["roles"]["researcher"]},
                      dict(two_roles()["roles"], other=team()["roles"]["researcher"])):
            data = team()
            data["roles"] = roles
            with self.subTest(roles=roles), self.assertRaisesRegex(ConfigError, "roles"):
                self.load(data)
        data = two_roles()
        data["roles"]["reviewer"]["output_contract"] = "evidence-v1"
        with self.assertRaisesRegex(ConfigError, "output_contract"):
            self.load(data)

    def test_task_ref_rejects_absolute_traversal_and_control_characters(self):
        for value in ("/root/demo", "../demo", "tasks/../demo", "tasks//demo", "tasks/./demo",
                      "tasks\\demo", "C:/demo", "tasks/new\nline", "tasks/<TASK>"):
            data = team()
            data["roles"]["researcher"]["task_ref"] = value
            with self.subTest(value=value), self.assertRaisesRegex(ConfigError, "task_ref"):
                self.load(data)

    def test_config_file_size_is_capped_even_if_json_is_valid(self):
        data = json.dumps(team())
        exact = data.ljust(256 * 1024)
        self.path.write_text(exact)
        self.assertEqual(load_team(self.path)["schema_version"], 2)
        self.path.write_text(exact + " ")
        with self.assertRaisesRegex(ConfigError, "256 KiB"):
            load_team(self.path)

    def test_invalid_json_and_encoding_use_safe_config_errors(self):
        for data in (b'{"fixture-marker"', b'\xff', b'[' * 5000,
                     b'{"fixture-marker":' + b'9' * 6000 + b'}', b'{"driver":NaN}'):
            self.path.write_bytes(data)
            with self.subTest(prefix=data[:3]):
                with self.assertRaisesRegex(ConfigError, "UTF-8 JSON") as ctx:
                    load_team(self.path)
                self.assertNotIn("fixture-marker", str(ctx.exception))

    def test_config_rejects_symlink_components_and_traversal(self):
        self.load(team())
        link = self.root / "alias.json"
        link.symlink_to(self.path)
        alias_dir = self.root / "alias"
        alias_dir.symlink_to(self.root, target_is_directory=True)
        (self.root / "real").mkdir()
        for path in (link, alias_dir / self.path.name, self.root / "real" / ".." / self.path.name):
            with self.subTest(path=path.name), self.assertRaisesRegex(ConfigError, "symlink|traversal"):
                load_team(path)

    def test_published_schema_documents_closed_sections_and_mvp_limits(self):
        path = Path(__file__).absolute().parents[1] / "schemas/team-v2.schema.json"
        schema = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(set(schema["required"]), set(team()))
        self.assertEqual(schema["properties"]["routes"]["maxProperties"], 1)
        for obj in (schema, schema["$defs"]["role"], schema["$defs"]["route"],
                    schema["properties"]["data_policy"], schema["properties"]["limits"]):
            self.assertIs(obj["additionalProperties"], False)
        limits = schema["properties"]["limits"]["properties"]
        self.assertEqual(set(limits), set(team()["limits"]))
        self.assertEqual(limits["max_turns"]["maximum"], 100)
        self.assertEqual(limits["max_output_bytes_per_role"]["maximum"], 1 << 20)

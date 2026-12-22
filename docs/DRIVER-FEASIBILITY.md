# ADR: one text turn through the installed Hermes runtime (0.2.0 candidate)

**Result:** local transport and text-only feasibility demonstrated on one Linux installation. Not release approval or live provider evidence. The portable plugin bundles skills; it cannot register this Python guard. The supervisor must launch a fresh process with the trusted Hermes interpreter (`--hermes-python /opt/hermes/.venv/bin/python`, module `team_runtime.worker`). No native DelegationProvider seam assumed.

## Why not `hermes chat`?

On Hermes 0.22.2, release 2026.9.24, install stamp commit `d923a5eb487a17c0a68801bba9ef0f56c81040a8` (tested CPython 3.14.7), empty CLI toolsets can mean defaults. CLI prompt preprocessing may activate skills or images. `agent/turn_api_request.py` and `hermes_cli/middleware.py` can suppress hook errors. Neither an init event nor an observer is an enforcement point. This is the only allowed build, not a forward-compatible minimum. The stamp is a version check, not a code integrity proof.

Instead use `run_agent.AIAgent`, its `_build_api_kwargs` and Hermes `agent.chat_completion_helpers.direct_api_call` (nonstreaming, request-local client). One user message, one turn, no conversation loop, no second SDK implementation. Never preprocess the prompt, execute a tool or continue on tool calls. Suppress plugin discovery, dotenv autoload and `agent.agent_init._load_tools` in the disposable worker; use empty runtime home, no session DB, memory, background review, project context or trajectories. The process redirects fd 1/2 away from the protocol stream. Success means a complete text response within the byte limit, not owner acceptance.

## Route and network boundary

Read the selected profile's literal config snapshot, not CLI aliases or ephemeral session settings. Even `load_config_readonly` can create directories and backups, hence a separate temporary runtime home and explicit snapshot. Only exact named custom entries (including a profile default pointing to one), plain bearer auth, Chat Completions. No Codex/Responses, automatic routing, command credentials, pools, inline secrets, external refresh or managed config overlay support. Ordinary routes require HTTPS. The expected URL is a check, never a credential destination override.

Both `resolve` and `run` use `hermes_cli.runtime_provider_custom._get_named_custom_provider` without credentials first, then resolve the exact `key_env` with Hermes `agent.secret_scope` and the same config snapshot. Use a high-entropy API key in the selected profile's regular UTF-8 `.env` (maximum 256 KiB, no symlink), not the process environment. This is a local presence and scope check, not an account entitlement test. A missing key blocks even `resolve`. No auth refresh, key command or model probe. The loopback harness alone uses `test_mode:true`, matching synthetic HOME and HERMES_HOME, `FIXTURE_AUTH` with one of two literal dummy values, and HTTP 127.0.0.1 with an explicit port. This is a private test seam, not a CLI option or proof of isolation.

The approval includes a 64-hex `auth_scope_fingerprint` (HMAC-SHA256 with the bearer over a domain tag, canonical profile home, exact provider reference, canonical endpoint and key selector). The worker recomputes it and compares the entire approved route before constructing the agent. Neither the key, selector nor profile path is returned. The fingerprint is linkable; keep it private. It detects local key/scope changes, not server-side changes to an account behind an unchanged key. `runtime_identity` reports the pinned build, platform, Python version and a digest over worker, guard and config source for the coordinator's approval check. This does not attest installed dependencies or protect against changes after the check.

The CPython audit hook is installed and checked before Hermes construction. It denies process launch, ordinary Python resolution/connect outside a thread-local approved transport window, and datagram paths. Only the request-local Hermes client receives the isolated HTTPX transport, without environment proxies or redirects. It checks the serialized POST, URL, host, bearer, model, exact plain user message, non-streaming and closed body fields before allowing DNS/connect to the target addresses. The transport consumes its single attempt **before** checking: even a swallowed exception cannot authorize a retry. No fallback, title or context compression. `omit` removes the Hermes custom default and rejects unexpected controls at transport. Unconfigured `inherit` can send Hermes' `medium`; the observed label or null in evidence is not a provider acknowledgement. Explicit effort, disabled and configured reasoning overrides lack verified vendor semantics and are blocked. The worker does not attest relay behavior or upstream identity.

For `inherit_profile`, a saved `model.provider: custom:fixture` can select `providers.fixture`. The suffix must be the exact lowercase key (letters, digits, dot, underscore or hyphen, starting alphanumeric), unambiguous under Hermes `custom_provider_slug`. The native lookup must select that entry, not a display alias or legacy fallback. Approval and scoped auth retain `custom:fixture`. Explicit `named` still takes the exact configured key.

The tested Hermes call omits `temperature` in both the API kwargs and serialized body. No value is authorized: any occurrence in the final body blocks the request, including numeric defaults. Models that require this field are outside the verified path.

## Independent bounds

- The trusted supervisor supplies `HERMES_TEAM_PARENT_PID` and an absolute `HERMES_TEAM_DEADLINE_NS` from `time.monotonic_ns()` via the environment, not the JSON request. Before reading stdin the Linux child checks its parent PID on both sides of arming and verifying `PR_SET_PDEATHSIG` (`SIGKILL`). Missing protection blocks startup. The guard checks parent and deadline before and after address lookup and again at audited resolution/connect. The supervisor still enforces wall time and cleans up the process group. These checks cannot recall a request already sent.
- The worker reads at most 4 MiB plus one overflow byte, then requires one strict UTF-8 JSON object with no duplicate keys or unknown fields. Before importing Hermes it validates the action, route spec, and for `run` the exact expected route schema, safe role ID, complete v2 integer limits and nonblank prompt (at most 2 MiB UTF-8).
- One wire token parameter requests **4096 output tokens**, independent of the role's UTF-8 artifact quota. It is not a conversion from bytes, a guarantee of upstream compliance or a billing ceiling. A truncated reply is not a successful answer.
- `Accept-Encoding: identity` is requested. Non-identity content encodings including gzip are rejected before HTTPX decompression. The transport rejects oversized `Content-Length` and wraps the raw `httpx.SyncByteStream` before SDK buffering, including error responses. The body cap is `4 * max_output_bytes_per_role + 65536` bytes for JSON escaping and metadata, counted on every chunk even without a length. Violations close the response. The extracted assistant text is separately checked against the exact artifact cap. Structured reasoning fields are not forwarded; provider text remains untrusted and requires owner review.

## Evidence and remaining gates

Executed in vertical slices with `TMPDIR=/opt/data/cache/scratch PYTHONDONTWRITEBYTECODE=1`, from the checkout. Commands below describe the test selections (not a single final full-suite run):

```sh
HP=/opt/hermes/.venv/bin/python
DR='-m unittest discover -s tests/integration -p test_driver_feasibility.py -v'
$HP $DR -k test_text_only
$HP $DR -k test_same_host_wrong_model
$HP $DR -k test_wire -k test_broken_guard -k test_text_only
$HP $DR -k test_tool_call -k test_output_budget
$HP $DR -k test_resolve -k test_text_only
$HP -m unittest discover -s tests -p test_guard.py -v
$HP $DR -k test_named -k test_binding -k test_text_only
$HP $DR -k test_reasoning -k test_unknown -k test_unsafe_provider
$HP $DR -k test_redirect -k test_fallback -k test_implicit -k test_replacement
```

Selected actual RED → GREEN output: `expected 1, got 7` (six startup metadata requests on loopback), then `{'reasoning_effort'} is not false` → `test_text_only ... ok`. Wrong-model mutation initially reached the approved listener → `test_same_host_wrong_model ... ok` with zero requests. Wire controls and destination: `FAILED (failures=2)` → `Ran 4 tests in 23.268s ... OK` including broken guard and normal request. Process audit marker absent: `FAILED (failures=1)` → `Ran 4 tests in 23.919s ... OK` including redirect, 503/fallback, implicit activation and auxiliary replacement client. These are real Hermes runs with synthetic responses from local ThreadingHTTPServer only. Cloud.ru, production HTTPS, real credentials, streaming and tool-enabled workflows were not tested.

The hardening tests also caught oversized and duplicate input reaching host import, a changed key resolving without a fingerprint, a swallowed check followed by a successful second send, and valid small answers surrounded by oversized metadata (fixed-length, chunked and gzip). The loopback tests preserve HTTPX request extensions when mutating wire fields so missing timeout metadata cannot masquerade as an effective guard.

```sh
/usr/bin/python3 -m unittest -v tests.test_worker_protocol
$HP -m unittest -v tests.test_guard tests.test_worker_protocol tests.integration.test_driver_feasibility tests.integration.test_team_e2e.TeamE2E
```

Treat the module as private to the trusted supervisor, not a public untrusted-input service. Body and artifact byte limits are **not** a hard RSS limit on Python, JSON parsing, HTTP metadata or SDK objects. CPython audit hooks are not an OS sandbox for hostile Python, native libraries or a compromised interpreter. Temporary files can remain on hard kill. Do not infer publication permission, provider compliance, cost limits or content acceptance from the receipt.

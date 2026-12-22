# CLI: text-only Hermes campaign

The portable plugin bundles this script; it does not register a native Hermes delegation backend. Run the following commands **from the plugin checkout or unpacked plugin root** on Linux. `plan`, `status` and `accept` use only the coordinator's Python standard library. `doctor`, `run` and `resume` default to the current interpreter; use `--hermes-python` to choose the trusted, supported Hermes installation explicitly. The verified build is Linux Hermes 0.22.2, commit `d923a5eb487a17c0a68801bba9ef0f56c81040a8`. Do not point the command at an untrusted executable.

## Plan offline

```sh
python scripts/team_runner.py --help
python scripts/team_runner.py plan --team team.json
```

The bundled `team.json` and `presets/inherit.json` use the configured profile default. Copy the preset **and its relative task files** for a real project; inspect or edit both task texts before approval. Put the allowed brief and sources directly in the respective local UTF-8 task files. `brief` is only a symbolic input reference: the runner does not fetch files, follow source links, or read the current chat, project context, memory or history. `plan` hashes the validated declarations and exact task text and shows the DAG, route declarations, limits and policies, not the task bodies; it does not read the profile or make a network request. `plan_digest` is **not** an approval token.

## Resolve, review and approve

```sh
HP=/opt/hermes/.venv/bin/python
python scripts/team_runner.py doctor --team team.json --hermes-python "$HP"
```

`doctor` is local but **not** an offline plan: it resolves the route and scoped credentials read-only in the selected Hermes profile. It does not refresh auth, change defaults, call inference or prove entitlement. Review `resolved_route`, `runtime_identity`, the displayed policies and the task files. `approval_digest` binds the offline snapshot, resolved provider/model/endpoint/API mode, credential-scope fingerprint and observed runtime identity. The fingerprint is opaque metadata, not a credential; treat the route and digest as private campaign metadata. A changed task, route, key/scope or observed runtime needs a fresh review and approval. The runtime identity is not a trusted attestation of the installed Hermes code.

Supported routes are exact named Chat Completions providers already configured in the selected Hermes profile (or a profile default pointing to one), over HTTPS, with plain scoped bearer credentials using a configured `key_env`. No Codex/Responses, `auto`, session inheritance, tool execution, streaming, fallback, auxiliary inference or provider probes. Reasoning: `omit` sends no reasoning control; unconfigured `inherit` can retain a Hermes default such as `medium`. Neither establishes what the provider actually computed. Explicit reasoning overrides are rejected.

## Run and accept

These commands can send the approved task text and explicitly accepted evidence to the selected provider. Do not execute them against a production route until the owner has reviewed and authorized transmission. Choose a new private output path outside the checkout under an existing, trusted, non-symlink parent. The example uses `$HOME/editorial-run`, which must not exist. Paste the reported lowercase hex values when prompted rather than supplying any secret.

```sh
RUN="$HOME/editorial-run"
printf 'Approved doctor approval_digest: '; read -r APPROVED
python scripts/team_runner.py run --team team.json --output "$RUN" \
  --approve-plan "$APPROVED" --hermes-python "$HP"
python scripts/team_runner.py status --run "$RUN"
```

`run` re-resolves before creating the directory or sending a prompt and runs only the researcher. `awaiting_acceptance` is not content approval. Inspect `$RUN/artifacts/researcher/response.md` and the matching receipt. Copy the researcher's `artifact_sha256` from `status`, but run `accept` only if you actually accept those bytes:

```sh
printf 'Accepted researcher artifact_sha256: '; read -r RESEARCH_SHA
python scripts/team_runner.py accept --run "$RUN" --role researcher --sha256 "$RESEARCH_SHA"
python scripts/team_runner.py resume --run "$RUN" --hermes-python "$HP"
python scripts/team_runner.py status --run "$RUN"
```

`resume` resolves again before starting the reviewer. An unaccepted researcher, mismatched digest, modified/symlinked artifact or changed route/build blocks this handoff. The reviewer gets only its task and the accepted evidence if declared in `input_refs`. For a researcher-only team, the researcher acceptance is final. Otherwise inspect `$RUN/artifacts/reviewer/response.md` and its receipt before accepting:

```sh
printf 'Accepted reviewer artifact_sha256: '; read -r REVIEW_SHA
python scripts/team_runner.py accept --run "$RUN" --role reviewer --sha256 "$REVIEW_SHA"
python scripts/team_runner.py status --run "$RUN"
```

The output is one JSON record on stdout (`--help` is human-readable). Command errors exit nonzero; `status` can successfully read a failed campaign and returns its stored status. Run artifacts include a private `plan.json` with task text, private state, Markdown replies and receipts. Keep the whole directory private; do not archive or publish real campaign artifacts. Mode 0700 directories, mode 0600 files, atomic file replacement and a local mutation lock guard against accidental partial writes and concurrent commands. This is not a sandbox or protection against a malicious same-user process. Replies are untrusted plaintext; no automatic rendering, execution or publication is performed. Unknown token usage is reported as `unknown`, not zero. No hard cost ceiling is guaranteed.

`campaign_wall_seconds` starts when the run directory is created and includes human turnaround and resume preflight. An inference attempt is limited by the smaller of `attempt_wall_seconds` and the remaining campaign time. The stored campaign deadline uses wall time: clock changes can alter the remaining budget for a future attempt, so do not change the clock during a campaign. At spawn the coordinator passes the worker the expected parent PID and an absolute monotonic deadline. The worker requires Linux kernel parent-death protection, confirms its parent, and checks the monotonic deadline again immediately before opening the guarded transport.

On `SIGTERM` or `SIGINT`, the CLI unwinds and terminates the worker's process group, with a short grace period; Linux parent-death protection also stops the worker if the coordinator cannot run cleanup (for example, on `SIGKILL`). This is not a sandbox for malicious native code, does not contain descendants that escape the process group, and cannot recall a request already sent. No automatic retries or replay are allowed, including for an attempt whose last durable status is `running`; `resume` then returns `ATTEMPT_INTERRUPTED`. You may inspect and accept an already completed artifact after expiry, but no additional role may run. A fresh approval starts a new campaign; the previous provider-side outcome may still be unknown.

## Verification and migration

The v1 `--role ... --prompt ... --run` Codex launcher is removed. No implicit v1 execution or fallback. Migrate to a v2 team file and create a fresh approved campaign. The five root test cases were replaced with CLI regressions for help, missing approval, v1 rejection, absence of a public test flag, and offline planning; run them alongside `tests/` discovery.

```sh
export TMPDIR=/opt/data/cache/scratch PYTHONDONTWRITEBYTECODE=1
HP=/opt/hermes/.venv/bin/python
python -m unittest test_runner tests.test_cli tests.test_supervisor tests.test_process -v
HERMES_TEST_PYTHON="$HP" "$HP" -m unittest tests.integration.test_team_e2e -v
HERMES_TEST_PYTHON="$HP" "$HP" -m unittest discover -s tests -v
"$HP" -m unittest test_runner -v
```

The end-to-end harness drives the real public parser, coordinator, worker subprocess and installed Hermes AIAgent with a synthetic profile and a fake credential. Test-only injection permits two loopback recording listeners; there is no public flag for this. The fixture checks two requests total for the two accepted roles, no tools or stream, zero connections on pre-start route drift, and no new request on resume after credential drift. It also delays transport, signals only the coordinator, and verifies that neither listener gets a connection after both budgets expire and the interrupted attempt is not replayed. Only local transport behavior is verified: neither Cloud.ru nor any production provider, real credentials or HTTPS inference was probed.

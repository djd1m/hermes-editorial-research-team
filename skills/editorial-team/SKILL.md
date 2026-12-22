---
name: editorial-team
description: "Use when coordinating an approved editorial research team. Pin models, evidence and reviewer handoffs."
---
# Editorial Research Team

Use the bundled `team.json` as a dated, revalidation-required preset. First obtain task scope and owner approval; approved research is not publication approval. Confirm the live model catalog and supported effort before a new campaign.

Run three independent workers A/B/C in parallel at most. They write only their assigned task directories and return source URLs, exact quotes, version/date, uncertainties, comparisons and draft author thoughts. R reviews all three after they finish. The editor synthesizes once, with only one owner of shared article files. Use `scripts/team_runner.py --help` from the plugin root for explicit-route CLI workers. The runner is dry-run unless `--run` is passed. It launches separate Hermes processes, not native `delegate_task` children.

The preset pins A to Sol 6.2 high and B/C/R/editor to Astra 6.3 high. Terra is optional for visual work, Luna for bounded transformations. Do not equate newest with suitable for every task. Use deterministic code for deterministic checks. Do not raise effort to xhigh/max without a demonstrated quality benefit.

The CLI invocation uses `--ignore-user-config` to avoid inherited fallback routes while preserving default-profile authentication. This also omits custom configuration for the worker. It is an explicit per-process choice, not a global config change. Tools and prompt instructions do not create a filesystem sandbox. Record process receipts, session ID, startup model, exit code and actual outputs. Startup metadata is not proof of the upstream response model.

No profile edits, installation, external publication, Git push, cloud changes, paid evaluator calls or transmission of private trajectories without separate authority. A fresh reviewer context does not imply provider/family independence. Do not export the owner's wiki or absolute private paths into public copy.

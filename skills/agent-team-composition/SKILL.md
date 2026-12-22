---
name: agent-team-composition
description: "Select approved team roles, routes and evidence standards."
version: 0.2.0
author: djd1m, Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  tags: "delegation, orchestration, model-selection, research"
  related_skills: "editorial-team"
---

# Agent Team Composition

## When to Use

Use for an authorized multi-agent research task, deliberate route selection or an independent review. This is portable coordinator guidance; the bundled execution driver remains Linux-only. All script and documentation paths below are relative to the plugin root, not the target project's root. Discover that directory before invoking a script with `terminal`.

Define the deliverable, approved side effects, evidence standard and genuinely distinct responsibilities. Use deterministic code for mechanical checks; do not assume extra agents or model diversity improve correctness. Choose provider, model and reasoning according to the task and supported runtime, not a fixed roster or mandatory high effort. A configured route, an advertised model, a successful inference and an accepted result are different facts.

If the owner requests distinct models or providers, disclose when the available workflow cannot meet that request; do not silently substitute inheritance. Different model IDs do not prove independent errors. Consult current primary documentation and verify the actual available mechanism without printing credentials or changing unrelated profile defaults.

## This plugin's MVP

The bundled workflow is narrower than general team methodology: exactly one shared route, one researcher and optionally one reviewer, sequentially. Review follows owner inspection and hash-bound acceptance of the research artifact. Offline `plan_digest` is not execution approval: the owner reviews and approves doctor `approval_digest` and data transmission. The script's help and `docs/CLI.md` describe the actual interface, not a native Hermes team command.

## Pitfalls

Workers are text-only, use only supplied task and source text, and have no web, terminal, MCP or model tools. Bundled methodology skills guide the coordinator and are not activated in workers (`skills=[]`). This is not a filesystem sandbox. Unsupported builds, Codex Responses, mixed routes and unsupported reasoning policies are not worked around via fallback.

## Verification

Request concise evidence, source references, uncertainties and counterexamples rather than hidden reasoning. Check material claims independently; `process_ok` is not content acceptance. Do not publish, modify profiles, install software, send private data or perform other external side effects without separate authority.
---
name: editorial-team
description: "Coordinate approved, evidence-first editorial research."
version: 0.2.0
author: djd1m, Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  tags: "research, editorial, review"
  related_skills: "agent-team-composition"
---
# Editorial Research Team

## When to Use

Use for source-backed research with a reviewer and explicit owner acceptance, not autonomous publication. This is portable coordinator guidance; the execution driver is Linux-only. Locate the plugin root before invoking its relative scripts through `terminal`; consult `docs/CLI.md` in that same package.

Obtain a task, supplied sources, scope and owner approval; research approval is not publication approval. Separate claims, source citations, assumptions and unresolved questions. Check important claims independently and do not request hidden reasoning.

The bundled v2 preset has one shared approved route, one text-only researcher and one dependent reviewer. The reviewer may proceed only after the owner inspects and accepts the research artifact by digest. `process_ok` does not mean accepted. Use the project script and its `--help`; consult `docs/CLI.md` for the common brief and approval flow. The owner approves doctor `approval_digest`, not merely the offline `plan_digest`.

## Pitfalls

Workers have no web, shell, MCP or model tools and do not automatically activate this skill or any other (`skills=[]`). They work only with provided task and source text. The skill is guidance for the coordinator, not a runtime hook. An isolated process is not an OS sandbox.

## Verification

Select a supported configured Chat Completions route deliberately; Codex Responses is unsupported. Do not prescribe a fixed model, provider or reasoning level. No profile edits, installations, external publication, Git push, cloud changes or transmission of private data without separate authority. Do not publish private paths, credentials or logs.

Before a handoff, inspect the artifact, verify its digest and accept those exact bytes. Require separate process outcome, reviewer findings, unresolved limitations and owner acceptance in the final report. Verify consequential claims against supplied sources rather than treating agent agreement as evidence.
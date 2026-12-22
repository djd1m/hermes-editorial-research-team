---
name: agent-team-composition
description: "Use when forming agent teams. Match models and effort."
version: 0.1.0
author: djd1m, Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  tags: "delegation, orchestration, model-selection, reasoning, research"
  related_skills: "hermes-agent, research-dialogue"
---

# Agent Team Composition

Build a task-specific team with explicit responsibilities, model routes, reasoning budgets and evidence contracts. Do not equate role prompts with different models or use a swarm when deterministic code or one agent is sufficient.

## When to Use

- The user requests a swarm, competent AI team, independent review, different brains or model diversity.
- You split substantive research, architecture, security, coding or evaluation among agents.
- You must choose models and reasoning effort for heterogeneous work.
- Do not use for a purely mechanical batch: use code and deterministic checks instead.

## User Convention

For team tasks, the user expects deliberate selection of model AND reasoning for each task class, informed by current OpenAI recommendations and documented practice from experienced production builders. Same-model inheritance is not an adequate substitute for this selection. When the user explicitly asks for different brains, use distinct verified model IDs or disclose a blocker; do not silently substitute the same model. Provider diversity is a separate choice and must not be implied by different model IDs.

## Prerequisites

1. Load `hermes-agent` before inspecting or changing Hermes execution routes. Check its official documentation and live CLI/source; features differ across versions.
2. Separate three checks: exposed session controls, configured/authenticated active-profile routes, and success of the requested live calls. None proves the other two. Never print credentials or infer missing authentication from a missing tool field.
3. Reuse an existing task-specific preset if it fits, but treat presets as dated starting points. Editorial presets do not automatically fit security or infrastructure design.

## Procedure

### 1. Define the decision and decomposition

Identify the deliverable, constraints, stakes, evidence standard and authorized side effects. Split by genuinely independent workstreams, not three paraphrases of the same question. Typical roles: systems architect; security/adversarial reviewer; implementation/UX verifier. Use fewer roles when sufficient. Add dependent review only after independent outputs exist.

Completion: each role has a non-overlapping responsibility, concrete output and bounded scope.

### 2. Consult current guidance

Read current official guidance before selecting models:
- OpenAI model/task/effort selection: https://developers.openai.com/api/docs/guides/model-selection
- Available Codex models and client limitations: https://developers.openai.com/codex/models
- Reasoning prompting: https://developers.openai.com/api/docs/guides/reasoning-best-practices
- Production multi-agent lessons: https://www.anthropic.com/engineering/multi-agent-research-system

Prefer primary vendor documentation and named, reproducible production reports over vague appeals to best practices. Distinguish a source's measured result from a transferable recommendation. Some official pages retain older model examples; do not copy old model IDs as current recommendations. Guidance is a starting hypothesis, not proof of optimality on this task.

Completion: record which sources informed this campaign and what remains a local selection judgment.

### 3. Choose model and effort independently per role

Prepare a route matrix: role, task class, provider, exact model ID, reasoning effort, reason for selection, evidence/output contract.

- Complex architecture, conflicting evidence and high-impact decisions warrant stronger reasoning candidates.
- Bounded documentation checks, extraction and transformations usually need less effort and may suit a lighter model.
- Security analysis is not a cheap clerical task; preserve sufficient reasoning and require concrete counterexamples.
- Visual/computer-use model suitability matters when the task actually includes screenshots or live UI, not merely the word browser.
- Do not set xhigh/max everywhere. Escalate after an observed miss, difficult unresolved disagreement or explicit quality requirement; verify supported levels.
- Prefer the lightest setting that meets the quality bar in representative comparisons. Cost/latency/quality and task stakes matter more than novelty.
- Model heterogeneity can reveal different failure modes but does not establish correctness or statistical independence. Same-family models may share biases. Do not force a weaker model into a critical role merely to get three distinct names.

Completion: every route is explicit and justified; requested diversity is represented honestly.

### 4. Verify routes without changing global defaults

Check the active account's live catalog and supported effort, not only a static/cached list. A catalog entry is not yet a successful inference call.

If the current `delegate_task` schema exposes per-task model/provider/effort routing, use it. If not, do not invent schema parameters or mutate the active conversation's tool prefix. Use verified separate Hermes CLI processes with per-invocation provider/model/reasoning overrides, or another documented routing mechanism. Verify CLI flags with `hermes chat --help` first.

Avoid modifying global `delegation.*`, fallback chains or another profile merely to run one campaign. An explicit per-process `--ignore-user-config` can avoid inherited fallbacks, but also removes custom configuration; disclose that tradeoff and verify the resulting route. Toolset narrowing and prompt constraints are not an OS/filesystem sandbox.

Completion: each launched task has an unambiguous requested route and failures cannot silently collapse the team onto the default model.

### 5. Run independent first passes

Give each worker the same neutral problem frame, necessary constraints, approved source access and role-specific acceptance criteria. Do not show the old consensus answer when the purpose is independent reconsideration. Bound work/time and output size. Require citations, uncertainties, counterexamples and concise decision justifications, not hidden chain-of-thought. Restrict changes to explicitly authorized artifacts.

Completion: retain original outputs and per-worker receipts: role, requested provider/model/effort, process or task ID, exit status, session ID when available, startup route, elapsed time and token/cost metadata when available. Distinguish requested effort from observed transport settings and undisclosed upstream computation. Startup metadata is not independent proof of the upstream response model.

### 6. Review and synthesize

Check important facts against primary sources or executable tests yourself. Compare disagreements explicitly. For consequential conclusions, run an adversarial review after all first-pass outputs; ask what would falsify the proposed design. A majority vote and agent confidence are not verification. Separate facts, recommendations and unknowns. Explain what changed from a prior run without claiming measured improvement absent a controlled comparison.

Completion: deliver a coherent recommendation, meaningful dissent, residual risks and a falsifiable next experiment. Do not replay all worker transcripts.

## Pitfalls

- Silent model inheritance: multiple contexts/roles are not model diversity.
- Fixed universal roster: architecture, coding, evidence retrieval and editorial work need different allocations.
- Global config edits for a one-off roster affect unrelated work.
- A model's presence in public docs, an active-account catalog and a successful live call are different facts.
- Different effort labels do not imply equal computational budgets across models/providers.
- A second reviewer is additional scrutiny, not a hard security boundary.
- A staged skill write is not persisted memory. Report approval pending honestly; do not bypass the skill approval system with filesystem writes.

## Verification

- Each role has a task-specific model AND effort rationale.
- Current sources and active-route checks support the choices.
- Distinct requested model IDs are actually launched when diversity was requested.
- Receipts show completion/failure; any fallback or route ambiguity is disclosed.
- Important conclusions have source/test support beyond agent self-report.
- Persistent methodology changes are confirmed saved, or explicitly marked awaiting approval.

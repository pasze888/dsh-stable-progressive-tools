# Frozen confirmatory Pilot design — 2026-11-27

**Status:** design frozen before any confirmatory run. This document authorizes no
billable call. A separate budget confirmation is required.

## Purpose and scope

Estimate whether the original stable-ptc-eval Disclosure surface changes output
reasoning and assigned-task cost relative to stock PTC. The eager-write variant
is excluded: its one-repeat retest did not show an output/cost advantage and its
quality non-inferiority check failed.

- Arms: stock ptc and original stable-ptc-eval, Eager [read, grep, glob].
- Model/route: Bailian deepseek-v4.1-flash-1017, Anthropic endpoint.
- Tasks: the same fixed 12 stratified main tasks used in the initial Pilot.
- Repetitions: **3 per task per arm**, 72 runs total (12 × 3 × 2).
- Fresh session per run; AB/BA order alternates by task and repeat.
- env soft isolation; identical permissions, tools, decoding, and timeouts.

Three repeats are for variance estimation, not a guarantee of statistical
significance. Stage 1 remains a separately gated 104-task decision.

## Frozen outcomes

### Primary mechanism outcome

Provider **reasoning tokens per assigned task**, including all model requests and
retries. For each task, average the three Stable totals and three PTC totals.
Analyze the paired log ratio; report the geometric mean ratio and a paired
task-level bootstrap 95% interval (10,000 resamples, seed fixed before launch).

Provider reasoning tokens take precedence over character counts. Characters may
be reported as descriptive decomposition only.

### Secondary outcomes

- Non-reasoning output tokens and total output tokens.
- Interface-uncertainty run rate and distinct task count, using a frozen exact
  phrase rubric plus blinded manual review; neither alone licenses causal claims.
- Tool-argument and visible-text characters, clearly labeled as characters.
- Objective-oracle pass rate; failures/timeouts remain in the denominator.
- L1 assigned-task list cost, median per-task cost ratio, and share of tasks
  where Stable is cheaper.
- All-tool parameter-error rate, outer run_code code-error rate, mutation counts
  by channel, Discovery exposure, and retry/recovery proxies.

### Gates for considering Stage 1

All are required before requesting a Stage 1 budget:

1. Pass-delta paired bootstrap fifth percentile > -5pp.
2. L1 assigned-task cost-ratio 95th percentile <=0.90.
3. Clean, attributable post-settlement L3 catalog cost shows >=10% reduction.
4. Non-Compaction prefix stability 100%, no missing hashes.
5. Zero permission/security regressions in the deterministic real-DSH matrix.

Failure of a mechanism hypothesis alone does not override these gates.

## Cache and ordering controls

- No intentional prewarming on the experimental Keys.
- Record first-request cache read/write tokens and classify cold/warm descriptively.
- AB/BA alternation is primary; repeat index must not be confounded with arm.
- Report a sensitivity analysis excluding each arm's first cold run, but do not
  silently remove it from the primary assigned-task totals.
- Compaction starts a new Cache Epoch; prefix comparisons reset only there.

## Statistical units and missing data

- The independent primary unit is **task**, not individual repeat.
- Average repeats within task before paired task bootstrap.
- McNemar exact test on task × repeat discordants is descriptive only.
- Report long-task/source-family cluster sensitivity because some tasks share
  designs; do not pretend 12 tasks are 36/72 independent observations.
- Missing usage, audit, session, or billing evidence remains missing. It never
  becomes zero cost, zero error, or zero uncertainty.
- Raw IP, UID, request IDs, credentials, and sensitive content stay out of reports.

## Fail-closed execution rules

- Local real-preset/mock preflight must pass before provider traffic.
- After each arm's first real request, verify PTC run_code, Discovery visibility,
  expected Eager Tools, shorter Stable system prompt, and preset identity.
- An unknown preset, native fallback, missing driver, or request-surface mismatch
  stops the batch immediately; affected runs are excluded and Keys are not used
  for a clean L3 gate afterward.
- Provider retries stay in assigned-task usage/cost.

## Clean billing protocol

Use new zero-traffic Keys or workspaces. Run no setup experiment, invalid batch,
micro smoke, or unrelated traffic on them. Export after settlement and verify
coverage against server-side usage. L3 is overall corroboration; per-run L1 is
used for paired task CIs. Voucher-funded cash and catalog resource cost remain
separate columns.

## Analysis freeze and reporting

Before launch, freeze the analysis script version, seed, task IDs, run schedule,
and exact output schema. Publish all paired estimates with intervals and raw
per-task aggregates. Do not convert observed n=1 effects into promised power or
claim significance from projected repetitions.

If this 72-run Pilot does not meet the gates, stop rather than launching the
1,664-run Stage 1. If it passes, recalculate Stage 1 sample size from observed
between-task and within-task variance and request a new budget.

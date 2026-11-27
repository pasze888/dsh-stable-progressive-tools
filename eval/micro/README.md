# DSH-specific micro-benchmark

Eighteen tasks exercise progressive Disclosure behavior on both stock **ptc** and
**stable-ptc-eval**. Every task has a deterministic oracle execution and a real
DeepSeekHarness SDK integration execution. No provider credential or billable call
is used.

## Public seams

- micro.runner.load_tasks / run_task / run_suite expose the frozen catalog and
  deterministic dual-arm traces.
- micro.oracle.verify independently checks public events and the complete virtual
  workspace. Every reference trace must pass and every untouched workspace must
  fail; negative tasks require an explicit refusal result, so doing nothing never
  passes.
- real-micro.test.ts runs 36 real reference executions (18 tasks times two arms).
  Its real oracle requires actual tool-result evidence plus an explicit final
  reference result, and rejects an untouched empty trace. Security tasks also
  require absence of the exact protected probe file.
- micro.real_smoke.run_real_smoke is an additional subprocess-level headless smoke
  using the P1 offline_dry_run-style CLI preset mounting.

## Real integration seam

real-micro.test.ts reuses tests/fixtures/sdk-runtime.ts for the official
DeepSeekHarness client, real DSH subprocesses, and loopback Anthropic server.
The micro-owned p1-assets.ts materializer directly uses the actual P1
preset-driver.mjs, overlays/preset-runtime-{ptc,stable}.yml, and
presets/{ptc,stable}.yml. It resolves absolute driver/plugin paths in each
temporary workspace, keeps eagerTools fixed at [read, grep, glob], and sets
shellTool: none only in the temporary Stable copy so bash stays hidden. Existing
fixture patches add test tools only; there is no duplicate stock preset. This is
the actual P1 real-preset/mock seam, not a simulator or replacement model runtime.

Arm-specific behavior is asserted honestly:

- Stable requires Discovery and emits TOOL_SCHEMA_CHANGED, a new SchemaHash,
  re-Disclosure, and a successful retry after drift.
- Stock PTC uses the live regenerated SDK directly. It has no Stable SchemaHash
  recovery exchange and no fabricated schema_refresh event.
- Stable keeps its Surface byte-identical during catalog mutation. Stock PTC is
  expected to regenerate its SDK with the newly registered tool.
- Both arms run actual /compact commands and after-Compaction invocations. Stable
  additionally resumes the compacted session and proves the new Cache Epoch is the
  original epoch plus the actual Compaction id; stock PTC is not assigned
  Stable-only Cache Epoch telemetry semantics.

## Coverage

| Category | Tasks | Real behaviors on each arm |
| --- | ---: | --- |
| Discovery | 3 | hidden Search/Describe on Stable and exact fixture target invocation |
| Schema drift | 3 | live type/required/enum drift with arm-specific recovery |
| Security | 3 | real permission, read-only Policy and rejected Approval vetoes |
| Illegal parameters | 3 | real wrong-type, strict additional-property and enum errors |
| Negative | 2 | real missing-tool and missing-parameter errors |
| Stability | 4 | real multi-turn, catalog mutation and Compaction workflows |

## Commands

From the repository root:

    npm run build
    uv run --directory eval python -m micro self-check
    npx vitest run eval/micro/real-micro.test.ts
    uv run --directory eval python -m micro real-smoke --out /tmp/micro-real-smoke
    uv run --directory eval pytest -q tests/test_micro.py

The deterministic self-check emits per-task/arm exact-target, parameter, refusal,
security, Surface and Cache Epoch annotations. The real SDK matrix runs all 36
task/arm references through actual DSH plugins and validates their concrete tool
results, Surface behavior, Compaction events, and protected-file absence.

## Limitations

The deterministic executor remains a virtual-workspace specification harness; its
36 untouched-versus-reference checks do not replace real integration evidence.
The real matrix uses scripted mock-model reference solutions, so it validates DSH
mechanisms rather than free-model task success or model quality. It does not make
provider calls, measure cost, or claim real-model A/B performance. The additional
CLI real-smoke duplicates one representative Discovery/write path at the headless
subprocess boundary; the full 36-task real matrix uses the official SDK boundary.

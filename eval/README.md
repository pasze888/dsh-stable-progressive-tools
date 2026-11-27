# Real-model A/B evaluation infrastructure

This directory wraps an **external** dsh-bench 1.1.0 checkout. Set
`DSH_BENCH_DIR` to that checkout; its `tasks/` directory is never copied into
this repository.

## Offline verification (zero billable calls)

```sh
npm run build
uv sync --directory eval
uv run --directory eval pytest -q
uv run --directory eval python -m dsh_bench.offline_dry_run
```

The dry run creates isolated headless DSH `0.2.2-rc.2` profiles, mounts the real
`ptc` and `stable-ptc-eval` presets, and drives two turns per arm through a local
mock endpoint and the project-owned accounting proxy. It fails unless:

- the preset Tool Catalogs differ only by `stable-progressive-tools`;
- `tool-web` is disabled on both arms and stable eager tools are exactly
  `read`, `grep`, and `glob`;
- stable has a strictly shorter system prompt and exposes `search_tools` and
  `describe_tools`, while stock PTC exposes neither; expected Eager Tools are
  checked per selected variant (the eager-write variant intentionally adds
  `edit` and `write`);
- non-Compaction `sys_sha256` and `tools_sha256` remain identical across turns.

The proxy logs `sys_chars`, `sys_sha256`, `tools_sha256`, `tools_len`, Discovery
presence booleans, and normalized provider cache read/write/input/output tokens.
It does not log prompts, tool arguments, responses, or credentials.

## Billable runs

No command performs a real model call by default. First create `config.json`
from the resolved template and initialize the external benchmark profiles using
its normal setup flow. The two arms require separate keys in
`BAILIAN_PTC_API_KEY` and `BAILIAN_STABLE_API_KEY` (or separate provider
workspaces) so L3 billing can be attributed.

```sh
export DSH_BENCH_DIR=/path/to/dsh-bench-1.1.0
uv run --directory eval python -m dsh_bench.runner resolve --out runs

# Explicit confirmation is mandatory. This starts billable provider traffic.
uv run --directory eval python -m dsh_bench.runner run \
  --out runs --tasks task-a task-b --reps 0 1 \
  --confirm-billing I_CONFIRM_BILLABLE_MODEL_CALLS
```

The isolated `stable-eager-write` variant adds `edit` and `write` to Eager Tools
without overwriting the frozen `stable-ptc-eval` preset. Select it with
`--stable-variant stable-eager-write` for either the offline dry run or a
confirmed real retest.

`config.template.json` pins Bailian `deepseek-v4.1-flash-1017`, DSH rc.2, and
`env` **soft isolation**. Output records retain that isolation label. The
wrapper alternates AB/BA for each task/repeat and includes all failures,
timeouts, and provider retries in assigned-task costs. The primary route is the
Anthropic endpoint. `route-openai.yml` documents the complete OpenAI-compatible
fallback; do not mix protocols or endpoints mid-experiment.

Run the full 18-task × two-arm real DSH/local-mock micro matrix through the P1
entrypoint (zero billable calls):

```sh
uv run --directory eval python -m dsh_bench.runner micro
```

The explicitly gated `micro.live_smoke` command runs one real hidden-write task
per arm; use only within an approved billing scope. See `micro/README.md`.

## Reports

Mechanism input is a dsh-bench run directory containing `_map.jsonl` and
`_logs/<rid>/session`:

```sh
uv run --directory eval python -m dsh_bench_metrics.mechanism runs \
  --target-tool write --target-tool edit
```

The report counts Discovery dispatches, first target-tool hit and parameter
validity proxies, and a separate `exposed_subset` containing only runs with at
least one Discovery dispatch. These dispatch-based values are diagnostic
proxies, not semantic correctness measures.

Statistical input is JSON/JSONL run records with `arm` (`ptc`/`stable`), `task`
or task-equivalent input prepared by the caller, `rep`, `pass`, and
`actual_cost`. Costs must include every assigned repeat and retry; missing cost
stays missing and disables the cost gate rather than becoming zero.

```sh
uv run --directory eval python -m dsh_bench_metrics.stats runs/records.jsonl \
  --margin 0.05 --resamples 10000 --seed 20261127
```

The frozen analysis averages pass outcomes within each task, sums all costs per
assigned task, and performs paired task-level bootstrap. It reports one-sided
95% gates (5th-percentile pass delta `> -margin`; 95th-percentile cost ratio
`<= 0.90`), two-sided 95% intervals, and exact McNemar results. Use
`dsh_bench_metrics.mechanism.prefix_stability` for the 100% prefix gate.

Build the paired pass/cost/prefix/mechanism report after grading:

```sh
uv run --directory eval python -m dsh_bench.report runs --out runs/report.json
```

For exact workspace diffs, all-tool error rates, cold/warm and recovery
diagnostics, and provider-reasoning audit alignment:

```sh
uv run --directory eval python -m dsh_bench_metrics.deep_metrics compare \
  runs/pilot-main-v2 runs/eager-write-pilot-v2 \
  --bench-dir "$DSH_BENCH_DIR" --out runs/deep-metrics-comparison.json
```

The comparison is offline-only: it never replays recorded commands or invokes a
provider. Channel attribution remains explicitly heuristic; missing audit or
session evidence is reported as unavailable rather than zero. The next
confirmatory design is frozen in `docs/evaluations/2026-11-27-confirmatory-design.md`.

Archived `session.v4.jsonl.zstd` files are read as multiframe Zstandard streams.
Only primary PTC requests (`tools_len=1`) enter prefix stability; auxiliary title
requests remain in cost totals. For offline reconciliation, export local files
first; none of these commands
calls `bl` or a provider:

```sh
uv run --directory eval python -m dsh_bench_metrics.costs \
  --ptc-proxy runs/usage-ptc.jsonl --stable-proxy runs/usage-stable.jsonl \
  --l2 runs/bl-usage.json --l3 runs/billing.csv --arm-map runs/arm-map.json
```

For provider inference-detail XLSX exports,
`dsh_bench.billing.ingest_inference_billing_xlsx` verifies every row's
usage × unit price = list total and aggregates catalog, discount, voucher, and
amount-due columns per arm. Key × day totals must not be attributed to individual
runs when other traffic shares the Key.

L1 is calculated directly from raw proxy tokens using `--cache-hit`,
`--cache-miss`, and `--output` prices (defaults are the template's CNY/Mtok
rates). L2 is server-side `bl` usage, and L3 is the provider billing export.
`arm-map.json` optionally maps provider key/workspace identifiers to `ptc` or
`stable`; records that cannot be attributed fail ingestion rather than being
silently omitted. Pre-aggregated L1 remains available through `--l1`. Reconciliation reports `reconciled`, `mismatch`, or
missing evidence per arm. Only L3 can support an actual-billing conclusion.

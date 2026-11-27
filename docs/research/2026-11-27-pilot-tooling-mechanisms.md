# Pilot tooling mechanisms — independent verification (2026-11-27)

Status: read-only verification of the `pilot-main-v2` real-model A/B run and of the
temporary investigation archive. No file outside this document was modified; no
provider call, no `bl` call, and no billable action was performed.

Primary sources

- Run artifacts: `eval/runs/pilot-main-v2/` (`_map.jsonl`, `usage-*.jsonl`,
  `session-overview/sessions/*.jsonl`, `_logs/*/stderr.txt`, `results_*.jsonl`,
  `audit-*.json`, `pilot-report.json`).
- Investigation archive: `/tmp/xlsxprobe/docs/investigation-2026-11-27/`
  (`00-summary.md`, `05-pilot-errors.md`, `06-tooling-behavior.md`,
  `scripts/11..15`).
- Frozen report: `docs/evaluations/2026-11-27-pilot.md`.
- Surface implementation: `src/surface.ts`, `docs/adr/0001-preset-scoped-stable-progressive-tools.md`.
- PTC evaluator: `/home/lz/.npm-global/lib/node_modules/@deepseek-ai/dsh/node_modules/@deepseek-ai/dsh-ptc-runtime-node/lib/process.js`.

Sensitive data handling: audit exports contain client IPs, UIDs, request IDs and
API-key IDs. This document reports only aggregates (counts, HTTP status, token
sums, costs) and refers to keys generically as "PTC key" / "Stable key". No raw
log lines, IDs, task payloads, or credentials are reproduced here.

## 1. Ground truth: what the two arms actually did

Re-derived from `_map.jsonl` + `session-overview/sessions/` + `usage-*.jsonl`:

| Quantity | PTC | Stable |
|---|---:|---:|
| Runs / graded passes | 12 / 12 | 12 / 12 |
| Provider requests (primary + auxiliary) | 97 (85 + 12) | 94 (82 + 12) |
| Model steps (`step/start`) | 85 | 82 |
| Top-level `run_code` calls | 73 | 70 |
| Inner tool dispatches | 97 | 91 |
| Tool-layer error events | 2 | 1 |
| Total tokens (in + cache read + out) | 1,154,336 | 714,897 |
| L1 list cost (CNY, peak) | 0.49991784 | 0.49708368 |

The L1 figures are exactly reproducible from the proxy records with the report's
prices (`pilot-report.json` `pricing_cny_per_mtok`): cache hit 0.04, cache miss 2,
output 8 CNY/Mtok, and `cache_creation_input_tokens == 0` on all 191 records.

Independent L2 check from the raw audit exports: 383 unique rows, **HTTP 200 for
all 383**; in the 17:39–17:59 (+08:00) window there are exactly 191 rows (97 / 94),
and their token sums are 1,118,905 / 1,031,296 / 35,431 (PTC) and
677,422 / 590,592 / 37,475 (Stable). Re-pricing those gives
0.49991784 and 0.49708368, i.e. L2 = L1 to the last digit. This corroborates
`docs/evaluations/2026-11-27-pilot.md` §Valid results (L1/L2 rows; this file is
being edited concurrently, so cite by section), and also the archive's
"HTTP 200 × 383" claim (`00-summary.md:66`).

All 24 `turn/end` events are `{"kind":"completed"}`; all 24 `results_*.jsonl`
records are `status: ok` with empty provider fields; every `_logs/*/stderr.txt`
contains only Node's `ExperimentalWarning: stripTypeScriptTypes`. Prefix identity
holds: each arm has exactly one `sys_sha256` and one `tools_sha256` across all
primary requests (85 / 82). Wall clock 17:40:02–17:57:48 (+08:00), entirely inside
Bailian peak (08:00–22:00).

## 2. Errors: `require` vs `present` are two different layers

There are exactly three error events, and they fail at different layers.

| # | Run | Task | Layer | Exact message | Recovery |
|---|---|---|---|---|---|
| 1 | `ec9ddd0d5089` (PTC) | code-lcb-abc390_c | `tool/result` — whole `run_code` fails | `Error: code run failed (exception): ReferenceError: require is not defined` | next step drops `require` and uses the `write` tool |
| 2 | `57dc3fc9b52a` (PTC) | long-chain-10-0 | `tool/result` — whole `run_code` fails | same message | next step uses `await import("node:path")` |
| 3 | `af4c4cd798c1` (Stable) | office-self-config-0 | inner `tool/ptc-dispatch` — `present` rejects | `Error: invalid arguments: "files[0]" must be an object` | same program catches it in `try/catch`; the next step sends `{files:[{path}]}` and succeeds |

This matches `05-pilot-errors.md:8-19` in count and wording. Two refinements:

- Run 2 is not "the model wrote CommonJS". It had already completed 15 steps using
  `await import("node:fs")` and slipped a single `require("node:path")` into a
  helper at line 11 of that program. Run 1 is the genuine `require('fs')` opener.
- On a whole-program exception the runtime returns the captured `console.log`
  output ("Captured output: …"), so a failed program is not a lost step.

### 2.1 Why `require` is undefined (mechanism, verified in the runtime)

`process.js:1281-1301` evaluates the program body with
`new AsyncFunction(...Object.keys(globals), body)` (or `compileFunction` with
`importModuleDynamically`). `globals` contains only the tool bindings; there is no
CommonJS `require`, and the body is strict-mode async-function code, so the
identifier is simply absent. Dynamic `import()` is wired up; `require` is not.

Neither arm's system prompt says anything about module loading: measured 0
occurrences of `import(` and 0 of `node:fs` in both the 31,425-char PTC prompt and
the 10,981-char Stable prompt. So "use `await import`" is discoverable only by
failing once. This is an environment-documentation gap, not a model-quality
finding, and it is testable without a model (see E2).

### 2.2 `present`: the schema *was* obtainable

The archive says the model could not have checked `present` ("想查也无从查",
`06-tooling-behavior.md:80`, repeated at `00-summary.md:70`). That is not supported
by the logs:

1. Stable's system prompt has no `present` declaration — verified: 10,981 chars,
   six declared tools (`bash`, `describe_tools`, `glob`, `grep`, `read`,
   `search_tools`). PTC's 31,425-char prompt declares 24 tools, `present` included.
2. But the model's own `search_tools({query:"write edit file"})` result **listed
   `present`** with its summary and `schemaHash` (the same result also listed
   `todo_write` and `workflow`, so the search is a loose catalog query).
3. `describe_tools` is declared in the Stable SDK and accepts exact live names
   (`src/surface.ts:76-82`, ADR `§5.2`); the ADR explicitly permits invoking an
   undescribed tool by exact name (`0001-...md:18`). One extra name in the
   existing `describe_tools({names:["write","edit"]})` call would have returned
   the `present` schema at zero extra steps.
4. The failing call was defensive: `try { await tools.present(...) } catch (e) {
   console.log("present failed:", …) }` plus a `bash: ls -la` probe in the same
   program. The model treated the schema as optional and priced the check at one
   turn; the retry then cost one turn anyway.

Cost of that choice on the task: the Stable run used 10 requests vs PTC's 7.
Discovery (search + describe) cost 0.003939 + 0.004624 = 0.008563 CNY; the failed
`present` request cost 0.002788 and the retry 0.001880. Total 0.0114 ≈ the whole
0.010699 task-level gap (0.028760 vs 0.018061). So on this task the cost difference
is **discovery + retry turns**, not prefix length.

Script defect to record: `scripts/12_present_call_trace.py:16-18` looks for
`"present: {"` inside the top-level `run_code` **tool description**. SDK
declarations never live there (they are the `tools:sdk` system-prompt section), so
that probe is a guaranteed false negative for both arms. `scripts/13` checks the
right object and its 10,981-char / "no `present(`" result is correct.

## 3. bash vs write/edit: the archive's headline claim is backwards

Verified raw counts (identical to `06-tooling-behavior.md:5`):

| | bash | write | edit | inner total |
|---|---:|---:|---:|---:|
| PTC | 36 | 10 | 5 | 97 |
| Stable | 54 | 1 | 0 | 91 |

(`06-tooling-behavior.md:17` prints 90 inner calls; the event count is 91 — the
`00-summary` per-run average of 7.6 already implies 91.)

The archive then classifies bash commands with a regex
(`scripts/15_bash_write_vs_read.py:10`) and concludes that Stable's extra bash is
"probing/verification (41 read-only calls), not bash replacing write/edit"
(`06-tooling-behavior.md:21-26`). That conclusion does not survive inspection.

### 3.1 The classifier is wrong in both directions

False positives (counted as writes, actually read-only):

- `wc -l src/**/*.py 2>/dev/null` — `2>/dev/null` matches `>\s*\S`.
- `awk 'NR>1 && $0<=prev …'` — the comparison `NR>1` matches the redirect pattern.
- `python3 -c "import openpyxl; print(version)"` — `python3 -c` is treated as a write.

False negatives (real mutations, counted as reads): any `python3 - <<'PY'` heredoc
that calls `open(...,'w')` or `Path(...).write_text(...)`. Stable's
long-chain-10-0 run performs **12 sequential in-place edits this way**
(`config.json` mode/counters, `notes/*.txt`, `table.csv`, `REPORT.md`) and the
regex scores only 2 of its 14 bash calls as writes; the final call is a read-only
assertion.

Reproducibility check: the shipped script currently prints 7 (PTC) and 16 (Stable)
write-classified calls, while `06-tooling-behavior.md:23-24` reports 6 and 13.
The documented table cannot be regenerated from the documented script.

### 3.2 Hand-adjudicated classification (all 90 bash calls inspected)

| | content-mutating | cleanup only | read-only |
|---|---:|---:|---:|
| PTC (36) | 2 | 2 | 32 |
| Stable (54) | 20 | 1 | 33 |

Content mutations in PTC are `printf 'C' > ANSWER.txt` and one Python/openpyxl
workbook save; its two cleanup calls are `rm -f check_tmp.py` and
`rm -rf __pycache__`. Stable's 20 are four `printf … > ANSWER.txt` writes, three
`cat > solution.py` heredocs, the 12 long-chain Python heredocs, and one
openpyxl save; its cleanup is `rm -rf __pycache__`.

Therefore the PTC→Stable bash delta (+18 calls) decomposes as **+1 read-only and
~+18 mutating calls**. Stable's extra bash is overwhelmingly *editing*, not
probing. A secondary observation from the same data: Stable reaches for bash
instead of `write`/`edit` whenever it has not already paid for Discovery — e.g.
`cat > solution.py` in code-lcb-3708/3733/abc390_c, with no `search_tools` call at
all. The "one full-file write and done" framing in `06:35-40` describes only
office-self-config-0, the single run that did use Discovery.

### 3.3 A third mutation channel the archive missed

Because both arms run PTC code mode, file mutation can also happen through raw
Node `fs` **inside the `run_code` program**, with no inner dispatch at all. PTC
does this in 13 of 73 programs (12 of 17 programs in long-chain-10-0); Stable in
2 of 70. Consequences:

- "write/edit dispatch count" is a **surface-dependent** metric, not a behavior
  metric: PTC can mutate files without ever dispatching `write`/`edit`.
- The `mechanism` report's parameter-validity denominator is
  `DEFAULT_TARGET_TOOLS = {"write","edit"}` (`eval/dsh_bench_metrics/mechanism.py:20`),
  so the one real parameter error (`present`) is invisible and the report prints
  100% (see `docs/evaluations/2026-11-27-pilot.md` §Valid results and
  §Mechanism observations).
- The archive's proposed metric "whole-file rewrite rate" (`06:87`) is measurable
  offline from the `write` dispatch results, which contain `Created file` /
  `Updated file`. In this pilot PTC writes were 6 create + 4 update, Stable 1
  update — i.e. there is no evidence that "Stable rewrites whole files more".

## 4. Output/cache cost mechanism, quantified

Recomputed from the 97 / 94 proxy records with the frozen peak prices:

| Component | PTC (CNY) | Stable (CNY) | Δ (Stable−PTC) |
|---|---:|---:|---:|
| cache-read input (1,031,296 / 590,592 tok) | 0.041252 | 0.023624 | **−0.017628** |
| cache-miss input (87,609 / 86,830 tok) | 0.175218 | 0.173660 | −0.001558 |
| output (35,431 / 37,475 tok) | 0.283448 | 0.299800 | **+0.016352** |
| total | 0.499918 | 0.497084 | −0.002834 |

So the 65%-shorter prefix saves 0.0176 CNY, and Stable's +2,044 output tokens
spend 0.0164 of it back — a 93% offset. In price terms one output token costs as
much as **200** cache-hit input tokens, so the break-even output budget for the
whole prompt reduction is **2,203 tokens**; Stable spent 2,044. That is the
mechanism behind "65% fewer characters, 0.57% less cost", stated exactly.

### 4.1 The prefix cache is warm across sessions

Per-request cache reads: PTC `0 → 8,320 → 8,704 → 8,832 → 9,088 → 9,344 → 9,856`;
Stable `640 → 3,456 → 3,840 → 3,968 → 4,352 → 5,760 → 6,912 → 7,296 → 7,808 → 8,064`
(`usage-*.jsonl`). The first value equals the system-prompt token count (≈3.8
chars/token); the growth is the conversation prefix. All 12 runs per arm after the
first see the full system prompt as a **cache hit on their very first request**,
because the 24 runs share an identical prefix within an 18-minute window and
`cache_creation` is reported as 0 throughout.

Two consequences the archive does not state:

1. Shortening the prompt is priced at 0.04/Mtok from request 1, not 2/Mtok. That
   is why the lever is so weak: ~4,900 fewer cached tokens per request × 97
   requests ≈ 0.0176 CNY.
2. Exactly one request per arm batch pays a **cold start**. The first PTC primary
   request has `cache_read=0` and 9,052 uncached input tokens (0.0214 CNY);
   Stable's has 3,456−640 = 2,816 uncached prefix tokens (0.0055 CNY). That
   one-time premium differs by **0.0108 CNY — 3.8× the measured 0.57% delta**.
   Re-pricing only that cold share at the cache rate gives warm-only totals of
   0.48361 (PTC) vs 0.49156 (Stable), i.e. **Stable is 1.4–1.6% more expensive in
   steady state**. The sign of the ratio depends on whether the cold start is
   treated as part of the treatment.

This does not invalidate the frozen gate (all-in billed cost is the declared
denominator), but it does mean the pilot cannot attribute the 0.57% to prompt
length. No metric in the archive isolates cold from warm cost.

### 4.2 Per-task distribution is not represented by the aggregate

Per-task L1 costs from the same records (each pair sums into the totals above):

| Task | PTC | Stable | ratio |
|---|---:|---:|---:|
| code-lcb-3708 | 0.033070 | 0.023602 | 0.714 |
| code-lcb-3733 | 0.114005 | 0.109009 | 0.956 |
| code-lcb-abc390_c | 0.033492 | 0.037574 | 1.122 |
| know-mmlupro-10359 | 0.007280 | 0.007899 | 1.085 |
| know-mmlupro-1706 | 0.006881 | 0.014584 | 2.119 |
| know-mmlupro-8263 | 0.004478 | 0.006082 | 1.358 |
| long-chain-10-0 | 0.080930 | 0.077222 | 0.954 |
| long-lb2-…497 | 0.108268 | 0.112621 | 1.040 |
| long-needle-single-S-0 | 0.030845 | 0.013000 | 0.421 |
| office-self-budget-0 | 0.038970 | 0.041058 | 1.054 |
| office-self-calendar-0 | 0.023639 | 0.025674 | 1.086 |
| office-self-config-0 | 0.018061 | 0.028760 | 1.592 |

Median ratio **1.069**, mean **1.125**, Stable more expensive on **8/12** tasks,
while the ratio of totals is **0.9943**. Three long-context tasks
(code-lcb-3733, long-lb2, long-chain-10-0) carry 60.7% of PTC cost and all three
are ≈0.95–1.04, so they flatten the aggregate. Reporting only the ratio of totals
hides both the spread and the direction on most tasks.

Per-request economics: 0.005154 (PTC) vs 0.005288 (Stable) CNY/request; Stable
spends 0.000248 more per request on output and saves only 0.000174 per request on
cache. Its total is lower only because it used 3 fewer requests. That is a
request-count story, not a prefix story.

## 5. Disagreements with the investigation, ranked

D1. **"Stable's extra bash is mostly probing"** (`06:26`, `00-summary.md:75`)
— contradicted by hand adjudication: +18 bash ≈ +18 mutations, +1 read. The
archive's own regex is the cause (false positives `2>/dev/null`, `awk NR>1`,
`python3 -c`; false negatives Python heredoc writes).

D2. **"想查也无从查" for `present`** (`06:80`, `00-summary:70`) — the
`search_tools` result the model itself printed contained `present` with a
`schemaHash`; `describe_tools` was one call away and ADR §18 permits invoking
undescribed tools. What is unsupported is "no path existed", not "the model chose
not to spend a turn".

D3. **Script 12's probe location is wrong** (`scripts/12_present_call_trace.py:16-18`):
SDK declarations are not in the top-level tool description, so its
"(未在描述里找到 'present: {')" cannot be evidence about declaration availability.
Checked in the correct object: PTC has the `present` declaration, Stable does not.

D4. **Bash write counts are stale/irreproducible**: `06:21-24` says 6/13; the
shipped script yields 7/16; both figures are wrong (true content mutations ≈2/20,
plus 2/1 cleanup-only).

D5. **Internal inconsistencies**: `06:17` says 90 inner calls (actual 91);
`06:23` says PTC "9 write/edit" while `06:12` and the event log say 15.

D6. **The cost explanation is incomplete**: `03-cost-accounting.md` is right that
output + cache-miss dominate spend, but for *this pilot's delta* the operative
facts are (a) cache saving 0.01763 is 93% cancelled by +0.01635 output, and
(b) a one-time cold-start premium of 0.0108 exceeds the 0.00283 delta, so the
steady-state sign is negative for Stable. The archive's "leverage too small" is
directionally right but understates that the reported ratio is order-sensitive.

D7. **Missing mutation channel**: raw `fs` writes inside `run_code` (PTC 13
programs) are invisible to write/edit dispatch metrics; the archive's "stable
rebuilds whole files / ptc edits precisely" framing therefore cannot be inferred
from dispatch counts.

Not disputed: the 3-error inventory, "code error vs parameter error" framing,
the static-scope of the pass/fail results, the peak-window observation, the
data-quality warning about the audit exports, and the L1↔L2 cost identity.

## 6. Minimal next experiments (zero billable model calls)

Each experiment uses only recorded logs, the local mock harness, or the local
runtime, and has a pass/fail criterion.

**E1 — Mutation-channel replay with filesystem diff (settles D1/D7).**
For each of the 24 runs, copy `work/<rid>/work` to a throwaway directory, replay
the recorded dispatches in order (`write`/`edit` directly; `bash` via
`bash -c` in the copy), and diff the tree after each call. Output: per-call
`{arm, task, rid, channel, mutates, files_changed}`. Acceptance: the replayed
mutation set reproduces the final work tree; classifier disagreement <2 calls.
Safety: run only under a throwaway root, strip network from the shell env, and
never replay outside the copy (`rm -rf` calls exist).

**E2 — Error-surface characterization without a model.**
Drive the PTC runtime directly with the three recorded failing programs and with
canonical wrong shapes (`present({files:["x"]})`, `edit` missing `old_string`,
`require('fs')`). Acceptance: every case produces the documented message class and
the message names the fix; record whether the runtime could add a `require` hint
without changing behavior.

**E3 — "Preload write/edit" surface cost, offline.**
Render the Stable SDK with `write`+`edit` promoted to eager (`src/surface.ts:68-82`
and the ADR `§6.1` already contemplate this) and measure chars/tokens added.
Estimate: ~1,112 chars per declaration (26,695 chars / 24 PTC declarations), so
≈+2.2k chars ≈ +580 tokens ≈ 0.000023 CNY/request ≈ 0.0022 CNY over 97 requests —
about 4× cheaper than the observed 2-request Discovery chain (0.0086 CNY).
Acceptance: exact rendered delta and a break-even rule (Discovery chains per task
vs preload cost).

**E4 — Warm vs cold re-pricing.**
Re-price the existing 191 records at peak/off-peak, and separately with the
batch-first request's cold prefix re-priced at the cache rate. Acceptance: four
totals (peak/off-peak × cold/warm) and the ratio for each, so the next stage never
reports a ratio whose sign is set by one cold request.

**E5 — Power/decision analysis from existing per-task ratios.**
Using the 12 paired ratios (median 1.069, mean 1.125, SD from the record), compute
the task-level bootstrap CI of the ratio of totals, the probability of a sign flip
under resampling, and the N needed for the 10% gate at the observed per-task
variance. Acceptance: a written minimum N and a statement of whether 8 reps is
sufficient; no new traffic.

**E6 — Extend the local mock mechanism matrix.**
Add to `uv run --directory eval python -m dsh_bench.runner micro` three cases:
(a) hidden tool named in `search_tools` output but not described, invoked with a
bad shape → expect the recorded error class and that it is counted, not dropped by
the `{write,edit}` denominator; (b) eager-preload variant from E3 (surface size,
no behavior change); (c) a program containing `require(...)` → error class and
whether the message hints `await import`. Acceptance: all cases pass offline and
the new metrics appear in the report.

## 7. Metrics to add (definitions and why)

| Metric | Definition | Fixes |
|---|---|---|
| `mutation_events{channel}` | count of mutations split into `write_edit`, `bash`, `program_fs` (E1 ground truth) | D1, D7 |
| `bash_mutation_share` | mutate-bash / all bash calls | D1 |
| `discovery_requests` / `discovery_tax_cny` | requests from the first `search_tools`/`describe_tools` until the first mutation, and their cost | D6 |
| `error_retries` / `error_retry_tax_cny` | requests after an `isError` dispatch until the next success, with cost | §2 |
| `parameter_error_rate_all_tools` | isError dispatches over **all** dispatched names, not `{write,edit}` | §3.3 |
| `requests_per_task`, `output_tokens_per_request` | request-count and per-request output | D6 |
| `cache_read_per_request` / `prefix_tokens` | billing-unit cache tokens vs system-prompt tokens | §4.1 |
| `cold_start_premium_cny` | uncached prefix on a batch's first request × (miss−hit price) | §4.1 |
| `break_even_output_tokens` | Δcache_cost / output price | §4 |
| `cost_ratio_median`, `share_tasks_stable_cheaper` | per-task ratio distribution beside the ratio of totals | §4.2 |

The archive's two proposals (`edit 使用率`, `整文件重写率`, `06:87`) are kept, but
they must be computed per channel from E1; the `write` dispatch result already
carries `Created file` / `Updated file`, so the rewrite share needs no new traffic.

## 8. Reproduction (read-only, no network)

```sh
# L1 recomputation from proxy records (prices: 0.04 / 2 / 8 CNY per Mtok)
python3 - <<'PY'
import json
for p in ("eval/runs/pilot-main-v2/usage-ptc.jsonl","eval/runs/pilot-main-v2/usage-stable.jsonl"):
    rows=[json.loads(l) for l in open(p)]
    cr=sum(r["cache_read_input_tokens"] for r in rows)
    i=sum(r["input_tokens"] for r in rows); o=sum(r["output_tokens"] for r in rows)
    print(p, len(rows), cr*0.04e-6+i*2e-6+o*8e-6)
PY

# Error inventory (3 events) and prefix identity
python3 - <<'PY'
import json, pathlib
root=pathlib.Path("eval/runs/pilot-main-v2/session-overview/sessions")
for f in sorted(root.glob("*.jsonl")):
    for line in open(f):
        e=json.loads(line); d=e.get("data") or {}
        if e["type"]=="tool/ptc-dispatch" and d.get("isError"):
            print(f.stem, d.get("name"))
        m=(d.get("message") or {}) if e["type"]=="tool/result" else {}
        if m.get("isError"): print(f.stem, "run_code")
PY

# Offline suite that must stay green after any change
npm run build && uv run --directory eval pytest -q
uv run --directory eval python -m dsh_bench.offline_dry_run
```

`scripts/11_error_audit.py`, `scripts/13_system_prompt_check.py`,
`scripts/14_present_usage_compare.py` remain valid; do **not** use
`scripts/12` (wrong object) or `scripts/15`'s regex counts (D4) as evidence.

## 9. Bottom line

1. The 24-run result is internally clean: 191 provider requests, all HTTP 200,
   L1 and L2 agree to the cent, one prefix per arm, three self-healed tool errors.
2. `require` is an actual runtime property (no CommonJS in the async-function
   evaluator) and is undocumented in the prompt; `present` was fully discoverable
   through `search_tools`/`describe_tools`, and the model chose to guess and
   retry. These are different failure classes and should not be merged into a
   single "tool error" count.
3. The "Stable prefers probing bash" explanation is not supported: Stable's extra
   bash is mutating bash, because `write`/`edit` sit behind Discovery. PTC also
   mutates through raw `fs` inside `run_code`, so dispatch counts cannot stand in
   for behavior.
4. The cost delta is a near-exact cancellation of cache saving (0.01763) and extra
   output (0.01635), and it is smaller than the batch's one-time cold-start
   premium (0.0108). Excluding the cold share, Stable is 1.4–1.6% more expensive,
   and the per-task median ratio is 1.069 (8/12 tasks). The pilot does not
   identify a prompt-length cost effect.

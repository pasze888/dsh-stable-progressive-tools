# Billing Reconciliation — Issue #14 Pilot (2026-11-27)

**Status:** independent verification of the cost accounting behind the Pilot decision in
[`docs/evaluations/2026-11-27-pilot.md`](../evaluations/2026-11-27-pilot.md). This report
supersedes that document's billing interpretation: its L1 model result is reproducible, but its
L2/L3 corroboration claims are not.
**Scope:** local-only primary evidence; no new billable model calls were made.
**Sensitive data:** the billing XLSX and the raw audit snapshot contain client IPs, UIDs,
request IDs, and API key IDs. Only aggregates and arithmetic are reproduced here; raw rows
are not published.

## Verdict

1. **The original no-go is invalid as stated; the actual-billing cost verdict is
   inconclusive.** Its L2/L3 support does not exist: L2 is the same usage data as L1, and the only
   L3 export is a 62.23% partial snapshot. The valid 24-run main stage has an L1 list-cost ratio
   **0.994331** (stable/PTC, 0.57% lower; one-sided 95% upper bound **1.091255**), so the
   `<= 0.90` gate is **not met on the L1 model** either. That is a modeled list cost, not billed
   amounts; an actual-billed ratio cannot be computed from the available export. Stage 1 should
   remain unapproved pending a clean, attributable rerun.
2. **L2 audit does not independently corroborate L1.** L1 and L2 are both computed from the same
   per-request provider `usage` tokens (the proxy logs them; the audit returns them). The
   "exact match" is a consistency check, not billing evidence.
3. **The only L3 billing export is a partial, lagging snapshot.** It contains **2,679,637 tokens
   (CNY 1.37340872 catalog)**, while the platform's own `bl usage stats` for the same date returns
   **4,307,126 tokens**, exactly equal to the per-key audit totals. The export was created at
   **18:42:13 CST**, after the last key call at **18:15:23 CST**, yet it contains only **62.23%**
   of the day's metered usage. It is not a complete day's bill.
4. **Billed amounts cannot be allocated specifically to valid `pilot-main-v2` or `micro`.**
   The export granularity is *API key × billing item × day* (6 rows), with no run, task, or
   request dimension. Under a time-ordered settlement decomposition its cost is **invalid pre-Pilot
   L1 1.19038328 + 0.18302544 (18.36% of valid-pilot L1)**; **~86.7% of the bill is the
   invalidated pre-Pilot batch**, and
   the micro runs (18:15) are not shown to be included. The **25.74%** lower stable total in the
   bill is therefore **not** a valid-pilot result; it is dominated by the invalid batch, whose own
   L1 ratio is 0.712442 (28.76% lower).
5. **Voucher correction:** all six rows have a **non-zero coupon deduction** (total
   **CNY 1.3583012244**) and **amount due 0**; the separate `优惠总金额` line is exactly 1.1% of
   each row's catalog price (total **CNY 0.0151074956**). The investigation note that the coupon
   column is all zero is false.

**Do not claim a Stage 1 gate from whole-day totals.** The bill is neither complete nor
separable by arm. The valid-only L1 estimate does not meet the 10% gate, but the actual-billing
verdict is inconclusive. A corrected decision is given in
[Corrected decision](#corrected-decision).

## 1. Evidence used

| Evidence | Role | Handling |
|---|---|---|
| `/home/lz/Downloads/20261127_inference_billing_export_415858e086b0464a8416e177c1c76833.xlsx` | L3 provider billing export; 6 rows, 39 columns; created `2026-11-27T10:42:13Z` (18:42:13 CST) | parsed locally with `zipfile` + XML; only aggregates published |
| `data/audit_all_2026-11-27.json` (investigation archive) | per-call platform audit snapshot: 384 records, 384 unique request IDs, no duplicates, 383 HTTP 200 + 1 HTTP 403 (unrelated qwen key) | raw IP/UID/request IDs withheld |
| `eval/runs/pilot-main-v2/usage-{ptc,stable}.jsonl` | project-owned accounting proxy, 97 + 94 valid main requests | per-run token sums |
| `eval/runs/pilot-main/usage-{ptc,stable}.jsonl` | invalidated pre-Pilot batch, 99 + 84 requests | per-run token sums |
| `eval/runs/pilot-micro-live/usage-{ptc,stable}.jsonl` | live micro smoke, 4 + 5 requests | per-run token sums |
| `eval/runs/pilot-main-v2/pilot-report.json` | frozen L1/statistics/prefix results | numbers cross-checked |
| `eval/runs/pilot-main-v2/l2-audit-reconciliation.json` | prior audit attribution (prior agent) | recomputed and checked |
| `bl usage stats --days 1 --output json` | first-party server-side usage, queried 2026-11-27 ~19:35 CST | direct comparison |
| `bl model list --model deepseek-v4.1-flash-1017 --output json` | first-party price catalog | peak/off-peak prices |
| [Alibaba Cloud Model Studio pricing](https://www.alibabacloud.com/help/en/model-studio/model-pricing) | official peak/off-peak definition | quoted below |

The repo is at commit `33dbec3` ("Finalize Pilot cost no-go under voucher billing (#14)").

## 2. What the billing export actually contains

The export has one sheet, `A1:AL7` (header + 6 data rows), all
`deepseek-v4.1-flash-1017`, `bailian-claude-code-proxy`, `实时推理`, and all `_peak` billing
items. Rows are labeled by key here; full key IDs are withheld.

| Key | Billing item | Usage (ktok) | Unit (CNY/ktok) | Catalog (CNY) | 1.1% discount (CNY) | Coupon (CNY) | Due (CNY) |
|---|---|---:|---:|---:|---:|---:|---:|
| PTC | `input_token_peak` (cache miss) | 153.931 | 0.002 | 0.30786200 | 0.0033864820 | 0.3044755180 | 0 |
| PTC | `input_token_cache_peak` (hit) | 1,431.680 | 0.00004 | 0.05726720 | 0.0006299391 | 0.0566372609 | 0 |
| PTC | `output_token_peak` | 52.877 | 0.008 | 0.42301600 | 0.0046531760 | 0.4183628240 | 0 |
| Stable | `input_token_peak` (cache miss) | 157.830 | 0.002 | 0.31566000 | 0.0034722600 | 0.3121877400 | 0 |
| Stable | `input_token_cache_peak` (hit) | 853.888 | 0.00004 | 0.03415552 | 0.0003757105 | 0.0337798095 | 0 |
| Stable | `output_token_peak` | 29.431 | 0.008 | 0.23544800 | 0.0025899280 | 0.2328580720 | 0 |
| **Total** | | **2,679.637** | | **1.37340872** | **0.0151074956** | **1.3583012244** | **0** |

Arithmetic checks (exact to 8 decimals):

- Every row satisfies `usage × unit = catalog` (e.g. `29.431 × 0.008 = 0.235448`;
  `1431.680 × 0.00004 = 0.0572672`).
- Every `优惠总金额` is exactly **1.100%** of its row catalog:
  `0.235448 × 0.011 = 0.002589928`, etc.
- `catalog - discount - coupon = 0` for every row; **amount due is 0 on all six rows**.
- The voucher therefore covers **98.9%** of the catalog price, and the 1.1% line is a separate
  merchant discount. The earlier investigation note "优惠券抵扣总金额 6 行全为 0" is a column
  misread; the actual coupon total is **CNY 1.3583012244**.

This matters for the gate: net cash is zero on this export, so the only non-zero monetary
measure available is the catalog ("resource cost") column. That is a defensible denominator for
a relative efficiency gate, but it is **not** an actual-billing measure, and the report must say
so explicitly.

## 3. Audit vs server-side usage vs bill

### 3.1 Audit integrity

The snapshot contains 384 records, **384 unique `request_id`s and no duplicates**. 383 are HTTP
200 on the two eval keys; the single 403 is an unrelated `qwen3.8-max` call on a third key
(free-tier exhausted, zero tokens). Per-key audit totals:

| Key | Calls | Cache miss | Cache hit | Output | Total tokens | L1 at peak prices (CNY) |
|---|---:|---:|---:|---:|---:|---:|
| PTC | 200 | 224,505 | 2,246,400 | 82,721 | 2,553,626 | 1.20063400 |
| Stable | 183 | 213,166 | 1,475,200 | 65,134 | 1,753,500 | 1.00641200 |
| **Total** | **383** | **437,671** | **3,721,600** | **147,855** | **4,307,126** | **2.20704600** |

L1 formula: `miss×2 + cache×0.04 + output×8` CNY per million tokens (all calls are peak; see §4).

### 3.2 The decisive comparison

`bl usage stats --days 1 --output json`, queried at **~19:35 CST on 2026-11-27**, returned:

```
successfulCalls: 383
input_token:      437,671
input_token_cache: 3,721,600
output_token:     147,855
total_token:      4,307,126
```

That is **identical, token for token**, to the per-key audit aggregate above. The platform's own
server-side usage meter, the audit log, and the project proxy all agree on the *usage*.

The 18:42 billing export, however, contains only **2,679,637 tokens** and **CNY 1.37340872**
catalog. Coverage of the platform's own metered usage:

| Component | Audit / usage stats | 18:42 bill | Bill / audit |
|---|---:|---:|---:|
| Cache miss | 437,671 | 311,761 | 71.23% |
| Cache hit | 3,721,600 | 2,285,568 | 61.41% |
| Output | 147,855 | 82,308 | 55.67% |
| **Total tokens** | **4,307,126** | **2,679,637** | **62.23%** |
| **Catalog CNY** | **2.20704600** | **1.37340872** | **62.23%** |

Per key, the bill covers **64.16%** of PTC tokens (65.64% of PTC list cost) and **59.38%** of
Stable tokens (58.15% of Stable list cost). The component ratios are **not uniform** (Stable miss
74.0%, Stable cache 57.9%, Stable output 45.2%). A uniform tokenizer or unit conversion would
scale all components by one factor; this pattern instead indicates that **a subset of calls was
settled**, with a task/usage mix different from the day average.

**Conclusion:** the prior note's "audit is ~35% above the bill because of billing-metering
conversion" is false on two counts. First, its own table (2.207046 vs 1.373409) implies **+60.7%**,
not +35%. Second, the audit is not an inflated alternate meter: it equals `bl usage stats`
exactly. The bill is a **lagging/partial settlement snapshot** of the same metered usage.
The export's `docProps/core.xml` creation time is `2026-11-27T10:42:13Z` = 18:42:13 CST, while the
last key call is at 18:15:23 CST; a complete export at 18:42 would have included all 4.307M tokens.
The 18:37 "Tokens usage trend" XLSX (2,607,267 tokens) shows the same lag on the dashboard side.

## 4. Prices and time windows

`bl model list --model deepseek-v4.1-flash-1017` returns four price rows for each token type,
with explicit `timeBand` fields:

| Item | Off-peak (CNY/Mtok) | Peak (CNY/Mtok) |
|---|---:|---:|
| `input_token` (cache miss) | 1 | **2** |
| `input_token_cache` (hit) | 0.02 | **0.04** |
| `output_token` | 4 | **8** |

The official Model Studio pricing page states (English edition): *"Off-peak hours are 22:00 to
8:00 the next day in UTC+8, and all other hours are peak hours, based on the billing time."*
(<https://www.alibabacloud.com/help/en/model-studio/model-pricing>). The 08:00–22:00 CST peak
window is therefore the correct one for these runs.

All valid main-stage runs are in **17:40:02–17:57:48 CST**; micro runs are **18:15:05–18:15:23
CST**. Both are inside 08:00–22:00, so **all calls are peak**, consistent with the six `_peak`
rows and the absence of `_offpeak` rows. No run crosses 22:00.

Peak-price cost of the valid main stage, by component:

| Component | PTC tokens | PTC CNY | PTC share | Stable tokens | Stable CNY | Stable share |
|---|---:|---:|---:|---:|---:|---:|
| Cache miss | 87,609 | 0.17521800 | 35.05% | 86,830 | 0.17366000 | 34.94% |
| Cache hit | 1,031,296 | 0.04125184 | 8.25% | 590,592 | 0.02362368 | 4.75% |
| Output | 35,431 | 0.28344800 | 56.70% | 37,475 | 0.29980000 | 60.31% |
| **Total** | **1,154,336** | **0.49991784** | | **714,897** | **0.49708368** | |

This is the mechanism behind the Pilot's "65% shorter system prompt, 0.57% lower cost": cache
hits are **85.3% / 82.6% of tokens** but only **8.25% / 4.75% of cost**, while output is **56.7% /
60.3% of cost**. Cutting cached prefix text has little leverage; Stable's higher output and lower
cache hit volume offset its shorter prefix. Off-peak pricing would halve the absolute numbers
uniformly, leaving the **ratio** unchanged, so the cost-gate conclusion is time-window invariant.

## 5. Per-key totals and why the bill cannot be allocated

### 5.1 The bill has no run dimension

The export is aggregated at **API key × billing item × day**. There is no run ID, task ID,
session ID, or request ID column. There are exactly six rows. Any statement of the form "the
valid Pilot cost CNY X on this bill" requires an allocation assumption external to the bill.

The only external allocation key available is the audit `start_time` plus the per-key run
windows. That works for **usage**, and it works exactly for the valid groups:

| Group | Window (CST) | PTC calls | Stable calls | Audit = proxy? |
|---|---|---:|---:|---|
| Invalid pre-Pilot `pilot-main` | 17:08:52–17:32:22 | 99 | 83/84 (one ambiguous) | yes, except one call (see §7) |
| Valid `pilot-main-v2` | 17:40:02–17:57:48 | 97 | 94 | **exact** (tokens and calls) |
| `pilot-micro-live` | 18:15:05–18:15:23 | 4 | 5 | **exact** |

The windows are separated by more than seven minutes and runs within a key are sequential, so
the valid attribution is not ambiguous. But this allocation yields **audit tokens**, which can be
priced at list rates; it does **not** yield the billed amount for those tokens, because the bill
itself is partial and cannot be split.

### 5.2 The bill is dominated by the invalid batch

| Scope | PTC CNY | Stable CNY | Stable/PTC | Stable lower |
|---|---:|---:|---:|---:|
| **18:42 bill (partial)** | 0.78814520 | 0.58526352 | **0.742583** | **25.74%** |
| Audit list, full day | 1.20063400 | 1.00641200 | 0.838234 | 16.18% |
| Invalid pre-Pilot only | 0.69513776 | 0.49524552 | **0.712442** | **28.76%** |
| **Valid pilot only** | 0.49991784 | 0.49708368 | **0.994331** | **0.57%** |
| Micro only | 0.00557840 | 0.01307568 | 2.34405 | −134.4% |

Decomposition of the bill's catalog total, **assuming the time-ordered settlement contains the
whole invalid batch** (the earliest traffic, ending 17:32; the snapshot cut is ~17:42–17:44):

| | PTC CNY | Stable CNY | Total CNY |
|---|---:|---:|---:|
| Bill catalog | 0.78814520 | 0.58526352 | 1.37340872 |
| Less invalid pre-Pilot L1 | 0.69513776 | 0.49524552 | 1.19038328 |
| **Residual** | **0.09300744** | **0.09001800** | **0.18302544** |
| Residual as % of valid-pilot L1 | 18.60% | 18.11% | **18.36%** |
| Invalid share of bill | 88.20% | 84.62% | **86.67%** |
| Micro L1 (not shown to be included) | 0.00557840 | 0.01307568 | 0.01865408 |

The residual is **18.4% of the valid-pilot list cost**, and the best time-cut fit places the
snapshot near **17:42–17:44 CST** — only the first two or three valid runs per arm, before the
18:15 micro runs. The component-level fit is imperfect (Stable's billed cache line is 0.3% below
the invalid-batch audit cache, while its miss/output lines are above), so this is an **aggregate
decomposition, not a line-item allocation**. If some invalid calls were also missing from the
snapshot, the invalid share would be lower and the valid residual higher; the time ordering
makes that unlikely, but the export itself cannot prove it. The robust conclusions are:

- **~86.7%** of the bill's cost is the invalidated pre-Pilot batch under this decomposition.
- **~18.4%** of the bill's cost is attributable to the valid window under this decomposition.
- **No micro amount is identifiable** in the bill; the timing evidence places the cutoff before it.
- The whole-day per-key ratio **0.742583** is close to the invalid batch's **0.712442**, not the
  valid pilot's **0.994331**, regardless of the exact residual split.

Therefore the bill's "Stable is 25.74% cheaper" is an artifact of the invalid batch; it is **not**
evidence for or against the valid Pilot's 10% gate. Conversely, the valid Pilot's 0.57% gap is
**not** corroborated by L3 — L3 cannot see it.

### 5.3 Can a different whole-day total rescue a Stage 1 claim?

No. Even if a fresh, fully settled bill eventually reports the full 4.307M tokens (list cost
~2.207 CNY), it will still be aggregated by key × item × day, and it will still contain the
invalid batch plus valid plus micro. The valid share would have to be inferred from audit time
windows, which is a modeled allocation, not an actual invoice line. The Stage 1 criterion
explicitly requires a **corroborating L3 provider CSV >= 10% reduction**; the available export
fails both completeness (62.23%) and separability (86.7% invalid). It cannot decide the gate.

## 6. What the Pilot report got right, and what must be corrected

### Right

- 12/12 graded tasks on both arms; pass delta 0; prefix stability 143/143 = 100%; lexical
  Recall@5 0.99; 97/94 main calls and 4/5 micro calls, all HTTP 200.
- The valid main-stage L1 arithmetic is reproducible: 0.49991784 / 0.49708368, ratio 0.994331,
  one-sided 95% upper bound 1.091255. The 10% gate is not met on this L1 measure.
- The configured prices are the official peak prices, and all valid runs are peak.
- The 65% shorter system prompt did not translate into a 10% cost reduction; §4 shows why.

### Must be corrected

| Current claim | Status | Correction |
|---|---|---|
| "exact Key-level L2 audit corroboration" ([pilot.md:19-20](../evaluations/2026-11-27-pilot.md#L19-L20), [:50](../evaluations/2026-11-27-pilot.md#L50)) | **Invalid as corroboration** | L1 and L2 use the same per-request provider `usage` tokens. Audit confirms calls/status and usage, not billed money. Restate as "audit confirms 97/94 calls, all HTTP 200, and the same token counts"; remove "exact L1 match" as independent evidence. |
| "audit tokens × model price is the actual billing-consumption calculation" ([pilot.md:90](../evaluations/2026-11-27-pilot.md#L90)) | **Unsupported** | Audit/usage tokens are the platform's usage meter (they equal `bl usage stats`), but the only bill export is partial (62.23%) and non-attributable. Usage is not the settled bill in this export. |
| "coupon column all zero" (investigation `03-cost-accounting.md:82`) | **False** | Six of six rows have coupon deductions; total CNY 1.3583012244; due 0. The 1.1% `优惠总金额` is separate. |
| "audit is ~35% above bill due to billing conversion" (investigation `03-cost-accounting.md:33-34`) | **False** | Its own numbers imply +60.7%. The audit equals `bl usage stats` exactly; the bill is a lagging 62.23% snapshot. |
| "whole-day bill shows Stable 25.74% cheaper" (derived from the export) | **Not separable** | 86.7% of the bill is the invalid batch, whose ratio is 28.76%; valid is 0.57%. Do not use for Stage 1. |
| "No separate invoice export is claimed" ([pilot.md:90](../evaluations/2026-11-27-pilot.md#L90)) | **Incomplete** | An export exists but is partial; the report should describe it, its 18:42 snapshot time, and its non-attributability. |

The no-go **as a proven cost failure with L2/L3 corroboration** is invalid. The L1 list-cost
estimate still does not meet the 10% gate, but that is a model result; the actual-billed verdict
is inconclusive because the only L3 export is partial and non-attributable. The correct posture
is to revoke the no-go's evidentiary claim and keep Stage 1 unapproved pending a clean,
attributable rerun — not to claim a Stage 1 pass from the partial bill.

## Corrected decision

> **Corrected decision: the no-go is superseded; the valid Pilot's actual-billing cost verdict
> is inconclusive.** The valid 24-run main stage costs **CNY 0.49991784 (PTC)** versus
> **CNY 0.49708368 (Stable)** at the model's peak list prices, a ratio of **0.994331**
> (one-sided 95% upper bound **1.091255**). That **L1 model** does not meet the frozen `<= 0.90`
> gate, so there is no evidence of a 10% saving. But it is not an actual-billing result: the L2
> audit is the same per-request usage data as L1, and the only L3 export is an 18:42 partial
> snapshot covering 62.23% of the day's metered usage, 86.7% of whose cost is the invalidated
> pre-Pilot batch. The whole-day per-key bill ratio (Stable 25.74% lower) is **not** a valid-Pilot
> result and must not be used to pass or fail the gate. **Stage 1 is not approved** on this
> evidence; a clean, attributable rerun (or a settled per-run bill) is required. The
> voucher-covered amount due is zero; the catalog column, not cash, is the resource-cost
> denominator.

### What would make an L3-backed gate possible

1. Re-export the bill **after settlement** (next day) and verify its total usage equals
   `bl usage stats` for 2026-11-27 (expected 4,307,126 tokens / 383 calls). The 18:42 file
   cannot be treated as final.
2. Obtain **per-run or per-request** billing attribution (provider cost tags, per-key
   per-invocation bill lines, or a provider-side allocation report). The current export's
   key × item × day granularity cannot separate valid from invalid traffic.
3. If only catalog list cost is available, pre-register that the gate denominator is the
   catalog column and that vouchers make cash zero; otherwise the "L3 >= 10%" clause is not
   evaluable.
4. Keep the invalid pre-Pilot batch **out of every gate calculation**. Its L1 is 1.19038328
   (PTC 0.69513776, Stable 0.49524552) and it is not valid evidence.

## 7. Limitations

- **One day, one model, one region, peak only.** All valid runs are 17:40–17:58 CST, well inside
  the peak window. No off-peak sample exists; the ratio is invariant to a uniform price halving,
  but absolute costs are not.
- **The bill cannot be re-exported from the CLI.** No invoice/balance statement was available;
  the 18:42 XLSX is the only L3 file. The `bl usage stats` query is usage, not money.
- **The aggregate decomposition is an inference.** The bill's component mix does not fit a sharp
  time cutoff exactly; the residual (18.4% of valid L1) is a bound, not a per-row allocation.
- **One ambiguous invalid-batch call.** A Stable `pilot-main` request at 17:15:44 has proxy
  tokens `(17,979 input, 0 cache, 0 output)` but an audit record `(16,428 incl. 10,496 cache,
  553 output)`; ~17k tokens, ~1.7% of the invalid Stable group. It does not touch the valid or
  micro groups (those match exactly), but the invalid-batch L1 has a ~1% uncertainty.
- **Time-window attribution is not provider tagging.** It is reliable here because the valid
  groups match audit call-for-call and token-for-token, but it remains an allocation method.
- **The 1.1% `优惠总金额` interpretation is inferred** from exact per-row arithmetic; the export
  does not label its business meaning. The coupon and zero-due facts are explicit columns.
- **Raw data withheld.** The audit snapshot and billing XLSX contain IPs, UIDs, request IDs, and
  key IDs; none are reproduced. Aggregates only.

## 8. Reproduce

```sh
# 1. Price catalog (first-party, no auth)
bl model list --model deepseek-v4.1-flash-1017 --output json

# 2. Server-side usage for the day (first-party, Console auth)
bl usage stats --days 1 --output json

# 3. Parse the billing XLSX without openpyxl
python3 - <<'PY'
import zipfile, re
p = "/home/lz/Downloads/20261127_inference_billing_export_415858e086b0464a8416e177c1c76833.xlsx"
d = zipfile.ZipFile(p).read("xl/worksheets/sheet1.xml").decode()
for row in re.findall(r'<row r="(\d+)">(.*?)</row>', d, re.S):
    print([re.sub(r"<[^>]+>", "", c) for c in re.findall(r"<t>(.*?)</t>", row[1], re.S)][:8])
PY

# 4. Per-run proxy totals and L1 (peak prices 2 / 0.04 / 8 CNY per Mtok)
python3 - <<'PY'
import json, glob
for path in sorted(glob.glob("eval/runs/pilot-*/usage-*.jsonl")):
    rows = [json.loads(l) for l in open(path) if l.strip()]
    miss = sum(r.get("input_tokens", 0) for r in rows)
    cache = sum(r.get("cache_read_input_tokens") or 0 for r in rows)
    out = sum(r.get("output_tokens", 0) for r in rows)
    print(path, len(rows), miss, cache, out, round(miss*2/1e6 + cache*0.04/1e6 + out*8/1e6, 8))
PY
```

The audit aggregation uses `input_tokens - prompt_tokens_details.cached_tokens` for cache miss,
`prompt_tokens_details.cached_tokens` for cache hit, and `output_tokens` for output. Audit
`input_tokens` **includes** the cached tokens (verified by exact equality with
`proxy input + cache_read` for the valid groups).

## 9. Bottom line

- The 18:42 bill is not a final 2026-11-27 bill: **2,679,637 / 4,307,126 tokens = 62.23%**.
- The audit is the platform's usage meter, not an inflated alternate: it equals `bl usage stats`
  exactly (383 calls, 4,307,126 tokens).
- The bill is **86.7% invalid pre-Pilot traffic**; valid pilot is ~18.4% of its cost, micro is
  not identifiable. **No Stage 1 gate from whole-day totals.**
- Valid-pilot L1 ratio **0.994331** (upper 95% **1.091255**) — the 10% gate is **not met on the
  L1 list-cost model**; the actual-billed verdict is inconclusive.
- The no-go is **superseded as a proven cost failure**; Stage 1 remains unapproved pending a
  clean, attributable rerun. The L2 "exact corroboration" and "audit = actual billing" claims are
  withdrawn. The voucher column is non-zero (CNY 1.3583012244), and amount due is 0.

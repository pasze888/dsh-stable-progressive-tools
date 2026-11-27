# Offline deep metrics: exact workspaces, all-tool errors, and provider reasoning (2026-11-27)

Status: zero-spend, read-only analysis of the archived
[pilot-main-v2](../../eval/runs/pilot-main-v2) and
[eager-write-pilot-v2](../../eval/runs/eager-write-pilot-v2) runs. No provider
request, no billable call, no bl call, and no replay of a recorded shell command
was performed. The only tracked files created for this work are
[deep_metrics.py](../../eval/dsh_bench_metrics/deep_metrics.py),
[test_deep_metrics.py](../../eval/tests/test_deep_metrics.py), and this
document.

## 1. Scope and evidence

Primary evidence, all local:

- [eval/runs/pilot-main-v2](../../eval/runs/pilot-main-v2): _map.jsonl,
  results_*.jsonl, usage-*.jsonl, _logs/<rid>/session/**/*.jsonl.zstd,
  _logs/<rid>/work, and per-key audit pages audit-ptc-*.json /
  audit-stable-*.json.
- [eval/runs/eager-write-pilot-v2](../../eval/runs/eager-write-pilot-v2): the
  same artifacts except there are no per-key audit JSON pages for this batch.
- External initial workspaces: DSH_BENCH_DIR=/home/lz/dev/dsh-bench-1.1.0,
  specifically tasks/<task_id>/workspace. Task files were not copied into this
  repository.
- Prior interpretation:
  [pilot-tooling-mechanisms.md](2026-11-27-pilot-tooling-mechanisms.md#L188) and
  [eager-write-retest.md](../evaluations/2026-11-27-eager-write-retest.md#L17).
  The old mechanism.py denominator is
  [DEFAULT_TARGET_TOOLS = write/edit](../../eval/dsh_bench_metrics/mechanism.py#L20).

Run shape: 12 tasks, one repeat, two arms, 24 runs per directory. The pilot has
191 provider requests and the eager retest has 161; both are the same counts
reported in the prior documents. Every proxy record in both directories has HTTP
status 200, and every graded result reports retried: 0. The eager retest reports
11/12 passes per arm; the original pilot reports 12/12.

## 2. Contracts implemented in deep_metrics.py

The module is importable as dsh_bench_metrics.deep_metrics and has a CLI:

    .venv/bin/python -m dsh_bench_metrics.deep_metrics runs <runs_dir> --bench-dir /home/lz/dev/dsh-bench-1.1.0 --out report.json

    .venv/bin/python -m dsh_bench_metrics.deep_metrics compare <original_runs> <eager_runs> --bench-dir /home/lz/dev/dsh-bench-1.1.0 --out compare.json

Public functions include workspace_diff, collect_workspace_diffs,
attribute_mutation_channels, classify_nested_error, collect_dispatch_metrics,
collect_request_diagnostics, align_provider_reasoning, collect_reasoning_metrics,
collect_deep_metrics, compare_deep_metrics, and main.

### 2.1 Workspace diff

[workspace_diff](../../eval/dsh_bench_metrics/deep_metrics.py#L327) walks both
trees with os.scandir, never follows a symlink, hashes every regular file with
SHA-256, and records exact byte sizes. Added, modified, and deleted paths are
reported individually, and content_bytes decomposes into added bytes, deleted
bytes, modified before/after bytes, the absolute modified size delta, and the
net byte change. It never executes a file name, command, or recorded shell line.
The final archive is taken from _logs/<rid>/work, which is where dsh-bench moves
the work directory under keep_workdirs: move.

### 2.2 Dispatch errors

[collect_dispatch_metrics](../../eval/dsh_bench_metrics/deep_metrics.py#L1829)
uses all completed nested tool/ptc-dispatch events with an explicit boolean
isError as the denominator. There is no write/edit-only subset. A nested error is
a parameter_validation only when its recorded content contains explicit
validation wording (for example "invalid arguments", "must be an object",
"expected ... received"); otherwise it is runtime_tool. Interface errors are kept
separate, and an error with no explicit boolean status is unclassified, not
silently valid. Outer method failures are counted from tool/result records whose
message.isError is true and whose call is run_code; those failures are excluded
from the nested denominator.

### 2.3 Cold/warm, cost, retry/recovery, Discovery

[collect_request_diagnostics](../../eval/dsh_bench_metrics/deep_metrics.py#L1835)
prices every proxy request with the frozen peak rates 0.04 / 2.00 / 8.00
CNY/Mtok, with cache-hit, cache-miss, and output components. The first primary
request of each run (tools_len == 1) is classified as cold when
cache_read_input_tokens == 0, otherwise warm. The first-request uncached premium
is (input + cache_creation) * (miss - hit); the cold-start premium is the subset
of that value on cold runs. "Cost excluding first-request premium" re-prices all
first-request uncached input at the hit rate; this is a stated upper-bound
adjustment, not a controlled measurement.

Retry/recovery has two separate statuses. Provider retry is a non-200 proxy
record when one exists, exactly 0 when retried == 0, and unavailable when the
result reports retries but no non-200 record identifies the retried tokens.
Tool-error recovery is a proxy: model requests whose start timestamp lies
between a recorded isError event and the next successful tool event in the same
run. It is not provider retry accounting.

Discovery exposure is always reported as unavailable. The declarations of
search_tools and describe_tools are embedded in the stable system prompt / tool
SDK, and the archived provider token counts cannot separate their declaration
cost from the shorter-prompt difference without a controlled prefix-only
measurement. Only dispatch counts are reported.

### 2.4 Provider reasoning audit

[align_provider_reasoning](../../eval/dsh_bench_metrics/deep_metrics.py#L1517)
aligns per-key audit rows to proxy requests for one arm/rid. It first tries strict
timestamp order. If that fails only because two near-concurrent requests (for
example an auxiliary title request) reached the provider in the opposite order,
it performs a deterministic key-matching pass, with a 10-second skew guard. Every
proxy request must have exactly one audit row and the prompt, output, and
cached-token counts must match exactly; any count or token mismatch raises
AuditAlignmentError. Reasoning tokens come from
output_tokens_details.reasoning_tokens; other output is
output_tokens - reasoning_tokens. Absent reasoning_tokens is treated as zero
reasoning for that request, and the number of such requests is reported
explicitly. Character metrics are counted separately from session
assistant/message events: reasoning text characters, visible text characters,
tool-argument characters, and reasoning blocks.

## 3. Workspace results

Exact aggregate diffs over the 12 runs per arm:

| run directory | arm | added files | modified | deleted | added bytes | deleted bytes | modified bytes before -> after | net bytes |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| pilot-main-v2 | PTC | 14 | 5 | 1 | 7,251 | 4 | 536 -> 5,023 | +11,734 |
| pilot-main-v2 | Stable | 14 | 5 | 1 | 7,151 | 4 | 536 -> 4,260 | +10,871 |
| eager-write-pilot-v2 | PTC | 15 | 5 | 1 | 10,602 | 4 | 536 -> 4,626 | +14,688 |
| eager-write-pilot-v2 | Stable | 14 | 5 | 1 | 7,371 | 4 | 536 -> 5,946 | +12,777 |

The file counts are identical on the original pilot (20 changed paths per arm:
19 non-generated files plus one pyc), but the byte totals differ on individual
tasks. Notable exact pairs:

- code-lcb-3708: both arms added a __pycache__/solution.cpython-314.pyc artifact
  (1,295 bytes PTC, 1,197 Stable) and modified solution.py (113 -> 412 bytes PTC,
  113 -> 396 Stable).
- code-lcb-3733: solution.py grew 106 -> 3,640 (PTC) and 106 -> 2,842 (Stable),
  with no pyc in the original pilot. In the eager retest the PTC run also added a
  3,369-byte pyc, which alone explains most of its higher added-byte total.
- long-chain-10-0: both arms added 195 bytes across six files, modified
  config.json 79 -> 130, and deleted notes/scratch.tmp (4 bytes). Eager Stable
  REPORT.md is 53 bytes versus 7 in the other three runs, explaining its larger
  added-byte total.
- office-self-budget-0: added budget.xlsx, 5,622 / 5,620 bytes in the pilot and
  5,627 / 5,696 bytes in the eager retest.

Excluding generated artifacts, all four arms changed exactly 19 non-generated
files. Added bytes were 5,956 (original PTC), 5,954 (original Stable), 5,962
(eager PTC), and 6,078 (eager Stable). The exact mode still includes the pyc
files; the non-generated view is secondary and explicitly labelled.

### 3.1 Channel attribution is heuristic

[attribute_mutation_channels](../../eval/dsh_bench_metrics/deep_metrics.py#L614)
classifies recorded write/edit dispatches, bash commands matching a mutation
pattern, and run_code programs containing fs write markers. It is labelled
heuristic-textual-no-replay; no command or program is executed. File counts below
are changed-file attributions, so a file can appear in more than one channel:

| run directory | arm | changed | attributed | coverage | write/edit files | bash files | direct-fs files | unattributed |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| pilot-main-v2 | PTC | 20 | 18 | 90% | 9 | 2 | 8 | 2 |
| pilot-main-v2 | Stable | 20 | 17 | 85% | 1 | 15 | 3 | 3 |
| eager-write-pilot-v2 | PTC | 21 | 19 | 90.5% | 16 | 2 | 1 | 2 |
| eager-write-pilot-v2 | Stable | 20 | 17 | 85% | 10 | 1 | 7 | 3 |

Recorded candidate counts (not file attributions) were:

| run directory | arm | write/edit dispatches | bash dispatches | bash mutation candidates | direct-fs program candidates |
|---|---|---:|---:|---:|---:|
| pilot-main-v2 | PTC | 15 | 36 | 4 | 13 |
| pilot-main-v2 | Stable | 1 | 54 | 15 | 3 |
| eager-write-pilot-v2 | PTC | 21 | 61 | 16 | 2 |
| eager-write-pilot-v2 | Stable | 22 | 35 | 3 | 1 |

The attribution shows the expected surface dependence: pilot Stable has one
write/edit dispatch and 15 bash mutation candidates, while pilot PTC has 15
write/edit dispatches and 13 direct-fs program candidates. It also shows the
heuristic's limits: __pycache__ pyc files are unattributed; config.json and
notes/scratch.tmp in long-chain-10-0 are not textually matched on the Stable
side; and eager Stable office-self-budget-0 has four write dispatches and one bash
mutation candidate but its budget.xlsx path is never mentioned, so the changed
file is unattributed. These are exactly the cases where a replay would be
required for ground truth, and a replay is deliberately not performed.

Scale check against the prior hand adjudication
([pilot-tooling-mechanisms.md](2026-11-27-pilot-tooling-mechanisms.md#L161)):
the regex finds 4 pilot PTC bash candidates, versus 2 content-mutating + 2
cleanup-only by hand, and 15 pilot Stable candidates, versus 20 content-mutating
+ 1 cleanup-only by hand. The gap is the expected false-negative rate for Python
heredocs and library saves; the candidate count is not a substitute for the
hand count.

## 4. All-tool dispatch errors

| run directory | arm | nested completed | parameter | runtime/tool | interface | unclassified | parameter rate | any-error rate | outer run_code calls | outer code errors | outer code rate |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| pilot-main-v2 | PTC | 97 | 0 | 0 | 0 | 0 | 0.000% | 0.000% | 73 | 2 | 2.740% |
| pilot-main-v2 | Stable | 91 | 1 | 0 | 0 | 0 | 1.099% | 1.099% | 70 | 0 | 0.000% |
| eager-write-pilot-v2 | PTC | 129 | 0 | 2 | 0 | 0 | 0.000% | 1.550% | 60 | 0 | 0.000% |
| eager-write-pilot-v2 | Stable | 91 | 0 | 0 | 0 | 0 | 0.000% | 0.000% | 53 | 0 | 0.000% |

The original pilot's single parameter error is the recorded present validation
failure in run af4c4cd798c1: Error: invalid arguments: "files[0]" must be an
object. It is 1 of 91 Stable nested dispatches (1.099%), not invisible behind a
write/edit denominator. The old write/edit denominator would have shown 0 of 15
PTC write/edit dispatches and 0 of 1 Stable write dispatch, i.e. a false 100%.
Both PTC outer run_code failures in the pilot are counted separately: 2 of 73
top-level programs (2.740%), with 0 in Stable.

The eager retest has no parameter errors at all. Its two nested errors are read
failures in one PTC run (b8fb213bf7f6, long-chain-10-0):
Error: cannot read "...progress.log": not found and
Error: cannot read "...REPORT.md": not found. Both are runtime/tool errors, 2 of
129 PTC dispatches (1.550%), and neither is a parameter error. The eager Stable
arm has zero nested errors.

Per-tool denominators are emitted in the JSON, so the rate can be recomputed for
any tool, including bash (36/54/61/35 dispatches), read (29/24/32/27), grep
(7/5/7/5), glob (6/3/6/2), write (10/1/21/15), edit (5/0/0/7), present (1/2/1/0),
and the Discovery tools in Stable (one search_tools and one describe_tools in the
pilot).

## 5. Provider reasoning tokens

### 5.1 Alignment

Both pilot audit pages are single-key: the PTC page set has 200 unique rows for
one key, the Stable page set has 183 unique rows for one key. The 24 run windows
contain exactly 97 PTC and 94 Stable requests; rows outside those windows are
other traffic on the same key and are excluded. Per run, the audit-row count must
equal the proxy-request count and every matched row must reproduce prompt,
output, and cached tokens exactly.

| arm | proxy requests | audit rows used | alignment | order repairs | max skew |
|---|---:|---:|---|---:|---:|
| pilot PTC | 97 | 97 | 12/12 greedy reorder | 24 | 6.372 s |
| pilot Stable | 94 | 94 | 11/12 greedy reorder, 1 strict | 22 | 2.669 s |

The reorder is the auxiliary title request running concurrently with the first
main request; provider start-time order can invert relative to proxy start-time
order by a fraction of a second. The 6.372 s maximum is a network/queue delay,
well inside the 10 s guard. A count or token mismatch is a hard failure: the
fixture tests exercise count mismatch, token mismatch, reasoning above output, and
a missing run's audit page.

### 5.2 Token split

The aligned totals reproduce the prior L2 audit sums digit for digit
([pilot-tooling-mechanisms.md](2026-11-27-pilot-tooling-mechanisms.md#L43)):

| arm | input | cache read | output | reasoning (lower bound) | other output | reasoning share | reported / missing |
|---|---:|---:|---:|---:|---:|---:|---:|
| pilot PTC | 1,118,905 | 1,031,296 | 35,431 | 19,160 | 16,271 | 54.08% | 68 / 29 |
| pilot Stable | 677,422 | 590,592 | 37,475 | 20,799 | 16,676 | 55.50% | 67 / 27 |

Stable emitted 1,639 more reasoning tokens and 405 more other output tokens than
PTC, for 2,044 more output tokens total. Reasoning is more than half of output in
both arms, and the two shares differ by only 1.42 percentage points. The 29/27
rows without a reasoning field are all explicit absences; treating them as zero
is reported as a count, not hidden. The reasoning column is therefore a lower
bound, and the JSON also carries reasoning_tokens_complete,
reasoning_tokens_lower_bound, and reasoning_upper_bound_tokens (the output
total). Provider reasoning is unavailable for the eager retest because no
per-key audit pages exist for that directory; the module does not report zero.

Character metrics, computed from session events and independent of the audit:

| run directory | arm | reasoning chars | visible text chars | tool-argument chars | reasoning blocks | chars per reasoning token |
|---|---|---:|---:|---:|---:|---:|
| pilot-main-v2 | PTC | 73,997 | 1,017 | 44,429 | 68 | 3.862 |
| pilot-main-v2 | Stable | 79,856 | 845 | 45,555 | 67 | 3.839 |
| eager-write-pilot-v2 | PTC | 84,509 | 718 | 40,766 | 55 | unavailable |
| eager-write-pilot-v2 | Stable | 93,112 | 1,494 | 37,359 | 45 | unavailable |

The eager Stable character totals match the independent retest report exactly
(79,856 -> 93,112 reasoning characters; 45,555 -> 37,359 tool-argument
characters), which cross-checks the session reader. The reason-token ratio is
stable at 3.84-3.86 characters per reasoning token in the pilot, so the extra
eager Stable reasoning characters are not a tokenizer artifact.

## 6. Cold/warm and cost diagnostics

| arm | cold runs | cold-start premium CNY | first-request cost CNY | first-request uncached premium CNY | cost excluding first-request premium CNY | first-request cache-hit share |
|---|---:|---:|---:|---:|---:|---:|
| pilot PTC | 1 | 0.01774192 | 0.05734944 | 0.03197152 | 0.46794632 | 84.82% |
| pilot Stable | 0 | 0.00000000 | 0.05015224 | 0.02229500 | 0.47478868 | 77.26% |
| eager PTC | 0 | 0.00000000 | 0.04740472 | 0.01473724 | 0.47914132 | 93.00% |
| eager Stable | 0 | 0.00000000 | 0.07224152 | 0.02267132 | 0.49251156 | 79.29% |

The original PTC batch has exactly one fully cold first request (run
855c56dd0e9d, code-lcb-3708): 9,052 uncached input tokens and a 0.017742 CNY
cold premium. The original Stable batch has no fully cold first request: its
first run begins with 640 cache-read tokens and 3,627 uncached input tokens, so
its first-request premium is 0.022295 CNY over all 12 first requests, with a
77.26% first-request cache-hit share. This asymmetry is why "cold start" must be
reported per arm, not assumed one per batch. The eager PTC first request is
already warm at 8,832 cache-read tokens; eager Stable's is 640.

The first-request adjustment changes the sign of the pilot comparison and widens the eager gap. All-in list cost
strongly favors Stable in the pilot (0.49708368 versus 0.49991784) and favors PTC
in the eager retest (0.51518288 versus 0.49387856). After re-pricing only the
first-request uncached input at the cache-hit rate, Stable/PTC is 1.014622 in the
pilot and 1.027905 in the eager retest, i.e. Stable is 1.46% / 2.79% more
expensive in this steady-state view. This agrees in direction and magnitude with
the prior report's 1.4-1.6% steady-state estimate, which used a different
partial-prefix decomposition
([pilot-tooling-mechanisms.md](2026-11-27-pilot-tooling-mechanisms.md#L232)). The
exact all-in totals remain the declared cost denominator; the steady-state row is
a diagnostic, not a replacement.

Cost components:

| arm | total CNY | cache hit | cache miss | output | per request | per pass |
|---|---:|---:|---:|---:|---:|---:|
| pilot PTC | 0.49991784 | 0.04125184 | 0.17521800 | 0.28344800 | 0.005153792 | 0.04165982 |
| pilot Stable | 0.49708368 | 0.02362368 | 0.17366000 | 0.29980000 | 0.005288124 | 0.04142364 |
| eager PTC | 0.49387856 | 0.03654656 | 0.16625200 | 0.29108000 | 0.005879507 | 0.044898051 |
| eager Stable | 0.51518288 | 0.02329088 | 0.19377200 | 0.29812000 | 0.006690687 | 0.046834807 |

Per-pass cost uses 12 passes in the pilot and 11 in the eager retest. Stable's
pilot total is lower only because 3 fewer requests outweigh a higher per-request
cost (0.005288 versus 0.005154); this is a request-count story, as the prior
report concluded.

## 7. Retry and recovery

| arm | reported provider retries | non-200 proxy records | recovery requests | recovery output tokens | recovery output cost CNY |
|---|---:|---:|---:|---:|---:|
| pilot PTC | 0 | 0 | 2 | 693 | 0.00554400 |
| pilot Stable | 0 | 0 | 0 | 0 | 0.00000000 |
| eager PTC | 0 | 0 | 0 | 0 | 0.00000000 |
| eager Stable | 0 | 0 | 0 | 0 | 0.00000000 |

All 191 pilot and 161 eager proxy records are HTTP 200 and all graded results
report zero retries, so provider retry cost is exactly zero, not missing. The only
nonzero recovery proxy is pilot PTC: the two outer run_code failures in
ec9ddd0d5089 and 57dc3fc9b52a are followed by one model request each before the
next successful tool event, accounting for 283 + 410 = 693 output tokens and
0.00226400 + 0.00328000 = 0.00554400 CNY of output-token cost. The Stable present validation error was
caught inside the same program and retried without a new model request, so its
recovery proxy is zero; the eager read errors behave the same way. This is a
useful distinction: a recorded tool error does not imply a paid recovery turn.

## 8. Discovery exposure

| run directory | PTC search/describe | Stable search/describe | exposure cost |
|---|---:|---:|---|
| pilot-main-v2 | 0 / 0 | 1 / 1 | unavailable |
| eager-write-pilot-v2 | 0 / 0 | 0 / 0 | unavailable |

The dispatch counts are exact and go into the per-run records, but the exposure
cost is not honestly identifiable from these artifacts. The stable system prompt
and tool SDK include the two declarations; aggregate provider input tokens cannot
separate their cost from the 20,444-character prompt reduction between the arms,
and there is no controlled prefix-only measurement. The module reports
status: unavailable with that reason rather than estimating a number. This is
deliberately stricter than the prior report's step-level Discovery dispatch cost
(0.003939 + 0.004624 CNY), which prices model turns that used Discovery, not the
always-on exposure.

## 9. Per-task and original/eager comparison

Per-task list cost, pass, and request counts:

| task | original PTC | original Stable | ratio S/P | eager PTC | eager Stable | ratio S/P | original pass P/S | eager pass P/S |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| code-lcb-3708 | 0.033070 | 0.023602 | 0.714 | 0.010853 | 0.017515 | 1.614 | 1/1 | 1/1 |
| code-lcb-3733 | 0.114005 | 0.109009 | 0.956 | 0.123638 | 0.172053 | 1.392 | 1/1 | 1/1 |
| code-lcb-abc390_c | 0.033492 | 0.037574 | 1.122 | 0.024865 | 0.015000 | 0.603 | 1/1 | 1/1 |
| know-mmlupro-10359 | 0.007280 | 0.007899 | 1.085 | 0.004622 | 0.006131 | 1.326 | 1/1 | 1/1 |
| know-mmlupro-1706 | 0.006881 | 0.014584 | 2.119 | 0.007391 | 0.041955 | 5.677 | 1/1 | 1/1 |
| know-mmlupro-8263 | 0.004478 | 0.006082 | 1.358 | 0.004263 | 0.003667 | 0.860 | 1/1 | 1/1 |
| long-chain-10-0 | 0.080930 | 0.077222 | 0.954 | 0.079534 | 0.033266 | 0.418 | 1/1 | 1/0 |
| long-lb2-66ebc95f5a08c7b9b35df497 | 0.108268 | 0.112621 | 1.040 | 0.136120 | 0.119282 | 0.876 | 1/1 | 0/1 |
| long-needle-single-S-0 | 0.030845 | 0.013000 | 0.421 | 0.019526 | 0.026833 | 1.374 | 1/1 | 1/1 |
| office-self-budget-0 | 0.038970 | 0.041058 | 1.054 | 0.045480 | 0.048257 | 1.061 | 1/1 | 1/1 |
| office-self-calendar-0 | 0.023639 | 0.025674 | 1.086 | 0.025364 | 0.016625 | 0.655 | 1/1 | 1/1 |
| office-self-config-0 | 0.018061 | 0.028760 | 1.592 | 0.012224 | 0.014598 | 1.194 | 1/1 | 1/1 |
| total | 0.499918 | 0.497084 | 0.994 | 0.493879 | 0.515183 | 1.043 | 12/12 | 11/12 each |

The eager failures are discordant: PTC failed
long-lb2-66ebc95f5a08c7b9b35df497 and Stable failed long-chain-10-0. The aggregate
pass count is therefore not a paired task swap; it is one failure per arm on
different tasks. The eager retest report already records McNemar 1/1 and the
failed 5pp gate
([eager-write-retest.md](../evaluations/2026-11-27-eager-write-retest.md#L27)).
The comparison object reports status: partial with missing: [eager.reasoning],
and the reasoning-token deltas are null, not zero.

Original -> eager descriptive deltas:

| arm | cost delta CNY | cost ratio eager/original | request delta | output-token delta | pass delta |
|---|---:|---:|---:|---:|---:|
| PTC | -0.00603928 | 0.987919 | -13 | +954 | -1 task |
| Stable | +0.01809920 | 1.036411 | -17 | -210 | -1 task |

The original Stable -> eager Stable cost increase is +3.641%, while the PTC arm
(not treated) moved -1.208%; the difference is not isolated to the Eager
declarations. Original Stable reasoning characters rose 79,856 -> 93,112
(+13,256), tool-argument characters fell 45,555 -> 37,359 (-8,196), and visible
text rose 845 -> 1,494 (+649). The PTC arm moved in the same broad directions,
which is the run-to-run content variance the retest report warned about.

Task ratios: original pilot median 1.069 and Stable cheaper on 4/12 tasks; eager
retest median 1.128 and Stable cheaper on 5/12 tasks. The eager know-mmlupro-1706
ratio of 5.677 is the main outlier (Stable 3,910 output tokens versus PTC 450).
The pilot ratio of totals 0.994 hides this spread, which is why the module emits
task summaries rather than only arm totals.

## 10. What this changes

1. The all-tool error denominator is now legitimate. The one real parameter error
   in the pilot (present, 1.099% of Stable dispatches) is visible, and the two
   PTC outer run_code code failures (2.740%) are separate rather than folded into
   a tool-parameter rate. The eager PTC read failures are runtime/tool errors
   (1.550%), not parameter errors. The existing mechanism.py is unchanged; this
   module is the all-tool view and does not replace its write/edit diagnostic.
2. Provider reasoning is now measured, not inferred from characters. The pilot's
   19,160 / 20,799 reasoning tokens account for 54.08% / 55.50% of output; the
   remaining output is 16,271 / 16,676 tokens. The aligned audit totals reproduce
   the prior L2 input/cache/output sums exactly, so the split is anchored to
   provider accounting.
3. Cold-start treatment matters. The original PTC batch pays one fully cold first
   request (0.017742 CNY premium); the original Stable batch has none. Re-pricing
   first-request uncached input at the hit rate reverses the all-in result from
   "Stable 0.57% cheaper" to "Stable 1.46% more expensive", within the prior
   1.4-1.6% steady-state estimate. The eager retest is 2.79% more expensive in the
   same view.
4. Recovery cost is not the same as error count. Pilot PTC's 2 outer code errors
   cost 693 output tokens / 0.005544 CNY in recovery; Stable's one validation
   error cost zero additional model requests because the program caught and
   retried it. The eager read errors also recovered inside the same program.
5. Discovery exposure remains unestimated. Dispatch counts are 1 search +
   1 describe for pilot Stable and zero elsewhere; no exposure number is
   defensible from these files.

## 11. Limitations

- Workspace metrics prove final file content, not the channel or command that
  produced it. The exact mode includes __pycache__ artifacts; the non-generated
  breakdown is secondary. Files created and deleted during a run leave no trace.
- Channel attribution is textual and heuristic. It cannot prove that a matched
  bash command changed a file, and it misses paths referenced only through
  variables, loops, or library save calls. The eager Stable budget.xlsx case is a
  concrete miss. No replay is performed, by design; replaying recorded rm -rf and
  editor commands would be unsafe.
- Parameter errors require explicit validation wording in the recorded content.
  An error whose message is generic stays runtime_tool or unclassified; this is
  conservative, not a semantic correctness measure.
- Outer run_code failures are counted from the outer tool result. A program that
  throws but is caught inside the program is not an outer error; a nested dispatch
  error is not an outer error. The two layers are intentionally separate.
- Provider reasoning alignment is only as good as the audit pages. It fails closed
  on count or token mismatch; it treats absent reasoning as zero and counts those
  requests. The pilot's maximum pairing skew is 6.372 s; the guard is 10 s. The
  audit pages contain 200/183 unique rows, of which only the 97/94 in the run
  windows are used; rows outside the windows are other key traffic.
- The eager retest has no audit pages, so its provider reasoning and
  reasoning-token character ratio are unavailable, not zero. Its character
  metrics remain available.
- Retry/recovery is a proxy over request start timestamps between a recorded
  error and the next success. It is not provider retry accounting. All observed
  provider records are HTTP 200 and all results report zero retries, so the
  provider-retry component is exactly zero in these batches.
- Cold/warm uses cache_read_input_tokens == 0 as the cold definition. The original
  Stable first request is partially warm (640 cache-read tokens), so it is not
  counted as a cold run; the first-request premium column is the symmetric
  measure. "Cost excluding first-request premium" is a diagnostic upper-bound
  adjustment, not a controlled estimate.
- This is a 12-task, one-repeat, descriptive comparison. It does not establish a
  population effect, and the PTC arm in the original/eager comparison is a
  run-to-run variation check, not a treatment arm.
- The module reads only local files and provides no protection against a
  malicious workspace tree beyond not following symlinks; it does not execute
  anything from that tree.

## 12. Reproduction and tests

The focused suite has 25 tests, all passing:

    cd eval
    .venv/bin/python -m pytest -q tests/test_deep_metrics.py
    # 25 passed

The complete existing eval suite also passes (69 tests, 25.66 s at the last run):

    .venv/bin/python -m pytest -q

The analyses behind this document:

    cd eval
    .venv/bin/python -m dsh_bench_metrics.deep_metrics runs runs/pilot-main-v2 --bench-dir /home/lz/dev/dsh-bench-1.1.0 --out /tmp/pilot-deep.json
    .venv/bin/python -m dsh_bench_metrics.deep_metrics runs runs/eager-write-pilot-v2 --bench-dir /home/lz/dev/dsh-bench-1.1.0 --out /tmp/eager-deep.json
    .venv/bin/python -m dsh_bench_metrics.deep_metrics compare runs/pilot-main-v2 runs/eager-write-pilot-v2 --bench-dir /home/lz/dev/dsh-bench-1.1.0 --out /tmp/compare-deep.json

The tests cover exact added/modified/deleted bytes, symlink non-following shell
metacharacter safety, explicit validation vs runtime vs outer code errors,
all-tool denominator, concurrent audit order repair, count and token mismatch
failures, reasoning above output, missing audit as unavailable, partial audit as
failed-closed, empty alignment, missing usage without a recovery crash, cold/warm
premiums, failed-request retry proxy, unavailable retries, channel labelling,
character metrics, per-task summaries, comparison, and CLI success/failure.

## 13. Bottom line

The offline layer is now exact where it can be exact and explicit where it cannot.
The pilot's final workspaces changed 20 paths per arm and ~5.95-5.96 KB of
non-generated added content; the all-tool rate exposes the one present parameter
error at 1.099% and the two PTC outer run_code failures at 2.740%; provider
reasoning is 54.08% / 55.50% of output with 19,160 / 20,799 tokens; and the
pilot's all-in 0.57% Stable saving becomes a 1.46% Stable premium once the
asymmetric first-request uncached input is re-priced. The eager retest has no
audit pages, so its provider reasoning is unavailable, not zero; its character
metrics and costs still allow a descriptive comparison, which shows Stable at
1.043x PTC cost and 11/12 passes per arm on different failed tasks. Discovery
exposure, replay-based channel truth, and provider-retry accounting remain
honestly unavailable from these artifacts.

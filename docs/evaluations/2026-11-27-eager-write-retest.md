# Eager edit/write retest — 2026-11-27

## Design

New isolated preset **stable-ptc-eager-write** with Eager Tools
[read, grep, glob, edit, write]. The original stable-ptc-eval configuration and
results are unchanged. Both arms ran the same 12 tasks × one repeat, AB/BA,
fresh sessions, Bailian deepseek-v4.1-flash-1017, env soft isolation.

The authorized scope was 26 calls. One initial PTC run occurred before a Stable
runner patch-resolution bug selected the new preset ID while retaining the old
preset file, stopping the batch; it is excluded. A corrected fresh
24-run paired batch followed, for 25 total calls. No live micro was run.

## Results

| Metric | Original PTC | Original Stable | Retest PTC | Eager-write Stable |
|---|---:|---:|---:|---:|
| Passed tasks | 12/12 | 12/12 | 11/12 | 11/12 |
| Provider requests | 97 | 94 | 84 | 77 |
| Output tokens (all requests) | 35,431 | 37,475 | 36,385 | 37,265 |
| Uncached input tokens | 87,609 | 86,830 | 83,126 | 96,886 |
| Cache-read tokens | 1,031,296 | 590,592 | 913,664 | 582,272 |
| L1 list cost (CNY) | 0.49991784 | 0.49708368 | 0.49387856 | 0.51518288 |
| System chars | 31,425 | 10,981 | 31,425 | 13,035 |

Retest paired results:

- Pass delta = 0 (both 11/12), but the predeclared 5pp quality gate **fails**:
  lower95 = -0.1667. Failures are discordant: PTC failed long-lb2 while Stable
  passed; Stable failed long-chain-10-0 while PTC passed. McNemar 1/1.
- Cost ratio Stable/PTC = **1.043137**, one-sided 95% upper **1.352646**.
- Median per-task cost ratio = **1.12767**; Stable was cheaper on 5/12 tasks.
- Non-Compaction prefix stability passed; no missing usage.
- This is a list-cost mechanism retest, not a clean L3 billing gate.

## Did Eager write/edit remove interface uncertainty?

**The specific passages disappeared in this run.** The comparison parser found zero
interface-uncertainty tasks in the Eager-write Stable arm (zero in PTC as well),
versus five in original Stable under the same fixed pattern.

Stable session output excluding auxiliary title calls moved from 37,382 to
37,167 tokens, only **215 tokens (0.58%) lower**. Tool-argument characters fell
45,555 → 37,359, but reasoning characters rose 79,856 → 93,112. Retest PTC also
changed substantially, demonstrating run-to-run content variance.

The legal task illustrates why one repeat cannot identify the mechanism:

| Legal task | Output tokens | Reasoning chars | Interface uncertainty |
|---|---:|---:|---|
| Original PTC | 416 | 1,004 | no |
| Original Stable | 1,234 | 5,176 | yes |
| Retest PTC | 440 | 1,526 | no |
| Eager-write Stable | 3,903 | 17,346 | no |

Eager write/edit removed the tool-uncertainty passage, but legal reasoning grew
far more in the opposite direction. The prior “all extra output is interface
uncertainty” hypothesis is therefore not supported.

## Interpretation

1. Eager declarations removed the observed uncertainty passages in this run,
   consistent with reducing discoverability uncertainty; one repeat does not
   establish a general solution.
2. They did **not** produce a meaningful aggregate output-token saving in this
   one-repeat retest.
3. Original-Stable → Eager-Stable uncached input rose descriptively by 10,056,
   but this is cross-run, not a controlled effect (PTC moved -4,483). In the
   controlled retest pair, Stable had 13,760 more uncached input tokens and
   higher list cost; neither difference isolates Eager declarations as cause.
4. The new paired data do not support a 10% cost reduction. They also show that
   repeated PTC/Stable content reasoning is variable; at least three pre-planned
   repeats are needed to estimate the interface effect rather than infer it from
   a single legal or office example.

Raw generated metrics: eval/runs/eager-write-pilot-v2/comparison.json
(gitignored). Reproduce with dsh_bench.compare_variants.

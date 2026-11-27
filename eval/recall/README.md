# Production Search Recall@5

This directory contains the frozen, zero-billable-call recall suite for issue #13 deliverable 1.

## Catalog provenance

- **Preset:** `stable-ptc-eval` from the repository production `cordis.patch.yml`.
- **Runtime:** installed DeepSeek Harness **0.2.2-rc.2**, Linux, with the preset's production plugin configuration (including disabled web plugin tools; `web_search` and `web_fetch` remain preset tools).
- **Extraction:** a real offline `DeepSeekHarness` composed the production preset against a local scripted model endpoint. `run_code` paged through `search_tools({ query: "*" })`, then passed every returned name to `describe_tools`. The resulting 32 live names and full descriptions were frozen in `production-search-recall-v1.json`. No fixture-only tools, external Provider, or billable model call was used.
- **Frozen catalog SHA-256:** `2ce2fc5b4ceefdd937f9e2fce481a37f9897bbe709b85410bce9cded0f6ec7cf` over the compact JSON catalog array.
- **Dataset:** exactly 100 unique labelled queries (63 English, 37 Chinese; 17 synonym, 7 confusable, 13 multi-tool). The Vitest suite freezes the complete production name list and coverage counts so fixture substitution or silent catalog drift fails loudly.

## Metrics and current result

`evaluateProductionSearchRecall` calls the public `evaluateSearchRecall` seam for raw lexical ranking. It independently reproduces `zeroMatch: "catalog"` only when lexical ranking returns zero results, matching `src/host.ts`. Both scores are macro-averaged per-query Recall@5; each missing label in a multi-tool query contributes fractionally.

Current deterministic result:

| Ranking | Recall@5 | Explicit misses |
| --- | ---: | --- |
| Raw lexical | **0.99** | `q085`: `read`; `q086`: `write` |
| `zeroMatch:catalog` | **0.99** | `q085`: `read`; `q086`: `write` |

The hard CI gate applies only to raw lexical ranking: **score >= 0.97**. Fallback is reported separately and is never allowed to conceal a raw miss.

## Run

```sh
npx vitest run tests/production-search-recall.test.ts --reporter=verbose
```

The test emits one JSON object containing both scores and both miss lists. Evaluation is entirely local and deterministic.

import { rankCatalog } from '../../src/discovery.ts'
import { evaluateSearchRecall, type LabelledSearchDataset } from '../../src/search-recall.ts'

export interface RecallResult {
  score: number
  misses: { queryId: string; relevant: string[] }[]
}

/** Reproduce the host's zeroMatch:catalog behavior without hiding raw lexical misses. */
export function evaluateProductionSearchRecall(dataset: LabelledSearchDataset): {
  raw: RecallResult
  fallback: RecallResult
} {
  const raw = evaluateSearchRecall(dataset)
  let total = 0
  const misses: RecallResult['misses'] = []
  for (const labelled of dataset.queries) {
    const lexical = rankCatalog(dataset.catalog, {
      query: labelled.query,
      ...labelled.namespace === undefined ? {} : { namespace: labelled.namespace },
    })
    // This deliberately ignores namespace on zero matches, exactly like src/host.ts.
    const top = (lexical.length > 0 ? lexical : [...dataset.catalog]
      .sort((left, right) => left.name < right.name ? -1 : left.name > right.name ? 1 : 0))
      .slice(0, 5).map(tool => tool.name)
    const missing = labelled.relevant.filter(name => !top.includes(name))
    if (missing.length > 0) misses.push({ queryId: labelled.id, relevant: missing })
    total += (labelled.relevant.length - missing.length) / labelled.relevant.length
  }
  return { raw, fallback: { score: total / dataset.queries.length, misses } }
}

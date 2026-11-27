import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { evaluateProductionSearchRecall } from '../eval/recall/evaluate.ts'
import type { LabelledSearchDataset } from '../src/search-recall.ts'

const productionDataset = JSON.parse(await readFile(fileURLToPath(
  new URL('../eval/recall/production-search-recall-v1.json', import.meta.url),
), 'utf8')) as Omit<LabelledSearchDataset, 'queries'> & {
  queries: (LabelledSearchDataset['queries'][number] & { language: 'en' | 'zh'; categories: string[] })[]
}

describe('production Search Recall@5 evaluation', () => {
  it('separates raw lexical misses from zeroMatch catalog fallback', () => {
    const dataset: LabelledSearchDataset = {
      version: 1,
      catalog: [
        { name: 'alpha', description: 'read text files' },
        { name: 'beta', description: 'search the web' },
        { name: 'gamma', description: 'run shell commands' },
      ],
      queries: [
        { id: 'direct', query: 'read', relevant: ['alpha'] },
        { id: 'zero-match', query: 'nonexistent vocabulary', relevant: ['alpha'] },
      ],
    }

    expect(evaluateProductionSearchRecall(dataset)).toEqual({
      raw: { score: 0.5, misses: [{ queryId: 'zero-match', relevant: ['alpha'] }] },
      fallback: { score: 1, misses: [] },
    })
  })

  it('freezes exactly 100 bilingual production-catalog queries with adversarial intents', () => {
    expect(productionDataset.queries).toHaveLength(100)
    expect(new Set(productionDataset.queries.map(query => query.id)).size).toBe(100)
    expect(productionDataset.catalog.map(tool => tool.name)).toEqual([
      'ask_user_question', 'bash', 'create_goal', 'edit', 'get_goal', 'glob', 'grep',
      'job_kill', 'job_list', 'job_output', 'list_agents', 'list_subagent_models',
      'plugin_manager', 'present', 'read', 'read_image', 'schedule_create', 'schedule_edit',
      'schedule_list', 'schedule_view', 'send_message', 'skill', 'subagent', 'subagent_fork',
      'todo_write', 'update_goal', 'wait_agent', 'web_fetch', 'web_search', 'workflow',
      'working_directory', 'write',
    ])
    expect(productionDataset.queries.filter(query => query.language === 'zh').length).toBeGreaterThanOrEqual(30)
    expect(productionDataset.queries.filter(query => query.categories.includes('synonym')).length).toBeGreaterThanOrEqual(15)
    expect(productionDataset.queries.filter(query => query.categories.includes('confusable')).length).toBeGreaterThanOrEqual(7)
    expect(productionDataset.queries.filter(query => query.categories.includes('multi-tool')).length).toBeGreaterThanOrEqual(10)
  })

  it('enforces the frozen raw lexical Recall@5 gate and reports fallback separately', () => {
    const result = evaluateProductionSearchRecall(productionDataset)
    console.info(JSON.stringify({
      dataset: 'stable-ptc-eval-production-search-recall-v1',
      queries: productionDataset.queries.length,
      rawLexicalRecallAt5: result.raw.score,
      zeroMatchCatalogRecallAt5: result.fallback.score,
      rawMisses: result.raw.misses,
      fallbackMisses: result.fallback.misses,
    }))
    expect(result.fallback.score).toBeGreaterThanOrEqual(result.raw.score)
    expect(result.raw.score, JSON.stringify(result.raw.misses)).toBeGreaterThanOrEqual(0.97)
  })
})

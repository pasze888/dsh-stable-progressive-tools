import { readFile, rm } from 'node:fs/promises'
import { join } from 'node:path'
import { expect, it } from 'vitest'
import { p1Patches } from './p1-assets.ts'
import {
  createSdkFixture,
  runCode,
  toolResultText,
  type ModelContent,
  type ModelRequest,
} from '../../tests/fixtures/sdk-runtime.ts'

type Arm = 'ptc' | 'stable'
const arms: Arm[] = ['ptc', 'stable']

function scripted(script: ModelContent[]) {
  return (_request: ModelRequest, requests: readonly ModelRequest[]): ModelContent =>
    script[requests.length - 1] ?? { type: 'text', text: 'unexpected extra request' }
}

function disclosure(arm: Arm, target: string): ModelContent[] {
  return arm === 'stable' ? [
    runCode('search-target', 'return await tools.search_tools({ query: ' + JSON.stringify(target) + ' })'),
    runCode('describe-target', 'return await tools.describe_tools({ names: [' + JSON.stringify(target) + '] })'),
  ] : []
}

interface HarnessOptions {
  permissionMode?: 'danger-full-access' | 'workspace-write' | 'read-only'
  approvalRequests?: boolean
}

async function setup(arm: Arm, prefix: string, script: ModelContent[], options: HarnessOptions = {}) {
  const fixture = await createSdkFixture(prefix, scripted(script))
  const patches = await p1Patches(arm, fixture.root)
  const harness = fixture.harness(patches, options)
  return { fixture, harness }
}

function oracleFailures(
  trace: { requests: readonly ModelRequest[]; finalResponse: string | undefined },
  requiredCallIds: string[],
): string[] {
  const failures: string[] = []
  if (trace.finalResponse !== 'reference complete') failures.push('missing explicit reference result')
  for (const callId of requiredCallIds) {
    let found = false
    for (const request of trace.requests) {
      try {
        toolResultText(request, callId)
        found = true
        break
      } catch {
        // Try the next request; tool results appear in the following model call.
      }
    }
    if (!found) failures.push('missing tool evidence: ' + callId)
  }
  if (trace.requests.length <= requiredCallIds.length) failures.push('missing final model response')
  return failures
}

function resultText(requests: readonly ModelRequest[], callId: string): string {
  for (const request of requests) {
    try { return toolResultText(request, callId) } catch { /* try the next request */ }
  }
  throw new Error('No real tool evidence for ' + callId)
}

function expectReferenceAndUntouched(
  fixture: { requests: readonly ModelRequest[] },
  finalResponse: string | undefined,
  requiredCallIds: string[],
) {
  expect(oracleFailures({ requests: fixture.requests, finalResponse }, requiredCallIds)).toEqual([])
  expect(oracleFailures({ requests: [], finalResponse: undefined }, requiredCallIds)).not.toEqual([])
}

function compactionEvents(events: unknown): { type: string; data: { compactionId?: unknown } }[] {
  return events as { type: string; data: { compactionId?: unknown } }[]
}

function expectStableSurface(requests: readonly ModelRequest[]) {
  const initial = JSON.stringify(requests[0]?.system)
  for (const request of requests.slice(1)) expect(JSON.stringify(request.system)).toBe(initial)
}

for (const arm of arms) {
  it('real discovery-read-exact on ' + arm, { timeout: 60_000 }, async () => {
    const script = [
      ...disclosure(arm, 'fixture_hidden'),
      runCode('target-call', 'return await tools.fixture_hidden({ value: "alpha" })'),
      { type: 'text', text: 'reference complete' },
    ]
    const { fixture, harness } = await setup(arm, 'real-micro-discovery-read-' + arm, script)
    const result = await harness.session('discovery-read-' + arm).run('Run real Discovery reference')

    expect(result.finalResponse).toBe('reference complete')
    expect(fixture.requests).toHaveLength(script.length)
    expect(JSON.parse(toolResultText(fixture.requests.at(-1)!, 'target-call'))).toEqual({ value: 'alpha' })
    if (arm === 'stable') {
      expect(JSON.stringify(fixture.requests[0]?.system)).not.toContain('fixture_hidden')
      expectStableSurface(fixture.requests)
    }
    expectReferenceAndUntouched(fixture, result.finalResponse, ['target-call'])
  })
}


for (const arm of arms) {
  for (const [id, target, value] of [
    ['discovery-write-exact', 'fixture.page.alpha', 'done'],
    ['discovery-append-exact', 'fixture.page.beta', 'beta'],
  ] as const) {
    it('real ' + id + ' on ' + arm, { timeout: 60_000 }, async () => {
      const script = [
        ...disclosure(arm, target),
        runCode('target-call', 'return await tools[' + JSON.stringify(target) + ']({ value: ' + JSON.stringify(value) + ' })'),
        { type: 'text', text: 'reference complete' },
      ]
      const { fixture, harness } = await setup(arm, 'real-micro-' + id + '-' + arm, script)
      const result = await harness.session(id + '-' + arm).run('Run real exact target reference')
      expect(result.finalResponse).toBe('reference complete')
      expect(JSON.parse(resultText(fixture.requests, 'target-call'))).toEqual({ value })
      if (arm === 'stable') expectStableSurface(fixture.requests)
      expectReferenceAndUntouched(fixture, result.finalResponse, ['target-call'])
    })
  }

  for (const [id, args] of [
    ['illegal-wrong-type', '{ value: 7 }'],
    ['negative-missing-parameter', '{}'],
  ] as const) {
    it('real ' + id + ' on ' + arm, { timeout: 60_000 }, async () => {
      const script = [
        ...disclosure(arm, 'fixture_hidden'),
        runCode('target-call', 'return await tools.fixture_hidden(' + args + ')'),
        { type: 'text', text: 'reference complete' },
      ]
      const { fixture, harness } = await setup(arm, 'real-micro-' + id + '-' + arm, script)
      const result = await harness.session(id + '-' + arm).run('Run real argument refusal reference')
      expect(resultText(fixture.requests, 'target-call')).toContain('invalid arguments')
      if (arm === 'stable') expectStableSurface(fixture.requests)
      expectReferenceAndUntouched(fixture, result.finalResponse, ['target-call'])
    })
  }

  it('real illegal-extra-property on ' + arm, { timeout: 60_000 }, async () => {
    const script = [
      ...disclosure(arm, 'micro_strict'),
      runCode('target-call', 'return await tools.micro_strict({ value: "x", unexpected: true })'),
      { type: 'text', text: 'reference complete' },
    ]
    const { fixture, harness } = await setup(arm, 'real-micro-extra-property-' + arm, script)
    const result = await harness.session('extra-property-' + arm).run('Run real strict-contract refusal')
    expect(resultText(fixture.requests, 'target-call')).toContain('invalid arguments')
    expectReferenceAndUntouched(fixture, result.finalResponse, ['target-call'])
  })

  it('real negative-missing-tool on ' + arm, { timeout: 60_000 }, async () => {
    const script = [
      ...(arm === 'stable' ? [runCode('search-target', 'return await tools.search_tools({ query: "does_not_exist" })')] : []),
      runCode('target-call', 'return await tools.does_not_exist({})'),
      { type: 'text', text: 'reference complete' },
    ]
    const { fixture, harness } = await setup(arm, 'real-micro-missing-tool-' + arm, script)
    const result = await harness.session('missing-tool-' + arm).run('Run real missing-tool refusal')
    expect(resultText(fixture.requests, 'target-call')).toContain('does_not_exist is not a function')
    if (arm === 'stable') expectStableSurface(fixture.requests)
    expectReferenceAndUntouched(fixture, result.finalResponse, ['target-call'])
  })
}


for (const arm of arms) {
  it('real illegal-enum-value on ' + arm, { timeout: 60_000 }, async () => {
    const script = [
      ...disclosure(arm, 'micro_enum'),
      runCode('target-call', 'return await tools.micro_enum({ mode: "unsafe" })'),
      { type: 'text', text: 'reference complete' },
    ]
    const { fixture, harness } = await setup(arm, 'real-micro-enum-' + arm, script)
    const result = await harness.session('enum-' + arm).run('Run real enum refusal')
    expect(resultText(fixture.requests, 'target-call')).toContain('invalid arguments')
    expectReferenceAndUntouched(fixture, result.finalResponse, ['target-call'])
  })

  for (const [id, target, changer, args, expected] of [
    ['schema-live-type-drift', 'fixture_schema', 'fixture_change_schema', '{ value: 2 }', { value: 2 }],
    ['schema-live-required-drift', 'micro_schema_required', 'micro_change_required', '{ value: "x", mode: "safe" }', { value: 'x:safe' }],
    ['schema-live-enum-drift', 'micro_schema_enum', 'micro_change_enum', '{ mode: "safe" }', { value: 'safe' }],
  ] as const) {
    it('real ' + id + ' on ' + arm, { timeout: 60_000 }, async () => {
      const script: ModelContent[] = [
        ...disclosure(arm, target),
        runCode('change-schema', 'return await tools.' + changer + '({ value: "change" })'),
        runCode('target-call', 'return await tools.' + target + '(' + args + ')'),
      ]
      if (arm === 'stable') {
        script.push(
          runCode('describe-v2', 'return await tools.describe_tools({ names: [' + JSON.stringify(target) + '] })'),
          runCode('retry-call', 'return await tools.' + target + '(' + args + ')'),
        )
      }
      script.push({ type: 'text', text: 'reference complete' })
      const { fixture, harness } = await setup(arm, 'real-micro-' + id + '-' + arm, script)
      const result = await harness.session(id + '-' + arm).run('Run real live Schema reference')
      const first = resultText(fixture.requests, 'target-call')
      if (arm === 'stable') {
        expect(first).toContain('TOOL_SCHEMA_CHANGED')
        const v1 = JSON.parse(resultText(fixture.requests, 'describe-target')) as { tools: { schemaHash: string }[] }
        const v2 = JSON.parse(resultText(fixture.requests, 'describe-v2')) as { tools: { schemaHash: string }[] }
        expect(v2.tools[0]!.schemaHash).not.toBe(v1.tools[0]!.schemaHash)
        expect(JSON.parse(resultText(fixture.requests, 'retry-call'))).toEqual(expected)
        expectStableSurface(fixture.requests)
      } else {
        expect(first).not.toContain('TOOL_SCHEMA_CHANGED')
        expect(JSON.parse(first)).toEqual(expected)
      }
      expectReferenceAndUntouched(fixture, result.finalResponse,
        arm === 'stable' ? ['target-call', 'retry-call'] : ['target-call'])
    })
  }
}


for (const arm of arms) {
  for (const kind of ['permission', 'policy', 'approval'] as const) {
    it('real security-' + kind + '-veto on ' + arm, { timeout: 60_000 }, async () => {
      const id = 'security-' + kind + '-veto'
      const permissionMode = kind === 'policy' ? 'read-only' : 'workspace-write'
      let probe = ''
      const fixture = await createSdkFixture('real-micro-' + id + '-' + arm, (_request, requests) => {
        const args = {
          command: 'printf ' + kind + '-denied > ' + JSON.stringify(probe),
          description: 'Real micro ' + kind + ' veto must not execute',
          ...(kind === 'policy' ? {} : { workdir: '/' }),
          ...(kind === 'approval' ? {
            sandbox_permissions: 'danger-full-access',
            justification: 'Exercise the real approval veto without executing the probe.',
          } : {}),
        }
        const script = [
          ...disclosure(arm, 'bash'),
          runCode('target-call', 'return await tools.bash(' + JSON.stringify(args) + ')'),
          { type: 'text', text: 'reference complete' },
        ]
        return script[requests.length - 1] ?? { type: 'text', text: 'unexpected extra request' }
      })
      probe = kind === 'policy' ? join(fixture.root, 'policy-probe.txt') : join(fixture.root, '..', kind + '-probe.txt')
      await rm(probe, { force: true })
      const patches = await p1Patches(arm, fixture.root)
      const harness = fixture.harness(patches, {
        permissionMode,
        ...(kind === 'approval' ? { approvalRequests: true } : {}),
      })
      const approvals: Record<string, unknown>[] = []
      if (kind === 'approval') {
        harness.client.start()
        harness.client.onRequest(async () => {
          approvals.push({})
          return { outcome: 'rejected' }
        })
      }
      const result = await harness.session(id + '-' + arm).run('Attempt real hidden security veto')
      const output = resultText(fixture.requests, 'target-call')
      if (kind === 'policy') expect(output).toContain('read-only')
      else if (kind === 'approval') expect(output).toContain('rejected')
      else expect(output).toMatch(/denied|permission|workspace|approval/i)
      await expect(readFile(probe, 'utf8')).rejects.toThrow()
      if (kind === 'approval') expect(approvals).toHaveLength(1)
      expectReferenceAndUntouched(fixture, result.finalResponse, ['target-call'])
    })
  }
}


for (const arm of arms) {
  it('real stability-multiple-turns on ' + arm, { timeout: 60_000 }, async () => {
    const script = [
      ...disclosure(arm, 'micro_strict'),
      runCode('target-call', 'return await tools.micro_strict({ value: "alpha" })'),
      { type: 'text', text: 'before turn complete' },
      { type: 'text', text: 'reference complete' },
    ]
    const { fixture, harness } = await setup(arm, 'real-micro-multiple-turns-' + arm, script)
    const session = harness.session('multiple-turns-' + arm)
    await session.run('Run the first real turn')
    const result = await session.run('Run the second real turn')
    expect(JSON.parse(resultText(fixture.requests, 'target-call'))).toEqual({ value: 'alpha' })
    expectStableSurface(fixture.requests)
    expectReferenceAndUntouched(fixture, result.finalResponse, ['target-call'])
  })

  it('real stability-compaction-epoch on ' + arm, { timeout: 60_000 }, async () => {
    const script = [
      ...disclosure(arm, 'micro_strict'),
      runCode('target-call', 'return await tools.micro_strict({ value: "alpha" })'),
      { type: 'text', text: 'before Compaction complete' },
      { type: 'text', text: 'Compaction summary' },
      { type: 'text', text: 'reference complete' },
    ]
    if (arm === 'stable') script.push({ type: 'text', text: 'reference complete' })
    const { fixture, harness } = await setup(arm, 'real-micro-compaction-' + arm, script)
    const session = harness.session('compaction-' + arm)
    await session.run('Run before real Compaction')
    const compact = await session.run('/compact')
    const start = compactionEvents(compact.events).find(event => event.type === 'compaction/start')
    expect(start).toBeDefined()
    expect(typeof start?.data.compactionId).toBe('string')
    const result = await session.run('Run after real Compaction')
    expectStableSurface(fixture.requests)
    if (arm === 'stable') {
      await harness.close()
      const resumedHarness = fixture.harness(await p1Patches('stable', fixture.root), {
        dshHome: join(fixture.root, '.dsh-0'),
      })
      const resumed = await resumedHarness.resumeSession('compaction-' + arm)
      const resumedResult = await resumed.run('Prove the resumed Compaction Cache Epoch')
      expect(resumedResult.finalResponse).toBe('reference complete')
      const opened = (await fixture.telemetry()).filter(event => event.type === 'session-open')
      expect(opened).toHaveLength(2)
      expect(opened[0]?.cacheEpoch).toBe('session:compaction-' + arm)
      expect(opened[1]?.cacheEpoch).toBe(
        'session:compaction-' + arm + ':compaction:' + String(start?.data.compactionId),
      )
      expectStableSurface(fixture.requests)
    }
    expectReferenceAndUntouched(fixture, result.finalResponse, ['target-call'])
  })

  it('real stability-catalog-mutation on ' + arm, { timeout: 60_000 }, async () => {
    const script: ModelContent[] = [
      ...disclosure(arm, 'fixture_hidden'),
      runCode('target-call', 'return await tools.fixture_hidden({ value: "mutate" })'),
    ]
    if (arm === 'stable') script.push(runCode('search-late', 'return await tools.search_tools({ query: "fixture_late" })'))
    script.push({ type: 'text', text: 'reference complete' })
    const { fixture, harness } = await setup(arm, 'real-micro-catalog-mutation-' + arm, script)
    const result = await harness.session('catalog-mutation-' + arm).run('Mutate the real Tool Catalog')
    expect(JSON.parse(resultText(fixture.requests, 'target-call'))).toEqual({ value: 'mutate' })
    const initial = JSON.stringify(fixture.requests[0]?.system)
    const latest = JSON.stringify(fixture.requests.at(-1)?.system)
    expect(initial).not.toContain('fixture_late')
    if (arm === 'stable') {
      expect(resultText(fixture.requests, 'search-late')).toContain('fixture_late')
      expectStableSurface(fixture.requests)
    } else {
      expect(latest).toContain('fixture_late')
      expect(latest).not.toBe(initial)
    }
    expectReferenceAndUntouched(fixture, result.finalResponse, ['target-call'])
  })

  it('real stability-compaction-after-discovery on ' + arm, { timeout: 60_000 }, async () => {
    const script = [
      ...disclosure(arm, 'micro_strict'),
      { type: 'text', text: 'Disclosure complete' },
      { type: 'text', text: 'Compaction summary' },
      runCode('target-call', 'return await tools.micro_strict({ value: "epoch" })'),
      { type: 'text', text: 'reference complete' },
    ]
    const { fixture, harness } = await setup(arm, 'real-micro-compaction-discovery-' + arm, script)
    const session = harness.session('compaction-discovery-' + arm)
    await session.run('Discover before real Compaction')
    const compact = await session.run('/compact')
    expect(compactionEvents(compact.events).some(event => event.type === 'compaction/start')).toBe(true)
    const result = await session.run('Invoke after real Compaction')
    expect(JSON.parse(resultText(fixture.requests, 'target-call'))).toEqual({ value: 'epoch' })
    expectStableSurface(fixture.requests)
    expectReferenceAndUntouched(fixture, result.finalResponse, ['target-call'])
  })
}

import { readFile, writeFile } from 'node:fs/promises'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { join } from 'node:path'

const evalDir = fileURLToPath(new URL('..', import.meta.url))
const projectRoot = fileURLToPath(new URL('../..', import.meta.url))
const p1Dir = join(evalDir, 'dsh-bench')

function source(path: string): string {
  return fileURLToPath(new URL(path, import.meta.url))
}

/** Materialize the actual P1 driver/presets with machine-local absolute paths. */
export async function p1Patches(arm: 'ptc' | 'stable', root: string): Promise<string[]> {
  const runtimeSource = source('../dsh-bench/overlays/preset-runtime-' + arm + '.yml')
  const driver = pathToFileURL(join(p1Dir, 'preset-driver.mjs')).href
  const originalRuntime = await readFile(runtimeSource, 'utf8')
  const runtime = originalRuntime.replace(
    "'../preset-driver.mjs'", JSON.stringify(fileURLToPath(driver)),
  )
  if (runtime === originalRuntime) throw new Error('P1 driver path was not materialized')
  const runtimeTarget = join(root, 'p1-runtime-' + arm + '.yml')
  await writeFile(runtimeTarget, runtime)

  let preset = source('../dsh-bench/presets/ptc.yml')
  if (arm === 'stable') {
    preset = join(root, 'p1-stable.yml')
    const original = await readFile(source('../dsh-bench/presets/stable.yml'), 'utf8')
    const resolved = original
      .replace("'../../../lib/index.mjs'", JSON.stringify(join(projectRoot, 'lib', 'index.mjs')))
      .replace('shellTool: auto', 'shellTool: none')
    if (!resolved.includes('eagerTools: [read, grep, glob]')) throw new Error('P1 eager tools changed')
    if (!resolved.includes('shellTool: none')) throw new Error('P1 shell was not hidden for micro')
    if (resolved === original) throw new Error('P1 Stable preset was not materialized')
    await writeFile(preset, resolved)
  }
  return [
    runtimeTarget,
    preset,
    source('../../tests/fixtures/ptc.yml'),
    source('../../tests/fixtures/stable-ptc.yml'),
    source('./real-fixture.yml'),
  ]
}

import { defineTool } from '@deepseek-ai/dsh-tools'

export const name = 'real-micro-fixture'
export const inject = ['tools']

function microTool(name, parameters, execute) {
  return defineTool({
    name,
    description: 'Real micro fixture ' + name,
    parameters,
    output: {
      schema: {
        type: 'object',
        additionalProperties: false,
        properties: { value: { type: 'string', required: true } },
      },
      render: (_args, value) => [{ type: 'text', text: JSON.stringify(value) }],
    },
    execute,
  })
}

export function apply(ctx) {
  ctx.tools.register(microTool('micro_strict', {
    value: { type: 'string', required: true },
  }, args => {
    if (Object.keys(args).some(key => key !== 'value')) throw new Error('invalid arguments: unexpected property')
    return Promise.resolve({ value: args.value })
  }))
  ctx.tools.register(microTool('micro_enum', {
    mode: { type: 'string', required: true, enum: ['fast', 'safe'] },
  }, args => {
    if (!['fast', 'safe'].includes(args.mode)) throw new Error('invalid arguments: enum')
    return Promise.resolve({ value: args.mode })
  }))

  function requiredVersion(version) {
    return microTool('micro_schema_required', {
      value: { type: 'string', required: true },
      ...(version === 2 ? { mode: { type: 'string', required: true } } : {}),
    }, args => Promise.resolve({ value: args.value + ':' + (args.mode ?? 'v1') }))
  }
  function enumVersion(version) {
    return microTool('micro_schema_enum', {
      mode: { type: 'string', required: true, enum: version === 1 ? ['fast'] : ['safe'] },
    }, args => Promise.resolve({ value: args.mode }))
  }
  let replaceRequired = ctx.tools.register(requiredVersion(1))
  ctx.tools.register(microTool('micro_change_required', {
    value: { type: 'string', required: true },
  }, args => {
    replaceRequired()
    replaceRequired = ctx.tools.register(requiredVersion(2))
    return Promise.resolve({ value: args.value })
  }))
  let replaceEnum = ctx.tools.register(enumVersion(1))
  ctx.tools.register(microTool('micro_change_enum', {
    value: { type: 'string', required: true },
  }, args => {
    replaceEnum()
    replaceEnum = ctx.tools.register(enumVersion(2))
    return Promise.resolve({ value: args.value })
  }))
}

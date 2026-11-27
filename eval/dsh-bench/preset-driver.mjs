export const name = 'dsh-bench-preset-driver'
export const inject = ['agentPresets', 'agents']

// Headless DSH creates uncomposed Agents. Mount during root setup, before
// agent/created and the first assembly; child Agents retain their parent scope.
export function apply(ctx, config) {
  const agents = ctx.agents
  const create = agents.create.bind(agents)
  const resume = agents.resume.bind(agents)
  const compose = options => ({
    ...options,
    setup: async (agentCtx, agent) => {
      const commit = await options.setup?.(agentCtx, agent)
      if (agent.session.header.origin !== 'subagent'
        && ctx.agentPresets.composedPreset(agentCtx) === undefined) {
        await ctx.agentPresets.mount(agentCtx, config.preset)
      }
      return commit
    },
  })
  agents.create = options => create(compose(options))
  agents.resume = options => resume(compose(options))
}

export const name = 'dsh-sleuth-groom'
export const inject = ['tools', 'agentPresets']

export function apply(ctx) {
  // 老版 DSH 允许 preset 选择工具呈现方式，避免继承程序执行入口。
  ctx.tools.presentAs?.('native')
  ctx.on('agent/created', ({ agent }) => {
    if (ctx.agentPresets.composedPreset(agent.ctx) !== 'sleuth-groom') return
    // 在子会话上限制继承工具，保留 preset 自己提供的文件读取和检索。
    agent.ctx.tools.restrict({ allow: ['read', 'grep', 'glob'] })
  })
}

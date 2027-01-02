// Windows 专项。参数是含已构建 DSH 依赖的目录。真实 PowerShell、ACL 和 Python，只有合成诊断。
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { runPython } from '../../dsh-sleuth-trace-offload/lib/store.js'
import { createTraceTask } from '../lib/packing.js'

assert.equal(process.platform, 'win32', '需要真实 Windows 宿主')
assert.ok(process.argv[2], '请传入已安装 DSH 宿主依赖的目录')
const fromHost = createRequire(resolve(process.argv[2], 'package.json'))
const host = name => import(pathToFileURL(fromHost.resolve('@deepseek-ai/' + name)).href)
const { Context } = await host('cordis')
const { AclWriteGrant, workspaceWriteSid } = await host('dsh-sandbox-windows-acl')
const { LocalSandboxProvider } = await host('dsh-sandbox-local')
const { LocalSubprocessRuntime } = await host('dsh-subprocess-local')
const { SandboxPwshExecutor } = await host('dsh-pwsh-sandbox')
const koffi = createRequire(fromHost.resolve('@deepseek-ai/dsh-sandbox-windows-acl'))('koffi')
const setLabel = koffi.load('advapi32.dll').func('SetNamedSecurityInfoW', 'uint32',
  ['str16', 'int', 'uint32', 'void *', 'void *', 'void *', 'void *'])

const source = fileURLToPath(new URL('../../../scripts', import.meta.url))
const root = mkdtempSync(join(tmpdir(), 'sleuth-pack-win-'))
const traces = join(root, 'traces')
const out = join(traces, 'exports')
const ctx = new Context()
let task
try {
  execFileSync('git', ['init', '-q', root])
  writeFileSync(join(root, '.gitignore'), 'traces/\n')
  cpSync(source, join(root, 'scripts'), { recursive: true, filter: p => !p.endsWith('__pycache__') })
  cpSync(join(source, '..', 'trace-status.yaml'), join(root, 'trace-status.yaml'))
  mkdirSync(out, { recursive: true })
  writeFileSync(join(out, 'existing.txt'), 'keep')
  writeFileSync(join(traces, 'resolved.yaml'), 'session_id: resolved\nstatus: resolved\nsummary: fixed\n')

  const inbox = join(root, 'postmortems', 'inbox')
  const locks = join(traces, '.offload-locks')
  for (const dir of [inbox, locks]) mkdirSync(dir, { recursive: true })

  // 模拟以前授权过的工作区。根目录保留授权，已有子目录缺失完整性标签。
  const grant = AclWriteGrant.create(workspaceWriteSid(root))
  try { grant.add(root, true) } finally { grant.dispose() }
  for (const path of [traces, out, inbox, locks]) assert.equal(setLabel(path, 1, 16, null, null, null, null), 0)

  const policy = { mode: 'workspace-write', workspaceRoot: root }
  ctx.provide('sandboxPolicy')
  ctx.set('sandboxPolicy', { resolve: () => policy })
  await ctx.plugin(LocalSubprocessRuntime)
  await ctx.plugin(LocalSandboxProvider, {})
  await ctx.plugin(SandboxPwshExecutor, {})
  const grantFile = { id: '1', action: 'enable', enabled: true, sandboxMode: policy.mode, sessionId: null, repo: root }
  writeFileSync(join(traces, 'packing.json'), JSON.stringify(grantFile))
  task = createTraceTask(ctx, { repo: root }, async dir => dir, () => false, 'packing')
  await task.tick()
  const result = JSON.parse(readFileSync(join(traces, 'packing-state.json'), 'utf8'))
  assert.equal(readFileSync(join(out, 'existing.txt'), 'utf8'), 'keep')
  if (process.argv.includes('--expect-denied')) {
    assert.equal(result.ok, false)
    assert.match(result.summary, /Windows 沙箱未授权该导出目录.*低完整性.*exports/)
    assert.doesNotMatch(result.summary, /切换会话|完全权限/)
    assert.ok(!existsSync(join(out, 'traces.zip.lock')))
    assert.ok(!existsSync(join(out, 'traces.zip')))
    console.log('Windows DSH workspace-write: actionable preflight denial OK')
  } else {
    assert.equal(result.ok, true, result.summary)
    assert.ok(existsSync(join(out, '.packed.json')))
    await runPython(['-c', 'import zipfile; z=zipfile.ZipFile("traces/exports/traces.zip"); assert z.testzip() is None and "resolved.yaml" in z.namelist()'], { cwd: root })
    console.log('Windows DSH workspace-write: first automatic pack OK')
  }

  task.dispose()
  const model = { provider: 'fixture', model: 'offline' }
  const { LlmAdapter } = await host('dsh-llm')
  for (const name of ['llm', 'session-store', 'session-data-persisted', 'session-projection', 'system-prompt',
    'tools', 'agent', 'agent-loop', 'tool-registry-native']) {
    const plugin = await host('dsh-' + name)
    await ctx.plugin(plugin.default || plugin)
  }
  const headers = []
  ctx.on('session/event', (_, event) => {
    if (event.type === 'request/header') headers.push(event.data.header.tools?.map(t => t.name))
  })
  // 在子会话自己的作用域加入额外工具，单靠过滤继承工具不能隐藏它。
  const create = ctx.agents.create.bind(ctx.agents)
  ctx.agents.create = opts => create({ ...opts, setup(scope) {
    opts.setup(scope)
    scope.get('tools').register({ name: 'cua_run_code', description: 'fixture', parameters: {},
      output: { schema: { type: 'string' }, render: () => [] }, execute: async () => 'unexpected' })
  } })
  const requests = []
  ctx.llm.registerAdapter([model.provider], new class extends LlmAdapter {
    async resolveModel(provider, id) { return { provider, id, name: id, inputModalities: ['text'] } }
    async * stream(options) {
      requests.push(options.tools?.map(t => t.name))
      if (requests.length === 1) {
        const row = { id: 'demo', source_session: 'resolved', title: '模拟', category: 'interrupt',
          symptoms: ['failed'], quickly_check: { primary: { command_template: 'echo a', expected: 'a' } },
          diagnosis: [{ check: '验证配置' }], root_cause: '模拟', fix: '检查配置',
          severity: 'benign', fix_type: 'config-change' }
        yield { type: 'block-start', index: 0, blockType: 'tool-call' }
        yield { type: 'block-end', index: 0, block: { type: 'tool-call', id: 'save', name: 'save_postmortem',
          arguments: JSON.stringify({ markdown: '模拟复盘', yaml: JSON.stringify({ cases: [row] }) }) } }
        yield { type: 'finish', reason: { kind: 'tool-calls' } }
      } else {
        yield { type: 'block-start', index: 0, blockType: 'text' }
        yield { type: 'block-end', index: 0, block: { type: 'text', text: 'done' } }
        yield { type: 'finish', reason: { kind: 'stop' } }
      }
    }
  }())
  ctx.provide('agentDefaultModel')
  ctx.set('agentDefaultModel', { currentSelection: () => model })
  writeFileSync(join(traces, 'drafting.json'), JSON.stringify({ ...grantFile, ...model }))
  task = createTraceTask(ctx, { repo: root }, async dir => dir, () => false, 'drafting')
  await task.tick()
  if (process.argv.includes('--expect-denied')) {
    assert.match(task.state.summary, /Windows 沙箱未授权该目录.*低完整性.*inbox/)
    assert.doesNotMatch(task.state.summary, /切换会话|完全权限/)
    assert.deepEqual(headers, [])
    assert.deepEqual(requests, [])
  } else {
    assert.match(task.state.summary, /低完整性.*resolved.yaml/)
    assert.deepEqual(requests, [])
    // 同一份旧诊断在补好文件权限后再试。这里只在临时检出中重建文件以继承已修复的标签。
    const sourcePath = join(traces, 'resolved.yaml')
    const original = readFileSync(sourcePath)
    rmSync(sourcePath)
    writeFileSync(sourcePath, original)
    writeFileSync(join(traces, 'drafting.json'), JSON.stringify({ ...grantFile, ...model, id: '2' }))
    await task.tick()
    assert.equal(task.state.ok, true, task.state.summary)
    assert.equal(task.state.progress.completed, 1)
    assert.ok(headers.length)
    assert.equal(requests.length, 2)
    for (const names of [...headers, ...requests]) assert.deepEqual(names, ['save_postmortem'])
    assert.match(readFileSync(join(traces, 'resolved.yaml'), 'utf8'), /submitted/)
  }
  console.log('Windows DSH draft preflight and tool visibility OK', headers)
} finally {
  task?.dispose()
  await ctx.fiber.dispose()
  rmSync(root, { recursive: true, force: true, maxRetries: 3 })
}

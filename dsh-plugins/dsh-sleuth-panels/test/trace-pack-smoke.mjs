// 在模拟的链接检出里测试打包设置，不触碰用户目录。
import assert from 'node:assert'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { panelRpc } from './panel-rpc.mjs'

const root = fs.mkdtempSync(path.join(os.tmpdir(), 'trace-pack-'))
const linked = path.join(root, 'linked')
const other = path.join(root, 'other')
fs.mkdirSync(path.join(root, '.git'))
fs.mkdirSync(linked)
fs.mkdirSync(path.join(other, '.git'), { recursive: true })
fs.writeFileSync(path.join(linked, '.git'), 'gitdir: ' + path.join(root, '.git', 'worktrees', 'test'))
let mode = 'workspace-write'
let model = 'demo'
let revealed
let revealError = false
let canOpen = false
let shellCalls = 0
const rpc = panelRpc(root, {
  cwd: linked, sessionDir: other,
  sandboxPolicy: { resolve: () => ({ mode }) },
  agentDefaultModel: { currentSelection: () => ({ provider: 'test', model }) },
  shell: { resolve: s => s, run: async () => { shellCalls++; return { exitCode: 0 } } },
  desktopFiles: {
    canOpen: () => canOpen,
    async open(request, signal) {
      assert.equal(signal.aborted, false)
      if (revealError) throw new Error('desktop unavailable')
      revealed = request
      return { opened: true }
    },
  },
})
const call = action => rpc(action ? 'ascend-trace-pack-config' : 'ascend-trace-pack-state', { action })
const draft = args => rpc(args ? 'ascend-trace-draft-config' : 'ascend-trace-draft-state', args || {})
const sweep = args => rpc(args ? 'ascend-autoclose-config' : 'ascend-autoclose-state',
  args ? { action: 'save', ...args } : {})
const evidence = path => rpc('ascend-open-evidence', { sessionId: 'test', path })

try {
  const dir = path.join(root, 'traces')
  const groom = path.join(root, 'postmortems', 'inbox', '.groom')
  const oldConfig = path.join(groom, 'autoclose-config.json')
  fs.mkdirSync(groom, { recursive: true })
  const old = JSON.stringify({ enabled: true, intervalMinutes: 720, confirmFirstRun: true })
  fs.writeFileSync(oldConfig, old)
  assert.equal((await sweep()).config.enabled, true, '保留主干旧版自动收尾设置')
  assert.equal((await call()).enabled, false, '开启收尾不会开启打包')
  assert.equal((await call('enable')).pending, true)
  const config = JSON.parse(fs.readFileSync(path.join(dir, 'packing.json'), 'utf8'))
  assert.equal(config.enabled, true)
  assert.equal(config.sessionId, null)
  assert.equal(config.sandboxMode, mode)
  mode = 'danger-full-access'
  assert.equal((await call('all')).ok, false, '单次操作不能提升每日打包的权限')
  mode = config.sandboxMode
  assert.ok(!fs.existsSync(path.join(other, 'traces')))
  assert.equal((await call('open')).opened, false)
  assert.equal(revealed, undefined)
  fs.mkdirSync(path.join(dir, 'exports'))
  const target = path.join(dir, 'exports', 'traces.zip')
  fs.mkdirSync(target)
  assert.equal((await call()).exists, false)
  assert.match((await call('open')).error, /找不到/)
  fs.rmdirSync(target)
  fs.writeFileSync(target, '')
  assert.match((await call('open')).error, /未启用/)
  assert.equal(revealed, undefined)
  canOpen = true
  fs.writeFileSync(path.join(dir, 'packing-state.json'), JSON.stringify({ id: config.id, ok: false, summary: 'test' }))
  const result = await call()
  assert.equal(result.pending, false)
  assert.equal(result.last.summary, 'test')
  assert.equal(result.exists, true)
  assert.equal((await call('open')).opened, true)
  assert.equal(revealed.action, 'reveal')
  assert.equal(path.normalize(revealed.path), target)
  const report = 'traces/resolved.report.md'
  fs.writeFileSync(path.join(root, report), 'report')
  assert.ok((await evidence(report)).opened)
  assert.equal(revealed.action, 'open')
  assert.equal(path.normalize(revealed.path), path.join(root, report))
  assert.ok((await evidence('traces/exports')).opened)
  assert.equal(revealed.action, 'open')
  for (const outside of ['../x', 'D:\\test', '\\\\server\\file']) assert.equal((await evidence(outside)).opened, false)
  revealError = true
  assert.match((await evidence(report)).error, /手动打开.*report/)
  const refused = await call('open')
  assert.equal(refused.opened, false)
  assert.match(refused.error, /手动打开.*exports/)
  assert.equal(shellCalls, 0, '受限的 shell 即使返回 0 也不能充当桌面打开操作')
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(dir, 'packing.json'), 'utf8')), config)
  assert.equal((await call('disable')).enabled, false)
  assert.equal((await call('all')).enabled, false)
  assert.equal(fs.readFileSync(oldConfig, 'utf8'), old, '打包操作不得改写收尾配置')
  const packed = fs.readFileSync(path.join(dir, 'packing.json'), 'utf8')
  assert.equal((await sweep({ enabled: false })).ok, true)
  assert.equal(fs.readFileSync(path.join(dir, 'packing.json'), 'utf8'), packed, '关闭收尾不得改写打包请求')
  for (const weekly of [{ id: 'weekly-1' }, null]) {
    const legacy = { enabled: true, weekly, requestId: '9', runNow: true, resume: true,
      confirmFirstRun: true, confirmSubmissions: ['old'] }
    fs.writeFileSync(oldConfig, JSON.stringify(legacy))
    fs.writeFileSync(path.join(groom, 'autoclose-state.json'), JSON.stringify({ weekly, enabled: true, paused: true }))
    const data = await sweep()
    assert.equal(data.config.enabled, false, '旧任务授权不能开启 PR 收尾')
    assert.ok(!data.plugin, '旧任务状态不能显示为收尾状态')
    assert.equal((await sweep({ runNow: true })).ok, false)
    assert.equal((await sweep({ intervalMinutes: 720 })).enabled, false, '只改间隔不能开启 PR 收尾')
    assert.equal((await sweep({ enabled: true })).enabled, true)
    assert.deepEqual(JSON.parse(fs.readFileSync(oldConfig, 'utf8')), { enabled: true, intervalMinutes: 720 })
  }
  const initial = await draft()
  assert.equal(initial.enabled, false)
  assert.equal((await draft({ action: 'enable' })).ok, false, '开启前需核对模型')
  const selection = initial.model
  const before = fs.readFileSync(oldConfig, 'utf8')
  assert.equal((await draft({ ...selection, action: 'enable' })).enabled, true)
  const draftConfig = JSON.parse(fs.readFileSync(path.join(dir, 'drafting.json'), 'utf8'))
  model = 'changed'
  assert.equal((await draft({ ...(await draft()).model, action: 'now' })).ok, false)
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(dir, 'drafting.json'), 'utf8')), draftConfig)
  model = selection.model
  fs.writeFileSync(path.join(dir, 'drafting-state.json'), JSON.stringify({ id: draftConfig.id, running: true, summary: '处理中' }))
  const active = await draft()
  assert.equal(active.pending, true)
  assert.equal(active.running, true)
  assert.equal(active.last.summary, '处理中')
  const stopping = await draft({ action: 'disable' })
  assert.equal(stopping.pending, true)
  assert.match(stopping.last.summary, /正在停止/)
  await draft({ ...selection, action: 'enable' })
  const latest = JSON.parse(fs.readFileSync(path.join(dir, 'drafting.json'), 'utf8'))
  fs.writeFileSync(path.join(dir, 'drafting-state.json'), JSON.stringify({ blockedRequest: latest.id }))
  const blocked = await draft()
  assert.equal(blocked.pending, false)
  assert.match(blocked.last.summary, /原会话不可用/)
  assert.equal((await draft({ action: 'disable' })).enabled, false)
  assert.equal((await draft({ ...selection, action: 'now' })).enabled, false)
  assert.equal(fs.readFileSync(oldConfig, 'utf8'), before)
  assert.equal(fs.readFileSync(path.join(dir, 'packing.json'), 'utf8'), packed)
  mode = 'read-only'
  assert.equal((await draft({ ...selection, action: 'now' })).ok, false)
  assert.equal((await call('now')).ok, false)
  assert.equal((await call('enable')).ok, false)
  console.log('trace packing panel: ok')
} finally {
  fs.rmSync(root, { recursive: true, force: true })
}

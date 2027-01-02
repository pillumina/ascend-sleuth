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
  assert.match(blocked.last.summary, /当前授权检查未通过/)
  assert.doesNotMatch(blocked.last.summary, /原会话不可用|有写权限的会话|切换会话/)
  assert.equal((await draft({ action: 'disable' })).enabled, false)
  assert.equal((await draft({ ...selection, action: 'now' })).enabled, false)
  assert.equal(fs.readFileSync(oldConfig, 'utf8'), before)
  assert.equal(fs.readFileSync(path.join(dir, 'packing.json'), 'utf8'), packed)
  mode = 'read-only'
  const deniedDraft = await draft({ ...selection, action: 'now' })
  assert.equal(deniedDraft.ok, false)
  assert.match(deniedDraft.error, /只读/)
  assert.match(deniedDraft.error, /部署默认/)
  assert.doesNotMatch(deniedDraft.error, /切换会话/)
  assert.equal((await call('now')).ok, false)
  assert.equal((await call('enable')).ok, false)
  console.log('trace packing panel: ok')
} finally {
  fs.rmSync(root, { recursive: true, force: true })
}

// 整页面板（无会话上下文）使用部署默认档位，不借用其他会话的权限；状态展示档位与来源。
{
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'trace-perm-'))
  try {
    fs.mkdirSync(path.join(root, '.git'))
    const policyArgs = []
    let mode = 'workspace-write'
    let sessionGets = 0
    let sessionLists = 0
    const other = { id: 'full', header: { cwd: root } }
    const rpc = panelRpc(root, {
      cwd: root, sessionDir: root, sleuthRepoRoot: root,
      sessions: {
        get: id => { sessionGets++; return id === 'full' ? other : null },
        list: () => { sessionLists++; return [other] },
      },
      sandboxPolicy: { resolve: arg => { policyArgs.push(arg); return { mode } } },
      agentDefaultModel: { currentSelection: () => ({ provider: 'test', model: 'demo' }) },
    })
    const pack = (action, extra = {}) => rpc(action ? 'ascend-trace-pack-config' : 'ascend-trace-pack-state',
      { ...(action ? { action } : {}), ...extra })
    const draft = (args = {}) => rpc(args.action ? 'ascend-trace-draft-config' : 'ascend-trace-draft-state', args)
    const initialPack = await pack()
    assert.equal(initialPack.ok, true)
    assert.deepEqual(initialPack.permission, {
      mode: 'workspace-write', source: 'deployment', label: '工作区写', sourceLabel: '部署默认', missing: false,
    })
    assert.deepEqual(initialPack.mismatch, [])
    assert.equal(sessionGets, 0, '无会话时不查询其他会话')
    assert.equal(sessionLists, 0, '无会话时不枚举其他会话')
    assert.equal((await pack('enable')).ok, true)
    const packConfig = JSON.parse(fs.readFileSync(path.join(root, 'traces', 'packing.json'), 'utf8'))
    assert.equal(packConfig.sessionId, null)
    assert.equal(packConfig.sandboxMode, 'workspace-write')
    const initialDraft = await draft()
    assert.equal(initialDraft.permission.mode, 'workspace-write')
    assert.equal(initialDraft.permission.source, 'deployment')
    assert.equal(initialDraft.permission.sourceLabel, '部署默认')
    assert.equal((await draft({ action: 'enable', provider: 'test', model: 'demo' })).ok, true)
    const draftConfig = JSON.parse(fs.readFileSync(path.join(root, 'traces', 'drafting.json'), 'utf8'))
    assert.equal(draftConfig.sessionId, null)
    assert.equal(draftConfig.sandboxMode, 'workspace-write')
    assert.equal(sessionGets, 0)
    assert.equal(sessionLists, 0)
    assert.ok(policyArgs.length > 0 && policyArgs.every(arg => arg === undefined),
      '部署默认权限解析不传会话')

    mode = 'danger-full-access'
    const changed = await pack()
    assert.equal(changed.permission.mode, 'danger-full-access')
    assert.equal(changed.permission.source, 'deployment')
    assert.ok(changed.mismatch.some(line => line.includes('权限档位')
      && line.includes('工作区写') && line.includes('完全权限')), JSON.stringify(changed.mismatch))
    const blockedNow = await pack('now')
    assert.equal(blockedNow.ok, false)
    assert.match(blockedNow.error, /授权不一致/)
    assert.match(blockedNow.error, /权限档位/)
    assert.match(blockedNow.error, /工作区写.*完全权限/)
    assert.doesNotMatch(blockedNow.error, /工作区、权限或模型/)
    assert.equal((await pack('disable')).ok, true)
    mode = 'workspace-write'
    assert.equal((await pack('now')).ok, true, '恢复授权档位后可重新单次运行')

    mode = 'read-only'
    fs.writeFileSync(path.join(root, 'traces', 'drafting-state.json'), JSON.stringify({
      blockedRequest: draftConfig.id, blockedReason: 'read-only', blockedMode: 'read-only',
    }))
    const blockedDraft = await draft()
    assert.equal(blockedDraft.pending, false)
    assert.match(blockedDraft.last.summary, /只读/)
    assert.match(blockedDraft.last.summary, /授权时（工作区写）/)
    assert.doesNotMatch(blockedDraft.last.summary, /原会话不可用|有写权限的会话|切换会话/)
    const deniedDraft = await draft({ action: 'now', provider: 'test', model: 'demo' })
    assert.equal(deniedDraft.ok, false)
    assert.match(deniedDraft.error, /只读/)
    assert.match(deniedDraft.error, /部署默认/)
    assert.doesNotMatch(deniedDraft.error, /切换会话/)
    const gone = await pack('enable', { sessionId: 'gone' })
    assert.equal(gone.ok, false)
    assert.match(gone.error, /找不到当前会话/)
    assert.equal(sessionGets, 1, '只查询请求指定的会话，不借用其他会话')
    assert.equal(policyArgs.at(-1), undefined, '会话不可用时不解析其他会话权限')
    mode = 'workspace-write'
    assert.equal((await draft({ action: 'now', provider: 'test', model: 'demo' })).ok, true,
      '恢复授权档位后可重新单次运行')
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
}

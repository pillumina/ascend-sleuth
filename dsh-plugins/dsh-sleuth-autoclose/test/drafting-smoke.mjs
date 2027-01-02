// 临时检出和模拟模型，不读取实际会话。
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { link, mkdir, mkdtemp, readFile, realpath, rename, rm, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { basename, dirname, isAbsolute, join, resolve } from 'node:path'
import { createTraceTask } from '../lib/packing.js'

const root = await realpath(await mkdtemp(join(tmpdir(), 'draft-host-')))
const traces = join(root, 'traces')
const grant = { repo: root, sessionId: null, sandboxMode: 'workspace-write', action: 'enable',
  enabled: true, provider: 'test', model: 'test', id: '1' }
const save = change => writeFile(join(traces, 'drafting.json'), JSON.stringify({ ...grant, ...change }))
const hash = text => createHash('sha256').update(text).digest('hex')
const item = { sid: 'trace-1', fingerprint: 'demo', sha: hash('synthetic trace'), report: hash('sample report') }
let created = 0, written = 0, model = 'test', stop = false, blocked = false
let items = [item], hangAt, cancelled = 0, lateSave, hangAfterSave = false, hangScan = false
const status = async () => JSON.parse(await readFile(join(traces, 'drafting-state.json'), 'utf8'))
let expire
// 模拟宿主进入阻塞点后触发超时，避免慢机器在保存过程中提前超时。
const stall = () => new Promise(() => setImmediate(expire))
const shell = {
  async run({ command }) {
    if (hangScan) return stall()
    assert.match(command, /^python scripts\/draft_traces\.py --request \d+( --save [a-f0-9-]+)?$/)
    if (command.includes('--save')) {
      const id = command.split(' ').at(-1)
      const data = JSON.parse(await readFile(join(root, 'postmortems/inbox/.auto', id + '.json'), 'utf8'))
      assert.equal(data.sid, (await status()).progress.sid)
      assert.equal(data.markdown, 'demo')
      written++
    }
    return { exitCode: 0, stdout: { text: JSON.stringify({ ok: true, items }) } }
  },
}
const agents = {
  create(opts) {
    created++
    let tool, guard, prompt
    opts.setup({ get: () => ({
      restrict: value => assert.deepEqual(value.allow, []),
      guard: fn => { guard = fn },
      register: spec => { tool = spec },
    }) })
    assert.ok(guard({ name: 'shell' }))
    assert.equal(guard({ name: 'save_postmortem' }), undefined)
    return { dispose() {}, agent: {
      followup(msg) { prompt = msg.content[0].text },
      cancel() { cancelled++ },
      async whenIdle() {
        const current = await status()
        assert.equal(current.running, true)
        assert.match(current.summary, /正在处理第/)
        if (current.progress.current === hangAt) {
          lateSave = () => tool.execute({ markdown: 'demo', yaml: 'demo' })
          return stall()
        }
        assert.match(prompt, /synthetic trace/)
        assert.match(prompt, /sample report/)
        if (stop) await save({ action: 'disable', id: '4', enabled: false })
        await tool.execute({ markdown: 'demo', yaml: 'demo' })
        const saved = await status()
        assert.equal(saved.progress.completed, current.progress.completed + 1)
        if (hangAfterSave) return stall()
        await assert.rejects(tool.execute({ markdown: 'again', yaml: 'demo' }))
      },
    } }
  },
}
const ctx = { get(name) {
  return { shell, agents, sandboxPolicy: { resolve: () => ({ mode: 'workspace-write' }) },
    agentDefaultModel: { currentSelection: () => ({ provider: 'test', model }) } }[name]
} }
const task = createTraceTask(ctx, { repo: root, python: 'python' }, async () => root, () => blocked, 'drafting')
try {
  await mkdir(traces)
  await mkdir(join(root, 'scripts'))
  await writeFile(join(root, 'scripts/draft_traces.py'), '')
  await writeFile(join(traces, 'trace-1.yaml'), 'synthetic trace')
  await writeFile(join(traces, 'trace-1.report.md'), 'sample report')
  await task.tick()
  assert.equal(created, 0)
  await save({})
  blocked = true
  await task.tick()
  assert.equal(created, 0)
  blocked = false
  await task.tick()
  assert.equal(task.state.ok, true, task.state.summary)
  assert.equal(written, 1)
  await task.tick()
  assert.equal(created, 1)
  model = 'different'
  await save({ id: '2' })
  await task.tick()
  assert.equal(task.state.ok, false)
  assert.equal(created, 1)
  model = 'test'
  stop = true
  await save({ id: '3' })
  await task.tick()
  assert.equal(task.state.ok, false)
  assert.equal(written, 1)
  stop = false
  items = Array.from({ length: 7 }, (_, i) => ({ ...item, sid: 'item-' + i }))
  for (const { sid } of items) {
    await writeFile(join(traces, sid + '.yaml'), 'synthetic trace')
    await writeFile(join(traces, sid + '.report.md'), 'sample report')
  }
  hangAt = 2
  await save({ id: '5' })
  const original = globalThis.setTimeout
  try {
    globalThis.setTimeout = (fn, ms, ...args) => {
      if (ms !== 600_000) return original(fn, ms, ...args)
      expire = fn
    }
    await task.tick()
    const result = await status()
    assert.equal(cancelled, 1)
    assert.equal(result.ok, false)
    assert.equal(result.running, false)
    assert.equal(result.progress.current, 5)
    assert.equal(result.progress.completed, 4, result.summary)
    assert.equal(result.progress.remaining, 3)
    assert.match(result.summary, /第 2 条.*item-1.*超时/)
    await assert.rejects(lateSave())
    assert.equal(written, 5)
    hangAt = 0
    items = items.map((entry, i) => i < 5 ? { ...entry, error: '权限不足' } : entry)
    await save({ id: '6' })
    await task.tick()
    assert.equal(task.state.progress.completed, 2, '上一轮末条仍在队列，从后面两条继续')
    items = items.slice(-1)
    hangAfterSave = true
    await save({ id: '7' })
    await task.tick()
    assert.equal(task.state.ok, true, task.state.summary)
    assert.equal(task.state.progress.completed, 1)
    assert.equal(task.state.failures, 0)
    hangScan = true
    await save({ id: '8' })
    await task.tick()
    assert.match(task.state.summary, /扫描超时/)
  } finally { globalThis.setTimeout = original }
  console.log('trace drafting host: ok')
} finally {
  task.dispose()
  await rm(root, { recursive: true, force: true })
}

// ── 别名入口（8.3 短路径、根 junction）与来源边界 ──────────────────────────
function gitCommonRootFromGit(dir) {
  const out = execFileSync('git', ['-C', dir, 'rev-parse', '--git-common-dir'], {
    encoding: 'utf8', windowsHide: true,
  }).trim()
  if (!out) return dir
  const absolute = isAbsolute(out) ? out : resolve(dir, out)
  return basename(absolute) === '.git' ? dirname(absolute) : dir
}

async function makeAliasRepo(prefix) {
  const base = await realpath(await mkdtemp(join(tmpdir(), prefix)))
  const repo = join(base, 'long-repository-directory-name-for-alias-check')
  await mkdir(join(repo, 'scripts'), { recursive: true })
  await mkdir(join(repo, 'traces'), { recursive: true })
  await mkdir(join(repo, 'postmortems', 'inbox'), { recursive: true })
  execFileSync('git', ['init', '-q', repo], { windowsHide: true })
  await writeFile(join(repo, 'scripts', 'draft_traces.py'), '')
  await writeFile(join(repo, 'traces', 'trace-1.yaml'), 'synthetic trace')
  await writeFile(join(repo, 'traces', 'trace-1.report.md'), 'sample report')
  return { base, repo }
}

async function runAliasDraft({ entry, repo, gitCommonRoot = gitCommonRootFromGit,
  sid = 'trace-1', wrapper = x => x, shellHook = null, id = '1' }) {
  const item = { sid, fingerprint: 'demo', sha: hash('synthetic trace'), report: hash('sample report') }
  let created = 0, written = 0
  await writeFile(join(repo, 'traces', 'drafting.json'), JSON.stringify({
    id, action: 'enable', enabled: true, sessionId: null, sandboxMode: 'workspace-write',
    provider: 'test', model: 'test', repo: entry,
  }))
  const shell = {
    async run({ command }) {
      if (shellHook) await shellHook(command, repo)
      if (command.includes('--save')) {
        const id = command.split(' ').at(-1)
        const data = JSON.parse(await readFile(
          join(repo, 'postmortems', 'inbox', '.auto', id + '.json'), 'utf8'))
        assert.equal(data.markdown, 'demo')
        written++
        return { exitCode: 0, stdout: { text: JSON.stringify({ ok: true }) } }
      }
      return { exitCode: 0, stdout: { text: JSON.stringify({ ok: true, items: [item], errors: 0 }) } }
    },
  }
  const agents = {
    create(opts) {
      created++
      let tool, guard
      opts.setup({ get: () => ({
        restrict: value => assert.deepEqual(value.allow, []),
        guard: fn => { guard = fn },
        register: spec => { tool = spec },
      }) })
      assert.ok(guard({ name: 'shell' }))
      assert.equal(guard({ name: 'save_postmortem' }), undefined)
      return { dispose() {}, agent: {
        followup() {},
        cancel() {},
        async whenIdle() { await tool.execute({ markdown: 'demo', yaml: 'demo' }) },
      } }
    },
  }
  const policyArgs = []
  const ctx = { get(name) {
    return {
      shell, agents,
      sandboxPolicy: { resolve: arg => {
        policyArgs.push(arg)
        return { mode: 'workspace-write', workspaceRoot: repo }
      } },
      agentDefaultModel: { currentSelection: () => ({ provider: 'test', model: 'test' }) },
    }[name]
  } }
  const task = createTraceTask(ctx, { repo: entry, python: 'python' },
    wrapper(gitCommonRoot), () => false, 'drafting')
  try {
    await task.tick()
    return { created, written, state: task.state, policyArgs }
  } finally { task.dispose() }
}

async function withAliasRepo(prefix, fn) {
  const made = await makeAliasRepo(prefix)
  try { return await fn(made) } finally {
    await rm(made.base, { recursive: true, force: true, maxRetries: 3 })
  }
}

function windowsShortPath(path) {
  const quoted = path.replace(/'/g, "''")
  const script = "(New-Object -ComObject Scripting.FileSystemObject).GetFolder('"
    + quoted + "').ShortPath"
  return execFileSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', script], {
    encoding: 'utf8', windowsHide: true,
  }).trim()
}

async function runAliasExact(prefix, aliasOf, wrapper = x => x) {
  return await withAliasRepo(prefix, async ({ base, repo }) => {
    const entry = await aliasOf(base, repo)
    const result = await runAliasDraft({ entry, repo, wrapper })
    assert.equal(result.created, 1, result.state.summary)
    assert.equal(result.written, 1)
    return result
  })
}

try {
  if (process.platform === 'win32') {
    await runAliasExact('draft-alias-long-', async (_base, repo) => repo)
    // 对照：先把主根 realpath 再交给任务，真实长根、8.3 短路径与根 junction 都应成功。
    const normalize = fn => async dir => await realpath(await fn(dir))
    const shortResult = await withAliasRepo('draft-alias-short-', async ({ base, repo }) => {
      const short = windowsShortPath(repo)
      if (short.toLowerCase() === repo.toLowerCase()) return null
      const first = await runAliasDraft({ entry: short, repo })
      assert.equal(first.created, 1, '8.3 短路径应正常保存：' + first.state.summary)
      assert.equal(first.written, 1)
      const control = await runAliasDraft({
        entry: short, repo, wrapper: fn => normalize(fn), id: '2',
      })
      assert.equal(control.created, 1, control.state.summary)
      assert.equal(control.written, 1)
      return { short }
    })
    if (!shortResult) console.log('8.3 short path unavailable; skipped short alias check')
    await withAliasRepo('draft-alias-junction-', async ({ base, repo }) => {
      const junction = join(base, 'repo-root-junction')
      await symlink(repo, junction, 'junction')
      const first = await runAliasDraft({ entry: junction, repo })
      assert.equal(first.created, 1, '根 junction 应正常保存：' + first.state.summary)
      assert.equal(first.written, 1)
      const control = await runAliasDraft({
        entry: junction, repo, wrapper: fn => normalize(fn), id: '2',
      })
      assert.equal(control.created, 1, control.state.summary)
      assert.equal(control.written, 1)
    })
    // 库内 junction（来源路径经过重解析点）必须拒绝，不调用模型。
    await withAliasRepo('draft-inside-junction-', async ({ base, repo }) => {
      const outside = join(base, 'outside-traces')
      await rename(join(repo, 'traces'), outside)
      await symlink(outside, join(repo, 'traces'), 'junction')
      const result = await runAliasDraft({ entry: repo, repo })
      assert.equal(result.created, 0)
      assert.match(result.state.summary, /来源路径已变化/)
    })
  }

  // 内容在扫描后变化、硬链接、越界编号：都不能调用模型。
  await withAliasRepo('draft-source-changed-', async ({ repo }) => {
    const result = await runAliasDraft({
      entry: repo, repo,
      shellHook: async command => {
        if (!command.includes('--save') && !command.includes(' -c ')) {
          await writeFile(join(repo, 'traces', 'trace-1.yaml'), 'changed trace')
        }
      },
    })
    assert.equal(result.created, 0)
    assert.equal(result.written, 0)
    assert.match(result.state.summary, /来源已变化/)
  })
  await withAliasRepo('draft-source-hardlink-', async ({ repo }) => {
    await link(join(repo, 'traces', 'trace-1.yaml'), join(repo, 'traces', 'trace-1.link'))
    const result = await runAliasDraft({ entry: repo, repo })
    assert.equal(result.created, 0)
    assert.match(result.state.summary, /独立/)
  })
  await withAliasRepo('draft-source-escape-', async ({ repo }) => {
    const result = await runAliasDraft({ entry: repo, repo, sid: '../escape' })
    assert.equal(result.created, 0)
    assert.match(result.state.summary, /诊断编号/)
  })
  console.log('trace drafting aliases and source boundaries: ok')
} finally {
  // 每个 withAliasRepo 已在本地清理临时检出。
}

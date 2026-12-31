// 临时检出和模拟模型，不读取实际会话。
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { mkdir, mkdtemp, readFile, realpath, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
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

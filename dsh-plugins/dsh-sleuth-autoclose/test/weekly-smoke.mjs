// 临时脚本用 Node 充当 CLI，实现两个 JSON 接口，不启动 DSH 或接触网络。
import assert from 'node:assert/strict'
import { mkdtemp, mkdir, writeFile, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as wait } from 'node:timers/promises'
import { apply } from '../lib/index.js'

const repo = await mkdtemp(join(tmpdir(), 'weekly-'))
const inbox = join(repo, 'postmortems', 'inbox')
const dir = join(inbox, '.groom')
const config = join(dir, 'autoclose-config.json')
const weekly = { id: '17', target: { root: repo, repo: 'team/test', login: 'alice' },
  model: 'test', provider: 'local' }
const enable = () => writeFile(config, JSON.stringify({ enabled: true, weekly, intervalMinutes: 1 }))
const calls = []
const cleanup = []
const record = { session_id: 'local', fingerprint: 'abc', draft_key: 'auto-' + 'b'.repeat(24) }
let agentMode = 'ok'
let sweepResult
const ctx = {
  get(name) {
    if (name === 'agentDefaultModel') return { currentSelection: () => weekly }
    if (name === 'shell') return { async run(spec) {
      calls.push(spec.command)
      if (sweepResult) return sweepResult
      return { exitCode: 0, stdout: { text: '{"ok":true,"results":[]}' } }
    } }
    if (name === 'agents') return { async create(spec) {
      assert.equal(spec.meta.cwd, repo)
      assert.equal(spec.agentOptions.model, weekly.model)
      let tool
      spec.setup({ get: () => ({
        restrict: mask => assert.deepEqual(mask.allow, []),
        guard: fn => assert.ok(fn({ name: 'bash' })),
        register: value => { tool = value },
      }) })
      return {
        agent: {
          session: { snapshotEvents: () => [{ type: 'turn/end', data: {
            reason: { kind: agentMode === 'error' ? 'error' : 'completed' },
          } }] },
          followup: input => calls.push(input.content[0].text),
          async whenIdle() {
            await assert.rejects(tool.execute({ action: 'write', path: '../x.md', text: 'oops' }))
            await assert.rejects(tool.execute({ action: 'read', path: config }))
            await assert.rejects(tool.execute({ action: 'push' }))
            await assert.rejects(tool.execute({ action: 'write', path: 'manual.md', text: 'oops' }))
            await assert.rejects(tool.execute({ action: 'auto', args: ['--record', 'foreign', 'abc'] }))
            const path = record.draft_key + '.case.yaml'
            if (agentMode === 'ok') {
              const text = '# sediment-auto/v1 abc\ncases: []'
              await tool.execute({ action: 'write', path, text })
              assert.equal(await tool.execute({ action: 'read', path: join(inbox, path) }), text)
              assert.equal(await tool.execute({ action: 'candidates', path }), 'orders')
              assert.match(await tool.execute({ action: 'record', path, text: '{}' }), /recorded/)
            } else {
              // 中断后的自动草稿可以原样重评，不能新建同名手稿或覆盖已有内容。
              assert.equal(await tool.execute({ action: 'candidates', path }), 'orders')
              await assert.rejects(tool.execute({ action: 'write', path: record.draft_key + '.md', text: 'overlap' }))
            }
            if (agentMode === 'revoke') await writeFile(config, '{"enabled":false}')
          },
        },
        dispose: () => calls.push('disposed'),
      }
    } }
  },
  effect(fn) { cleanup.push(fn()) },
}

const log = join(repo, 'log')
async function stub(scan, ready) {
  const scripts = join(repo, 'scripts')
  await mkdir(scripts, { recursive: true })
  await writeFile(log, '')
  await writeFile(join(scripts, 'groom_snapshot.py'),
    "console.log(JSON.stringify({ok:true,authoritative:true,worktree:process.cwd()}))")
  await writeFile(join(scripts, 'groom_candidates.py'),
    "const pos = process.argv.indexOf('--run-id');"
    + "if(pos<0||process.argv[pos+1]!=='sediment-auto/v1')process.exit(2);"
    + "require('node:fs').writeFileSync(process.argv[process.argv.indexOf('--out')+1], 'orders')")
  await writeFile(join(scripts, 'groom_record.py'), "console.log('recorded')")
  const prelude = "const args = process.argv.slice(2);const fs = require('node:fs');"
    + "if(!args.includes('--json')||!args.includes('--repo')) process.exit(2);"
  await writeFile(join(scripts, 'sediment_auto.py'), prelude
    + "const ready = args.includes('--ready');const again = fs.readFileSync('log','utf8').includes('S');"
    + "fs.appendFileSync('log',ready?'R':'S');if(!ready&&again){console.log('{\"items\":[]}');process.exit()}"
    + "console.log(JSON.stringify(ready?" + JSON.stringify({ items: ready }) + ":"
    + JSON.stringify({ items: scan, prompt: '整理本地' }) + '))')
  await writeFile(join(scripts, 'sediment_publish.py'), prelude
    + "if(args.includes('--target')) console.log(JSON.stringify({ok:true,target:"
    + JSON.stringify(weekly.target) + "}));else { if(!args.includes('17'))process.exit(2);"
    + "fs.appendFileSync('log','P');console.log(JSON.stringify({ok:true,summary:'已登记'})) }")
}

try {
  await mkdir(dir, { recursive: true })
  await enable()
  await stub([], [])
  const plugin = apply(ctx, { repo, python: 'node', enabled: false, runOnStart: true })
  for (let i = 0; i < 200 && !plugin.state.weekly?.ok; i++) await wait(50)
  assert.equal(plugin.state.weekly?.ok, true, plugin.state.lastSummary)
  assert.equal(plugin.state.intervalMinutes, 10080)
  assert.match(calls[0], /groom_sweep\.py.*--fetch.*--apply/)
  assert.equal(calls.length, 1)
  assert.equal(await readFile(log, 'utf8'), 'SR')
  assert.ok(Date.parse(plugin.state.nextRun) - Date.now() > 6 * 86400_000)
  await wait(100)
  cleanup.pop()()
  const restarted = apply(ctx, { repo, python: 'node', runOnStart: true })
  for (let i = 0; i < 100 && !restarted.isRunning(); i++) await wait(50)
  assert.equal(restarted.isRunning(), true)
  assert.equal(calls.length, 1, '未到下周，重启不补跑')
  const item = { ...record, draft_key: 'new' }
  await stub([], [item])
  assert.equal((await restarted.sweep()).ok, true)
  assert.equal(await readFile(log, 'utf8'), 'SRP')
  assert.equal(calls.length, 2, '只有待发布清单时不启动模型')
  await stub([record], [item])
  assert.equal((await restarted.sweep()).ok, true)
  assert.match(calls.at(-2), /整理本地/)
  assert.equal(calls.at(-1), 'disposed')
  assert.equal(await readFile(log, 'utf8'), 'SRPS')
  // 本人修改过 PR，已合入但不能归档旧稿。周任务仍能发布其他就绪案例。
  sweepResult = { exitCode: 2, stdout: { text: JSON.stringify({
    ok: false, applied: true, checked: { ok: true }, summary: { failed: 1 },
    results: [{ draft: 'edited', status: 'head-mismatch', reason: 'PR head 已变化' }],
  }) } }
  await stub([], [item])
  const partial = await restarted.sweep()
  assert.equal(partial.resultSummary.failed, 1)
  assert.equal(partial.failures, 0)
  assert.equal(restarted.state.weekly.ok, true)
  assert.equal(await readFile(log, 'utf8'), 'SRP')
  sweepResult = { exitCode: 0, stdout: { text: JSON.stringify({
    ok: true, applied: true, checked: { ok: false }, results: [],
  }) } }
  await stub([], [item])
  assert.equal((await restarted.sweep()).ok, false)
  assert.equal(await readFile(log, 'utf8'), '')
  sweepResult = undefined
  for (agentMode of ['error', 'revoke']) {
    await stub([record], [item])
    assert.equal((await restarted.sweep()).ok, false)
    assert.equal(await readFile(log, 'utf8'), 'S')
  }
  console.log('weekly-smoke: ok')
} finally {
  cleanup.forEach(stop => stop())
  await rm(repo, { recursive: true, force: true })
}

// 用临时检出和模拟宿主验证打包与自动收尾的授权、排期和暂停互不干扰。
import assert from 'node:assert/strict'
import { mkdir, mkdtemp, readFile, realpath, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

export async function checkPacking(start) {
  const repo = await realpath(await mkdtemp(join(tmpdir(), 'pack-host-')))
  const traces = join(repo, 'traces')
  const save = (id, action, enabled = true) => writeFile(join(traces, 'packing.json'),
    JSON.stringify({ id, repo, enabled, action, sessionId: null, sandboxMode: 'workspace-write' }))
  const calls = []
  let dispose, pause
  let fail = false
  let mode = 'workspace-write'
  const policyArgs = []
  let sessionGets = 0
  const sweeps = []
  const submission = 'a'.repeat(64)

  // 等模拟 shell 真正开始读取，再安排并发操作。
  async function blockPack(plugin) {
    const started = new Promise(resolve => { pause = resolve })
    const done = plugin.tick()
    return { done, release: await started }
  }
  const ctx = {
    get(name) {
      if (name === 'sandboxPolicy') return { resolve: arg => { policyArgs.push(arg); return { mode } } }
      if (name === 'sessions') return {
        list: () => [],
        get: () => { sessionGets++; return { id: 'other' } },
      }
      if (name === 'shell') return { async run({ command, sandboxPolicy, workdir }) {
        assert.equal(sandboxPolicy.workspaceRoot, repo)
        assert.equal(workdir, repo)
        if (command.includes('groom_sweep.py')) {
          sweeps.push(command)
          const ready = { draft: 'example', status: 'ready', submission_id: submission }
          return { exitCode: 0, stdout: { text: JSON.stringify({ ok: true, results: [ready] }) } }
        }
        calls.push(command)
        if (command.includes(' -c ')) {
          assert.match(command, /import sys, yaml/)
          return { exitCode: command.startsWith('python3 ') ? 1 : 0, stdout: { text: '3.12' } }
        }
        assert.match(command, /^python scripts\/pack_traces\.py --request \d+( --all)?$/)
        if (fail) throw new Error('synthetic failure')
        if (pause) await new Promise(release => { pause(release); pause = null })
        return { exitCode: 0, stdout: { text: '{"ok":true,"total":3,"changed":0,"removed":1,"attached":8,"originals":8,"omitted":37,"errors":[]}' } }
      } }
      throw new Error('unexpected service ' + name)
    },
    effect(make) { dispose = make() },
  }
  try {
    await mkdir(traces)
    await mkdir(join(repo, 'scripts'))
    await writeFile(join(repo, 'scripts', 'pack_traces.py'), '')
    const old = join(repo, 'postmortems', 'inbox', '.groom')
    await mkdir(old, { recursive: true })
    const config = join(old, 'autoclose-config.json')
    const status = join(old, 'autoclose-state.json')
    const host = await start(ctx, { repo })
    const plugin = host.packing
    assert.equal(host.state.enabled, false)
    await plugin.tick()
    assert.deepEqual(calls, [])
    await save('1', 'now', false)
    await plugin.tick()
    assert.match(plugin.state.summary, /新增或更新 0 条，移除 1 条/)
    assert.match(plugin.state.summary, /已附证据 8 份，其中原件 8 份，未附文件 37 份/)
    assert.equal(plugin.state.nextRun, '')
    await plugin.tick()
    assert.equal(calls.length, 3, '单次请求只执行一次')
    await save('2', 'enable')
    await plugin.tick()
    assert.ok(Date.parse(plugin.state.nextRun) > Date.now() + 86_390_000)
    await plugin.tick()
    assert.equal(calls.length, 4)
    plugin.state.nextRun = new Date(0).toISOString()
    const due = await blockPack(plugin)
    await plugin.tick()
    due.release()
    await due.done
    assert.equal(calls.length, 5, '不重叠执行')
    fail = true
    for (let i = 1; i <= 3; i++) {
      plugin.state.nextRun = new Date(0).toISOString()
      await plugin.tick()
      assert.equal(plugin.state.failures, i)
    }
    await plugin.tick()
    assert.ok(plugin.state.paused)
    assert.equal(calls.length, 8)
    fail = false
    await save('3', 'all')
    await plugin.tick()
    assert.match(calls.at(-1), /--all$/)
    assert.ok(!plugin.state.paused)
    plugin.state.nextRun = new Date(0).toISOString()
    await plugin.tick()
    assert.doesNotMatch(calls.at(-1), /--all/)
    await save('4', 'disable', false)
    await plugin.tick()
    await save('5', 'enable')
    mode = 'read-only'
    await plugin.tick()
    assert.equal(calls.length, 10, '只读授权不执行打包')
    assert.equal(plugin.state.blockedRequest, '5')
    assert.equal(plugin.state.blockedReason, 'read-only')
    assert.equal(plugin.state.blockedMode, 'read-only')
    assert.equal(sessionGets, 0, '无会话授权的任务不查询其他会话')
    assert.ok(policyArgs.length > 0 && policyArgs.every(arg => arg === undefined))
    assert.notEqual(plugin.state.id, '5')
    mode = 'workspace-write'
    dispose()
    assert.equal(sweeps.length, 0, '只开打包时不得查 PR')
    const resumed = new Promise(resolve => { pause = resolve })
    const restarted = await start(ctx, { repo, python: 'python' })
    const again = restarted.packing
    const release = await resumed
    release()
    await again.running
    await again.tick()
    assert.equal(calls.length, 11)
    assert.equal(JSON.parse(await readFile(join(traces, 'packing-state.json'), 'utf8')).id, '5')
    assert.equal(restarted.state.enabled, false, '打包授权不启用收尾')
    dispose()

    // 旧版自动沉淀也写过 enabled 和 lastRun，不能借它执行已合入 PR 的收尾。
    const legacy = { enabled: true, weekly: { id: '881', target: { exportDir: 'out' } },
      runNow: true, resume: true, confirmFirstRun: true }
    await writeFile(config, JSON.stringify(legacy))
    await writeFile(status, JSON.stringify({ lastRun: new Date(0).toISOString() }))
    const upgraded = await start(ctx, { repo, python: 'python', runOnStart: true })
    await upgraded.configTick()
    assert.equal(upgraded.state.firstRunConfirmed, false)
    assert.equal(upgraded.state.enabled, false)
    assert.deepEqual(JSON.parse(await readFile(config, 'utf8')), legacy)
    assert.equal(sweeps.length, 0)
    dispose()

    // 升级后仅保留原有的收尾设置。首次仍先预览，不能把打包记录当成确认。
    await save('6', 'disable', false)
    await writeFile(config, JSON.stringify({ enabled: true, intervalMinutes: 120 }))
    await writeFile(status, JSON.stringify({ weekly: null, lastRun: new Date(0).toISOString() }))
    const both = await start(ctx, { repo, python: 'python', runOnStart: true })
    assert.equal(both.state.firstRunPending, true)
    assert.equal(both.state.intervalMinutes, 120)
    assert.equal(sweeps.length, 1)
    assert.doesNotMatch(sweeps[0], /--apply/)
    assert.equal(calls.length, 11, '开启收尾不会开启打包')

    // 打包期间触发收尾，不能在打包读取诊断时回写。
    await save('7', 'enable')
    const packing = await blockPack(both.packing)
    const sweeping = both.sweep()
    // 同一轮询前先点「立即检查 PR」再确认，不能在首次收尾后补跑不限范围的检查。
    await writeFile(config, JSON.stringify({ enabled: true, runNow: true, confirmFirstRun: true, confirmSubmissions: [submission] }))
    await both.configTick()
    assert.equal(sweeps.length, 1)
    const persisted = JSON.parse(await readFile(status, 'utf8'))
    assert.deepEqual(persisted.firstSubmissions, [submission], '确认范围要在 sweep 可能被跳过前落盘')
    assert.equal(persisted.firstRunPending, false)
    assert.equal(persisted.needsRun, true)
    packing.release()
    await Promise.all([packing.done, sweeping])
    await both.configTick()
    assert.equal(sweeps.length, 2, '等待打包的收尾已执行确认清单，不应再运行一次')
    assert.ok(sweeps[1].endsWith('--apply --submission-id ' + submission))
    assert.equal(both.packing.state.ok, true)
    assert.ok(both.packing.state.nextRun)
    assert.equal(both.state.firstRunConfirmed, true)

    // shell.run 没有响应取消时，已排队的收尾必须等实际读操作结束。
    await save('71', 'now', false)
    const cancelled = await blockPack(both.packing)
    const queued = both.sweep()
    await save('72', 'disable', false)
    await both.packing.tick()
    await cancelled.done
    assert.equal((await queued).reason, 'in-flight')
    assert.equal(sweeps.length, 2)
    cancelled.release()
    await both.configTick()
    assert.equal(sweeps.length, 3, '实际读操作结束后补做收尾')

    // 卸载要能取消仍在等待的打包，即使宿主没有返回执行结果。
    await save('8', 'now', false)
    const pending = await blockPack(both.packing)
    dispose()
    await pending.done
    assert.equal(both.isRunning(), false)
    assert.equal(JSON.parse(await readFile(join(traces, 'packing-state.json'), 'utf8')).id, '71')
    pending.release()
    assert.equal(JSON.parse(await readFile(config, 'utf8')).enabled, true)
    console.log('trace packing host: ok')
  } finally {
    dispose?.()
    await rm(repo, { recursive: true, force: true })
  }
}

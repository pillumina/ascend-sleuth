import { access, readFile, rename, writeFile } from 'node:fs/promises'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { draftSummary, draftTraces } from './drafting.js'

const pluginRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..')
const MAX_FAILURES = 3
const dayMs = 24 * 60 * 60_000

// 有些宿主收到取消请求后不会再返回结果，不能让下一轮一直等上一轮。
async function untilStopped(task, signal, cancel) {
  if (!signal) return task
  let stop
  const stopped = new Promise((_, reject) => {
    stop = () => {
      reject(new Error('已停止或运行超时'))
      Promise.resolve().then(cancel).catch(() => {})
    }
    if (signal.aborted) stop()
    else signal.addEventListener('abort', stop, { once: true })
  })
  try { return await Promise.race([stopped, task]) }
  finally { signal.removeEventListener('abort', stop) }
}

async function readJson(path) {
  try { return JSON.parse(await readFile(path, 'utf8')) } catch { return null }
}

// 每个任务有自己的授权、运行状态和取消信号。
export function createTraceTask(ctx, config, gitCommonRoot, blocked, task) {
  const drafting = task === 'drafting'
  const script = drafting ? 'draft_traces.py' : 'pack_traces.py'
  let running = null
  let readers = 0
  const repo = String(config.repo || '').trim()
  const timeoutMs = Math.max(60_000, Number(config.timeoutMs) || 600_000)
  let root, cwd, statePath, controller
  let disposed = false
  let python = String(config.python || '').trim()
  const state = { failures: 0 }

  async function locate() {
    if (root) return true
    if (!repo && config.discover === false) return false
    const candidates = repo ? [repo] : [pluginRoot,
      ...(ctx.get('sessions')?.list?.() || []).map(s => s.header?.cwd || s.cwd), process.cwd()]
    for (const dir of candidates) {
      if (!dir) continue
      try { await access(join(dir, 'scripts', script)) } catch { continue }
      cwd = resolve(dir)
      root = await gitCommonRoot(cwd)
      statePath = join(root, 'traces', task + '-state.json')
      const prior = await readJson(statePath)
      if (prior?.id) Object.assign(state, prior)
      if (drafting && state.running) {
        state.running = false
        state.summary = '上次沉淀中断。' + (state.progress?.failed ? draftSummary(state.progress, false) : '')
        await persist()
      }
      return true
    }
    return false
  }

  function policy(grant) {
    const session = grant.sessionId ? ctx.get('sessions')?.get?.(grant.sessionId) : null
    if (!session && grant.sessionId !== null) return null
    const p = ctx.get('sandboxPolicy')?.resolve(session ? { session } : undefined)
    if (!p || !['workspace-write', 'danger-full-access'].includes(p.mode) || p.mode !== grant.sandboxMode) return null
    return p.mode === 'workspace-write' ? { ...p, workspaceRoot: root } : p
  }

  async function runShell(command, grant, readsTraces = false, signal = controller.signal) {
    const shell = ctx.get('shell')
    signal.throwIfAborted()
    const sandboxPolicy = policy(grant)
    if (!sandboxPolicy) throw new Error('写入权限已改变，请在面板重新开启任务')
    const request = { command, workdir: cwd, signal, sandboxPolicy, timeoutMs, stdoutMaxBytes: 4194304,
      env: { PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' } }
    const spec = typeof shell.resolve === 'function' ? shell.resolve(request) : request
    const task = shell.execute ? Promise.resolve(shell.execute(spec)) : null
    const result = task
      ? task.then(t => typeof t.result === 'function' ? t.result() : t)
      : Promise.resolve(shell.run(spec))
    // 请求取消后宿主仍可能在读诊断。以实际命令结束为准，不能让排队的收尾提前写入。
    if (readsTraces) {
      readers++
      const done = () => { readers-- }
      result.then(done, done)
    }
    return untilStopped(result, signal, () => task?.then(t => t.cancel?.()))
  }

  async function probePython(grant) {
    for (const cmd of ['python3', 'python', 'py -3']) {
      try {
        const res = await runShell(cmd + ' -c "import sys, yaml; print(sys.version)"', grant)
        if (!res.sandbox?.denied && res.exitCode === 0 && /^3\./m.test(res.stdout?.text || '')) return cmd
      } catch { controller.signal.throwIfAborted() }
    }
    throw new Error('未找到可加载 PyYAML 的 Python 3，请检查 DSH 的 Python 环境')
  }

  async function tick() {
    if (disposed || !await locate()) return
    const grant = await readJson(join(root, 'traces', task + '.json'))
    const valid = grant?.repo && resolve(grant.repo) === cwd && /^\d+$/.test(grant.id)
    if (controller) {
      if (!valid || grant.id !== controller.requestId) controller.abort()
      return
    }
    if (!valid || disposed || !['now', 'all', 'enable'].includes(grant.action) || (drafting && grant.action === 'all')) return
    const fresh = grant.id !== state.id
    const manual = fresh && ['now', 'all'].includes(grant.action)
    if (!manual && (grant.enabled !== true || (!fresh && (state.paused || Date.parse(state.nextRun) > Date.now())))) return
    if (running || blocked()) return
    if (!policy(grant)) {
      // 没有执行过的请求不算已消费。权限恢复后仍要补跑。
      if (state.blockedRequest !== grant.id) {
        state.blockedRequest = grant.id
        await persist()
      }
      return
    }
    running = run(grant, fresh, manual)
    try { await running } finally { running = null }
  }

  async function run(grant, fresh, manual) {
    controller = new AbortController()
    controller.requestId = grant.id
    const timeout = setTimeout(() => controller.abort('timeout'), timeoutMs)
    const run = { id: grant.id, at: new Date().toISOString(), ok: false }
    if (drafting) Object.assign(run, { running: false, progress: {} })
    try {
      if (!python) python = await probePython(grant)
      const invoke = async (extra, signal) => {
        const result = await runShell(python + ' scripts/' + script + ' --request ' + grant.id + extra, grant, true, signal)
        let data
        try { data = JSON.parse(result.stdout?.text) } catch {}
        if (result.exitCode !== 0 || !data?.ok || result.sandbox?.denied) {
          throw new Error(data?.message || '执行失败，请检查 Python 环境和目录权限')
        }
        return data
      }
      if (drafting) {
        const signal = controller.signal
        const check = async () => {
          const current = await readJson(join(root, 'traces', 'drafting.json'))
          signal.throwIfAborted()
          if (current?.id !== grant.id || !policy(grant)) throw new Error('沉淀授权已改变')
          const model = ctx.get('agentDefaultModel')?.currentSelection?.()
          if (!model?.provider || !model.model || model.provider !== grant.provider || model.model !== grant.model) {
            throw new Error('默认模型已变化，请核对后重新开启自动沉淀')
          }
        }
        await check()
        const scan = await invoke('')
        clearTimeout(timeout) // 扫描完成后改为每条诊断单独计时。
        const publish = async () => {
          if (disposed) return
          await persist({ ...run, running: true, summary: draftSummary(run.progress, true) })
        }
        await draftTraces({ ctx, root, grant, invoke, check, signal, untilStopped, timeoutMs },
          scan, state.progress?.sid, run.progress, publish)
        run.summary = draftSummary(run.progress, false)
      } else {
        const data = await invoke(manual && grant.action === 'all' ? ' --all' : '')
        run.summary = '共 ' + data.total + ' 条，本次新增或更新 ' + data.changed + ' 条，移除 ' + (data.removed || 0) + ' 条'
        if (data.attached || data.omitted) run.summary += '。已附证据 ' + (data.attached || 0) + ' 份，其中原件 ' + (data.originals || 0) + ' 份，未附文件 ' + (data.omitted || 0) + ' 份，详见包内证据清单'
        if (data.errors.length) run.summary += '，跳过 ' + data.errors.length + ' 个无法读取的文件（' + data.errors[0] + '）'
      }
      run.ok = !run.progress?.failed.length
    } catch (e) {
      const message = controller.signal.aborted
        ? (controller.signal.reason === 'timeout' ? (drafting ? '扫描超时' : '打包超时') : '已停止')
        : String(e.message || e).slice(0, 240)
      run.summary = run.progress?.total ? draftSummary(run.progress, false) + '。' + message : message
    } finally {
      clearTimeout(timeout)
      controller = null
    }
    if (disposed) return
    const failures = run.ok ? 0 : (fresh ? 1 : state.failures + 1)
    const paused = failures >= MAX_FAILURES
    const nextRun = paused || !grant.enabled ? '' : new Date(Date.now() + dayMs).toISOString()
    delete state.blockedRequest
    Object.assign(state, run, { failures, paused, nextRun })
    await persist()
  }

  async function persist(snapshot = state) {
    const temp = statePath + '.' + process.pid + '.tmp'
    await writeFile(temp, JSON.stringify(snapshot), 'utf8')
    await rename(temp, statePath)
  }

  return {
    tick, state,
    get running() { return running },
    get reading() { return readers > 0 },
    dispose() {
      disposed = true
      controller?.abort()
    },
  }
}

// dsh-rsi-observatory —— host 半：实验台的数据与准备服务
//
// 职责三件：
//   1. 解析会话工作区（含桥脚本的那份检出）与 Python 解释器；
//   2. 经 shell 跑查看桥与准备桥，拿到归一化 JSON；
//   3. 注册 /rsi-observatory 的 prefix RPC 路由（list / detail / compare / proposals / proposal / prep）。
//
// 查看数据只经 RSIStore 的 open_store/read/history 取（在 scripts/rsi_observatory.py 里）。
// 准备页只把 payload 交给 scripts/rsi_prep.py；写配置的校验、冲突与备份都在脚本里，
// 本文件不读 JSONL、不解析事件、不写仓库。shell 服务缺席时返回 E_NO_SHELL。
//
// 路由信封与 dsh-sleuth-canvas 对齐：
//   POST <channel>/<endpoint>，body {type:'client-request', rpcId, method, payload}
//   应答 {type:'server-response', rpcId, result}，result 为 {ok,value} 或 {ok:false,error}
// 不用 connection.rpc.handle（owner 绑在 connection 服务自己的 ctx，注册时读不到 webServer）。

import { randomUUID } from 'node:crypto'
import { promises as fsp } from 'node:fs'
import os from 'node:os'
import path from 'node:path'

const CHANNEL = '/rsi-observatory'
const MAX_BODY_BYTES = 1024 * 1024
const SCRIPT_REL = 'scripts/rsi_observatory.py'
const PREP_SCRIPT = 'scripts/rsi_prep.py'
const PREP_ACTIONS = new Set([
  'proposal-pr-agent-defaults', 'proposal-pr-agent-task',
  'trace-step',
  'traces', 'attribute', 'attributions', 'attribution-task', 'attribution-import',
  'proposal-compare', 'proposal-task', 'proposal-tasks', 'proposal-import',
  'proposal-export', 'proposal-delivery', 'proposal-prs',
  'proposal-refs', 'proposal-refresh-main', 'proposal-pr-defaults', 'proposal-pr-preview', 'proposal-pr-create',
  'proposal-batch-preview', 'proposal-batch-validate', 'proposal-batch-prepare', 'proposal-batch-create',
  'validation-package', 'validation-packages', 'validation-package-load',
  'config-render', 'config-backups', 'config-restore',
  'scenario-files',
  'attribution-prepare',
  'bootstrap', 'read', 'validate', 'save', 'seed-files', 'seed-slice',
  'mount', 'explore-state', 'scope-preview',
  'effective', 'materials', 'protocol', 'generate', 'preps', 'prep-load',
  'runs', 'run-monitor', 'run-start', 'run-control', 'run-session', 'run-session-bind',
  'candidate-read', 'candidate-fork', 'candidate-proposal', 'proposal-candidate', 'validation-save', 'validation-task',
  'validation-read', 'judge-preview', 'validation-finalize',
])
const DEFAULT_CACHE_TTL_MS = 30000
// 只读准备动作：同会话同参数在缓存窗口内复用，避免每次打开面板都重起 Python。
const READ_PREP_ACTIONS = new Set([
  'bootstrap', 'preps', 'validation-packages', 'validation-package-load', 'prep-load',
  'traces', 'attributions', 'proposal-tasks', 'proposal-refs',
  'effective', 'seed-files', 'read', 'config-render', 'config-backups', 'validate',
  'materials', 'protocol', 'scenario-files', 'runs', 'run-monitor',
  'candidate-read', 'proposal-candidate', 'proposal-compare', 'validation-read',
  'judge-preview',
  'proposal-prs', 'proposal-pr-defaults', 'proposal-pr-preview',
  'mount', 'explore-state', 'scope-preview',
])
const ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/
const PARETO_METRICS = new Set([
  'score', 'baseline_score', 'case_hit', 'root_cause', 'fix', 'routing',
  'follow_ups', 'cost.tokens', 'cost.calls', 'cost.ms', 'steps',
])
const PYTHON_RE = /^[A-Za-z0-9._:/\\-]+(?: -3)?$/
const PYTHON_CANDIDATES = ['python3', 'python', 'py -3']

function codedError(code, message, details) {
  const error = new Error(message)
  error.code = code
  error.details = details === undefined ? {} : details
  return error
}

function stdoutText(result) {
  return result && result.stdout && typeof result.stdout.text === 'string' ? result.stdout.text : ''
}

function stderrText(result) {
  return result && result.stderr && typeof result.stderr.text === 'string' ? result.stderr.text : ''
}

// 两种 shell 形状都要吃：动态沙箱的 run(spec)，或常驻服务的 execute(spec) + result()。
async function runShell(shell, spec) {
  if (typeof shell.run === 'function') return await shell.run(spec)
  if (typeof shell.execute === 'function') {
    const execution = await shell.execute(spec)
    return typeof execution.result === 'function' ? await execution.result() : execution
  }
  throw codedError('E_NO_SHELL', 'shell 服务没有 run/execute，实验台取不到数据')
}

export function apply(ctx, config) {
  const options = config && typeof config === 'object' ? config : {}
  const configRepo = typeof options.repo === 'string' && options.repo.trim() ? options.repo.trim() : ''
  const configPython = typeof options.python === 'string' && options.python.trim() ? options.python.trim() : ''
  const cacheTtlMs = Number.isFinite(Number(options.cacheTtlMs)) && Number(options.cacheTtlMs) > 0
    ? Number(options.cacheTtlMs)
    : DEFAULT_CACHE_TTL_MS

  const handlers = new Map()
  const cache = new Map()
  let pythonCmd = ''

  function readPolicy(sessionId) {
    const service = ctx.get('sandboxPolicy')
    if (!service || typeof service.resolve !== 'function') return undefined
    const sessions = ctx.get('sessions')
    let session = null
    try {
      session = sessionId && sessions ? sessions.get(sessionId) : null
    } catch (error) {
      session = null
    }
    if (!session && sessions && typeof sessions.list === 'function') {
      try {
        for (const item of sessions.list() || []) {
          if (item && item.header && item.header.cwd) {
            session = item
            break
          }
        }
      } catch (error) {
        session = null
      }
    }
    try {
      const policy = session ? service.resolve({ session }) : service.resolve()
      return policy && typeof policy.mode === 'string' ? policy : undefined
    } catch (error) {
      return undefined
    }
  }

  function sessionCwds(sessionId) {
    const dirs = []
    if (configRepo) dirs.push(configRepo)
    const sessions = ctx.get('sessions')
    if (!sessions) return dirs.filter((dir, index) => dirs.indexOf(dir) === index)
    if (sessionId) {
      try {
        const session = sessions.get(sessionId)
        if (session && session.header && session.header.cwd) dirs.push(String(session.header.cwd))
      } catch (error) {
        // 会话不在列表里：继续用其余候选
      }
    }
    try {
      for (const session of sessions.list() || []) {
        const cwd = session && session.header && session.header.cwd
        if (cwd) dirs.push(String(cwd))
      }
    } catch (error) {
      // 拿不到会话列表：只剩 config.repo / 直接候选
    }
    return dirs.filter((dir, index) => dir && dirs.indexOf(dir) === index)
  }

  async function pickRepo(sessionId) {
    const dirs = sessionCwds(sessionId)
    if (!dirs.length) return null
    const fs = ctx.get('fs')
    if (!fs || typeof fs.resolve !== 'function' || typeof fs.stat !== 'function') {
      // 没有 fs 就不猜：把第一个候选交给 shell，脚本不存在时由它的报错暴露
      return dirs[0]
    }
    for (const dir of dirs) {
      try {
        const target = await fs.resolve(SCRIPT_REL, { cwd: dir })
        await fs.stat(target)
        return dir
      } catch (error) {
        // 这个候选不含桥脚本：试下一个
      }
    }
    return null
  }

  function shellResolve(command, cwd, policy) {
    const shell = ctx.get('shell')
    const spec = shell.resolve({
      command,
      workdir: cwd,
      stdoutMaxBytes: 4 * 1024 * 1024,
      env: { PYTHONIOENCODING: 'utf-8' },
      ...(policy ? { sandboxPolicy: policy } : {}),
    })
    return spec
  }

  async function resolvePython(shell, cwd, policy) {
    if (configPython) {
      if (!PYTHON_RE.test(configPython)) {
        throw codedError('E_NO_PYTHON', 'Config.python 含不支持的字符：' + configPython)
      }
      return configPython
    }
    if (pythonCmd) return pythonCmd
    const failures = []
    for (const candidate of PYTHON_CANDIDATES) {
      try {
        const result = await runShell(shell, shellResolve(candidate + ' --version', cwd, policy))
        const output = stdoutText(result) + '\n' + stderrText(result)
        if (result && result.exitCode === 0 && /Python 3\./.test(output)) {
          pythonCmd = candidate
          return candidate
        }
        failures.push(candidate + ' 不可用（退出码 ' + String(result && result.exitCode) + '）')
      } catch (error) {
        failures.push(candidate + ' 执行失败：' + String((error && error.message) || error))
      }
    }
    throw codedError(
      'E_NO_PYTHON',
      '未找到可用的 Python 3 解释器（已试 ' + PYTHON_CANDIDATES.join(' / ') + '）——'
        + '实验台的数据桥需要它；装好 Python 3 并放进 PATH，或在 Config.python 指定解释器。'
        + (failures.length ? '\n' + failures.join('\n') : ''),
    )
  }

  async function runBridge(sessionId, args) {
    const shell = ctx.get('shell')
    if (!shell || (typeof shell.run !== 'function' && typeof shell.execute !== 'function')) {
      throw codedError('E_NO_SHELL', '当前宿主不提供 shell 服务，实验台取不到数据。')
    }
    const cwd = await pickRepo(sessionId)
    if (!cwd) {
      throw codedError(
        'E_NO_REPO',
        '定位不到含 ' + SCRIPT_REL + ' 的检出：请在 Config.repo 填绝对路径，或从该检出开一个会话。',
      )
    }
    const policy = readPolicy(sessionId)
    const python = await resolvePython(shell, cwd, policy)
    // 面板与「准备页 + 生成命令」绑同一个检出：显式 --base 到该检出的运行时目录，
    // 否则脚本会按主检出归位，worktree 里生成的记录面板看不见。
    const base = path.join(cwd, '.s2-replay', 'evolve')
    const command = python + ' ' + SCRIPT_REL + ' ' + args.join(' ')
      + ' --base ' + JSON.stringify(base)
    let result
    try {
      result = await runShell(shell, shellResolve(command, cwd, policy))
    } catch (error) {
      if (error && error.code === 'E_NO_SHELL') throw error
      throw codedError(
        'E_BRIDGE',
        '实验台数据桥没跑起来：' + String((error && error.message) || error)
          + '\n手工复现：在仓库根目录执行 ' + command,
      )
    }
    const stdout = stdoutText(result)
    const stderr = stderrText(result)
    if (result && result.exitCode === 4) {
      throw codedError('E_NOT_FOUND', String(stderr || '找不到这条实验').slice(0, 800))
    }
    if (!stdout.trim()) {
      const message = String(stderr || '').slice(0, 800)
      if (/no module named ['"]?(yaml|pyyaml)/i.test(message)) {
        throw codedError(
          'E_PYTHON_DEPS',
          '运行实验台数据桥需要 PyYAML：' + python + ' -m pip install pyyaml 后重开面板。\n' + message,
          { command },
        )
      }
      throw codedError(
        'E_STORE',
        (message || '数据桥没有输出') + '\n脚本 ' + SCRIPT_REL + '（工作目录 ' + cwd + '）',
        { command },
      )
    }
    let data
    try {
      data = JSON.parse(stdout)
    } catch (error) {
      throw codedError('E_BRIDGE', SCRIPT_REL + ' 输出不是 JSON：' + String((error && error.message) || error))
    }
    return { data, cwd }
  }

  // 本地准备：payload 写临时文件再交给脚本，避免把多行配置拼进命令行。
  async function runPrep(sessionId, action, payload) {
    if (!PREP_ACTIONS.has(action)) {
      throw codedError('E_ARGS', '未知的准备动作：' + String(action))
    }
    const shell = ctx.get('shell')
    if (!shell || (typeof shell.run !== 'function' && typeof shell.execute !== 'function')) {
      throw codedError('E_NO_SHELL', '当前宿主不提供 shell 服务，准备页取不到数据。')
    }
    const cwd = await pickRepo(sessionId)
    if (!cwd) {
      throw codedError('E_NO_REPO',
        '定位不到含 ' + SCRIPT_REL + ' 的检出：请在 Config.repo 填绝对路径，或从该检出开一个会话。')
    }
    const policy = readPolicy(sessionId)
    const python = await resolvePython(shell, cwd, policy)
    const directory = await fsp.mkdtemp(path.join(os.tmpdir(), 'rsi-prep-'))
    const file = path.join(directory, 'payload.json')
    try {
      await fsp.writeFile(file, JSON.stringify(payload === undefined ? {} : payload), 'utf8')
      const base = path.join(cwd, '.s2-replay', 'evolve')
      const command = python + ' ' + PREP_SCRIPT + ' ' + action
        + ' --payload-file ' + JSON.stringify(file)
        + ' --base ' + JSON.stringify(base)
      let result
      try {
        result = await runShell(shell, shellResolve(command, cwd, policy))
      } catch (error) {
        if (error && error.code === 'E_NO_SHELL') throw error
        throw codedError('E_PREP', '准备脚本没跑起来：' + String((error && error.message) || error),
          { command })
      }
      const stdout = stdoutText(result)
      const stderr = stderrText(result)
      const detail = (stderr || stdout || '准备脚本失败').slice(0, 1200)
      if (/no module named ['"]?(yaml|pyyaml)/i.test(detail)) {
        throw codedError('E_PYTHON_DEPS',
          '运行准备页需要 PyYAML：' + python + ' -m pip install pyyaml 后重开面板。\n'
            + detail + '\n手工复现：' + command, { command })
      }
      if (result && result.exitCode !== 0) {
        throw codedError('E_PREP', detail + '\n手工复现：' + command, { command })
      }
      if (!stdout.trim()) {
        throw codedError('E_PREP',
          (stderr || '准备脚本没有输出').slice(0, 1200) + '\n手工复现：' + command,
          { command })
      }
      try {
        return JSON.parse(stdout)
      } catch (error) {
        throw codedError('E_PREP', '准备脚本输出不是 JSON：' + String((error && error.message) || error),
          { command })
      }
    } finally {
      await fsp.rm(directory, { recursive: true, force: true }).catch(() => {})
    }
  }

  async function cached(key, refresh, run) {
    const now = Date.now()
    if (!refresh) {
      const hit = cache.get(key)
      if (hit && hit.expiresAt > now) {
        if (hit.error) throw hit.error
        return hit.value
      }
    }
    try {
      const value = await run()
      remember(key, { expiresAt: now + cacheTtlMs, value })
      return value
    } catch (error) {
      // 失败同样按窗口复用（避免每次挂载都重跑一遍），但 refresh:true 能强制重试。
      remember(key, { expiresAt: now + cacheTtlMs, error })
      throw error
    }
  }

  // 带 draft 的读请求每次编辑都会换 key；超过上限时先清过期项，再按插入顺序淘汰。
  function remember(key, entry) {
    cache.set(key, entry)
    if (cache.size <= 200) return
    const now = Date.now()
    for (const [name, item] of cache) {
      if (item.expiresAt <= now) cache.delete(name)
    }
    while (cache.size > 200) cache.delete(cache.keys().next().value)
  }

  async function handleList(payload) {
    const sessionId = payload && typeof payload.sessionId === 'string' ? payload.sessionId : ''
    const refresh = Boolean(payload && payload.refresh)
    const result = await cached('list:' + sessionId, refresh,
      () => runBridge(sessionId, ['list', '--json']))
    return result.data
  }

  async function handleDetail(payload) {
    const sessionId = payload && typeof payload.sessionId === 'string' ? payload.sessionId : ''
    const refresh = Boolean(payload && payload.refresh)
    const key = payload && typeof payload.experimentId === 'string' ? payload.experimentId : ''
    if (!ID_RE.test(key)) {
      throw codedError('E_ARGS', 'experimentId 形状不对：只接受字母、数字与 . _ -，长度 1–64')
    }
    const result = await cached('detail:' + sessionId + ':' + key, refresh,
      () => runBridge(sessionId, ['detail', '--experiment', key, '--json']))
    return result.data
  }

  async function handleCompare(payload) {
    const sessionId = payload && typeof payload.sessionId === 'string' ? payload.sessionId : ''
    const refresh = Boolean(payload && payload.refresh)
    if (payload && payload.mode === 'pareto') {
      const rawIds = payload.experimentIds !== undefined
        ? payload.experimentIds
        : [payload.experimentA, payload.experimentB]
      if (!Array.isArray(rawIds)) {
        throw codedError('E_ARGS', 'pareto 需要 experimentIds 数组')
      }
      const ids = rawIds.map((value) => typeof value === 'string' ? value : '')
      if (ids.length > 20 || ids.length < 2) {
        throw codedError('E_ARGS', 'pareto 需要 2 到 20 条实验记录')
      }
      for (const key of ids) {
        if (!ID_RE.test(key)) {
          throw codedError('E_ARGS', 'experimentIds 形状不对：只接受字母、数字与 . _ -，长度 1–64')
        }
      }
      if (new Set(ids).size !== ids.length) {
        throw codedError('E_ARGS', 'experimentIds 不能重复')
      }
      const rawMetrics = payload.metrics === undefined ? ['score', 'cost.tokens'] : payload.metrics
      if (!Array.isArray(rawMetrics) || rawMetrics.length !== 2
          || rawMetrics.some((value) => typeof value !== 'string' || !PARETO_METRICS.has(value))
          || new Set(rawMetrics).size !== rawMetrics.length) {
        throw codedError('E_ARGS', 'pareto 需要两个不同的白名单指标')
      }
      const key = 'compare:pareto:' + sessionId + ':' + JSON.stringify(ids)
        + ':' + JSON.stringify(rawMetrics)
      const args = ['compare', '--mode', 'pareto']
      for (const id of ids) args.push('--experiment', id)
      for (const metric of rawMetrics) args.push('--metric', metric)
      args.push('--json')
      const result = await cached(key, refresh, () => runBridge(sessionId, args))
      return result.data
    }
    const first = payload && typeof payload.experimentA === 'string' ? payload.experimentA : ''
    const second = payload && typeof payload.experimentB === 'string' ? payload.experimentB : ''
    for (const key of [first, second]) {
      if (!ID_RE.test(key)) {
        throw codedError('E_ARGS', 'experimentA/B 形状不对：只接受字母、数字与 . _ -，长度 1–64')
      }
    }
    if (first === second) {
      throw codedError('E_ARGS', '对比需要两个不同的实验')
    }
    const result = await cached('compare:' + sessionId + ':' + first + ':' + second, refresh,
      () => runBridge(sessionId, ['compare', '--experiment', first,
        '--experiment', second, '--json']))
    return result.data
  }

  async function handleProposals(payload) {
    const sessionId = payload && typeof payload.sessionId === 'string' ? payload.sessionId : ''
    const refresh = Boolean(payload && payload.refresh)
    const result = await cached('proposals:' + sessionId, refresh,
      () => runBridge(sessionId, ['proposals', '--json']))
    return result.data
  }

  async function handleProposal(payload) {
    const sessionId = payload && typeof payload.sessionId === 'string' ? payload.sessionId : ''
    const refresh = Boolean(payload && payload.refresh)
    const key = payload && typeof payload.proposalId === 'string' ? payload.proposalId : ''
    if (!ID_RE.test(key)) {
      throw codedError('E_ARGS', 'proposalId 形状不对：只接受字母、数字与 . _ -，长度 1–64')
    }
    const result = await cached('proposal:' + sessionId + ':' + key, refresh,
      () => runBridge(sessionId, ['proposal', '--proposal', key, '--json']))
    return result.data
  }

  async function withSessionStates(action, data) {
    if (!data || typeof data !== 'object') return data
    if (action === 'run-monitor') {
      if (typeof data.agentSessionId !== 'string' || !data.agentSessionId) return data
      return await attachSessionState(data)
    }
    if (action !== 'runs' && action !== 'mount') return data
    const rows = Array.isArray(data.runs) ? data.runs : []
    if (!rows.some((row) => row && typeof row.agentSessionId === 'string' && row.agentSessionId)) return data
    const decorated = await Promise.all(rows.map(attachSessionState))
    return Object.assign({}, data, { runs: decorated })
  }

  async function attachSessionState(row) {
    if (!row || typeof row.agentSessionId !== 'string' || !row.agentSessionId) return row
    const controller = ctx.get('sessionController')
    if (!controller || typeof controller.state !== 'function') {
      return Object.assign({}, row, { agentSessionError: '当前 DSH 未提供会话状态接口' })
    }
    try {
      const state = await controller.state({ sessionId: row.agentSessionId }, new AbortController().signal)
      return Object.assign({}, row, { agentSession: state })
    } catch (error) {
      return Object.assign({}, row, { agentSessionError: String((error && error.message) || error) })
    }
  }

  async function startRunSession(paneSessionId, body) {
    const prepId = body && typeof body.prepId === 'string' ? body.prepId : ''
    const instruction = body && typeof body.instruction === 'string' ? body.instruction : ''
    if (!ID_RE.test(prepId)) throw codedError('E_ARGS', '实验标识形状不对')
    if (!instruction.trim() || instruction.length > 200000) {
      throw codedError('E_ARGS', '实验指令为空或超过 200000 个字符')
    }
    const controller = ctx.get('sessionController')
    const cwd = await pickRepo(paneSessionId)
    if (!cwd) throw codedError('E_NO_REPO', '定位不到含 ' + SCRIPT_REL + ' 的检出')
    const resume = body && (body.resume === 'prompt' || body.resume === 'bind') ? body.resume : ''
    let agentSessionId = body && typeof body.sessionId === 'string' ? body.sessionId.trim() : ''
    if (agentSessionId && !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/.test(agentSessionId)) {
      throw codedError('E_ARGS', 'sessionId 形状不对')
    }
    if (!agentSessionId && resume) {
      throw codedError('E_ARGS', '恢复会话操作需要提供已有 sessionId')
    }
    const canCreate = Boolean(controller && typeof controller.create === 'function')
    const canPrompt = Boolean(controller && typeof controller.prompt === 'function')
    if ((!agentSessionId && !canCreate) || (resume !== 'bind' && !canPrompt)) {
      const needs = []
      if (!agentSessionId && !canCreate) needs.push('创建会话')
      if (resume !== 'bind' && !canPrompt) needs.push('提交指令')
      throw codedError(
        'E_NO_SESSION',
        '当前 DSH 不提供' + needs.join('或') + '接口，指令没有发送。可以在实验监控中复制指令，按需填入会话。',
        { canCreate: canCreate, canPrompt: canPrompt },
      )
    }
    if (!agentSessionId) {
      let workspaceId
      const registry = ctx.get('workspaceRegistry')
      if (registry && typeof registry.resolveByPath === 'function') {
        try {
          const workspace = await registry.resolveByPath(cwd)
          if (workspace && typeof workspace.id === 'string') workspaceId = workspace.id
        } catch (error) {
          // 没有注册工作区时按 cwd 建会话。
        }
      }
      let created
      try {
        created = await controller.create(workspaceId ? { workspaceId } : { cwd })
      } catch (error) {
        throw codedError('E_SESSION_CREATE', '创建实验会话失败：' + String((error && error.message) || error))
      }
      agentSessionId = created && typeof created.sessionId === 'string' ? created.sessionId : ''
      if (!agentSessionId) throw codedError('E_SESSION_CREATE', '会话创建结果没有 sessionId')
    }
    if (resume !== 'bind') {
      try {
        await controller.prompt({
          requestId: randomUUID(),
          sessionId: agentSessionId,
          mode: 'queue',
          content: [{ type: 'text', text: instruction }],
        }, new AbortController().signal)
      } catch (error) {
        throw codedError('E_SESSION_PROMPT',
          '实验会话 ' + agentSessionId + ' 已创建，但提交指令失败：'
            + String((error && error.message) || error),
          { sessionId: agentSessionId, stage: 'prompt' })
      }
    }
    let bound
    try {
      bound = await runPrep(paneSessionId, 'run-session-bind', { prepId, agentSessionId })
    } catch (error) {
      throw codedError('E_SESSION_BIND',
        '实验会话 ' + agentSessionId + ' 已提交指令，但保存运行关联失败：'
          + String((error && error.message) || error),
        { sessionId: agentSessionId, stage: 'bind' })
    }
    if (!bound || bound.ok === false) {
      const detail = bound && Array.isArray(bound.errors) ? bound.errors.join('；') : ''
      throw codedError('E_SESSION_BIND',
        '实验会话 ' + agentSessionId + ' 已提交指令，但保存运行关联失败：' + (detail || '准备脚本没有确认'),
        { sessionId: agentSessionId, stage: 'bind' })
    }
    cache.clear()
    return { ok: true, sessionId: agentSessionId, run: bound.run || null }
  }

  async function handlePrep(payload) {
    const sessionId = payload && typeof payload.sessionId === 'string' ? payload.sessionId : ''
    const action = payload && typeof payload.action === 'string' ? payload.action : ''
    const body = payload && payload.payload && typeof payload.payload === 'object'
      ? payload.payload : {}
    if (action === 'run-session') {
      return startRunSession(sessionId, body)
    }
    if (!READ_PREP_ACTIONS.has(action)) {
      const result = await runPrep(sessionId, action, body)
      cache.clear()
      if (action === 'run-control' && result && result.ok !== false
          && (body.command === 'approve' || body.command === 'resume')
          && result.run && result.run.agentSessionId) {
        const controller = ctx.get('sessionController')
        try {
          if (!controller || typeof controller.prompt !== 'function') throw new Error('当前宿主缺少会话提交接口')
          await controller.prompt({ requestId: randomUUID(), sessionId: result.run.agentSessionId,
            mode: 'queue', content: [{ type: 'text', text:
              '实验控制状态已更新。继续原实验，从 experiment arms next 重新读取持久化状态，按原任务执行 next/apply 循环并登记结果；遇到暂停或停止立即遵守，不要重新初始化。多文件候选动作携带 files 完整映射，按快照评测并回写完整 files；长时间执行单个评估动作时可调用 experiment arms heartbeat --state <state> 刷新心跳。如仍有待确认动作，在对话中说明并等待用户决定，不在实验台审批。' }] },
          new AbortController().signal)
        } catch (error) {
          result.warning = '实验控制已保存，但继续执行指令未提交：' + String(error.message || error)
        }
      }
      return result
    }
    const key = 'prep:' + sessionId + ':' + action + ':' + JSON.stringify(body)
    const forceRefresh = Boolean(payload && payload.refresh) || Boolean(body && body.refresh)
    const result = await cached(key, forceRefresh, () => runPrep(sessionId, action, body))
    return withSessionStates(action, result)
  }

  handlers.set('rsi-list', handleList)
  handlers.set('rsi-detail', handleDetail)
  handlers.set('rsi-compare', handleCompare)
  handlers.set('rsi-proposals', handleProposals)
  handlers.set('rsi-proposal', handleProposal)
  handlers.set('rsi-prep', handlePrep)

  function registerRoute(webCtx) {
    const dispose = webCtx.effect(() => webCtx.webServer.register({
      kind: 'prefix',
      path: CHANNEL,
      handler: async (req, res) => {
        if (req.method !== 'POST') {
          res.setHeader('Allow', 'POST')
          res.writeHead(405)
          res.end()
          return
        }
        const rejection = webCtx.get('connection')?.requestRejection?.(req)
        if (rejection !== undefined) {
          res.writeHead(rejection)
          res.end(rejection === 401 ? 'unauthorized' : 'forbidden')
          return
        }
        const chunks = []
        let received = 0
        for await (const chunk of req) {
          received += chunk.length
          if (received > MAX_BODY_BYTES) {
            res.writeHead(413)
            res.end('payload too large')
            return
          }
          chunks.push(chunk)
        }
        let body
        try {
          body = JSON.parse(Buffer.concat(chunks).toString('utf8'))
        } catch (error) {
          res.writeHead(400)
          res.end('body is not JSON')
          return
        }
        const rawPath = new URL(req.url === undefined ? '/' : req.url, 'http://localhost').pathname
        const pathEndpoint = rawPath.startsWith(CHANNEL + '/') ? rawPath.slice(CHANNEL.length + 1) : ''
        const endpoint = pathEndpoint !== ''
          ? pathEndpoint
          : (typeof body.method === 'string' ? body.method : '')
        const handler = handlers.get(endpoint)
        let result
        if (handler === undefined) {
          result = {
            ok: false,
            error: { code: 'not-found', message: '未知的 RPC 端点: ' + endpoint, details: {} },
          }
        } else {
          try {
            const payload = body === undefined || body.payload === undefined ? {} : body.payload
            result = { ok: true, value: await handler(payload) }
          } catch (error) {
            result = {
              ok: false,
              error: {
                code: String((error && error.code) || 'internal'),
                message: String((error && error.message) || error),
                details: (error && error.details) || {},
              },
            }
          }
        }
        res.writeHead(200, { 'Content-Type': 'application/json' })
        res.end(JSON.stringify({
          type: 'server-response',
          rpcId: body === undefined ? undefined : body.rpcId,
          result,
        }))
      },
    }), 'dsh-rsi-observatory: ' + CHANNEL + ' rpc route')
    console.error('[dsh-rsi-observatory] RPC 路由已注册: ' + CHANNEL)
    return dispose
  }

  try {
    if (typeof ctx.inject !== 'function') {
      console.error('[dsh-rsi-observatory] ctx.inject 不可用，RPC 路由未注册')
    } else {
      ctx.inject(['webServer'], registerRoute)
    }
  } catch (error) {
    console.error('[dsh-rsi-observatory] webServer 服务不可用，RPC 路由未注册: '
      + String((error && error.message) || error))
  }

  return () => {
    handlers.clear()
    cache.clear()
  }
}

// 测试入口：纯函数从这里取，node 直跑 test/host.test.mjs。
export const __test = {
  CHANNEL,
  MAX_BODY_BYTES,
  SCRIPT_REL,
  PREP_SCRIPT,
  PREP_ACTIONS,
  ID_RE,
  PARETO_METRICS,
  runShell,
}

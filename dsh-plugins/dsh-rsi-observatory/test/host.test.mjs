// host 半测试：路由注册、两条 RPC 的信封、参数校验、错误码与结果复用窗口。
// 不依赖 DSH、不跑真 Python：shell 用 stub，数据用 fixtures。

import assert from 'node:assert/strict'
import test from 'node:test'
import { readFileSync } from 'node:fs'
import { apply, __test } from '../host/index.js'

const listFixture = JSON.parse(readFileSync(new URL('./fixtures/list.json', import.meta.url), 'utf8'))
const detailFixture = JSON.parse(readFileSync(new URL('./fixtures/detail.json', import.meta.url), 'utf8'))
const compareFixture = JSON.parse(readFileSync(new URL('./fixtures/compare.json', import.meta.url), 'utf8'))

function ok(text) {
  return { exitCode: 0, stdout: { text }, stderr: { text: '' } }
}

function fail(code, text) {
  return { exitCode: code, stdout: { text: '' }, stderr: { text } }
}

function makeShell(handler) {
  const calls = []
  const shell = {
    calls,
    resolve(spec) { return spec },
    async run(spec) {
      calls.push(spec)
      if (handler) {
        const result = handler(spec)
        if (result !== undefined) return result
      }
      const command = String(spec.command)
      if (command.includes('--version')) return ok('Python 3.12.0\n')
      if (command.includes(' list ')) return ok(JSON.stringify(listFixture))
      if (command.includes(' detail ')) return ok(JSON.stringify(detailFixture))
      if (command.includes(' compare ')) return ok(JSON.stringify(compareFixture))
      return fail(3, 'unexpected command: ' + command)
    },
  }
  return shell
}

function makeCtx(services) {
  const registered = []
  const webCtx = {
    get(name) { return services[name] },
    effect(fn) {
      const dispose = fn()
      return () => { if (typeof dispose === 'function') dispose() }
    },
    webServer: {
      register(options) {
        registered.push(options)
        return () => {}
      },
    },
  }
  const ctx = {
    get(name) { return services[name] },
    inject(names, callback) { callback(webCtx) },
  }
  return { ctx, webCtx, registered }
}

function makeSessions(cwd = '/repo') {
  return {
    get() { return { header: { cwd } } },
    list() { return [{ header: { cwd } }] },
  }
}

function makeRes() {
  return {
    status: 0,
    headers: {},
    body: '',
    setHeader(key, value) { this.headers[key] = value },
    writeHead(status) { this.status = status },
    end(text) { this.body = text === undefined ? '' : String(text) },
  }
}

async function post(route, endpoint, payload, options = {}) {
  const method = options.method || 'POST'
  const req = {
    method,
    url: '/rsi-observatory/' + endpoint,
    async *[Symbol.asyncIterator]() {
      yield Buffer.from(JSON.stringify({
        type: 'client-request',
        rpcId: options.rpcId || 'r1',
        method: endpoint,
        payload: payload === undefined ? {} : payload,
      }))
    },
  }
  const res = makeRes()
  await route.handler(req, res)
  return { status: res.status, body: res.body ? JSON.parse(res.body) : null }
}

test('注册一条 prefix 路由并返回卸载函数', () => {
  const shell = makeShell()
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  const dispose = apply(ctx, {})
  assert.equal(registered.length, 1)
  assert.equal(registered[0].kind, 'prefix')
  assert.equal(registered[0].path, __test.CHANNEL)
  assert.equal(typeof dispose, 'function')
  dispose()
  assert.equal(__test.SCRIPT_REL, 'scripts/rsi_observatory.py')
  assert.ok(__test.PREP_ACTIONS.has('candidate-read'))
  assert.ok(__test.PREP_ACTIONS.has('validation-save'))
  assert.ok(__test.PREP_ACTIONS.has('validation-task'))
  assert.ok(__test.PREP_ACTIONS.has('validation-read'))
  assert.ok(__test.PREP_ACTIONS.has('validation-finalize'))
  assert.ok(__test.PREP_ACTIONS.has('judge-preview'))
  assert.ok(__test.PREP_ACTIONS.has('proposal-task'))
  assert.ok(__test.PREP_ACTIONS.has('proposal-import'))
  assert.ok(__test.PREP_ACTIONS.has('proposal-refs'))
  assert.ok(__test.PREP_ACTIONS.has('proposal-refresh-main'))
  assert.ok(__test.PREP_ACTIONS.has('proposal-pr-defaults'))
  assert.ok(__test.PREP_ACTIONS.has('proposal-pr-preview'))
  assert.ok(__test.PREP_ACTIONS.has('proposal-pr-create'))
  assert.ok(__test.PREP_ACTIONS.has('validation-package'))
  assert.ok(__test.PREP_ACTIONS.has('validation-packages'))
  assert.ok(__test.PREP_ACTIONS.has('mount'))
  assert.ok(__test.PREP_ACTIONS.has('explore-state'))
  assert.ok(__test.PREP_ACTIONS.has('config-backups'))
  assert.ok(__test.PREP_ACTIONS.has('config-restore'))
})

test('rsi-list 返回 server-response 信封与 fixture 数据', async () => {
  const shell = makeShell()
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const { status, body } = await post(registered[0], 'rsi-list', { sessionId: 's1' })
  assert.equal(status, 200)
  assert.equal(body.type, 'server-response')
  assert.equal(body.rpcId, 'r1')
  assert.equal(body.result.ok, true)
  assert.equal(body.result.value.counts.experiments, listFixture.counts.experiments)
  const listCall = shell.calls.find((call) => String(call.command).includes(' list '))
  assert.ok(listCall, '应调用桥脚本的 list')
  assert.ok(listCall.command.includes('scripts/rsi_observatory.py list --json'))
  // 面板显式绑定该检出的运行时目录，避免 worktree 与主检出各读一份。
  assert.ok(listCall.command.includes('--base'))
  assert.ok(listCall.command.includes('.s2-replay'))
  assert.equal(listCall.workdir, '/repo')
})

test('rsi-detail 把 experimentId 作为固定参数传给桥脚本', async () => {
  const shell = makeShell()
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const { body } = await post(registered[0], 'rsi-detail', { experimentId: 'E-abc123' })
  assert.equal(body.result.ok, true)
  const detailCall = shell.calls.find((call) => String(call.command).includes(' detail '))
  assert.ok(detailCall)
  assert.ok(detailCall.command.includes('detail --experiment E-abc123 --json'))
})

test('rsi-compare 把两个实验作为固定参数传给桥脚本', async () => {
  const shell = makeShell()
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const { body } = await post(registered[0], 'rsi-compare', {
    experimentA: 'E-a1', experimentB: 'E-b2',
  })
  assert.equal(body.result.ok, true)
  assert.equal(body.result.value.schema, 'rsi-observatory-compare-v1')
  const compareCall = shell.calls.find((call) => String(call.command).includes(' compare '))
  assert.ok(compareCall)
  assert.ok(compareCall.command.includes('compare --experiment E-a1 --experiment E-b2 --json'))
})

test('rsi-compare 拒绝非法 id 与同一个实验', async () => {
  const shell = makeShell()
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const bad = await post(registered[0], 'rsi-compare', {
    experimentA: 'E-1; rm -rf /', experimentB: 'E-2',
  })
  assert.equal(bad.body.result.ok, false)
  assert.equal(bad.body.result.error.code, 'E_ARGS')
  const same = await post(registered[0], 'rsi-compare', {
    experimentA: 'E-1', experimentB: 'E-1',
  })
  assert.equal(same.body.result.ok, false)
  assert.equal(same.body.result.error.code, 'E_ARGS')
  assert.equal(shell.calls.length, 0)
})

test('rsi-compare pareto 校验记录集合与指标白名单并固定参数', async () => {
  const shell = makeShell((spec) => {
    if (String(spec.command).includes(' compare ') && String(spec.command).includes('--mode pareto')) {
      return ok(JSON.stringify({ schema: 'rsi-observatory-pareto-v1' }))
    }
    return undefined
  })
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const { body } = await post(registered[0], 'rsi-compare', {
    mode: 'pareto', experimentIds: ['E-a', 'E-b', 'E-c'], metrics: ['score', 'cost.tokens'],
  })
  assert.equal(body.result.ok, true)
  assert.equal(body.result.value.schema, 'rsi-observatory-pareto-v1')
  const call = shell.calls.find((item) => String(item.command).includes(' compare '))
  assert.ok(call.command.includes('compare --mode pareto --experiment E-a --experiment E-b --experiment E-c --metric score --metric cost.tokens --json'))
  const before = shell.calls.length
  const bad = await post(registered[0], 'rsi-compare', {
    mode: 'pareto', experimentIds: ['E-a', 'E-a'], metrics: ['score', 'cost.tokens'],
  })
  assert.equal(bad.body.result.error.code, 'E_ARGS')
  const badMetric = await post(registered[0], 'rsi-compare', {
    mode: 'pareto', experimentIds: ['E-a', 'E-b'], metrics: ['score', 'usage.tokens'],
  })
  assert.equal(badMetric.body.result.error.code, 'E_ARGS')
  const tooMany = await post(registered[0], 'rsi-compare', {
    mode: 'pareto', experimentIds: Array.from({ length: 21 }, (_, i) => 'E-' + i),
    metrics: ['score', 'cost.tokens'],
  })
  assert.equal(tooMany.body.result.error.code, 'E_ARGS')
  assert.equal(shell.calls.length, before)
})

test('rsi-compare side-by-side 与 pareto 缓存键分开', async () => {
  const shell = makeShell()
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  await post(registered[0], 'rsi-compare', { experimentA: 'E-a', experimentB: 'E-b' })
  await post(registered[0], 'rsi-compare', {
    mode: 'pareto', experimentIds: ['E-a', 'E-b'], metrics: ['score', 'cost.tokens'],
  })
  const compareCalls = shell.calls.filter((item) => String(item.command).includes(' compare '))
  assert.equal(compareCalls.length, 2)
  assert.ok(compareCalls[0].command.includes('compare --experiment E-a --experiment E-b --json'))
  assert.ok(compareCalls[1].command.includes('--mode pareto'))
})

test('rsi-proposals 与 rsi-proposal 走同一只读桥', async () => {
  const shell = makeShell((spec) => {
    if (String(spec.command).includes(' proposals ')) {
      return ok(JSON.stringify({ schema: 'rsi-observatory-v1', proposals: [], counts: { proposals: 0, versions: 0 } }))
    }
    if (String(spec.command).includes(' proposal ')) {
      return ok(JSON.stringify({ schema: 'rsi-observatory-v1', proposalId: 'P-1', versions: [] }))
    }
    return undefined
  })
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const listed = await post(registered[0], 'rsi-proposals', { sessionId: 's1' })
  assert.equal(listed.body.result.ok, true)
  assert.deepEqual(listed.body.result.value.proposals, [])
  const detail = await post(registered[0], 'rsi-proposal', { proposalId: 'P-1' })
  assert.equal(detail.body.result.ok, true)
  assert.equal(detail.body.result.value.proposalId, 'P-1')
  const proposalCall = shell.calls.find((call) => String(call.command).includes('proposal --proposal P-1 --json'))
  assert.ok(proposalCall)
})

test('rsi-proposal 拒绝非法提案编号', async () => {
  const shell = makeShell()
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const response = await post(registered[0], 'rsi-proposal', { proposalId: 'P-1; rm -rf /' })
  assert.equal(response.body.result.ok, false)
  assert.equal(response.body.result.error.code, 'E_ARGS')
  assert.equal(shell.calls.length, 0)
})

test('rsi-prep 放行新的提案与验证动作', async () => {
  const shell = makeShell((spec) => {
    if (String(spec.command).includes('rsi_prep.py proposal-task')) {
      return ok(JSON.stringify({ ok: true, taskId: 't1', instruction: 'x' }))
    }
    if (String(spec.command).includes('rsi_prep.py validation-package')) {
      return ok(JSON.stringify({ ok: true, id: 'v1', instruction: 'y' }))
    }
    if (String(spec.command).includes('rsi_prep.py proposal-pr-agent-')) {
      return ok(JSON.stringify({ ok: true, instruction: 'PR task' }))
    }
    return undefined
  })
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  for (const [action, payload] of [
    ['proposal-task', { name: 'x', requirement: 'y' }],
    ['validation-package', { proposalId: 'P-1' }],
    ['proposal-pr-agent-defaults', {}],
    ['proposal-pr-agent-task', { proposalId: 'P-1', targetRepo: 'another/repo', targetBranch: 'release' }],
  ]) {
    const response = await post(registered[0], 'rsi-prep', { sessionId: 's1', action, payload })
    assert.equal(response.body.result.ok, true, action)
  }
  assert.equal(shell.calls.filter((call) => String(call.command).includes('rsi_prep.py')).length, 4)
})

test('只读准备动作在缓存窗口内复用，写动作后作废，refresh 绕过缓存', async () => {
  const shell = makeShell((spec) => {
    const command = String(spec.command)
    if (command.includes('rsi_prep.py bootstrap')) return ok(JSON.stringify({ ok: true, loops: [] }))
    if (command.includes('rsi_prep.py effective')) return ok(JSON.stringify({ ok: true, params: {} }))
    if (command.includes('rsi_prep.py proposal-prs')) return ok(JSON.stringify({ ok: true, deliveries: [] }))
    if (command.includes('rsi_prep.py proposal-task')) return ok(JSON.stringify({ ok: true, taskId: 't1' }))
    return undefined
  })
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const prepared = (name) => shell.calls.filter((call) => String(call.command).includes('rsi_prep.py ' + name)).length
  const bootstrap = (extra) => post(registered[0], 'rsi-prep', Object.assign({
    sessionId: 's1', action: 'bootstrap', payload: {},
  }, extra || {}))
  await bootstrap()
  await bootstrap()
  assert.equal(prepared('bootstrap'), 1, '同一窗口内只跑一次')
  const effective = () => post(registered[0], 'rsi-prep', {
    sessionId: 's1', action: 'effective', payload: { draft: { loop: 'gepa' } },
  })
  await effective()
  await effective()
  assert.equal(prepared('effective'), 1, '带 draft 参数的读动作同样复用')
  const prs = (refresh) => post(registered[0], 'rsi-prep', {
    sessionId: 's1', action: 'proposal-prs', payload: { proposalId: 'P-1', refresh },
  })
  await prs(false)
  await prs(false)
  assert.equal(prepared('proposal-prs'), 1, 'PR 查询在窗口内复用')
  await prs(true)
  assert.equal(prepared('proposal-prs'), 2, '动作参数里的 refresh 强制重查')
  await post(registered[0], 'rsi-prep', { sessionId: 's1', action: 'proposal-task', payload: { name: 'x' } })
  await bootstrap()
  assert.equal(prepared('bootstrap'), 2, '写动作后缓存作废')
  await effective()
  assert.equal(prepared('effective'), 2, '写动作也清掉带参数的读缓存')
  await bootstrap({ refresh: true })
  assert.equal(prepared('bootstrap'), 3, 'refresh 绕过缓存')
})

test('rsi-prep 把 payload 写临时文件并调用准备脚本', async () => {
  const shell = makeShell((spec) => {
    if (String(spec.command).includes('rsi_prep.py bootstrap')) {
      return ok(JSON.stringify({ ok: true, loops: [] }))
    }
    return undefined
  })
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const { body } = await post(registered[0], 'rsi-prep', {
    sessionId: 's1', action: 'bootstrap', payload: { draft: { target: 'skill' } },
  })
  assert.equal(body.result.ok, true)
  assert.deepEqual(body.result.value.loops, [])
  const prepCall = shell.calls.find((call) => String(call.command).includes('rsi_prep.py bootstrap'))
  assert.ok(prepCall, '应调用准备脚本')
  assert.ok(prepCall.command.includes('--payload-file'))
  assert.ok(prepCall.command.includes('--base'))
  assert.equal(prepCall.workdir, '/repo')
})

test('rsi-prep 放行 runs 动作并原样返回运行列表', async () => {
  const shell = makeShell((spec) => {
    if (String(spec.command).includes('rsi_prep.py runs')) {
      return ok(JSON.stringify({ source: { base: '/repo/.s2-replay/evolve' },
                                 generated_at: '2026-12-09T01:02:03+00:00', runs: [] }))
    }
    return undefined
  })
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const { body } = await post(registered[0], 'rsi-prep', {
    sessionId: 's1', action: 'runs', payload: {},
  })
  assert.equal(body.result.ok, true)
  assert.deepEqual(body.result.value.runs, [])
  const runsCall = shell.calls.find((call) => String(call.command).includes('rsi_prep.py runs'))
  assert.ok(runsCall, '应调用准备脚本的 runs 动作')
})

test('批准实验后向原会话提交继续指令', async () => {
  const prompts = []
  const shell = makeShell((spec) => String(spec.command).includes('rsi_prep.py run-control')
    ? ok(JSON.stringify({ ok: true, run: { prepId: 'prep-1', agentSessionId: 'sess-1' } })) : undefined)
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions(),
    sessionController: { async prompt(request) { prompts.push(request); return { accepted: true } } } })
  apply(ctx, {})
  const { body } = await post(registered[0], 'rsi-prep', {
    sessionId: 's1', action: 'run-control', payload: { prepId: 'prep-1', command: 'approve', actionKey: 'key-1' },
  })
  assert.equal(body.result.value.ok, true)
  assert.equal(prompts.length, 1)
  assert.equal(prompts[0].sessionId, 'sess-1')
  assert.ok(prompts[0].content[0].text.includes('不要重新初始化'))
})

test('rsi-prep run-session 创建会话并提交指令', async () => {
  const calls = []
  const controller = {
    async create(request) {
      calls.push({ type: 'create', request })
      return { sessionId: 'sess-1' }
    },
    async prompt(request) {
      calls.push({ type: 'prompt', request })
      return { accepted: true }
    },
  }
  const shell = makeShell((spec) => {
    if (String(spec.command).includes('rsi_prep.py run-session-bind')) {
      return ok(JSON.stringify({ ok: true, run: { prepId: 'prep-1', agentSessionId: 'sess-1' } }))
    }
    return undefined
  })
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions(), sessionController: controller })
  apply(ctx, {})
  const { body } = await post(registered[0], 'rsi-prep', {
    sessionId: 's1', action: 'run-session',
    payload: { prepId: 'prep-1', instruction: '请开始实验' },
  })
  assert.equal(body.result.ok, true)
  assert.equal(body.result.value.sessionId, 'sess-1')
  assert.equal(calls[0].type, 'create')
  assert.equal(calls[0].request.cwd, '/repo')
  assert.equal(calls[1].type, 'prompt')
  assert.equal(calls[1].request.sessionId, 'sess-1')
  assert.equal(calls[1].request.content[0].text, '请开始实验')
  assert.ok(shell.calls.some((call) => String(call.command).includes('rsi_prep.py run-session-bind')))
})

test('rsi-prep run-session 在没有会话接口时明确失败', async () => {
  const shell = makeShell()
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const { body } = await post(registered[0], 'rsi-prep', {
    sessionId: 's1', action: 'run-session',
    payload: { prepId: 'prep-1', instruction: '请开始实验' },
  })
  assert.equal(body.result.ok, false)
  assert.equal(body.result.error.code, 'E_NO_SESSION')
  assert.equal(shell.calls.length, 0)
})

test('rsi-prep run-session 支持只提交指令或只修复关联', async () => {
  const calls = []
  const controller = {
    async create() { calls.push('create'); return { sessionId: 'new-session' } },
    async prompt(request) { calls.push('prompt:' + request.sessionId); return { accepted: true } },
  }
  const shell = makeShell((spec) => {
    if (String(spec.command).includes('rsi_prep.py run-session-bind')) {
      return ok(JSON.stringify({ ok: true, run: { prepId: 'prep-1', agentSessionId: 'sess-1' } }))
    }
    return undefined
  })
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions(), sessionController: controller })
  apply(ctx, {})
  const retried = await post(registered[0], 'rsi-prep', {
    sessionId: 's1', action: 'run-session',
    payload: { prepId: 'prep-1', instruction: '继续实验', sessionId: 'sess-1', resume: 'prompt' },
  })
  assert.equal(retried.body.result.ok, true)
  assert.deepEqual(calls, ['prompt:sess-1'])
  const repaired = await post(registered[0], 'rsi-prep', {
    sessionId: 's1', action: 'run-session',
    payload: { prepId: 'prep-1', instruction: '继续实验', sessionId: 'sess-1', resume: 'bind' },
  })
  assert.equal(repaired.body.result.ok, true)
  assert.deepEqual(calls, ['prompt:sess-1'])
  const missing = await post(registered[0], 'rsi-prep', {
    sessionId: 's1', action: 'run-session',
    payload: { prepId: 'prep-1', instruction: '继续实验', resume: 'bind' },
  })
  assert.equal(missing.body.result.ok, false)
  assert.equal(missing.body.result.error.code, 'E_ARGS')
})

test('rsi-prep run-session 提交失败时返回已有会话标识', async () => {
  const controller = {
    async create() { return { sessionId: 'sess-1' } },
    async prompt() { throw new Error('queue unavailable') },
  }
  const shell = makeShell()
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions(), sessionController: controller })
  apply(ctx, {})
  const { body } = await post(registered[0], 'rsi-prep', {
    sessionId: 's1', action: 'run-session',
    payload: { prepId: 'prep-1', instruction: '请开始实验' },
  })
  assert.equal(body.result.ok, false)
  assert.equal(body.result.error.code, 'E_SESSION_PROMPT')
  assert.equal(body.result.error.details.sessionId, 'sess-1')
  assert.equal(body.result.error.details.stage, 'prompt')
})

test('rsi-prep run-monitor 读取单个运行并附带会话状态', async () => {
  const shell = makeShell((spec) => {
    if (String(spec.command).includes('rsi_prep.py run-monitor')) {
      return ok(JSON.stringify({ ok: true, experimentId: 'EX-1', runId: 'EX-1',
        prepId: 'EX-1', status: 'running', agentSessionId: 'sess-1', events: [] }))
    }
    return undefined
  })
  const controller = {
    async state(request) {
      assert.equal(request.sessionId, 'sess-1')
      return { active: true, running: true, pendingInput: [] }
    },
  }
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions(), sessionController: controller })
  apply(ctx, {})
  const { body } = await post(registered[0], 'rsi-prep', {
    sessionId: 's1', action: 'run-monitor',
    payload: { prepId: 'EX-1', runId: 'EX-1', cursor: '4' }, refresh: true,
  })
  assert.equal(body.result.ok, true)
  assert.equal(body.result.value.agentSession.running, true)
  assert.ok(shell.calls.some((call) => String(call.command).includes('rsi_prep.py run-monitor')))
  assert.ok(__test.PREP_ACTIONS.has('run-monitor'))
})

test('rsi-prep runs 附带关联会话状态', async () => {
  const shell = makeShell((spec) => {
    if (String(spec.command).includes('rsi_prep.py runs')) {
      return ok(JSON.stringify({ runs: [
        { prepId: 'EX-1', agentSessionId: 'sess-1' },
        { prepId: 'EX-2' },
      ] }))
    }
    return undefined
  })
  const controller = {
    async state(request) {
      assert.equal(request.sessionId, 'sess-1')
      return { active: true, running: false, pendingInput: ['approval'] }
    },
  }
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions(), sessionController: controller })
  apply(ctx, {})
  const { body } = await post(registered[0], 'rsi-prep', {
    sessionId: 's1', action: 'runs', payload: {},
  })
  assert.equal(body.result.ok, true)
  assert.deepEqual(body.result.value.runs[0].agentSession,
    { active: true, running: false, pendingInput: ['approval'] })
  assert.equal(body.result.value.runs[1].agentSession, undefined)
})

test('rsi-prep 放行 preps 与 prep-load 动作', async () => {
  const shell = makeShell((spec) => {
    if (String(spec.command).includes('rsi_prep.py preps')) {
      return ok(JSON.stringify({ ok: true, preps: [] }))
    }
    if (String(spec.command).includes('rsi_prep.py prep-load')) {
      return ok(JSON.stringify({ ok: true, draft: { loop: 'gepa' } }))
    }
    return undefined
  })
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const listed = await post(registered[0], 'rsi-prep', {
    sessionId: 's1', action: 'preps', payload: {},
  })
  assert.equal(listed.body.result.ok, true)
  const loaded = await post(registered[0], 'rsi-prep', {
    sessionId: 's1', action: 'prep-load', payload: { id: 'gepa-routing-preview' },
  })
  assert.equal(loaded.body.result.ok, true)
  assert.equal(loaded.body.result.value.draft.loop, 'gepa')
})

test('诊断证据下钻经过 rsi-prep 白名单', async () => {
  const shell = makeShell(spec => String(spec.command).includes('rsi_prep.py trace-step')
    ? ok(JSON.stringify({ ok: true, traceId: 't1', events: [{ position: 2, event: { output: '原文' } }] }))
    : undefined)
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const response = await post(registered[0], 'rsi-prep', {
    sessionId: 's1', action: 'trace-step', payload: { traceId: 't1', step: 2, sha256: 'snapshot' },
  })
  assert.equal(response.body.result.ok, true)
  assert.equal(response.body.result.value.events[0].event.output, '原文')
})

test('rsi-prep 拒绝未知动作与未知端点', async () => {
  const shell = makeShell()
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const unknown = await post(registered[0], 'rsi-prep', { sessionId: 's1', action: 'rm-rf' })
  assert.equal(unknown.body.result.ok, false)
  assert.equal(unknown.body.result.error.code, 'E_ARGS')
  const missing = await post(registered[0], 'rsi-nope', {})
  assert.equal(missing.body.result.ok, false)
  assert.equal(missing.body.result.error.code, 'not-found')
})

test('experimentId 形状不对时在起子进程之前拒绝', async () => {
  const shell = makeShell()
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const { body } = await post(registered[0], 'rsi-detail', { experimentId: 'E-1; rm -rf /' })
  assert.equal(body.result.ok, false)
  assert.equal(body.result.error.code, 'E_ARGS')
  assert.equal(shell.calls.length, 0)
})

test('没有 shell 服务时返回 E_NO_SHELL', async () => {
  const { ctx, registered } = makeCtx({ sessions: makeSessions() })
  apply(ctx, {})
  const { body } = await post(registered[0], 'rsi-list', {})
  assert.equal(body.result.ok, false)
  assert.equal(body.result.error.code, 'E_NO_SHELL')
})

test('定位不到检出时返回 E_NO_REPO', async () => {
  const shell = makeShell()
  const { ctx, registered } = makeCtx({ shell })
  apply(ctx, {})
  const { body } = await post(registered[0], 'rsi-list', {})
  assert.equal(body.result.ok, false)
  assert.equal(body.result.error.code, 'E_NO_REPO')
  assert.equal(shell.calls.length, 0)
})

test('store 读失败映射到 E_STORE 并保留 stderr 原文', async () => {
  const shell = makeShell((spec) => {
    if (String(spec.command).includes(' list ')) {
      return fail(3, 'error: RecordError: invalid JSON in /repo/.s2-replay/evolve/rsi-events.jsonl line 2')
    }
    return undefined
  })
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const { body } = await post(registered[0], 'rsi-list', {})
  assert.equal(body.result.ok, false)
  assert.equal(body.result.error.code, 'E_STORE')
  assert.match(body.result.error.message, /invalid JSON/)
})

test('缺 PyYAML 映射到 E_PYTHON_DEPS', async () => {
  const shell = makeShell((spec) => {
    if (String(spec.command).includes(' list ')) {
      return fail(1, "ModuleNotFoundError: No module named 'yaml'")
    }
    return undefined
  })
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const { body } = await post(registered[0], 'rsi-list', {})
  assert.equal(body.result.ok, false)
  assert.equal(body.result.error.code, 'E_PYTHON_DEPS')
})

test('Config.python 接受带盘符的 Windows 绝对路径', async () => {
  const shell = makeShell()
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, { python: 'C:/Python312/python.exe' })
  const { body } = await post(registered[0], 'rsi-list', { sessionId: '', refresh: true })
  assert.equal(body.result.ok, true)
  assert.ok(shell.calls.some((call) => String(call.command)
    .startsWith('C:/Python312/python.exe scripts/rsi_observatory.py list ')))
})

test('结果按窗口复用，refresh 绕过窗口', async () => {
  const shell = makeShell()
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  await post(registered[0], 'rsi-list', {})
  await post(registered[0], 'rsi-list', {})
  const countList = () => shell.calls.filter((call) => String(call.command).includes(' list ')).length
  assert.equal(countList(), 1)
  await post(registered[0], 'rsi-list', { refresh: true })
  assert.equal(countList(), 2)
})

test('失败结果同样按窗口复用，但可被 refresh 强制重试', async () => {
  let attempt = 0
  const shell = makeShell((spec) => {
    if (String(spec.command).includes(' list ')) {
      attempt += 1
      return attempt === 1 ? fail(3, 'boom') : ok(JSON.stringify(listFixture))
    }
    return undefined
  })
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const first = await post(registered[0], 'rsi-list', {})
  assert.equal(first.body.result.error.code, 'E_STORE')
  const second = await post(registered[0], 'rsi-list', {})
  assert.equal(second.body.result.error.code, 'E_STORE')
  const third = await post(registered[0], 'rsi-list', { refresh: true })
  assert.equal(third.body.result.ok, true)
})

test('非 POST 返回 405，未知端点返回 not-found', async () => {
  const shell = makeShell()
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const wrongMethod = await post(registered[0], 'rsi-list', {}, { method: 'GET' })
  assert.equal(wrongMethod.status, 405)
  const unknown = await post(registered[0], 'rsi-nope', {})
  assert.equal(unknown.body.result.ok, false)
  assert.equal(unknown.body.result.error.code, 'not-found')
})

test('只有 execute 形状的 shell 也能跑通（execute + result）', async () => {
  const calls = []
  const handler = (spec) => {
    const command = String(spec.command)
    if (command.includes('--version')) return ok('Python 3.12.0\n')
    if (command.includes(' list ')) return ok(JSON.stringify(listFixture))
    return fail(3, 'unexpected')
  }
  const shell = {
    calls,
    resolve(spec) { return spec },
    async execute(spec) {
      calls.push(spec)
      return { async result() { return handler(spec) } }
    },
  }
  const { ctx, registered } = makeCtx({ shell, sessions: makeSessions() })
  apply(ctx, {})
  const { body } = await post(registered[0], 'rsi-list', {})
  assert.equal(body.result.ok, true)
  const listCall = calls.find((call) => String(call.command).includes(' list '))
  assert.ok(listCall)
})

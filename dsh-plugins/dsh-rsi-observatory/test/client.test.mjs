// client 半测试：模块形态、主导航、纯展示工具与各页首屏。
// 用 vm + mock React，不依赖 DSH、不碰浏览器；真实交互仍在宿主或本地替身里验收。

import assert from 'node:assert/strict'
import test from 'node:test'
import vm from 'node:vm'
import { readFileSync } from 'node:fs'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const src = readFileSync(new URL('../lib/client.js', import.meta.url), 'utf8')

const BOOT = {
  ok: true,
  root: '/repo',
  base: '/repo/.s2-replay/evolve',
  defaults: { target: 'skill', loop: 'gepa', recipe: '' },
  targets: [
    { id: 'skill', description: '诊断说明' },
    { id: 'knowledge', description: '知识条目' },
  ],
  regions: [
    { id: 'diagnose.routing_hints', targetKind: 'skill', description: 'triage 提示、追问顺序、路由提示；不改 phase' },
    { id: 'diagnose.knowledge_usage', targetKind: 'skill', description: '知识检索顺序与候选数' },
  ],
  loops: [
    { id: 'gepa', kind: 'search', targets: ['skill'], roles: ['eval'], params: { population: 4 }, description: '多改法与不同样本优势' },
    { id: 'baseline', kind: 'control', targets: ['skill'], roles: ['eval'], params: {}, description: '对照臂' },
  ],
  recipes: [
    { id: 'gepa-default', loop: 'gepa', description: 'GEPA 默认配方', params: { population: 4 } },
  ],
  proposalPolicies: [{ id: 'alphaevolve', description: '按场景选择提案' }],
  samples: [
    { id: 'S-EVAL', purpose: 'evaluation', status: 'active', path: 'samples/S-EVAL.yaml', title: '评估样本' },
    { id: 'S-TEST', purpose: 'test', status: 'active', path: 'samples/S-TEST.yaml', title: '测试样本' },
  ],
  configDefaults: {
    global: { evolution: { role: 'maintainer', policy: { decision: { alpha: 0.1 } } } },
    recipes: { 'gepa-default': { params: { population: 4, seed: 0 } } },
  },
  policy: {
    objective: { primary: 'case_hit', hard_constraints: ['safety', 'fix'] },
    decision: { method: 'paired_binary', alpha: 0.1 },
    samples: { field_eval: 9 },
    rubrics: { case_version: 'case-v1', threshold: 0.7 },
  },
}

const PROPOSALS = [
  {
    proposalId: 'P-1', name: '路由提示按现象分组', summary: '路由提示按现象分组', problem: '工程师找不到对应现象',
    target: 'skill', component: 'diagnose.routing_hints', status: 'candidate',
    decision: 'insufficient', at: '2026-12-01T02:00:00Z', latestEventId: 'E-2',
    baselineEventId: 'E-1', versionCount: 2, headline: '改动 skills/diagnose/SKILL.md，1 处：新增 2 行，删除 1 行',
    files: ['skills/diagnose/SKILL.md'], hasCandidate: true, evidence: ['trace-1'],
    versions: [
      {
        eventId: 'E-1', at: '2026-12-01T01:00:00Z', kind: 'proposal', experimentId: '',
        name: '路由提示按现象分组', summary: '路由提示按现象分组', decision: '',
        headline: '改动 skills/diagnose/SKILL.md，1 处：新增 1 行，删除 0 行',
        hasCandidate: true, parent: null, diff: '--- a/SKILL.md\n+++ b/SKILL.md\n@@ -1 +1,2 @@\n+路由提示\n',
      },
      {
        eventId: 'E-2', at: '2026-12-01T02:00:00Z', kind: 'experiment', experimentId: 'EX-1',
        name: '路由提示按现象分组', summary: '路由提示按现象分组', decision: 'insufficient',
        headline: '改动 skills/diagnose/SKILL.md，1 处：新增 2 行，删除 1 行',
        hasCandidate: true, parent: 'E-1', diff: '--- a/SKILL.md\n+++ b/SKILL.md\n@@ -1 +1,2 @@\n-旧\n+路由提示\n+补充\n',
      },
    ],
    records: [],
    validations: [],
  },
]

function makeReact() {
  return {
    createElement(type, props, ...children) {
      return { type, props: props || {}, children }
    },
    useState(value) { return [value, () => {}] },
    useEffect() {},
    useMemo(fn) { return fn() },
  }
}

function loadPlugin(services = {}, reactOverride = null, globals = null) {
  let definition = null
  const documentStub = {
    head: { appendChild() {} },
    createElement() {
      return { dataset: {}, textContent: '', remove() {}, setAttribute() {} }
    },
  }
  const context = vm.createContext(Object.assign({
    window: { __ModuleLoader__: { load(value) { definition = value } } },
    document: documentStub,
    navigator: { clipboard: { writeText() { return Promise.resolve() } } },
    console,
    setInterval() { return 1 },
    clearInterval() {},
  }, globals || {}))
  vm.runInContext(src, context, { filename: 'client.js' })
  assert.ok(definition, 'client.js 应调用 window.__ModuleLoader__.load')
  assert.equal(definition.id, 'dsh-rsi-observatory')
  const React = reactOverride || makeReact()
  const plugin = definition.factory((name) => {
    assert.equal(name, 'react')
    return React
  })
  const slots = {
    inject(name, register) { register(); return () => {} },
    register(options, component) { return Object.assign({}, options, { component }) },
  }
  const ctx = {
    get(name) {
      return services[name] !== undefined ? services[name] : (name === 'slots' ? slots : undefined)
    },
    effect(fn) { const dispose = fn(); return () => { if (typeof dispose === 'function') dispose() } },
  }
  plugin.apply(ctx)
  return { plugin, documentStub }
}

function makeStatefulRuntime(delayMs = 8) {
  const components = new Map()
  let counters = new Map()
  let currentStore = null
  function begin(key) {
    if (!components.has(key)) components.set(key, { hooks: [], deps: [], effects: [], cursor: 0 })
    currentStore = components.get(key)
    currentStore.cursor = 0
  }
  const React = {
    createElement(type, props, ...children) {
      const merged = Object.assign({}, props || {})
      if (children.length === 1) merged.children = children[0]
      else if (children.length > 1) merged.children = children
      if (typeof type === 'function') {
        const name = (type.name || 'anon') + ':' + String(counters.get(type) || 0)
        counters.set(type, (counters.get(type) || 0) + 1)
        const parent = currentStore
        begin(name)
        const tree = type(merged)
        currentStore = parent
        return tree
      }
      return { $$el: true, type, props: merged }
    },
    useState(initial) {
      const store = currentStore
      const index = store.cursor++
      if (!(index in store.hooks)) store.hooks[index] = typeof initial === 'function' ? initial() : initial
      return [store.hooks[index], (next) => {
        store.hooks[index] = typeof next === 'function' ? next(store.hooks[index]) : next
      }]
    },
    useMemo(fn) {
      const store = currentStore
      const index = store.cursor++
      if (!(index in store.hooks)) store.hooks[index] = fn()
      return store.hooks[index]
    },
    useEffect(fn, deps) {
      const store = currentStore
      const index = store.cursor++
      const prev = store.deps[index]
      const same = prev && Array.isArray(deps) && deps.length === prev.length
        && deps.every((item, offset) => Object.is(item, prev[offset]))
      if (same) return
      store.deps[index] = deps
      store.effects.push(fn)
    },
    useCallback(fn, deps) {
      const store = currentStore
      const index = store.cursor++
      const prev = store.deps[index]
      if (prev && Array.isArray(deps) && deps.length === prev.deps.length
        && deps.every((item, offset) => Object.is(item, prev.deps[offset]))) {
        return prev.fn
      }
      store.deps[index] = { fn, deps }
      return fn
    },
  }
  function runEffects() {
    for (const store of components.values()) {
      const queue = store.effects.splice(0)
      for (const fn of queue) fn()
    }
  }
  async function render(component, props, rounds = 4) {
    let tree = null
    for (let round = 0; round < rounds; round += 1) {
      counters = new Map()
      begin('Page:0')
      tree = component(props)
      currentStore = null
      runEffects()
      await new Promise((resolve) => setTimeout(resolve, round === 0 ? delayMs * 3 : delayMs))
    }
    counters = new Map()
    begin('Page:0')
    tree = component(props)
    currentStore = null
    return tree
  }
  return { React, render }
}

function walkRuntime(node, visit) {
  if (node === null || node === undefined) return
  if (Array.isArray(node)) { node.forEach((item) => walkRuntime(item, visit)); return }
  if (typeof node === 'string' || typeof node === 'number') return
  if (!node.$$el && !node.props) return
  visit(node)
  walkRuntime(node.props && node.props.children, visit)
}

function findRuntimeInput(tree, predicate) {
  let found = null
  walkRuntime(tree, (node) => {
    if (found || !node.$$el) return
    if ((node.type === 'input' || node.type === 'textarea' || node.type === 'select')
      && predicate(node)) found = node
  })
  return found
}

function findRuntimeButton(tree, text) {
  let found = null
  walkRuntime(tree, (node) => {
    if (found || !node.$$el || node.type !== 'button') return
    if (runtimeText(node).indexOf(text) >= 0) found = node
  })
  return found
}

function runtimeText(node) {
  if (node === null || node === undefined) return ''
  if (Array.isArray(node)) return node.map(runtimeText).join(' ')
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (node.$$el) return runtimeText(node.props && node.props.children)
  return ''
}

function setRuntimeValue(node, value) {
  assert.ok(node && typeof node.props.onChange === 'function', '应找到可修改的输入')
  node.props.onChange({ target: { value } })
}

function toggleRuntimeCheckbox(node, checked) {
  assert.ok(node && typeof node.props.onChange === 'function', '应找到可切换的复选框')
  node.props.onChange({ target: { checked: checked !== false } })
}

function render(node) {
  if (node === null || node === undefined || node === false) return []
  if (typeof node === 'string' || typeof node === 'number') return [String(node)]
  if (Array.isArray(node)) return node.flatMap(render)
  const props = Object.assign({}, node.props || {})
  if (node.children && node.children.length) {
    props.children = node.children.length === 1 ? node.children[0] : node.children
  }
  if (typeof node.type === 'function') return render(node.type(props))
  if (typeof node.type === 'string' && Object.prototype.hasOwnProperty.call(props, 'value')) {
    return [String(props.value)]
  }
  return render(node.children || [])
}

function textOf(node) {
  return render(node).join(' ')
}

function visibleTextOf(node) {
  if (node === null || node === undefined || node === false) return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(visibleTextOf).join(' ')
  if (typeof node.type === 'function') {
    const props = Object.assign({}, node.props || {})
    if (node.children && node.children.length) {
      props.children = node.children.length === 1 ? node.children[0] : node.children
    }
    return visibleTextOf(node.type(props))
  }
  if (node.type === 'details' && !node.props.open) {
    return visibleTextOf(node.children.find((child) => child && child.type === 'summary'))
  }
  return visibleTextOf(node.children || [])
}

function panel(name, props) {
  const { plugin } = loadPlugin()
  return plugin.__test[name](Object.assign({}, props))
}

test('模块形态与三个注册面', () => {
  const { plugin } = loadPlugin()
  assert.equal(plugin.name, 'dsh-rsi-observatory')
  assert.ok(plugin.inject.includes('slots'))
  assert.ok(plugin.inject.includes('connection'))
  assert.ok(plugin.inject.includes('uiWorkspace'))

  const registered = []
  const slots = {
    inject(name, register) { registered.push({ name, entry: register() }); return () => {} },
    register(options, component) { return Object.assign({}, options, { component }) },
  }
  const ctx = {
    get(name) { return name === 'slots' ? slots : undefined },
    effect(fn) { const dispose = fn(); return () => { if (typeof dispose === 'function') dispose() } },
  }
  const dispose = plugin.apply(ctx)
  assert.equal(typeof dispose, 'function')
  const main = registered.find((item) => item.name === 'main')
  const side = registered.find((item) => item.name === 'sidebar.panellist')
  const composer = registered.find((item) => item.name === 'conversation.input.right')
  assert.ok(main)
  assert.equal(main.entry.key, 'rsi-observatory')
  assert.ok(side)
  assert.equal(side.entry.label, '实验台')
  assert.ok(composer)
  dispose()
})

test('一级入口按实验、实验监控、提案、分析和资源组织', () => {
  const { plugin } = loadPlugin()
  const labels = plugin.__test.TABS.map((item) => item.label)
  assert.equal(JSON.stringify(labels),
    JSON.stringify(['实验', '实验监控', '提案与交付', '分析', '资源']))
  const text = visibleTextOf(panel('Page', { sessionId: '' }))
  for (const label of labels) assert.ok(text.includes(label), label)
  assert.ok(!text.includes('开始页'))
  assert.ok(!text.includes('首页'))
})

test('Page 把探索分区收进二级导航，点击配置后可回到新建', async () => {
  const runtime = makeStatefulRuntime()
  const services = {
    connection: { rpc: { call: async (_channel, endpoint, payload) => {
      if (endpoint !== 'rsi-prep') return { ok: true, value: {} }
      if (payload.action === 'mount') {
        return { ok: true, value: {
          ok: true, bootstrap: BOOT, proposals: [], preps: [], validationPackages: [], runs: [],
          list: { experiments: [], searches: [] },
        } }
      }
      if (payload.action === 'explore-state') {
        return { ok: true, value: {
          ok: true, seedFiles: [],
          effective: { ok: true, params: { population: 4 }, budget: { target_runs: 4 } },
        } }
      }
      return { ok: true, value: { ok: true } }
    } } },
  }
  const { plugin } = loadPlugin(services, runtime.React)
  function experimentNavigation(tree) {
    const navs = []
    walkRuntime(tree, (node) => {
      if (node.$$el && node.type === 'nav') navs.push(node)
    })
    assert.equal(navs.length, 2, '只显示主导航和实验操作两级导航')
    assert.equal(navs[0].props['aria-label'], '实验台主导航')
    assert.equal(navs[1].props['aria-label'], '实验操作')
    return navs[1].props.children
  }

  let tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 6)
  const shell = tree.props.children
  assert.equal(shell.props.className, 'rsi-shell')
  const pageChildren = shell.props.children
  const glossaryIndex = pageChildren.findIndex((node) => node && node.type === 'details' && node.props['data-rsi-glossary'] === 'true')
  assert.ok(glossaryIndex >= 0, '主导航后有可见的术语表')
  assert.equal(pageChildren[glossaryIndex].props.open, true, '术语表默认展开，第一次使用无需再点开')
  assert.ok(glossaryIndex > pageChildren.findIndex((node) => node && node.type === 'nav' && node.props['aria-label'] === '实验台主导航'))
  assert.ok(glossaryIndex < pageChildren.findIndex((node) => node && node.type === 'main'))
  assert.ok(runtimeText(pageChildren[glossaryIndex]).includes('智能体（Agent）'))
  assert.ok(runtimeText(pageChildren[glossaryIndex]).includes('可改方面（Region）'))
  let buttons = experimentNavigation(tree)
  assert.equal(JSON.stringify(buttons.map((node) => runtimeText(node))),
    JSON.stringify(['新建实验', '探索执行包 0', 'Trace 归因', '新建验证', '验证执行包 0',
      '实验记录 0', '实验对比', '配置管理']))
  assert.equal(buttons[0].props['aria-pressed'], 'true')
  let internalTablist = null
  walkRuntime(tree, (node) => {
    if (node.$$el && node.props && node.props['aria-label'] === '探索实验分区') internalTablist = node
  })
  assert.equal(internalTablist, null, '实验中不再同时渲染第三层分区按钮')
  assert.ok(runtimeText(tree).includes('实验设置'))
  assert.ok(!runtimeText(tree).includes('新建与探索'))

  buttons.find((node) => runtimeText(node) === '新建验证').props.onClick()
  tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 4)
  assert.ok(runtimeText(tree).includes('选择已有提案'))
  buttons = experimentNavigation(tree)
  assert.equal(buttons.find((node) => runtimeText(node) === '新建验证').props['aria-pressed'], 'true')
  internalTablist = null
  walkRuntime(tree, (node) => {
    if (node.$$el && node.props && node.props['aria-label'] === '验证实验分区') internalTablist = node
  })
  assert.equal(internalTablist, null, '验证分区在实验导航下直接展示，不再叠加一层分区按钮')

  buttons.find((node) => runtimeText(node) === '验证执行包 0').props.onClick()
  tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 4)
  assert.ok(runtimeText(tree).includes('还没有验证执行包'))
  buttons = experimentNavigation(tree)
  assert.equal(buttons.find((node) => runtimeText(node) === '验证执行包 0').props['aria-pressed'], 'true')

  buttons.find((node) => runtimeText(node) === '实验记录 0').props.onClick()
  tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 4)
  assert.ok(runtimeText(tree).includes('按 eventId 定位'))
  buttons = experimentNavigation(tree)
  assert.equal(buttons.find((node) => runtimeText(node) === '实验记录 0').props['aria-pressed'], 'true')

  buttons.find((node) => runtimeText(node) === '实验对比').props.onClick()
  tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 4)
  assert.ok(runtimeText(tree).includes('选择两条记录'))
  buttons = experimentNavigation(tree)
  assert.equal(buttons.find((node) => runtimeText(node) === '实验对比').props['aria-pressed'], 'true')

  findRuntimeButton(tree, '分析').props.onClick()
  tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 4)
  let navCount = 0
  walkRuntime(tree, (node) => {
    if (node.$$el && node.type === 'nav') navCount += 1
  })
  assert.equal(navCount, 1, '顶层分析只保留一级导航')
  assert.ok(runtimeText(tree).includes('选择两条记录'))

  findRuntimeButton(tree, '实验').props.onClick()
  tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 4)
  buttons.find((node) => runtimeText(node) === '配置管理').props.onClick()
  tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 4)
  assert.ok(runtimeText(tree).includes('全局配置'))
  assert.ok(findRuntimeButton(tree, '保存全局配置'))
  buttons = experimentNavigation(tree)
  assert.equal(buttons.find((node) => runtimeText(node) === '配置管理').props['aria-pressed'], 'true')
  assert.equal(buttons.find((node) => runtimeText(node) === '新建实验').props['aria-pressed'], 'false')

  findRuntimeButton(tree, '实验').props.onClick()
  tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 4)
  assert.equal(findRuntimeButton(tree, '保存全局配置'), null)
  assert.ok(findRuntimeInput(tree, (node) => node.props['aria-label'] === '搜索算法'))
  buttons = experimentNavigation(tree)
  assert.equal(buttons.find((node) => runtimeText(node) === '新建实验').props['aria-pressed'], 'true')
})

test('实验监控显示真实运行状态并调用运行控制', async () => {
  const runtime = makeStatefulRuntime()
  const calls = []
  const monitor = {
    ok: true, experimentId: 'EX-1', runId: 'EX-1', prepId: 'EX-1', name: 'EX-1',
    status: 'waiting_approval', phase: 'evaluate', stage: 'arm',
    automationMode: 'assisted', loop: 'gepa', arm: 'gepa',
    target: 'skill', component: 'diagnose.routing_hints',
    startedAt: '2026-12-18T02:00:00+00:00',
    waitingApproval: true, actionKey: 'key-1', paused: false,
    agentSessionId: 'sess-1',
    agentSession: { active: true, running: true, pendingInput: ['question'] },
    updatedAt: '2026-12-18T02:00:00+00:00', secondsSinceUpdate: 5, stale: false,
    bestScore: 0.5, stopReason: null, algorithmStopReason: null,
    budget: { totals: { target_runs: { used: 1, limit: 4 }, tokens: { used: 50, limit: 1000 },
      worker_calls: { used: 0, limit: null } } },
    candidates: [
      { arm: 'gepa', candidateId: 'seed', parentIds: [], meanScore: 0.5,
        evaluated: 1, total: 1, status: 'evaluated', isInitial: true, isBest: true,
        textDigest: 'a'.repeat(64) },
    ],
    evaluations: [{ evaluationId: 'gepa:seed:s1', candidateId: 'seed', sampleId: 's1',
      score: 0.5, tokens: 50, at: '2026-12-18T02:00:00+00:00', source: 'decision_log' }],
    events: [{ seq: 1, kind: 'evaluate', candidateId: 'seed', sampleId: 's1', score: 0.5,
      at: '2026-12-18T02:00:00+00:00' }],
    currentAction: { kind: 'evaluate', candidateId: 'seed', sampleId: 's1' },
    nextCursor: '1', full: true, cursorReset: false,
  }
  const services = {
    connection: { rpc: { call: async (_channel, endpoint, payload) => {
      if (endpoint !== 'rsi-prep') return { ok: true, value: {} }
      calls.push(payload)
      if (payload.action === 'mount') return { ok: true, value: {
        ok: true, bootstrap: BOOT, proposals: [], preps: [], validationPackages: [],
        runs: [{ prepId: 'EX-1', name: 'EX-1', automationMode: 'assisted', phase: 'arm',
          waitingApproval: true, actionKey: 'key-1', pendingKind: 'evaluate',
          agentSessionId: 'sess-1' }],
        list: { experiments: [], searches: [] },
      } }
      if (payload.action === 'run-monitor') return { ok: true, value: monitor }
      if (payload.action === 'run-control') return { ok: true, value: { ok: true, run: {} } }
      return { ok: true, value: { ok: true } }
    } } },
    uiWorkspace: { openSession(id) { calls.push({ type: 'open', id }) } },
  }
  const { plugin } = loadPlugin(services, runtime.React)
  let tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 6)
  findRuntimeButton(tree, '实验监控').props.onClick()
  tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 8)
  assert.ok(runtimeText(tree).includes('等待对话确认'))
  assert.ok(runtimeText(tree).includes('EX-1'))
  assert.ok(runtimeText(tree).includes('Agent 会话活跃'))
  assert.ok(runtimeText(tree).includes('等待回答'))
  assert.ok(runtimeText(tree).includes('目标 诊断说明与流程 · 范围 diagnose.routing_hints'))
  assert.ok(runtimeText(tree).includes('开始时间 2026-12-18'))
  assert.equal(findRuntimeButton(tree, '批准当前动作'), null)
  findRuntimeButton(tree, '暂停').props.onClick()
  tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 6)
  assert.ok(calls.some((entry) => entry.action === 'run-control'
    && entry.payload.command === 'pause' && entry.payload.actionKey === 'key-1'))
  findRuntimeButton(tree, '打开会话').props.onClick()
  assert.ok(calls.some((entry) => entry.type === 'open' && entry.id === 'sess-1'))
})

test('会话状态文本区分待处理事项与读取失败', () => {
  const { plugin } = loadPlugin()
  const agentSessionText = plugin.__test.agentSessionText
  assert.equal(agentSessionText({
    agentSessionId: 's1', agentSession: { active: true, running: false, pendingInput: ['approval'] },
  }), '会话空闲 · 待人工处理：等待审批')
  assert.equal(agentSessionText({
    agentSessionId: 's1', agentSession: { active: false, running: false, pendingInput: [] },
  }), '会话未加载')
  assert.equal(agentSessionText({ agentSessionId: 's1', agentSessionError: '未提供状态接口' }),
    '会话状态不可读：未提供状态接口')
})

test('候选树只按记录中的父节点建树，缺失关系不推断', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  const tree = t.buildCandidateTree([
    { arm: 'gepa', candidateId: 'seed', parentIds: [], isInitial: true, status: 'evaluated' },
    { arm: 'gepa', candidateId: 'c1', parentIds: ['seed'], status: 'evaluated' },
    { arm: 'gepa', candidateId: 'c5', parentIds: ['c3'], status: 'evaluating' },
    { arm: 'gepa', candidateId: 'c6', parentIds: ['c3', 'c5'], status: 'pending' },
    { arm: 'other', candidateId: 'c1', parentIds: ['seed'], status: 'pending' },
  ])
  assert.equal(tree.roots.length, 3)
  assert.equal(tree.byKey['gepa:seed'].children[0].key, 'gepa:c1')
  assert.equal(tree.byKey['gepa:c5'].inheritance, 'missing')
  assert.equal(tree.byKey['gepa:c6'].children.length, 0)
  assert.equal(tree.byKey['other:c1'].inheritance, 'missing')
  assert.equal(t.monitorDisplayStatus({ status: 'running', stale: true }), 'running')
  assert.equal(t.monitorDisplayStatus({
    status: 'running', stale: false, agentSession: { active: false, running: false },
  }), 'waiting_agent')
  assert.equal(t.monitorDisplayStatus({
    status: 'running', stale: false, agentSession: { active: true, running: true },
  }), 'running')
  assert.equal(t.monitorDisplayStatus({
    status: 'waiting_result', stale: true, secondsSinceUpdate: 1400,
    currentAction: { kind: 'evaluate' }, agentSession: { active: true, running: true },
  }), 'waiting_result')
  assert.equal(t.monitorDisplayStatus({
    status: 'waiting_result', stale: true, secondsSinceUpdate: 1801,
    currentAction: { kind: 'evaluate' }, agentSession: { active: true, running: false },
  }), 'lost')
  assert.equal(t.monitorStatusLabel('waiting_approval'), '等待对话确认')
  assert.equal(t.monitorEventText({
    seq: 1, kind: 'evaluate', candidateId: 'c1', sampleId: 's1', score: 0.5,
  }), '评估完成：c1 · 样本 s1 · 评分 0.5')
  assert.equal(t.monitorEventText({
    seq: 2, kind: 'evaluate', eval: true, candidateId: 'seed', score: 1,
  }), '复评完成：seed · 评分 1')
})

test('监控增量按事件序号与评估编号去重合并', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  const events = t.mergeMonitorEvents(
    [{ seq: 1, kind: 'evaluate' }, { seq: 2, kind: 'action_issued' }],
    [{ seq: 2, kind: 'evaluate' }, { seq: 3, kind: 'reflect' }])
  assert.equal(JSON.stringify(events.map((item) => item.seq)), JSON.stringify([1, 2, 3]))
  assert.equal(events[1].kind, 'evaluate')
  const evaluations = t.mergeMonitorEvaluations(
    [{ evaluationId: 'x', source: 'candidate_scores', score: 0.1 }],
    [{ evaluationId: 'x', source: 'decision_log', score: 0.2 }])
  assert.equal(evaluations.length, 1)
  assert.equal(evaluations[0].score, 0.2)
})

test('实验监控展示候选树、缺失指标与候选正文', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const calls = []
  const monitor = {
    ok: true, experimentId: 'EX-1', runId: 'EX-1', prepId: 'EX-1', name: 'EX-1',
    status: 'running', phase: 'evaluate', stage: 'arm', automationMode: 'assisted',
    loop: 'gepa', arm: 'gepa', agentSessionId: 'sess-1',
    agentSession: { active: true, running: true, pendingInput: [] },
    updatedAt: '2026-12-18T02:00:00+00:00', secondsSinceUpdate: 3, stale: false,
    waitingApproval: false, paused: false, bestScore: 0.75,
    budget: { totals: {
      target_runs: { used: 2, limit: 4 },
      tokens: { used: null, limit: 1000 },
      worker_calls: { used: 1, limit: null },
    } },
    candidates: [
      { arm: 'gepa', candidateId: 'seed', parentIds: [], meanScore: 0.5,
        evaluated: 1, total: 1, status: 'evaluated', isInitial: true, isBest: false,
        textDigest: 'a'.repeat(64) },
      { arm: 'gepa', candidateId: 'c1', parentIds: ['seed'], meanScore: 0.75,
        evaluated: 1, total: 1, status: 'evaluated', isInitial: false, isBest: true,
        textDigest: 'b'.repeat(64) },
    ],
    evaluations: [{ evaluationId: 'gepa:c1:s1', candidateId: 'c1', sampleId: 's1',
      score: 0.75, tokens: null, at: '2026-12-18T02:00:00+00:00', source: 'decision_log' }],
    events: [{ seq: 1, kind: 'evaluate', candidateId: 'c1', sampleId: 's1',
      score: 0.75, at: '2026-12-18T02:00:00+00:00' }],
    currentAction: { kind: 'evaluate', candidateId: 'c1', sampleId: 's1' },
    nextCursor: '1', full: true, cursorReset: false,
  }
  const prep = async (action, payload) => {
    calls.push({ action, payload })
    if (action === 'run-monitor') return monitor
    if (action === 'candidate-read') {
      return { ok: true, text: '候选正文', textLength: 4 }
    }
    return { ok: true }
  }
  let tree = await runtime.render(plugin.__test.MonitorPanel, {
    sessionId: 's-1', prep, runs: [{ prepId: 'EX-1', name: 'EX-1' }], initialRun: 'EX-1',
  }, 5)
  const text = runtimeText(tree)
  assert.ok(text.includes('等待评估结果'))
  assert.ok(text.includes('Agent 会话活跃'))
  assert.ok(text.includes('GEPA · 候选池与反思改进'), '运行头使用公开算法名')
  assert.ok(text.includes('当前最优评分'))
  assert.ok(text.includes('c1'))
  assert.ok(text.includes('评估完成：c1 · 样本 s1 · 评分 0.75'))
  assert.ok(text.includes('未记录'))
  const candidate = findRuntimeButton(tree, 'c1')
  assert.ok(candidate)
  candidate.props.onClick()
  tree = await runtime.render(plugin.__test.MonitorPanel, {
    sessionId: 's-1', prep, runs: [{ prepId: 'EX-1', name: 'EX-1' }], initialRun: 'EX-1',
  }, 5)
  assert.ok(calls.some((call) => call.action === 'candidate-read'
    && call.payload.candidateId === 'c1' && call.payload.arm === 'gepa'))
  assert.ok(runtimeText(tree).includes('候选正文'))
})

test('监控轮询在上一轮未返回时不叠加请求，失败后下一轮仍可重试', async () => {
  const intervals = []
  const timers = {
    setInterval(fn, ms) { intervals.push({ fn, ms }); return intervals.length },
    clearInterval(id) { const item = intervals[id - 1]; if (item) item.cleared = true },
  }
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React, timers)
  const base = {
    ok: true, experimentId: 'EX-1', runId: 'EX-1', prepId: 'EX-1', name: 'EX-1',
    status: 'completed', phase: 'done', stage: 'done', automationMode: 'manual',
    loop: 'gepa', arm: 'gepa', agentSessionId: null, waitingApproval: false, paused: false,
    budget: { totals: {} }, candidates: [], evaluations: [], events: [],
    nextCursor: '1', full: true, cursorReset: false,
  }
  let polls = 0
  let settle = null
  const prep = (action, payload) => {
    if (action !== 'run-monitor') return Promise.resolve({ ok: true })
    polls += 1
    if (polls === 1) return Promise.resolve(base)
    return new Promise((resolve, reject) => { settle = { resolve, reject, payload } })
  }
  await runtime.render(plugin.__test.MonitorPanel, {
    sessionId: 's-1', prep, runs: [{ prepId: 'EX-1', name: 'EX-1' }], initialRun: 'EX-1',
  }, 5)
  const timer = intervals.find((item) => item.ms === 5000)
  assert.ok(timer, '首屏完成后应安装 5 秒轮询')
  assert.equal(polls, 1)

  timer.fn()
  assert.equal(polls, 2)
  assert.equal(settle.payload.cursor, '1')
  timer.fn()
  timer.fn()
  timer.fn()
  assert.equal(polls, 2, '上一轮挂起期间不应再发轮询请求')

  settle.reject(new Error('网络超时'))
  await new Promise((resolve) => setTimeout(resolve, 0))
  timer.fn()
  assert.equal(polls, 3, '失败结束后下一轮应能重试')
  timer.fn()
  assert.equal(polls, 3, '重试挂起期间仍不叠加')

  settle.resolve(Object.assign({}, base, {
    full: false, nextCursor: '2',
    events: [{ seq: 2, kind: 'reflect', candidateId: 'c1' }],
  }))
  await new Promise((resolve) => setTimeout(resolve, 0))
  timer.fn()
  assert.equal(polls, 4, '成功结束后下一轮应能继续')
  settle.resolve(Object.assign({}, base, { full: false, nextCursor: '2' }))
  await new Promise((resolve) => setTimeout(resolve, 0))
})

test('一键启动在保存会话关联失败后可以只修复关联', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const calls = []
  const monitorOpened = []
  let sessionAttempt = 0
  const prep = async (action, payload) => {
    calls.push({ action, payload })
    if (action === 'explore-state') {
      return { ok: true, seedFiles: [],
        effective: { ok: true, params: {}, budget: { target_runs: 4 } } }
    }
    if (action === 'generate') {
      return { ok: true, id: 'prep-1', traceName: '实验',
        dir: '.s2-replay/evolve/workspace/prep/prep-1',
        task: '运行 arms init，再循环 arms next/apply。' }
    }
    if (action === 'run-start') return { ok: true, run: { prepId: 'prep-1' } }
    if (action === 'run-session') {
      sessionAttempt += 1
      if (sessionAttempt === 1) {
        const failure = new Error('关联写入失败')
        failure.code = 'E_SESSION_BIND'
        failure.details = { sessionId: 'sess-1', stage: 'bind' }
        throw failure
      }
      return { ok: true, sessionId: 'sess-1' }
    }
    return { ok: true }
  }
  const props = { boot: BOOT, prep, preps: [], list: { searches: [] },
    source: { root: '/repo', base: '/repo/.s2-replay/evolve' },
    onOpenMonitor: function (id) { monitorOpened.push(id) } }
  let tree = await runtime.render(plugin.__test.ExplorePanel, props, 4)
  toggleRuntimeCheckbox(findRuntimeInput(tree,
    (node) => node.props['aria-label'] === '选择修改范围 路由与追问顺序'))
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  toggleRuntimeCheckbox(findRuntimeInput(tree, (node) => node.type === 'input'
    && node.props.type === 'checkbox' && node.props['aria-label'] === '选择样本 S-EVAL'))
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  setRuntimeValue(findRuntimeInput(tree, (node) => node.type === 'textarea'
    && node.props['aria-label'] === '初始版本'), '初始正文')
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  findRuntimeButton(tree, '开始实验').props.onClick()
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 6)
  assert.ok(runtimeText(tree).includes('修复会话关联'))
  assert.equal(monitorOpened.length, 0)
  findRuntimeButton(tree, '修复会话关联').props.onClick()
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 6)
  const sessions = calls.filter((call) => call.action === 'run-session')
  assert.equal(sessions.length, 2)
  assert.equal(sessions[1].payload.sessionId, 'sess-1')
  assert.equal(sessions[1].payload.resume, 'bind')
  assert.deepEqual(monitorOpened, ['prep-1'])
})

async function startWithNoSession({ previewBindFailure = false } = {}) {
  const runtime = makeStatefulRuntime()
  const startCalls = []
  const monitorOpened = []
  const calls = []
  const { plugin } = loadPlugin({
    uiWorkspace: {
      startSession(workspaceId, options) {
        startCalls.push({ workspaceId, options })
      },
    },
    workspaces: {
      list: {
        getSnapshot() {
          return { items: [{ workspaceId: 'dev', path: '/repo' }] }
        },
      },
    },
  }, runtime.React)
  let sessionAttempt = 0
  const prep = async (action, payload) => {
    calls.push({ action, payload })
    if (action === 'explore-state') {
      return { ok: true, seedFiles: [],
        effective: { ok: true, params: {}, budget: { target_runs: 4 } } }
    }
    if (action === 'generate') {
      return { ok: true, id: 'prep-1', traceName: '实验',
        dir: '.s2-replay/evolve/workspace/prep/prep-1',
        task: '运行 arms init，再循环 arms next/apply。' }
    }
    if (action === 'run-start') return { ok: true, run: { prepId: 'prep-1' } }
    if (action === 'run-session') {
      sessionAttempt += 1
      const failure = new Error(previewBindFailure && sessionAttempt === 1 ? '关联写入失败' : '当前宿主不能建立实验会话')
      failure.code = previewBindFailure && sessionAttempt === 1 ? 'E_SESSION_BIND' : 'E_NO_SESSION'
      if (failure.code === 'E_SESSION_BIND') failure.details = { sessionId: 'sess-1', stage: 'bind' }
      throw failure
    }
    return { ok: true }
  }
  const props = { boot: BOOT, prep, preps: [], list: { searches: [] },
    source: { root: '/repo', base: '/repo/.s2-replay/evolve' },
    onOpenMonitor: function (id) { monitorOpened.push(id) } }
  let tree = await runtime.render(plugin.__test.ExplorePanel, props, 4)
  toggleRuntimeCheckbox(findRuntimeInput(tree,
    (node) => node.props['aria-label'] === '选择修改范围 路由与追问顺序'))
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  toggleRuntimeCheckbox(findRuntimeInput(tree, (node) => node.type === 'input'
    && node.props.type === 'checkbox' && node.props['aria-label'] === '选择样本 S-EVAL'))
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  setRuntimeValue(findRuntimeInput(tree, (node) => node.type === 'textarea'
    && node.props['aria-label'] === '初始版本'), '初始正文')
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  findRuntimeButton(tree, '开始实验').props.onClick()
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 6)
  return { runtime, plugin, props, calls, startCalls, monitorOpened,
    getTree: () => tree, setTree: (next) => { tree = next } }
}

test('启动时宿主不提供实验会话接口，仍把完整指令交给工作区并直接打开该实验监控', async () => {
  const flow = await startWithNoSession()
  assert.deepEqual(flow.monitorOpened, ['prep-1'])
  assert.equal(flow.startCalls.length, 1)
  assert.equal(flow.startCalls[0].workspaceId, 'dev')
  assert.ok(flow.startCalls[0].options.prompt.includes('# 实验运行状态已建立'))
  assert.ok(flow.startCalls[0].options.prompt.includes('arms next'))
  assert.equal(flow.startCalls[0].options.prompt, flow.calls.find((call) => call.action === 'run-session').payload.instruction)
  assert.ok(runtimeText(flow.getTree()).includes('可在「实验监控」查看'))
  assert.equal(flow.calls.find((call) => call.action === 'run-session').payload.prepId, 'prep-1')
})

test('修复会话关联时宿主不提供实验会话接口，仍直接打开原实验监控', async () => {
  const flow = await startWithNoSession({ previewBindFailure: true })
  assert.deepEqual(flow.monitorOpened, [])
  assert.equal(flow.startCalls.length, 0)
  assert.ok(runtimeText(flow.getTree()).includes('修复会话关联'))
  findRuntimeButton(flow.getTree(), '修复会话关联').props.onClick()
  flow.setTree(await flow.runtime.render(flow.plugin.__test.ExplorePanel, flow.props, 6))
  const sessions = flow.calls.filter((call) => call.action === 'run-session')
  assert.equal(sessions.length, 2)
  assert.equal(sessions[1].payload.prepId, 'prep-1')
  assert.equal(sessions[1].payload.sessionId, 'sess-1')
  assert.equal(sessions[1].payload.resume, 'bind')
  assert.equal(flow.startCalls.length, 1)
  assert.equal(flow.startCalls[0].workspaceId, 'dev')
  assert.equal(flow.startCalls[0].options.prompt, sessions[1].payload.instruction)
  assert.deepEqual(flow.monitorOpened, ['prep-1'])
})

test('文案映射保留未知枚举原值', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  assert.equal(t.decisionLabel('accept'), '通过')
  assert.equal(t.decisionLabel('reject'), '拒绝')
  assert.equal(t.decisionLabel('insufficient'), '证据不足')
  assert.equal(t.decisionLabel(''), '未记录')
  assert.equal(t.decisionLabel('rejected'), '拒绝')
  assert.equal(t.decisionLabel('odd_value'), 'odd_value')
  assert.equal(t.statusLabel('new'), '未运行')
  assert.equal(t.statusLabel('unconfirmed'), '未确认')
  assert.equal(t.statusLabel('broken'), '已损坏')
  assert.equal(t.statusLabel('weird'), 'weird')
  assert.equal(t.targetLabel('skill'), '诊断说明与流程')
  assert.equal(t.roleLabel('eval'), '评估样本')
  assert.equal(t.purposeLabel('evaluation'), '评估')
  assert.equal(t.gapLabel('no_conclusion'), '缺少结论')
})

test('Trace 短名与改动摘要来自记录', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  assert.equal(t.traceTitle({ traceName: '路由提示 · GEPA', runId: 'x' }), '路由提示 · GEPA')
  assert.equal(t.traceTitle({ title: '旧标题' }), '旧标题')
  assert.equal(t.traceTitle({}), '(未命名)')
  assert.equal(t.changeHeadline({ headline: '改动 a，1 处' }), '改动 a，1 处')
  assert.equal(t.changeHeadline(null), '未记录改动')
  assert.equal(t.versionLabel(0), 'v1')
  assert.equal(t.versionLabel(2), 'v3')
})

test('版本按记录编号，父子关系只在记录里出现', () => {
  const { plugin } = loadPlugin()
  const rows = plugin.__test.versionRows(PROPOSALS[0].versions)
  assert.equal(rows[0].label, 'v1')
  assert.equal(rows[0].parentText, '未记录父子关系')
  assert.equal(rows[1].label, 'v2')
  assert.ok(rows[1].parentText.includes('E-1'))
})

test('差异行按 hunk 计算新旧行号', () => {
  const { plugin } = loadPlugin()
  const rows = plugin.__test.diffRows('--- a/a\n+++ b/a\n@@ -1,2 +1,2 @@\n-old\n+new\n same\n')
  assert.equal(rows.filter((row) => row.kind === 'add').length, 1)
  assert.equal(rows.filter((row) => row.kind === 'del').length, 1)
  assert.equal(rows.filter((row) => row.kind === 'context').length, 1)
  assert.equal(rows.find((row) => row.kind === 'del').old, 1)
  assert.equal(rows.find((row) => row.kind === 'add').new, 1)
})

test('配置说明都包含是什么、作用、修改影响', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  for (const path of ['evolution.role', 'evolution.policy.decision.alpha']) {
    const text = t.configHelp(path)
    assert.ok(text.includes('是什么'), path)
    assert.ok(text.includes('作用'), path)
    assert.ok(text.includes('修改影响'), path)
  }
})

test('算法和预算提示解释具体行为，未登记字段不显示空泛说明', () => {
  const { plugin } = loadPlugin()
  const help = plugin.__test.configHelp
  const loops = ['甲', '乙'].map(id => ({ id, paramHelp: {
    rate: { label: '比例', description: id + '的用途', impact: '调整影响', example: '示例' },
  } }))
  for (const loop of loops) {
    const tip = help('evolution.policy.experiment.loops.' + loop.id + '.params.rate', loops)
    assert.match(tip, /^是什么：比例（rate）。/)
    assert.ok(tip.includes('作用：' + loop.id + '的用途'))
    assert.ok(tip.includes('示例：示例') && tip.includes('修改影响：调整影响'))
    assert.ok(tip.includes('默认：算法注册默认 未记录') && tip.includes('默认来源'))
  }
  assert.match(help('budget.target_runs'), /单位与取值：次[\s\S]*12 次[\s\S]*边界检查/)
  assert.match(help('budget.worker_calls'), /GEPA、ReAPO、RRSI、SkillOpt[\s\S]*LOO 审计与基线对照[\s\S]*动作边界检查/)
  assert.match(help('budget.tokens'), /SkillOpt、LOO 审计与基线对照当前不检查[\s\S]*不能中断在途请求[\s\S]*超过上限/)
  assert.equal(help('unknown.field'), '')
})

test('参数提示写出默认、单位、枚举逐项解释、示例与配方覆盖来源', () => {
  const { plugin } = loadPlugin()
  const { paramTip, paramDefaultText } = plugin.__test
  const loop = {
    id: 'gepa', params: { population: 4, seed: 0, select_stage: 'select.pareto', optimizer_model: 'm' },
    paramHelp: {
      population: { label: '候选池上限', description: '包含初始版本', unit: '个候选', example: '4', impact: '调大可增加尝试次数' },
      seed: { label: '记录种子', description: '只作记录', unit: '整数', example: '0', impact: '当前不改选择' },
      select_stage: { label: '选择节点', description: '决定哪些候选继续', unit: '枚举节点名', example: 'select.pareto', impact: '换节点改选择',
        values: { 'select.best': '只留最优', 'select.pareto': '排除被全面压过的', 'select.none': '不继续选' } },
      optimizer_model: { label: '优化模型', description: '交给 Worker 的模型名', unit: '模型名', example: 'qwen3', impact: '换模型改反馈', freeform: true },
    },
  }
  const plain = paramTip(loop, 'population')
  for (const text of ['是什么：候选池上限（population）。', '作用：包含初始版本', '单位与取值：个候选。',
    '默认：算法注册默认 4。', '默认来源：算法注册默认；未选配方时再叠加全局策略，最后叠加本次实验覆盖。',
    '示例：4', '修改影响：调大可增加尝试次数']) assert.ok(plain.includes(text), text)
  const overridden = paramTip(loop, 'population', { id: 'gepa-default', params: { population: 2 } })
  assert.ok(overridden.includes('配方：gepa-default 推荐 2，选中时叠加在注册默认之上。'))
  const inherited = paramTip(loop, 'seed', { id: 'gepa-default', params: { population: 2 } })
  assert.ok(inherited.includes('配方：gepa-default 未覆盖此项，沿用算法注册默认。'))
  const stage = paramTip(loop, 'select_stage')
  for (const [value, meaning] of Object.entries(loop.paramHelp.select_stage.values)) {
    assert.ok(stage.includes('· ' + value + '：' + meaning), value)
  }
  assert.equal(paramDefaultText(null), 'null（不额外限制）')
  assert.equal(paramDefaultText(''), '空串（由执行端选择）')
  assert.equal(paramDefaultText(false), 'false（关闭）')
  assert.equal(paramDefaultText(['control_flow', 'skill']), 'control_flow、skill')
})

test('真实引导与当前配置里每个可编辑叶、算法参数、配方和预算都有专属说明', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  const repo = fileURLToPath(new URL('../../../', import.meta.url))
  const python = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3')
  const probe = [
    'import json, pathlib, sys, yaml',
    'root = pathlib.Path.cwd()',
    'sys.path.insert(0, str(root / "scripts"))',
    'import rsi_prep',
    'boot = rsi_prep.action_bootstrap(root, root / ".s2-replay" / "evolve")',
    'doc = yaml.safe_load((root / "sleuth.config.yaml").read_text(encoding="utf-8"))',
    'print(json.dumps({"loops": boot["loops"], "recipes": boot["recipes"], "configDefaults": boot["configDefaults"], "document": doc}, ensure_ascii=False))',
  ].join('\n')
  const raw = execFileSync(python, ['-c', probe], {
    cwd: repo, encoding: 'utf8', env: Object.assign({}, process.env, { PYTHONIOENCODING: 'utf-8' }),
  })
  const real = JSON.parse(raw)
  assert.ok(real.loops.length >= 6, '应读到真实注册的算法')
  assert.ok(real.recipes.length >= 5, '应读到真实注册的配方')
  assert.ok(real.document && real.document.evolution && real.document.evolution.policy)
  const covered = t.configHelpCoverage(real, real.document)
  assert.equal(JSON.stringify(covered), '[]')
  assert.equal(JSON.stringify(t.paramHelpCoverage(real)), '[]')
  let checked = 0
  for (const loop of real.loops) {
    for (const key of Object.keys(loop.params || {})) {
      checked += 1
      const tip = t.paramTip(loop, key)
      assert.ok(tip.includes('默认：') && tip.includes('单位与取值：') && tip.includes('示例：') && tip.includes('修改影响：'), loop.id + '.' + key)
      assert.ok(!tip.includes('未登记') && !tip.includes('未记录'), loop.id + '.' + key)
    }
  }
  assert.equal(checked, 40, '六个内置循环的实参全部生成提示')
  // 引导数据是实参来源；刻意删掉单位、枚举解释、默认枚举项或自由文本标记时必须报告缺口。
  const damaged = JSON.parse(JSON.stringify(real))
  const gepa = damaged.loops.find((loop) => loop.id === 'gepa')
  delete gepa.paramHelp.population.unit
  gepa.paramHelp.select_stage.values['select.pareto'] = ''
  gepa.params.select_stage = 'select.unknown'
  const reapo = damaged.loops.find((loop) => loop.id === 'reapo')
  reapo.paramHelp.optimizer_model.freeform = false
  reapo.params.optimizer_model = 'qwen3'
  const gaps = t.paramHelpCoverage(damaged)
  for (const expected of ['paramHelp:gepa.population.unit', 'paramHelp:gepa.select_stage.values.select.pareto',
    'paramHelp:gepa.select_stage.values.default', 'paramHelp:reapo.optimizer_model.values']) {
    assert.ok(gaps.includes(expected), expected)
  }
  // 审计器本身要能抓到没有专属说明的字段，不能恒为空。
  const missing = t.configHelpCoverage({ loops: [], recipes: [] }, { newField: 1 })
  assert.equal(JSON.stringify(missing), '["config:newField"]')
})

test('配置别名、profile、动态范围与三种预算各有专属说明', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  const pairs = [
    ['evolution.policy.objective.primary', 'evolution.policy.objective.primary_metric'],
    ['evolution.policy.cost.primary_dimension', 'evolution.policy.cost.primary_cost_metric'],
    ['evolution.policy.cost.B', 'evolution.policy.cost.maximum_cost_increase_ratio'],
    ['evolution.policy.cost.epsilon', 'evolution.policy.cost.minimum_cost_improvement'],
    ['evolution.policy.cost.delta', 'evolution.policy.cost.max_quality_drop'],
    ['evolution.policy.samples.field_eval', 'evolution.policy.samples.field_evaluation'],
    ['evolution.policy.decision.alpha', 'evolution.profiles.latency.decision.alpha'],
  ]
  for (const [canonical, alias] of pairs) {
    assert.ok(t.configHelp(canonical), canonical)
    assert.ok(t.configHelp(alias), alias)
    if (alias.startsWith('evolution.profiles.')) {
      assert.match(t.configHelp(alias), /profile「latency」/)
      assert.ok(t.configHelp(alias).includes(t.configHelp(canonical)))
    } else {
      assert.equal(t.configHelp(alias), t.configHelp(canonical), alias)
    }
  }
  for (const path of [
    'evolution.policy.autonomy.overrides.feedback.pool',
    'evolution.policy.samples.strata.hard',
  ]) {
    const text = t.configHelp(path)
    assert.ok(text.includes('是什么') && text.includes('作用') && text.includes('修改影响'), path)
  }
  for (const key of ['target_runs', 'worker_calls', 'tokens']) {
    const text = t.configHelp('budget.' + key)
    assert.ok(text.includes('默认') && (text.includes('单位') || text.includes('次') || text.includes('Token')), key)
  }
  assert.equal(t.configHelp('budget.not_a_budget_key', '不再有兜底文案'), '')
  assert.equal(t.configHelp('budget.' + 'not_a_budget_key', '不再有兜底文案').includes('尚未登记'), false)
  for (const key of Object.keys(t.CONFIG_HELP)) {
    const text = t.CONFIG_HELP[key]
    assert.ok(text.includes('是什么') && text.includes('作用') && text.includes('修改影响'), key)
  }
})

test('算法与配方选择器枚举当前每个选项，字段说明覆盖含义、默认与示例', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  const boot = {
    loops: [
      { id: 'gepa', kind: 'search', targets: ['skill'], roles: ['eval'], params: { population: 4 }, description: '候选池与反思变异', supportsFiles: true },
      { id: 'reapo', kind: 'search', targets: ['skill'], roles: ['train'], fixedRoles: ['train'], params: { rounds: 3 }, description: '单活跃版本优化' },
    ],
    recipes: [
      { id: 'gepa-default', loop: 'gepa', description: 'GEPA 默认配方', use_when: '单评估集跑通', budget: { target_runs: 12 } },
      { id: 'reapo-default', loop: 'reapo', description: 'ReAPO 默认配方', use_when: '有训练集', budget: { target_runs: 12, worker_calls: 24 } },
    ],
  }
  const loopTip = t.loopChoiceTip(boot, 'skill', 'gepa')
  assert.match(loopTip, /是什么.*作用.*修改影响/s)
  for (const loop of boot.loops) {
    assert.ok(loopTip.includes('（' + loop.id + '）'), loop.id)
    assert.ok(loopTip.includes(loop.description), loop.id)
  }
  assert.ok(loopTip.includes('当前选中「GEPA'))
  assert.ok(loopTip.includes('可改完整文件'))
  assert.ok(loopTip.includes('固定只用 训练样本'))
  const recipeTip = t.recipeChoiceTip(boot, 'skill', 'gepa-default')
  for (const recipe of boot.recipes) {
    assert.ok(recipeTip.includes('· ' + recipe.id + '：'), recipe.id)
    assert.ok(recipeTip.includes(recipe.description), recipe.id)
    assert.ok(recipeTip.includes(recipe.use_when), recipe.id)
  }
  assert.match(recipeTip, /推荐预算：目标执行 12 次/)
  assert.ok(recipeTip.includes('当前为「gepa-default」'))
  assert.ok(!recipeTip.includes('[object Object]'))
  assert.match(t.recipeChoiceTip(boot, 'skill', '', 'reapo'), /Worker 24 次/)
  assert.ok(!t.recipeChoiceTip(boot, 'skill', '', 'reapo').includes('gepa-default'))
  assert.match(t.loopChoiceTip(boot, 'knowledge', ''), /没有可用的搜索算法/)
  for (const [name, tips] of [['validation', t.VALIDATION_FIELD_TIPS], ['form', t.FORM_FIELD_TIPS]]) {
    for (const key of Object.keys(tips)) {
      assert.ok(tips[key].includes('是什么') && tips[key].includes('作用') && tips[key].includes('修改影响'), name + ':' + key)
      assert.match(tips[key], /默认|留空|可选|关闭|开启|示例|例如/, name + ':' + key)
    }
  }
  assert.match(t.VALIDATION_FIELD_TIPS.repetitions, /默认 1/, '验证页重复次数默认值与表单一致')
})

test('术语表解释常用英文词，公开说明不暴露内部范围名与英文术语', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  const terms = t.GLOSSARY.map((entry) => entry.term).join('|')
  for (const word of ['候选（candidate）', '提案（Proposal）', '配方（recipe）', '工作轨迹（Trace）',
    '基线（baseline）', '评分器（judge）', '模型用量（Token）', '合并请求（PR）', '帕累托保留（Pareto）',
    '逐条规则留一审计（LOO）',
    '智能体（Agent）', '执行进程（Worker）', '评分规则（rubric）', '初始版本（seed）',
    '可改方面（Region）', '配置格式（schema）', '自动检查（CI）', '执行命令（runner）']) {
    assert.ok(terms.includes(word), word)
  }
  for (const entry of t.GLOSSARY) {
    assert.ok(entry.text.length >= 20, entry.term + ' 应有白话说明')
    assert.ok(!/[{}<>]/.test(entry.text), entry.term + ' 说明不夹带模板或标记')
  }
  const glossary = t.Glossary()
  assert.equal(glossary.props.open, true)
  assert.equal(glossary.props['data-rsi-glossary'], 'true')
  assert.ok(textOf(glossary).includes('智能体（Agent）'))
  assert.ok(!textOf(glossary).includes('[object Object]'))
})

test('可改方面使用中文公开名，未知项保留后端原值', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  const ids = Object.keys(t.REGION_PUBLIC).sort()
  assert.equal(ids.length, 10)
  for (const id of ids) {
    const publicRegion = t.regionPublic({ id, description: '后端原始说明' })
    assert.equal(publicRegion.id, id, '发送给后端的范围编号不变')
    assert.ok(publicRegion.label && publicRegion.label !== id, id + ' 应有中文公开名')
    assert.ok(publicRegion.description.length >= 12, id + ' 应有白话说明')
    const combined = publicRegion.label + ' ' + publicRegion.description
    for (const jargon of ['schema', 'triage', 'phase', 'evidence', 'rubric', 'grep', 'end-to-end', 'ref']) {
      assert.ok(!combined.toLowerCase().includes(jargon), id + ' 的公开说明仍含 ' + jargon)
    }
    assert.ok(!combined.includes(id), id + ' 的公开名和说明不重复内部编号')
  }
  for (const id of ['diagnose.routing_hints', 'diagnose.knowledge_usage', 'tooling.source_fetch']) {
    assert.ok(t.regionPublic({ id }).label)
  }
  const custom = t.regionPublic({ id: 'custom.region', description: '自定义范围说明' })
  assert.equal(custom.id, 'custom.region')
  assert.equal(custom.label, 'custom.region')
  assert.equal(custom.description, '自定义范围说明')
})

test('算法、配方、对象、目标与 PR 展示映射保留原值且统一中文', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  for (const description of Object.keys(t.PUBLIC_RECIPE_DESCRIPTION)) {
    const shown = t.publicText(description, t.PUBLIC_RECIPE_DESCRIPTION)
    assert.notEqual(shown, description)
    assert.ok(!/Pareto|train\/dev|seed|judge/.test(shown), description)
  }
  for (const value of Object.keys(t.PUBLIC_RECIPE_USE_WHEN)) {
    const shown = t.publicText(value, t.PUBLIC_RECIPE_USE_WHEN)
    assert.notEqual(shown, value)
    assert.ok(!/train\/dev|judge/.test(shown), value)
  }
  for (const value of Object.keys(t.PUBLIC_LOOP_DESCRIPTION)) {
    const shown = t.publicText(value, t.PUBLIC_LOOP_DESCRIPTION)
    assert.notEqual(shown, value)
    assert.ok(!/seed/.test(shown), value)
  }
  assert.equal(t.recipePublicDescription({ description: 'fixture 自定义配方说明' }), 'fixture 自定义配方说明')
  assert.equal(t.recipePublicUseWhen({ use_when: 'fixture 自定义适用条件' }), 'fixture 自定义适用条件')
  assert.equal(t.publicText('fixture 自定义循环说明', t.PUBLIC_LOOP_DESCRIPTION), 'fixture 自定义循环说明')
  assert.equal(t.loopLabel('alphaevolve'), 'AlphaEvolve · 按场景保留与选择候选')
  assert.equal(t.targetLabel('harness'), '智能体运行环境')
  assert.deepEqual(['diagnosis', 'case', 'reference', 'trace'].map(t.objectTypeLabel),
    ['诊断回放', '知识条目', '先验词条', '工作轨迹'])
  assert.deepEqual(['open', 'merged', 'closed', 'unknown', 'none', 'future'].map(t.prStateLabel),
    ['开放中', '已合并', '已关闭', '状态未知', '未关联', '状态未知'])
  assert.deepEqual([true, false, null].map(t.prDraftLabel), ['草稿', '可审查', '草稿状态未知'])
  assert.deepEqual(['APPROVED', 'Changes Requested', 'REVIEW_REQUIRED', 'future_review', 'unknown'].map(t.prReviewLabel),
    ['已批准', '要求修改', '等待审查', 'future_review', '未知'])
  assert.equal(t.configFieldLabel('schema', 'schema'), '配置文件格式标识（schema）')
  assert.equal(t.configFieldLabel('role', 'unknown.path'), '运行角色（role）')
  assert.equal(t.configFieldLabel('custom', 'unknown.path'), 'custom', '未知字段保留原键')
  assert.equal(t.gapLabel('missing_tokens'), '模型用量（Token）未记录')
  assert.equal(t.conditionGroupLabel('seed'), '初始随机种子')
})

test('监控阶段和算法名称用公开文字，不把内部枚举或循环编号直接当阶段', () => {
  const { plugin } = loadPlugin()
  const t = plugin.__test
  assert.equal(t.monitorStageLabel('arm'), '执行当前算法臂')
  assert.equal(t.monitorStageLabel('eval'), '逐样本评估')
  assert.equal(t.monitorStageLabel('done'), '运行已收尾')
  assert.equal(t.monitorStageLabel('unknown'), '阶段未记录')
  assert.equal(t.monitorStageLabel('future_stage'), '未登记阶段')
  assert.equal(t.monitorStageLabel(''), '未登记阶段')
  assert.equal(t.loopLabel('gepa'), 'GEPA · 候选池与反思改进')
  assert.equal(t.loopLabel('future_loop'), 'future_loop', '未知算法保留注册原值')
})

test('默认草稿取自原生注册表，评估角色始终可用', () => {
  const { plugin } = loadPlugin()
  const draft = plugin.__test.defaultRecipeDraft(BOOT)
  assert.equal(draft.target, 'skill')
  assert.equal(draft.loop, 'gepa')
  assert.equal(draft.evalRole, 'eval')
  assert.deepEqual(plugin.__test.rolesForDraft(BOOT, draft), ['eval'])
})

test('主算法采用配置的搜索配方，不提供无法生成的 control 配方', () => {
  const { plugin } = loadPlugin()
  const boot = Object.assign({}, BOOT, {
    loops: BOOT.loops.concat([
      { id: 'skillopt', kind: 'search', targets: ['skill'], roles: ['train', 'dev'], params: {}, description: '批次反思' },
    ]),
    recipes: BOOT.recipes.concat([
      { id: 'control', loop: 'baseline', description: '只评 seed', params: {} },
      { id: 'skillopt-fast', loop: 'skillopt', description: '快速配方', params: {} },
    ]),
    defaults: { target: 'skill', loop: '', recipe: 'skillopt-fast' },
  })
  const draft = plugin.__test.defaultRecipeDraft(boot)
  assert.equal(draft.loop, 'skillopt')
  assert.equal(draft.recipe, 'skillopt-fast')
  const ids = plugin.__test.searchRecipesForTarget(boot, 'skill').map((item) => item.id)
  assert.ok(ids.includes('skillopt-fast'))
  assert.ok(ids.includes('gepa-default'))
  assert.ok(!ids.includes('control'))
  const explicitLoop = plugin.__test.defaultRecipeDraft(Object.assign({}, boot, {
    defaults: { target: 'skill', loop: 'gepa', recipe: '' },
  }))
  assert.equal(explicitLoop.loop, 'gepa')
  assert.equal(explicitLoop.recipe, '')
  const fallback = plugin.__test.defaultRecipeDraft(Object.assign({}, boot, {
    defaults: { target: 'skill', loop: '', recipe: '' },
  }))
  assert.equal(fallback.loop, 'gepa')
  assert.equal(fallback.recipe, 'gepa-default')
})

test('首次异步加载配置后保留默认配方，直接生成会带上算法和样本', async () => {
  const runtime = makeStatefulRuntime()
  const sessions = []
  const { plugin } = loadPlugin({
    uiWorkspace: { startSession(id, options) { sessions.push({ id, options }) } },
    workspaces: { list: { getSnapshot() { return { items: [{ workspaceId: 'w1', path: '/repo' }] } } } },
  }, runtime.React)
  const boot = Object.assign({}, BOOT, {
    defaults: { target: 'skill', loop: '', recipe: 'gepa-alt' },
    recipes: BOOT.recipes.concat([
      { id: 'gepa-alt', loop: 'gepa', description: '配置的默认配方', params: { population: 2 } },
    ]),
  })
  const calls = []
  const prep = async (action, payload) => {
    if (action === 'explore-state') {
      return { ok: true, seedFiles: [], effective: { ok: true, params: { population: 2 }, budget: { target_runs: 4 } } }
    }
    if (action === 'generate') {
      calls.push(payload)
      return { ok: true, id: 'skill-routing-hints-gepa', traceName: '路由提示 · GEPA', dir: '.s2-replay/evolve/workspace/prep/skill-routing-hints-gepa', task: '运行 arms init，再循环 arms next/apply，最后写回搜索记录。' }
    }
    return { ok: true }
  }
  const props = { boot: null, prep, preps: [], list: { searches: [] }, source: { root: '/repo', base: '/repo/.s2-replay/evolve' } }
  await runtime.render(plugin.__test.ExplorePanel, props, 2)
  let tree = await runtime.render(plugin.__test.ExplorePanel, Object.assign({}, props, { boot }), 3)
  toggleRuntimeCheckbox(findRuntimeInput(tree,
    (node) => node.props['aria-label'] === '选择修改范围 路由与追问顺序'))
  tree = await runtime.render(plugin.__test.ExplorePanel, Object.assign({}, props, { boot }), 3)
  const sample = findRuntimeInput(tree, (node) => node.type === 'input'
    && node.props.type === 'checkbox' && node.props['aria-label'] === '选择样本 S-EVAL')
  assert.ok(sample)
  sample.props.onChange({ target: { checked: true } })
  tree = await runtime.render(plugin.__test.ExplorePanel, Object.assign({}, props, { boot }), 3)
  const seed = findRuntimeInput(tree, (node) => node.type === 'textarea'
    && node.props['aria-label'] === '初始版本')
  setRuntimeValue(seed, '初始正文')
  tree = await runtime.render(plugin.__test.ExplorePanel, Object.assign({}, props, { boot }), 2)
  const algorithm = findRuntimeInput(tree, (node) => node.props['aria-label'] === '搜索算法')
  assert.equal(algorithm.props.value, 'gepa')
  const recipe = findRuntimeInput(tree, (node) => node.props['aria-label'] === '运行配方')
  assert.equal(recipe.props.value, 'gepa-alt')
  const generate = findRuntimeButton(tree, '生成执行包')
  assert.ok(generate)
  generate.props.onClick()
  tree = await runtime.render(plugin.__test.ExplorePanel, Object.assign({}, props, { boot }), 2)
  assert.equal(calls.length, 1)
  assert.equal(calls[0].draft.loop, 'gepa')
  assert.equal(calls[0].draft.recipe, 'gepa-alt')
  assert.deepEqual(Array.from(calls[0].draft.samples.eval), ['S-EVAL'])
  assert.equal(calls[0].draft.seed.text, '初始正文')
  assert.ok(runtimeText(tree).includes('执行包已生成'))
  const start = findRuntimeButton(tree, '新建对话并填入指令')
  assert.ok(start, '生成后应直接显示新建对话入口，无需切换到执行包列表')
  assert.ok(findRuntimeButton(tree, '复制指令'))
  assert.ok(runtimeText(tree).includes('查看完整指令'))
  start.props.onClick()
  assert.equal(sessions.length, 1)
  assert.equal(sessions[0].id, 'w1')
  assert.ok(sessions[0].options.prompt.includes('.s2-replay/evolve/workspace/prep/skill-routing-hints-gepa'))
  assert.ok(sessions[0].options.prompt.includes('运行 arms init，再循环 arms next/apply，最后写回搜索记录。'))
})

test('半自动一键生成执行包、建立状态并提交会话指令', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const calls = []
  const prep = async (action, payload) => {
    calls.push({ action, payload })
    if (action === 'explore-state') {
      return { ok: true, seedFiles: [], effective: { ok: true, params: {}, budget: { target_runs: 4 } } }
    }
    if (action === 'generate') {
      return { ok: true, id: 'prep-1', traceName: '实验',
        dir: '.s2-replay/evolve/workspace/prep/prep-1',
        task: '运行 arms init，再循环 arms next/apply。' }
    }
    if (action === 'run-start') return { ok: true, run: { prepId: 'prep-1' } }
    if (action === 'run-session') return { ok: true, sessionId: 'sess-1' }
    if (action === 'runs') return { ok: true, runs: [] }
    return { ok: true }
  }
  const props = { boot: BOOT, prep, preps: [], list: { searches: [] },
    source: { root: '/repo', base: '/repo/.s2-replay/evolve' } }
  let tree = await runtime.render(plugin.__test.ExplorePanel, props, 4)
  toggleRuntimeCheckbox(findRuntimeInput(tree,
    (node) => node.props['aria-label'] === '选择修改范围 路由与追问顺序'))
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  const sample = findRuntimeInput(tree, (node) => node.type === 'input'
    && node.props.type === 'checkbox' && node.props['aria-label'] === '选择样本 S-EVAL')
  sample.props.onChange({ target: { checked: true } })
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  setRuntimeValue(findRuntimeInput(tree, (node) => node.type === 'textarea'
    && node.props['aria-label'] === '初始版本'), '初始正文')
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  findRuntimeButton(tree, '开始实验').props.onClick()
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 6)
  const start = calls.find((call) => call.action === 'run-start')
  const session = calls.find((call) => call.action === 'run-session')
  assert.ok(start)
  assert.equal(start.payload.mode, 'assisted')
  assert.equal(start.payload.approvals.length, 0)
  assert.ok(session)
  assert.equal(session.payload.prepId, 'prep-1')
  assert.ok(session.payload.instruction.includes('arms next'))
  assert.ok(session.payload.instruction.includes('不要为了开始实验'))
  assert.ok(runtimeText(tree).includes('已创建 Agent 会话并提交运行指令'))
})

test('从搜索候选生成提案无需填写修改方案，且保留完整来源和补充要求', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const calls = []
  const search = { eventId: 'E-search', experimentId: 'EX', title: '分析器实验', target: 'tooling', component: 'tooling.analyzers',
    candidateRows: [{ run_id: 'run-1', arm: 'gepa', candidate_id: 'c1', text_digest: 'a'.repeat(64) },
      { run_id: 'run-2', arm: 'gepa', candidate_id: 'c1', text_digest: 'b'.repeat(64) },
      { run_id: 'run-3', candidate_id: 'c2' }] }
  const props = { initialMode: 'generate', searches: [search], boot: BOOT, proposals: [],
    prep: async (action, payload) => {
      calls.push({ action, payload })
      return action === 'candidate-proposal' ? { ok: true, taskId: 't1', proposalId: 'p1', instruction: '按原始候选实施修改' } : { ok: true, tasks: [], results: [], refs: [] }
    } }
  let tree = await runtime.render(plugin.__test.ProposalPanel, props)
  assert.equal(findRuntimeButton(tree, '生成提案任务').props.disabled, true)
  const choose = findRuntimeInput(tree, n => n.props['aria-label'] === '搜索候选')
  const options = choose.props.children.flat(Infinity).filter(n => n && n.type === 'option')
  assert.notEqual(options[1].props.value, options[2].props.value, '同名候选按运行区分')
  assert.equal(options[3].props.disabled, true, '缺少哈希的候选不可选')
  setRuntimeValue(choose, options[2].props.value)
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  assert.equal(findRuntimeInput(tree, n => n.props['aria-label'] === '提案修改范围'), null)
  assert.ok(runtimeText(tree).includes('tooling.analyzers'))
  assert.ok(runtimeText(tree).includes('补充要求（选填）'))
  findRuntimeButton(tree, '生成提案任务').props.onClick()
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  const call = calls.find(c => c.action === 'candidate-proposal')
  assert.equal(call.payload.requirement, '')
  assert.equal(call.payload.runId, 'run-2')
  assert.equal(call.payload.textDigest, 'b'.repeat(64))
  assert.equal(call.payload.searchEventId, 'E-search')
  assert.equal(call.payload.candidateId, 'c1')
  assert.equal(call.payload.experimentId, 'EX')
  assert.ok(findRuntimeButton(tree, '新建对话并填入指令'))
  const extra = findRuntimeInput(tree, n => n.props['aria-label'] === '改动要求')
  setRuntimeValue(extra, '保留现有接口')
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  findRuntimeButton(tree, '生成提案任务').props.onClick()
  await runtime.render(plugin.__test.ProposalPanel, props)
  assert.equal(calls.filter(c => c.action === 'candidate-proposal')[1].payload.requirement, '保留现有接口')
  assert.equal(calls.filter(c => c.action === 'proposal-task').length, 0)
})

test('没有搜索记录时显示登记缺口并保留手工入口', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const props = { initialMode: 'generate', boot: BOOT, prep: async () => ({ ok: true }) }
  let tree = await runtime.render(plugin.__test.ProposalPanel, props)
  assert.ok(runtimeText(tree).includes('需要先补齐搜索记录'))
  assert.equal(findRuntimeButton(tree, '生成提案任务').props.disabled, true)
  setRuntimeValue(findRuntimeInput(tree, n => n.props['aria-label'] === '提案来源'), 'manual')
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  assert.ok(findRuntimeInput(tree, n => n.props['aria-label'] === '提案修改范围'))
})

test('创建PR使用本地检测与Agent指令，目标可修改且无需填写标题正文', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const calls = []
  const props = { initialMode: 'detail', initialProposalId: 'P-1', boot: BOOT, proposals: PROPOSALS,
    rpc: async () => PROPOSALS[0],
    prep: async (action, payload) => {
      calls.push({ action, payload })
      if (action === 'proposal-pr-agent-defaults') return { ok: true, targetRepo: 'git@example.com:team/repo.git', targetRemote: 'origin', targetBranch: 'release', sourceRemote: 'fork',
        remotes: { fork: 'git@example.com:me/repo.git', origin: 'git@example.com:team/repo.git', company: 'https://git.company.com/team/repo.git' },
        remoteOptions: [
          { name: 'fork', fetchUrls: ['git@example.com:me/repo.git'], pushUrls: ['git@example.com:me/repo.git'], branches: [] },
          { name: 'origin', fetchUrls: ['git@example.com:team/repo.git'], pushUrls: ['git@example.com:team/repo.git'], branches: ['release'], defaultBranch: 'release' },
          { name: 'company', fetchUrls: ['https://git.company.com/team/repo.git'], pushUrls: ['ssh://git@push.company.com/team/repo.git'], branches: ['trunk', 'hotfix'], defaultBranch: 'trunk' },
        ] }
      if (action === 'proposal-pr-agent-task') return { ok: true, request: { targetRepo: payload.targetRepo }, instruction: '根据实际diff自动生成PR标题和正文' }
      if (action === 'proposal-pr-preview' || action === 'proposal-pr-create') throw new Error('不应直接调用GitHub')
      return { ok: true, tasks: [], refs: [], results: [] }
    } }
  let tree = await runtime.render(plugin.__test.ProposalPanel, props)
  findRuntimeButton(tree, '创建 PR').props.onClick()
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  const target = findRuntimeInput(tree, n => n.props['aria-label'] === '目标仓库')
  assert.equal(target.props.value, 'git@example.com:team/repo.git')
  const remoteSelect = findRuntimeInput(tree, n => n.props['aria-label'] === '目标远端')
  assert.equal(remoteSelect.props.children.flat(Infinity).filter(n => n && n.type === 'option').length, 4)
  setRuntimeValue(remoteSelect, 'company')
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  assert.equal(findRuntimeInput(tree, n => n.props['aria-label'] === '目标仓库').props.value, 'https://git.company.com/team/repo.git')
  assert.equal(findRuntimeInput(tree, n => n.props['aria-label'] === '目标分支').props.value, 'trunk')
  assert.ok(runtimeText(tree).includes('ssh://git@push.company.com/team/repo.git'))
  assert.equal(findRuntimeInput(tree, n => n.props['aria-label'] === '来源远端').props.value, 'fork')
  setRuntimeValue(findRuntimeInput(tree, n => n.props['aria-label'] === '目标远端'), 'fork')
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  assert.equal(findRuntimeInput(tree, n => n.props['aria-label'] === '目标分支').props.value, '')
  assert.equal(findRuntimeButton(tree, '生成 PR 指令').props.disabled, true)
  setRuntimeValue(findRuntimeInput(tree, n => n.props['aria-label'] === '目标远端'), 'company')
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  assert.ok(!runtimeText(tree).includes('PR 标题'))
  setRuntimeValue(findRuntimeInput(tree, n => n.props['aria-label'] === '目标仓库'), 'https://gitlab.example.com/another/project.git')
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  findRuntimeButton(tree, '生成 PR 指令').props.onClick()
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  const task = calls.find(c => c.action === 'proposal-pr-agent-task')
  assert.equal(task.payload.proposalId, 'P-1')
  assert.equal(task.payload.targetRepo, 'https://gitlab.example.com/another/project.git')
  assert.equal(task.payload.targetBranch, 'trunk')
  assert.ok(findRuntimeButton(tree, '新建对话并填入指令'))
  assert.ok(findRuntimeButton(tree, '复制指令'))
  assert.equal(calls.filter(c => ['proposal-pr-preview', 'proposal-pr-create', 'proposal-pr-defaults'].includes(c.action)).length, 0)
})

test('创建PR在选择目标后显示平台能力与缺失原因，仍保留Agent交付入口', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const defaultForm = {
    ok: true, targetRepo: 'https://gitlab.example.com/team/repo.git', targetRemote: 'company',
    targetBranch: 'main', sourceRemote: 'fork',
    remotes: { fork: 'git@example.com:me/repo.git', company: 'https://gitlab.example.com/team/repo.git' },
    remoteOptions: [
      { name: 'fork', fetchUrls: ['git@example.com:me/repo.git'], pushUrls: [], branches: [], defaultBranch: '' },
      { name: 'company', fetchUrls: ['https://gitlab.example.com/team/repo.git'], pushUrls: [], branches: ['main'], defaultBranch: 'main' },
    ],
    capabilities: {
      fork: { platform: '', platform_name: '', status_supported: false, status_ready: false,
        native_delivery_supported: false, agent_delivery_supported: true,
        reason: '本机没有对应平台的 PR 适配器', install_hint: '' },
      company: { platform: 'gitlab', platform_name: 'GitLab', status_supported: true, status_ready: false,
        native_delivery_supported: false, agent_delivery_supported: true,
        reason: '缺少命令：glab', install_hint: '安装并登录 glab' },
    },
    platforms: [{ id: 'gitlab', name: 'GitLab', hosts: ['gitlab.com'], status_supported: true,
      status_ready: false, native_delivery_supported: false, agent_delivery_supported: true,
      reason: '缺少命令：glab', install_hint: '安装并登录 glab' }],
  }
  const props = { initialMode: 'detail', initialProposalId: 'P-1', boot: BOOT, proposals: PROPOSALS,
    rpc: async () => PROPOSALS[0],
    prep: async (action, payload) => {
      if (action === 'proposal-pr-agent-defaults') return defaultForm
      if (action === 'proposal-pr-agent-task') return { ok: true, request: { targetRepo: payload.targetRepo }, instruction: '生成 PR' }
      return { ok: true, tasks: [], refs: [], results: [] }
    } }
  let tree = await runtime.render(plugin.__test.ProposalPanel, props)
  findRuntimeButton(tree, '创建 PR').props.onClick()
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  let text = runtimeText(tree)
  assert.ok(text.includes('GitLab：状态暂不可自动查询（缺少命令：glab）'), text)
  assert.ok(text.includes('该平台不支持原生 PR 创建，交付使用 Agent 任务'), text)
  assert.equal(findRuntimeButton(tree, '生成 PR 指令').props.disabled, false)
  setRuntimeValue(findRuntimeInput(tree, n => n.props['aria-label'] === '目标仓库'),
    'https://forge.example.invalid/team/repo.git')
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  text = runtimeText(tree)
  assert.ok(text.includes('状态暂不可自动查询（本机没有对应平台的 PR 适配器）'), text)
  assert.ok(text.includes('仍可生成 Agent 任务'), text)
})

test('提案详情派生新提案可留空要求，自动沿用父提案范围', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const calls = []
  const props = { initialMode: 'detail', initialProposalId: 'P-1', boot: BOOT, proposals: PROPOSALS,
    rpc: async () => PROPOSALS[0],
    prep: async (action, payload) => {
      calls.push({ action, payload })
      return action === 'proposal-task' ? { ok: true, taskId: 'derived', proposalId: 'P-1', instruction: '读取父提案并确定方案' } : { ok: true, tasks: [], refs: [], results: [] }
    } }
  let tree = await runtime.render(plugin.__test.ProposalPanel, props)
  findRuntimeButton(tree, '派生新提案').props.onClick()
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  assert.equal(findRuntimeInput(tree, n => n.props['aria-label'] === '提案来源').props.value, 'proposal')
  assert.ok(runtimeText(tree).includes('补充要求（选填）'))
  assert.ok(runtimeText(tree).includes('diagnose.routing_hints'))
  assert.equal(findRuntimeInput(tree, n => n.props['aria-label'] === '提案修改范围'), null)
  assert.equal(findRuntimeInput(tree, n => n.props['aria-label'] === '改动要求').props.value, '')
  findRuntimeButton(tree, '生成提案任务').props.onClick()
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  const task = calls.find(c => c.action === 'proposal-task')
  assert.equal(task.payload.derive, true)
  assert.equal(task.payload.proposalId, 'P-1')
  assert.equal(task.payload.requirement, '')
  assert.ok(findRuntimeButton(tree, '新建对话并填入指令'))
})

test('改选候选后不展示上一次请求晚到的执行指令', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  let finish
  const props = { initialMode: 'generate', boot: BOOT,
    searches: [{ eventId: 'E', experimentId: 'EX', candidateRows: [
      { run_id: 'A', candidate_id: 'c1', text_digest: 'a'.repeat(64) },
      { run_id: 'B', candidate_id: 'c1', text_digest: 'b'.repeat(64) },
    ] }], prep: async action => action === 'candidate-proposal'
      ? new Promise(resolve => { finish = resolve }) : { ok: true, refs: [], tasks: [], results: [] } }
  let tree = await runtime.render(plugin.__test.ProposalPanel, props)
  let select = findRuntimeInput(tree, n => n.props['aria-label'] === '搜索候选')
  const options = select.props.children.flat(Infinity).filter(n => n && n.type === 'option')
  setRuntimeValue(select, options[1].props.value)
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  findRuntimeButton(tree, '生成提案任务').props.onClick()
  select = findRuntimeInput(tree, n => n.props['aria-label'] === '搜索候选')
  setRuntimeValue(select, options[2].props.value)
  await runtime.render(plugin.__test.ProposalPanel, props)
  finish({ ok: true, taskId: 'A-task', instruction: '候选 A 的指令' })
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  assert.equal(findRuntimeButton(tree, '新建对话并填入指令'), null)
  assert.ok(!runtimeText(tree).includes('候选 A 的指令'))
  assert.equal(findRuntimeButton(tree, '生成提案任务').props.disabled, false)
  findRuntimeButton(tree, '生成提案任务').props.onClick()
  finish({ ok: true, taskId: 'B-task', instruction: '候选 B 的指令' })
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  assert.ok(findRuntimeButton(tree, '新建对话并填入指令'))
  setRuntimeValue(findRuntimeInput(tree, n => n.props['aria-label'] === '改动要求'), '保留接口')
  tree = await runtime.render(plugin.__test.ProposalPanel, props)
  assert.equal(findRuntimeButton(tree, '新建对话并填入指令'), null)
})

test('从资源管理恢复验证包时保留模型、环境、重复次数与验收说明', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const form = {
    id: 'from-resources', proposalId: 'P-1', proposalEventId: 'E-2',
    sampleIds: ['S-EVAL'], model: 'specific-model', environment: 'target-env',
    repetitions: 3, acceptance: { note: 'my-policy' },
  }
  const tree = await runtime.render(plugin.__test.ValidationPanel, {
    sessionId: '', boot: BOOT, prep: async () => ({ ok: true }),
    rpc: async () => ({ proposalId: 'P-1', versions: [], hasCandidate: true }),
    proposals: PROPOSALS, validationPackages: [], initialForm: form,
    initialPackage: { instruction: '执行包指令' },
  }, 3)
  const values = {}
  for (const label of ['模型与版本', '运行环境', '重复次数', '验收说明']) {
    const input = findRuntimeInput(tree, (node) => node.props['aria-label'] === label)
    assert.ok(input, label)
    values[label] = input.props.value
  }
  assert.equal(values['模型与版本'], 'specific-model')
  assert.equal(values['运行环境'], 'target-env')
  assert.equal(values['重复次数'], 3)
  assert.equal(values['验收说明'], 'my-policy')
})

test('探索实验首屏保留配置能力并说明 Trace 短名', () => {
  const text = visibleTextOf(panel('ExplorePanel', {
    boot: BOOT, prep: async () => ({}), preps: [], list: { searches: [] }, source: {},
  }))
  assert.ok(text.includes('实验设置'))
  assert.ok(text.includes('优化对象'))
  assert.ok(text.includes('允许修改的范围'))
  assert.ok(text.includes('03 搜索与评估'))
  assert.ok(text.includes('04 运行方式'))
  assert.ok(text.includes('05 运行预算'))
  assert.ok(text.includes('高级算法设置'))
  assert.ok(text.includes('其他操作'))
  assert.ok(text.includes('最近产出的 Trace'))
  assert.ok(text.includes('短名'))
  assert.ok(text.includes('唯一 ID'))
  assert.ok(text.includes('开始实验'))
})

test('归因分析要求至少一条 Trace，且不生成 Proposal', () => {
  const text = visibleTextOf(panel('AttributionPanel', {
    prep: async () => ({ ok: true, traces: [], results: [], pending: [] }),
  }))
  assert.ok(text.includes('选择 Trace'))
  assert.ok(text.includes('生成归因任务'))
  assert.ok(text.includes('不在这里生成提案'))
  assert.ok(!text.includes('生成提案任务'))
})

test('提案管理有四个子 Tab，列表给出短名与版本数', () => {
  const text = visibleTextOf(panel('ProposalPanel', {
    rpc: async () => ({}), prep: async () => ({ ok: true, tasks: [] }),
    proposals: PROPOSALS, boot: BOOT,
  }))
  for (const label of ['提案一览', '改动对比', '提案详情', '生成提案']) {
    assert.ok(text.includes(label), label)
  }
  assert.ok(text.includes('路由提示按现象分组'))
  assert.ok(text.includes('2 个版本'))
  assert.ok(text.includes('不按时间编造父子关系'))
})

test('版本树展开后仍不画虚构父子线', () => {
  const text = textOf(pluginVersionTree())
  assert.ok(text.includes('v1'))
  assert.ok(text.includes('v2'))
  assert.ok(text.includes('版本按记录顺序编号'))
  assert.ok(text.includes('未记录父子关系') || text.includes('记录父版本'))
  assert.ok(!text.includes('根据时间推断'))
})

function pluginVersionTree() {
  const { plugin } = loadPlugin()
  return plugin.__test.VersionTree({
    versions: PROPOSALS[0].versions, selectedEventId: 'E-2', onSelect() {},
  })
}

test('改动对比默认与 Baseline 对比', () => {
  const text = visibleTextOf(panel('ProposalPanel', {
    rpc: async () => ({}), prep: async () => ({ ok: true, tasks: [] }),
    proposals: PROPOSALS, boot: BOOT,
    initialMode: 'compare', initialProposalId: 'P-1', initialEventId: 'E-2',
  }))
  assert.ok(text.includes('Baseline（提案原始版本）'))
  assert.ok(text.includes('改动对比'))
})

test('验证实验不要求 Seed 与搜索算法，展示评分和约束', () => {
  const text = visibleTextOf(panel('ValidationPanel', {
    boot: BOOT, proposals: PROPOSALS, validationPackages: [], prep: async () => ({}),
  }))
  assert.ok(text.includes('选择已有提案'))
  assert.ok(text.includes('评估样本'))
  assert.ok(text.includes('评分与约束'))
  assert.ok(text.includes('主指标'))
  assert.ok(text.includes('硬约束'))
  assert.ok(text.includes('不配置随机种子或搜索算法'))
  assert.ok(!text.includes('随机种子（'))
  assert.ok(!text.includes('搜索循环（'))
})

test('验证实验 bootstrap 失败仍可查看记录、详情、样本版本与判定文件状态', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const calls = []
  const detail = {
    experiment: { eventId: 'E-val', experimentId: 'EX-1', phase: 'validation',
      at: '2026-12-01T02:00:00Z', proposalId: 'P-1', exploratory: false },
    record: { decision: 'accept', baseline: { score: 0.5 }, candidate: { score: 0.7 },
      paired: { b: 2, c: 0, n: 2 } },
    conclusion: { reason: '达到门槛' },
    proposal: { id: 'P-1', summary: '改进检索', expected: '更快', risk: '低',
      rollback: '恢复原说明', source: {} },
    scoring: { id: 'subagent_judge', version: 'v1', scale: 'binary_0_1',
      direction: 'higher_is_better' },
    judge: { sha256: 'j'.repeat(64), agent: 'judge-x',
      calibration: { passed: true }, location: 'judge.json' },
    missing: ['model'], gaps: ['rolled_back'],
    sourceRefs: { source_candidate_id: 'c1' },
    samples: ['S-1'], sampleDigests: { 'S-1': 'old-digest' },
    stages: [{ id: 'judge', label: '评分', state: 'recorded', summary: '逐样本评分', fields: [] }],
    history: [{ eventId: 'E-val', kind: 'experiment', at: '2026-12-01T02:00:00Z',
      summary: '实验记录 · accept', data: { experiment: { decision: 'accept' } } }],
    trust: { level: 'high', items: [{ key: 'samples', label: '实验材料',
      value: '2 个样本', state: 'recorded', note: '' }], warnings: [] },
    notes: ['验证记录按记录里的阶段顺序排列'],
    metricGuide: {},
  }
  const props = {
    sessionId: 's1', boot: null, bootError: 'bootstrap failed',
    proposals: [], validationPackages: [], runs: [{ prepId: 'run-1', phase: 'evaluate', target: 'skill', startedAt: '2026-12-01T00:00:00Z' }],
    list: {
      experiments: [{ eventId: 'E-val', experimentId: 'EX-1', phase: 'validation',
        title: '验证 A', at: '2026-12-01T02:00:00Z', decision: 'accept', target: 'skill',
        component: 'diagnose.knowledge_usage' }],
      searches: [{ eventId: 'E-search', experimentId: 'EX-S', phase: 'search',
        title: '探索 B', at: '2026-12-01T01:00:00Z', stopReason: 'population',
        target: 'skill', component: 'diagnose.routing_hints' }],
    },
    rpc: async (endpoint, payload) => {
      calls.push({ endpoint, payload })
      if (endpoint === 'rsi-detail') return detail
      return {}
    },
    prep: async (action, payload) => {
      calls.push({ action, payload })
      if (action === 'read' && payload.kind === 'sample') {
        return { ok: true, sample: { id: 'S-1', purpose: 'evaluation',
          input: { title: '样本标题' }, expected: { resolution: '修复' }, rubric: null,
          contentDigest: 'new-digest', currentDigest: 'new-digest', fileSha256: 'f'.repeat(64),
          answerAccess: '可查看', version: '未记录' } }
      }
      if (action === 'judge-preview') {
        return { ok: true, status: 'digest_mismatch', reason: '判定文件摘要与实验记录不一致', text: null }
      }
      return { ok: true }
    },
  }
  let tree = await runtime.render(plugin.__test.ValidationPanel, props)
  let text = runtimeText(tree)
  assert.ok(text.includes('bootstrap failed'))
  assert.ok(text.includes('实验记录 2'))
  assert.ok(text.includes('实验对比'))
  findRuntimeButton(tree, '实验记录 2').props.onClick()
  tree = await runtime.render(plugin.__test.ValidationPanel, props)
  text = runtimeText(tree)
  assert.ok(text.includes('验证 A'))
  assert.ok(text.includes('探索 B'))
  assert.ok(text.includes('运行中的实验'))
  findRuntimeButton(tree, '探索记录').props.onClick()
  tree = await runtime.render(plugin.__test.ValidationPanel, props)
  assert.ok(runtimeText(tree).includes('探索 B'))
  assert.ok(!runtimeText(tree).includes('验证 A'))
  findRuntimeButton(tree, '验证记录').props.onClick()
  tree = await runtime.render(plugin.__test.ValidationPanel, props)
  findRuntimeButton(tree, '验证 A').props.onClick()
  tree = await runtime.render(plugin.__test.ValidationPanel, props)
  text = runtimeText(tree)
  for (const label of ['预期：更快', '风险：低', '回滚：恢复原说明', '判定：通过',
    'baseline 0.5 / candidate 0.7', '判定文件', '查看样本']) {
    assert.ok(text.includes(label), label)
  }
  findRuntimeButton(tree, '查看样本').props.onClick()
  tree = await runtime.render(plugin.__test.ValidationPanel, props)
  text = runtimeText(tree)
  assert.ok(text.includes('内容已变化'))
  assert.ok(text.includes('当前内容摘要：new-digest'))
  findRuntimeButton(tree, '按摘要校验并查看判定文件').props.onClick()
  tree = await runtime.render(plugin.__test.ValidationPanel, props)
  assert.ok(runtimeText(tree).includes('判定文件摘要与实验记录不一致'))
  findRuntimeButton(tree, '返回实验记录').props.onClick()
  tree = await runtime.render(plugin.__test.ValidationPanel, props)
  const filter = findRuntimeButton(tree, '验证记录')
  assert.equal(filter.props['aria-pressed'], 'true')
  assert.ok(runtimeText(tree).includes('验证 A'))
  assert.ok(!runtimeText(tree).includes('探索 B'))
})

test('实验对比展示可比性、统计与条件，帕累托展示方向、前沿和排除原因', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const compareData = {
    schema: 'rsi-observatory-compare-v1',
    experiments: [
      { eventId: 'E-a', experimentId: 'EX-A', phase: 'validation', title: '实验 A',
        at: '2026-12-01T02:00:00Z', decision: 'accept' },
      { eventId: 'E-b', experimentId: 'EX-B', phase: 'validation', title: '实验 B',
        at: '2026-12-01T03:00:00Z', decision: 'reject' },
    ],
    snapshots: [{ eventId: 'E-a', source: 'event', phase: 'validation', missing: [] },
      { eventId: 'E-b', source: 'event', phase: 'validation', missing: ['model'] }],
    comparability: { verdict: '有条件可比', checks: [
      { id: 'model', level: 'warn', title: '模型不同', detail: '模型 B 不同' },
    ] },
    statistics: { available: true, n: 4, confidenceInterval: { low: 0, high: 0.5, mean: 0.2 },
      significance: { state: 'not_significant', reason: '样本少' }, note: '探索性统计' },
    resultMetrics: [{ id: 'score', label: 'Score', direction: 'high', present: [true, true],
      values: [0.5, 0.7], delta: 0.2, rate: 0.4, note: '', role: 'outcome' }],
    conditions: [{ key: 'model', group: 'evaluation', label: '模型', values: ['a', 'b'],
      present: [true, true], sources: ['event', 'event'], differs: true }],
    perSample: { available: false, reason: '没有共同样本' },
    notes: ['只并列展示'],
    metricGuide: { score: { what: '主读数', how: '均值', why: '看整体', effect: '展示' } },
  }
  const paretoData = {
    schema: 'rsi-observatory-pareto-v1',
    metrics: [
      { id: 'score', label: '主读数', direction: 'high', directionSource: 'scoring.direction' },
      { id: 'cost.tokens', label: '诊断 Token', direction: 'low', directionSource: 'metric definition' },
    ],
    points: [
      { eventId: 'E-a', experimentId: 'EX-A', phase: 'validation', title: '实验 A',
        values: [0.8, 100], metricValues: { score: 0.8, 'cost.tokens': 100 },
        frontier: true, dominatedBy: [] },
      { eventId: 'E-b', experimentId: 'EX-B', phase: 'validation', title: '实验 B',
        values: [0.7, 50], metricValues: { score: 0.7, 'cost.tokens': 50 },
        frontier: true, dominatedBy: [] },
    ],
    frontier: ['E-a', 'E-b'],
    excluded: [{ eventId: 'E-c', experimentId: 'EX-C', title: '实验 C',
      reasons: ['探索性验证不进入前沿'] }],
    notes: ['前沿不表示显著、accept 或可以交付'],
  }
  const props = {
    sessionId: 's1', boot: BOOT, proposals: [], validationPackages: [],
    list: {
      experiments: [
        { eventId: 'E-a', experimentId: 'EX-A', phase: 'validation', title: '实验 A',
          at: '2026-12-01T02:00:00Z', decision: 'accept', target: 'skill' },
        { eventId: 'E-b', experimentId: 'EX-B', phase: 'validation', title: '实验 B',
          at: '2026-12-01T03:00:00Z', decision: 'reject', target: 'skill' },
        { eventId: 'E-c', experimentId: 'EX-C', phase: 'validation', title: '实验 C',
          at: '2026-12-01T04:00:00Z', decision: 'insufficient', target: 'skill',
          exploratory: true },
      ],
      searches: [],
    },
    rpc: async (endpoint, payload) => {
      assert.equal(endpoint, 'rsi-compare')
      return payload.mode === 'pareto' ? paretoData : compareData
    },
    prep: async () => ({ ok: true }),
  }
  let tree = await runtime.render(plugin.__test.ValidationPanel, props)
  findRuntimeButton(tree, '实验对比').props.onClick()
  tree = await runtime.render(plugin.__test.ValidationPanel, props)
  let text = runtimeText(tree)
  for (const label of ['双实验对比', '帕累托（多实验）', '可比性结论', '有条件可比',
    '模型不同', '统计判断', '实验 A', '实验 B']) {
    assert.ok(text.includes(label), label)
  }
  findRuntimeButton(tree, '帕累托（多实验）').props.onClick()
  tree = await runtime.render(plugin.__test.ValidationPanel, props)
  text = runtimeText(tree)
  assert.ok(text.includes('探索性验证，不能进入前沿'))
  findRuntimeInput(tree, n => n.props['aria-label'] === '选择帕累托记录 E-a').props.onChange()
  tree = await runtime.render(plugin.__test.ValidationPanel, props)
  findRuntimeInput(tree, n => n.props['aria-label'] === '选择帕累托记录 E-b').props.onChange()
  tree = await runtime.render(plugin.__test.ValidationPanel, props)
  text = runtimeText(tree)
  for (const label of ['跨实验帕累托前沿', '越高越好', '越低越好', '前沿点', '未进入前沿的记录',
    '探索性验证不进入前沿']) {
    assert.ok(text.includes(label), label)
  }
})

test('实验详情的迟到响应不会覆盖后选中的记录', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  let resolveFirst
  const first = new Promise((resolve) => { resolveFirst = resolve })
  let detailCalls = 0
  function detailFor(name) {
    return {
      experiment: { eventId: 'E-' + name, experimentId: 'EX-' + name,
        phase: 'validation', at: '2026-12-01T02:00:00Z', proposalId: 'P-' + name },
      record: { decision: 'accept', baseline: { score: 0.5 },
        candidate: { score: 0.7 }, paired: { b: 1, c: 0, n: 1 } },
      conclusion: { reason: name },
      proposal: { summary: '实验' + name, source: {} },
      scoring: { id: 's', version: 'v1', scale: 'binary_0_1', direction: 'higher_is_better' },
      judge: {}, missing: [], gaps: [], sourceRefs: {}, samples: [],
      sampleDigests: {}, stages: [], history: [], trust: { level: 'high', items: [], warnings: [] },
      notes: [], metricGuide: {},
    }
  }
  const props = {
    sessionId: 's1', boot: null, bootError: 'bootstrap failed',
    proposals: [], validationPackages: [],
    list: {
      experiments: [
        { eventId: 'E-one', experimentId: 'EX-one', phase: 'validation',
          title: '记录一', at: '2026-12-01T02:00:00Z', decision: 'accept', target: 'skill' },
        { eventId: 'E-two', experimentId: 'EX-two', phase: 'validation',
          title: '记录二', at: '2026-12-01T03:00:00Z', decision: 'reject', target: 'skill' },
      ],
      searches: [],
    },
    rpc: async (endpoint, payload) => {
      if (endpoint !== 'rsi-detail') return {}
      detailCalls += 1
      if (detailCalls === 1) return first
      return detailFor('二')
    },
    prep: async () => ({ ok: true }),
  }
  let tree = await runtime.render(plugin.__test.ValidationPanel, props)
  findRuntimeButton(tree, '实验记录 2').props.onClick()
  tree = await runtime.render(plugin.__test.ValidationPanel, props)
  findRuntimeButton(tree, '记录一').props.onClick()
  tree = await runtime.render(plugin.__test.ValidationPanel, props)
  assert.ok(runtimeText(tree).includes('正在读取实验详情'))
  findRuntimeButton(tree, '返回实验记录').props.onClick()
  tree = await runtime.render(plugin.__test.ValidationPanel, props)
  findRuntimeButton(tree, '记录二').props.onClick()
  tree = await runtime.render(plugin.__test.ValidationPanel, props)
  assert.ok(runtimeText(tree).includes('实验二'))
  resolveFirst(detailFor('一'))
  tree = await runtime.render(plugin.__test.ValidationPanel, props)
  assert.ok(runtimeText(tree).includes('实验二'))
  assert.ok(!runtimeText(tree).includes('实验一'))
})

test('资源管理列出样本、算法、执行包且不重复入口', () => {
  const text = visibleTextOf(panel('ResourcesPanel', {
    boot: BOOT, preps: [], validationPackages: [], prep: async () => ({}),
  }))
  assert.ok(text.includes('样本'))
  assert.ok(text.includes('算法'))
  assert.ok(text.includes('本地执行包'))
  assert.ok(text.includes('gepa'))
  assert.ok(text.includes('alphaevolve'))
})

test('配置字段展示实际值与默认值', () => {
  const { plugin } = loadPlugin()
  const tree = plugin.__test.ConfigFields({
    node: { evolution: { role: 'signal-only', policy: { decision: { alpha: 0.2 } } } },
    path: [], root: { evolution: { role: 'signal-only', policy: { decision: { alpha: 0.2 } } } },
    defaults: BOOT.configDefaults.global,
    onChange() {},
  })
  const text = textOf(tree)
  assert.ok(text.includes('role'))
  assert.ok(text.includes('signal-only'))
  assert.ok(text.includes('默认：maintainer') || text.includes('默认'))
  assert.ok(text.includes('alpha'))
})

test('所有面板的 style 传对象，不传字符串', () => {
  const cases = [
    ['ExplorePanel', { boot: BOOT, prep: async () => ({}), preps: [], list: { searches: [] }, source: {} }],
    ['AttributionPanel', { prep: async () => ({ ok: true, traces: [], results: [], pending: [] }) }],
    ['ProposalPanel', { rpc: async () => ({}), prep: async () => ({ ok: true, tasks: [] }), proposals: PROPOSALS, boot: BOOT }],
    ['ValidationPanel', { boot: BOOT, proposals: PROPOSALS, validationPackages: [], prep: async () => ({}) }],
    ['ResourcesPanel', { boot: BOOT, preps: [], validationPackages: [], prep: async () => ({}) }],
    ['ConfigPanel', { boot: BOOT, prep: async () => ({}) }],
    ['Page', { sessionId: '' }],
  ]
  for (const [name, props] of cases) {
    const tree = panel(name, props)
    const nodes = []
    function walk(node) {
      if (node === null || node === undefined) return
      if (Array.isArray(node)) { node.forEach(walk); return }
      if (typeof node !== 'object') return
      if (typeof node.type === 'function') {
        const next = Object.assign({}, node.props || {})
        if (node.children && node.children.length) {
          next.children = node.children.length === 1 ? node.children[0] : node.children
        }
        walk(node.type(next))
        return
      }
      nodes.push(node)
      walk(node.children)
    }
    walk(tree)
    for (const node of nodes) {
      if (node.props && Object.prototype.hasOwnProperty.call(node.props, 'style')) {
        assert.equal(typeof node.props.style, 'object', name + ' 的 style 必须是对象')
      }
    }
  }
})

test('配置字段编辑只落一次路径', () => {
  const { plugin } = loadPlugin()
  const changes = []
  const root = { evolution: { role: 'signal-only', policy: { decision: { alpha: 0.2 } } }, sync: { mode: 'auto' } }
  const tree = plugin.__test.ConfigFields({
    node: root, path: [], root, defaults: BOOT.configDefaults.global,
    onChange: (next) => changes.push(next),
  })
  let roleInput = null
  function walk(node) {
    if (node === null || node === undefined) return
    if (Array.isArray(node)) { node.forEach(walk); return }
    if (typeof node !== 'object') return
    if (typeof node.type === 'function') {
      const props = Object.assign({}, node.props || {})
      if (node.children && node.children.length) {
        props.children = node.children.length === 1 ? node.children[0] : node.children
      }
      walk(node.type(props))
      return
    }
    if (node.type === 'input' && node.props && node.props.value === 'signal-only') roleInput = node
    walk(node.children)
  }
  walk(tree)
  assert.ok(roleInput, '应渲染 role 输入框')
  roleInput.props.onChange({ target: { value: 'maintainer' } })
  assert.equal(changes.length, 1)
  assert.equal(changes[0].evolution.role, 'maintainer')
  assert.equal(changes[0].evolution.policy.decision.alpha, 0.2)
  assert.equal(changes[0].sync.mode, 'auto')
})

test('执行指令会按执行包目录新建会话并写入输入框', () => {
  const calls = []
  const { plugin } = loadPlugin({
    uiWorkspace: { startSession(id, options) { calls.push({ id, options }) } },
    workspaces: { list: { getSnapshot() { return { items: [{ workspaceId: 'w1', path: '/repo' }] } } } },
  })
  const result = plugin.__test.startAgentSession('执行这个任务', '/repo')
  assert.equal(result, 'session')
  assert.equal(calls.length, 1)
  assert.equal(calls[0].id, 'w1')
  assert.equal(calls[0].options.prompt, '执行这个任务')
})

test('没有对应工作区时只复制，不在错误目录新建会话', () => {
  const calls = []
  const { plugin } = loadPlugin({
    uiWorkspace: { startSession() { calls.push('session') } },
    workspaces: { list: { getSnapshot() { return { items: [{ workspaceId: 'other', path: '/other' }] } } } },
  })
  const result = plugin.__test.startAgentSession('x', '/repo')
  assert.equal(result, 'copy-no-workspace')
  assert.equal(calls.length, 0)
})

test('AgentAction 渲染完整指令入口', () => {
  const text = textOf(pluginAgentAction())
  assert.ok(text.includes('新建对话并填入指令'))
  assert.ok(text.includes('复制指令'))
  assert.ok(text.includes('查看完整指令'))
  assert.ok(text.includes('执行任务'))
})

function pluginAgentAction() {
  const { plugin } = loadPlugin()
  return plugin.__test.AgentAction({ instruction: '执行任务' })
}

test('配置页可以按原文编辑', () => {
  const text = visibleTextOf(panel('ConfigPanel', { boot: BOOT, prep: async () => ({}) }))
  assert.ok(text.includes('全局配置'))
  assert.ok(!text.includes('本次实验配置'))
  assert.ok(text.includes('按原文编辑'))
  assert.ok(text.includes('校验'))
  assert.ok(text.includes('保存'))
})

test('空数据不伪造内容', () => {
  const text = visibleTextOf(panel('ProposalPanel', {
    rpc: async () => ({}), prep: async () => ({ ok: true, tasks: [] }),
    proposals: [], boot: BOOT,
  }))
  assert.ok(text.includes('还没有提案快照'))
})


test('多文件 Diff 保留正文、逐文件统计及重命名路径', () => {
  const { plugin } = loadPlugin()
  const diff = 'diff --git a/old.py b/new.py\nrename from old.py\nrename to new.py\n--- a/old.py\n+++ b/new.py\n@@ -1 +1 @@\n-    old()\n+    新方法()\ndiff --git a/new.yaml b/new.yaml\nnew file mode 100644\n--- /dev/null\n+++ b/new.yaml\n@@ -0,0 +1 @@\n+name: 中文\n'
  const files = plugin.__test.diffFiles(diff)
  assert.equal(files.length, 2)
  assert.equal(files[0].added, 1)
  assert.equal(files[0].deleted, 1)
  assert.ok(files[0].path.includes('new.py'))
  assert.equal(files[0].rows.find(r => r.kind === 'add').text, '    新方法()')
  assert.equal(files[1].path, 'new.yaml')
  const source = src
  assert.ok(source.includes("h('colgroup'"))
  assert.ok(source.includes('table-layout:auto'))
  assert.ok(source.includes('自动换行'))
})


test('Diff hunk 内的 --- 与 +++ 正文不被当成文件头', () => {
  const { plugin } = loadPlugin()
  const diff = 'diff --git a/doc.md b/doc.md\n--- a/doc.md\n+++ b/doc.md\n@@ -1 +1 @@\n----\n++++\n'
  const rows = plugin.__test.diffFiles(diff)[0].rows
  assert.equal(rows.find(r => r.kind === 'del').text, '---')
  assert.equal(rows.find(r => r.kind === 'add').text, '+++')
})


test('交付验证标签区分未验证、新基线与代码变化', () => {
  const { plugin } = loadPlugin()
  const text = plugin.__test.deliveryValidationText
  assert.equal(text({ match: true, validation_applicable: false, proposal_ref: { base_rev: 'a' }, base_sha: 'a' }), '尚未实验验证')
  assert.equal(text({ match: true, validation_applicable: false, proposal_ref: { base_rev: 'a' }, base_sha: 'b' }), '新基线尚未重新验证')
  assert.equal(text({ match: false, validation_applicable: false }), 'PR 代码已变化，原验证不再适用')
  assert.equal(text({ match: true, validation_applicable: true }), '')
  assert.equal(text({ match: true, validation_applicable: false }), '验证状态未记录')
  assert.equal(text({ match: true }), '验证状态未记录')
})

test('Candidate 原文与生成入口传递固定来源，关联入口打开对应 Proposal', async () => {
  const calls = []
  let opened = ''
  let n = 0
  const React = { ...makeReact(), useState(value) { return [n++ === 0 ? 'E-search-1' : value, () => {}] } }
  const { plugin } = loadPlugin({}, React)
  const item = { run_id: 'EX/gepa', candidate_id: 'c1', text_digest: 'a'.repeat(64), mean_score: 0.8,
    linkedProposals: [{ id: 'P-version', summary: '缓存修改' }] }
  const tree = plugin.__test.SearchCandidates({ searches: [{ eventId: 'E-search-1', experimentId: 'EX', candidateRows: [item] }],
    prep: async (action, payload) => { calls.push({ action, payload }); return { ok: true, instruction: '任务' } },
    onOpenProposal: id => { opened = id } })
  const buttons = []
  function walk(node) {
    if (!node || typeof node !== 'object') return
    if (Array.isArray(node)) { node.forEach(walk); return }
    if (node.type === 'button') buttons.push(node)
    walk(node.children)
  }
  walk(tree)
  buttons.find(b => textOf(b) === '查看修改').props.onClick()
  buttons.find(b => textOf(b) === '生成提案').props.onClick()
  buttons.find(b => textOf(b).includes('查看已关联提案')).props.onClick()
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(opened, 'P-version')
  assert.deepEqual(calls.map(c => c.action), ['candidate-read', 'candidate-proposal'])
  for (const label of ['查看修改', '生成提案', '查看已关联提案']) {
    const target = buttons.find(b => textOf(b).startsWith(label))
  assert.ok(target.props.className.split(' ').includes('rsi-btn-sm'), label)
  }
  for (const call of calls) {
    assert.equal(call.payload.runId, 'EX/gepa')
    assert.equal(call.payload.candidateId, 'c1')
    assert.equal(call.payload.searchEventId, 'E-search-1')
    assert.equal(call.payload.textDigest, item.text_digest)
  }
  assert.ok(textOf(tree).includes('算法搜索评分不等于正式提案验证结果'))
})

test('搜索记录行的按钮用小号，且与记录名之间留出间距', () => {
  const { plugin } = loadPlugin()
  const tree = plugin.__test.SearchCandidates({
    searches: [{ eventId: 'E-search-1', experimentId: 'EX', component: 'diagnose.routing_hints' }],
  })
  const rows = []
  function walk(node) {
    if (!node || typeof node !== 'object') return
    if (Array.isArray(node)) { node.forEach(walk); return }
    if (node.type === 'li') rows.push(node)
    walk(node.children)
  }
  walk(tree)
  assert.equal(rows.length, 1)
  const [row] = rows
  const line = row.children[0]
  assert.equal(line.type, 'div')
  assert.equal(line.props.className, 'rsi-inline')
  const [label, button] = line.children
  assert.equal(label.type, 'strong')
  assert.ok(button.props.className.split(' ').includes('rsi-btn-sm'))
})

test('Proposal 来源入口携带完整来源，人工与归因无需搜索 Candidate', () => {
  const { plugin } = loadPlugin()
  const source = { kind: 'algorithm', experiment_id: 'EX', run_id: 'EX/gepa', candidate_id: 'c1',
    text_digest: 'a'.repeat(64), search_event_id: 'E-source' }
  let opened
  const tree = plugin.__test.CandidateSource({ item: { proposalId: 'P-fixed', source }, onOpenCandidate: value => { opened = value } })
  tree.children.find(child => child && child.type === 'button').props.onClick()
  assert.equal(opened, source)
  const manual = plugin.__test.CandidateSource({ item: { source: { kind: 'manual' } } })
  const attribution = plugin.__test.CandidateSource({ item: { source: { kind: 'attribution' } } })
  assert.ok(textOf(manual).includes('没有关联 candidate'))
  assert.ok(textOf(attribution).includes('来源：归因建议'))
})

test('Trace 版本区分轻量模式、报告过期与失败，引用只按历史摘要打开', async () => {
  const { plugin } = loadPlugin()
  const { traceReportText, traceVersionMeta } = plugin.__test
  assert.ok(traceReportText({ reportMode: 'off' }).includes('轻量模式'))
  assert.ok(traceReportText({ reportStatus: 'stale' }).includes('过期'))
  assert.ok(traceReportText({ reportStatus: 'failed' }).includes('失败'))
  const meta = traceVersionMeta({ traceProducer: 'offload', traceSchema: 'v2',
    topSession: 'top', sessions: ['session-1', 'session-2'], revisionCount: 2, factsCount: 3 })
  assert.ok(meta.includes('offload') && meta.includes('session-1') && meta.includes('事实旁路'))

  const runtime = makeStatefulRuntime()
  const loaded = loadPlugin({}, runtime.React)
  const calls = []
  const result = {
    summary: '归因结果',
    materials: [{ id: 't1', title: '诊断', sha256: 'old-digest', reportMode: 'off' }],
    regions: [{
      region: 'diagnose.routing_hints',
      citationVerification: { checks: [{ traceId: 't1', step: 2, matched: true }] },
      evidence: [],
    }],
  }
  const props = {
    result,
    prep: async (action, payload) => {
      calls.push({ action, payload })
      throw new Error('诊断记录已变化或缺少历史摘要，请重新分析后核对')
    },
  }
  let tree = await runtime.render(loaded.plugin.__test.AttributionResult, props)
  assert.ok(runtimeText(tree).includes('轻量模式'))
  findRuntimeButton(tree, '查看 Trace 第 2 条上下文').props.onClick()
  tree = await runtime.render(loaded.plugin.__test.AttributionResult, props)
  assert.ok(runtimeText(tree).includes('诊断记录已变化'))
  assert.equal(calls[0].action, 'trace-step')
  assert.equal(calls[0].payload.sha256, 'old-digest')
  assert.equal(calls[0].payload.step, 2)
})

test('归因建议带入来源、目标和初始版本，不把 Trace 当评估样本', async () => {
  const { plugin } = loadPlugin()
  const result = {
    id: 'A-1', snapshotId: 'snap-1', sourceId: 'source-1',
    regions: [
      {
        region: 'diagnose.routing_hints', target_kind: 'skill',
        files: ['skills/diagnose/SKILL.md'],
        explanation: {
          title: '路由提示', problem: '工程师找不到对应现象',
          suggestion: '按现象分组路由提示', expectedBenefit: '减少追问',
        },
      },
      {
        region: 'diagnose.verification_checklist', target_kind: 'skill',
        files: ['skills/diagnose/SKILL.md'],
        explanation: { problem: '验证候选过少', suggestion: '先检查证据' },
      },
    ],
  }
  const draft = plugin.__test.attributionExploreDraft(result, result.regions[0])
  assert.equal(JSON.stringify(draft.attribution),
    JSON.stringify({ id: 'A-1', snapshotId: 'snap-1', sourceId: 'source-1' }))
  assert.equal(draft.target, 'skill')
  assert.equal(draft.component, 'diagnose.routing_hints')
  assert.ok(draft.goal.includes('问题：工程师找不到对应现象'))
  assert.ok(draft.goal.includes('建议：按现象分组路由提示'))
  assert.ok(draft.goal.includes('预期影响：减少追问（未验证）'))
  assert.equal(draft.seed, undefined)
  assert.equal(draft.samples, undefined)
  assert.ok(!JSON.stringify(draft).includes('T-trace'))

  const { validateAttributionSuggestion } = plugin.__test
  assert.ok(validateAttributionSuggestion({}, result.regions[0], BOOT).includes('来源标识'))
  assert.ok(validateAttributionSuggestion(result, {
    region: 'diagnose.routing_hints', target_kind: 'unknown',
  }, BOOT).includes('目标对象不可用'))
  assert.ok(validateAttributionSuggestion(result, {
    region: 'diagnose.missing', target_kind: 'skill',
  }, BOOT).includes('修改范围不可用'))
  assert.ok(validateAttributionSuggestion(result, result.regions[0], null).includes('准备数据不可用'))
  assert.equal(validateAttributionSuggestion(result, result.regions[0], BOOT), '')

  const clicked = []
  const runtime = makeStatefulRuntime()
  const loaded = loadPlugin({}, runtime.React)
  const tree = await runtime.render(loaded.plugin.__test.AttributionResult, {
    result,
    onUseSuggestion: (value, region) => { clicked.push([value.id, region.region]) },
  })
  const buttons = []
  walkRuntime(tree, (node) => {
    if (node.$$el && node.type === 'button'
      && runtimeText(node).includes('按建议创建探索实验')) buttons.push(node)
  })
  assert.equal(buttons.length, 2)
  buttons[0].props.onClick()
  buttons[1].props.onClick()
  assert.deepEqual(clicked, [
    ['A-1', 'diagnose.routing_hints'],
    ['A-1', 'diagnose.verification_checklist'],
  ])

  const prepared = Object.assign({}, draft, {
    seed: { kind: 'file', path: 'skills/diagnose/SKILL.md', text: '初始版本正文' },
  })
  const calls = []
  const exploreProps = {
    boot: BOOT, prep: async (action, payload) => {
      calls.push({ action, payload })
      if (action === 'explore-state') {
        return {
          ok: true,
          seedFiles: [{ path: 'skills/diagnose/SKILL.md', bytes: 20, allowed: true, why: '' }],
          effective: { ok: true, params: { population: 4 }, budget: { target_runs: 4 } },
        }
      }
      if (action === 'generate') {
        return { ok: true, id: 'prep-1', dir: '.s2-replay/evolve/workspace/prep/prep-1', task: '执行' }
      }
      return { ok: true }
    },
    preps: [], list: { searches: [] },
    source: { root: '/repo', base: '/repo/.s2-replay/evolve' },
    initialDraft: prepared,
  }
  let explore = await runtime.render(loaded.plugin.__test.ExplorePanel, exploreProps, 6)
  assert.equal(findRuntimeInput(explore, (node) => node.props['aria-label'] === '优化对象').props.value, 'skill')
  const exploreRegion = findRuntimeInput(explore,
    (node) => node.props['aria-label'] === '选择修改范围 路由与追问顺序')
  assert.equal(exploreRegion.props.checked, true)
  assert.equal(exploreRegion.props.disabled, true)
  assert.ok(findRuntimeInput(explore, (node) => node.type === 'textarea'
    && String(node.props.value || '').includes('问题：工程师找不到对应现象')))
  assert.equal(findRuntimeInput(explore, (node) => node.props['aria-label'] === '初始版本').props.value,
    '初始版本正文')
  assert.ok(runtimeText(explore).includes('来自归因建议'))
  assert.ok(runtimeText(explore).includes('Trace 只作归因证据'))
  assert.ok(runtimeText(explore).includes('搜索得分不能替代独立验证'))
  assert.equal(findRuntimeInput(explore, (node) => node.props['aria-label'] === '选择样本 S-EVAL')
    .props.checked, false)
  assert.ok(!calls.some((call) => call.action === 'seed-slice'))
  assert.equal(findRuntimeButton(explore, '生成执行包').props.disabled, true,
    '归因带入草稿没有样本时应先让用户确认样本，不自动把 Trace 当样本')
  toggleRuntimeCheckbox(findRuntimeInput(explore,
    (node) => node.props['aria-label'] === '选择样本 S-EVAL'), true)
  explore = await runtime.render(loaded.plugin.__test.ExplorePanel, exploreProps, 2)
  assert.equal(findRuntimeButton(explore, '生成执行包').props.disabled, false)
  findRuntimeButton(explore, '生成执行包').props.onClick()
  const generated = await runtime.render(loaded.plugin.__test.ExplorePanel, {
    boot: BOOT, prep: async (action, payload) => {
      calls.push({ action, payload })
      if (action === 'explore-state') {
        return {
          ok: true,
          seedFiles: [{ path: 'skills/diagnose/SKILL.md', bytes: 20, allowed: true, why: '' }],
          effective: { ok: true, params: { population: 4 }, budget: { target_runs: 4 } },
        }
      }
      if (action === 'generate') {
        return { ok: true, id: 'prep-1', dir: '.s2-replay/evolve/workspace/prep/prep-1', task: '执行' }
      }
      return { ok: true }
    },
    preps: [], list: { searches: [] },
    source: { root: '/repo', base: '/repo/.s2-replay/evolve' },
    initialDraft: prepared,
  }, 4)
  const generateCall = calls.find((call) => call.action === 'generate')
  assert.ok(generateCall)
  assert.equal(generateCall.payload.draft.attribution.snapshotId, 'snap-1')
  assert.equal(generateCall.payload.draft.attribution.sourceId, 'source-1')
  assert.equal(generateCall.payload.draft.target, 'skill')
  assert.equal(generateCall.payload.draft.component, 'diagnose.routing_hints')
  assert.equal(generateCall.payload.draft.seed.text, '初始版本正文')

  assert.ok(runtimeText(generated).includes('执行包已生成'))
  findRuntimeButton(generated, '解除绑定，保留当前设置').props.onClick()
  const detached = await runtime.render(loaded.plugin.__test.ExplorePanel, exploreProps, 4)
  assert.ok(!runtimeText(detached).includes('来自归因建议'))
  assert.equal(findRuntimeInput(detached, (node) => node.props['aria-label'] === '优化对象')
    .props.disabled, false)
  assert.equal(findRuntimeInput(detached,
    (node) => node.props['aria-label'] === '选择修改范围 路由与追问顺序').props.disabled, false)
  assert.equal(findRuntimeInput(detached,
    (node) => node.props['aria-label'] === '选择资产类别 诊断技能').props.disabled, false)
  assert.equal(findRuntimeInput(detached,
    (node) => node.props['aria-label'] === '额外指定文件或目录').props.disabled, false)
  assert.equal(findRuntimeInput(detached,
    (node) => node.props['aria-label'] === '排除文件或目录').props.disabled, false)
  assert.ok(findRuntimeInput(detached, (node) => node.type === 'textarea'
    && String(node.props.value || '').includes('问题：工程师找不到对应现象')))
  assert.equal(findRuntimeInput(detached, (node) => node.props['aria-label'] === '初始版本').props.value,
    '初始版本正文')
  assert.ok(runtimeText(detached).includes('已解除归因绑定'))
  assert.ok(runtimeText(detached).includes('当前对象、范围、优化目标和初始版本已保留'))
  assert.ok(!runtimeText(detached).includes('执行包已生成'))
  assert.equal(findRuntimeButton(detached, '生成执行包').props.disabled, false)
  findRuntimeButton(detached, '生成执行包').props.onClick()
  await runtime.render(loaded.plugin.__test.ExplorePanel, exploreProps, 4)
  const regenerated = calls.filter((call) => call.action === 'generate').slice(-1)[0]
  assert.equal(regenerated.payload.draft.attribution, undefined)
  assert.equal(regenerated.payload.draft.target, 'skill')
  assert.equal(regenerated.payload.draft.component, 'diagnose.routing_hints')
  assert.equal(regenerated.payload.draft.seed.text, '初始版本正文')
})

test('归因草稿说明锁定原因，可以新建空白实验恢复独立默认设置', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const draft = {
    attribution: { id: 'A-1', snapshotId: 'snap-1', sourceId: 'source-1' },
    experimentName: '路由提示实验',
    target: 'skill', component: 'diagnose.routing_hints',
    goal: '问题：工程师找不到对应现象',
    scopeInclude: ['skills/diagnose/SKILL.md'],
    scopeExclude: ['skills/diagnose/references/old.md'],
    seed: { kind: 'file', path: 'skills/diagnose/SKILL.md', text: '初始版本正文' },
    override: { params: { population: 7 }, budget: { target_runs: 9 }, seed: 0 },
    maxSeconds: 120, targetScore: '0.9',
  }
  const calls = []
  const exploreProps = {
    boot: BOOT, prep: async (action, payload) => {
      calls.push({ action, payload })
      if (action === 'explore-state') {
        return {
          ok: true,
          seedFiles: [{ path: 'skills/diagnose/SKILL.md', bytes: 20, allowed: true, why: '' }],
          effective: { ok: true, params: { population: 4 }, budget: { target_runs: 4 } },
        }
      }
      return { ok: true }
    },
    preps: [], list: { searches: [] },
    source: { root: '/repo', base: '/repo/.s2-replay/evolve' },
    initialDraft: draft,
  }
  let tree = await runtime.render(plugin.__test.ExplorePanel, exploreProps, 6)
  const attributedText = runtimeText(tree)
  assert.ok(attributedText.includes('继承范围：优化对象「诊断说明与流程」；可改方面：路由与追问顺序（共 1 个可改方面）。'))
  assert.ok(attributedText.includes('为让本次实验及其后续验证仍对应这条归因建议'))
  assert.ok(attributedText.includes('额外包含/排除路径已锁定'))
  assert.ok(attributedText.includes('算法、配方、样本、预算和初始版本仍可修改'))
  assert.ok(attributedText.includes('作为独立实验继续'))
  assert.ok(attributedText.includes('从默认范围和推荐样本开始'))
  assert.ok(attributedText.includes('不会改写已保存的归因、执行包或运行记录'))
  assert.equal(findRuntimeInput(tree, (node) => node.props['aria-label'] === '额外指定文件或目录')
    .props.disabled, true)
  assert.equal(findRuntimeButton(tree, '解除绑定，保留当前设置').props.disabled, false)
  assert.equal(findRuntimeButton(tree, '新建空白实验').props.disabled, false)
  assert.ok(attributedText.includes('评估 9 次'))
  assert.ok(attributedText.includes('目标分数 0.9'))

  findRuntimeButton(tree, '新建空白实验').props.onClick()
  tree = await runtime.render(plugin.__test.ExplorePanel, exploreProps, 6)
  const blankText = runtimeText(tree)
  assert.ok(!blankText.includes('来自归因建议'))
  assert.ok(!blankText.includes('继承范围：'))
  assert.ok(!blankText.includes('额外包含/排除路径已锁定'))
  assert.ok(blankText.includes('已新建空白实验'))
  assert.ok(blankText.includes('恢复默认对象、全部可改方面和推荐样本'))
  assert.equal(blankText.includes('执行包已生成'), false)
  assert.ok(blankText.includes('已选 2 个可改方面'))
  assert.ok(blankText.includes('评估 4 次'))
  assert.ok(blankText.includes('目标分数未设置'))
  const target = findRuntimeInput(tree, (node) => node.props['aria-label'] === '优化对象')
  assert.equal(target.props.disabled, false)
  assert.equal(target.props.value, 'skill')
  const routing = findRuntimeInput(tree,
    (node) => node.props['aria-label'] === '选择修改范围 路由与追问顺序')
  const knowledge = findRuntimeInput(tree,
    (node) => node.props['aria-label'] === '选择修改范围 知识检索策略')
  assert.equal(routing.props.checked, true)
  assert.equal(routing.props.disabled, false)
  assert.equal(knowledge.props.checked, true)
  assert.equal(knowledge.props.disabled, false)
  const category = findRuntimeInput(tree,
    (node) => node.props['aria-label'] === '选择资产类别 诊断技能')
  assert.equal(category.props.checked, true)
  assert.equal(category.props.disabled, false)
  assert.equal(findRuntimeInput(tree, (node) => node.props['aria-label'] === '额外指定文件或目录')
    .props.value, '')
  assert.equal(findRuntimeInput(tree, (node) => node.props['aria-label'] === '排除文件或目录')
    .props.value, '')
  assert.equal(findRuntimeInput(tree, (node) => node.props.placeholder
    && node.props.placeholder.includes('可留空')).props.value, '')
  assert.equal(findRuntimeInput(tree, (node) => node.type === 'textarea'
    && node.props.className === 'rsi-textarea').props.value, '')
  assert.equal(findRuntimeInput(tree, (node) => node.props['aria-label'] === '初始版本').props.value, '')
  assert.equal(findRuntimeInput(tree, (node) => node.props['aria-label'] === '选择样本 S-EVAL').props.checked, true)
  assert.ok(!calls.some((call) => call.action === 'generate'))
})

test('Trace 选择每页 5 条，翻页保留勾选并提交全部已选', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const traces = Array.from({ length: 11 }, (_, index) => ({
    id: 'T-' + String(index), sha256: 'sha-' + String(index),
    title: 'Trace ' + String(index), createdAt: '2026-12-01T00:00:00Z',
    recordedAttributions: 0,
  }))
  const taskCalls = []
  const props = {
    prep: async (action, payload) => {
      if (action === 'traces') return { ok: true, traces, errors: [] }
      if (action === 'attributions') return { ok: true, results: [], pending: [], errors: [] }
      if (action === 'attribution-task') {
        taskCalls.push(payload)
        return { ok: true, task: { id: 'TASK-1' }, instruction: '读取 Trace' }
      }
      return { ok: true }
    },
  }
  function checkboxes(tree) {
    const found = []
    walkRuntime(tree, (node) => {
      if (node.$$el && node.type === 'input' && node.props.type === 'checkbox') found.push(node)
    })
    return found
  }
  let tree = await runtime.render(plugin.__test.AttributionPanel, props)
  assert.ok(runtimeText(tree).includes('第 1 / 3 页 · 共 11 条'))
  assert.equal(checkboxes(tree).length, 5)
  checkboxes(tree)[0].props.onChange({ target: { checked: true } })
  tree = await runtime.render(plugin.__test.AttributionPanel, props)
  findRuntimeButton(tree, '下一页').props.onClick()
  tree = await runtime.render(plugin.__test.AttributionPanel, props)
  assert.ok(runtimeText(tree).includes('第 2 / 3 页 · 共 11 条'))
  assert.equal(checkboxes(tree).length, 5)
  checkboxes(tree)[0].props.onChange({ target: { checked: true } })
  tree = await runtime.render(plugin.__test.AttributionPanel, props)
  findRuntimeButton(tree, '下一页').props.onClick()
  tree = await runtime.render(plugin.__test.AttributionPanel, props)
  assert.ok(runtimeText(tree).includes('第 3 / 3 页 · 共 11 条'))
  assert.equal(checkboxes(tree).length, 1)
  checkboxes(tree)[0].props.onChange({ target: { checked: true } })
  tree = await runtime.render(plugin.__test.AttributionPanel, props)
  assert.ok(runtimeText(tree).includes('已选 3 条（全部页面）'))
  findRuntimeButton(tree, '生成归因任务').props.onClick()
  tree = await runtime.render(plugin.__test.AttributionPanel, props)
  assert.equal(taskCalls.length, 1)
  assert.equal(JSON.stringify(taskCalls[0].traces), JSON.stringify([
    { id: 'T-0', sha256: 'sha-0' },
    { id: 'T-5', sha256: 'sha-5' },
    { id: 'T-10', sha256: 'sha-10' },
  ]))
})

test('刷新 Trace 后取消已删除或摘要变化的选择并回落页码', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  let traces = Array.from({ length: 11 }, (_, index) => ({
    id: 'T-' + String(index), sha256: 'sha-' + String(index),
    title: 'Trace ' + String(index), createdAt: '2026-12-01T00:00:00Z',
    recordedAttributions: 0,
  }))
  const props = {
    prep: async (action) => {
      if (action === 'traces') return { ok: true, traces, errors: [] }
      if (action === 'attributions') return { ok: true, results: [], pending: [], errors: [] }
      return { ok: true }
    },
  }
  function checkboxes(tree) {
    const found = []
    walkRuntime(tree, (node) => {
      if (node.$$el && node.type === 'input' && node.props.type === 'checkbox') found.push(node)
    })
    return found
  }
  let tree = await runtime.render(plugin.__test.AttributionPanel, props)
  checkboxes(tree)[1].props.onChange({ target: { checked: true } })
  tree = await runtime.render(plugin.__test.AttributionPanel, props)
  checkboxes(tree)[2].props.onChange({ target: { checked: true } })
  tree = await runtime.render(plugin.__test.AttributionPanel, props)
  findRuntimeButton(tree, '下一页').props.onClick()
  tree = await runtime.render(plugin.__test.AttributionPanel, props)
  findRuntimeButton(tree, '下一页').props.onClick()
  tree = await runtime.render(plugin.__test.AttributionPanel, props)
  checkboxes(tree)[0].props.onChange({ target: { checked: true } })
  tree = await runtime.render(plugin.__test.AttributionPanel, props)
  assert.ok(runtimeText(tree).includes('已选 3 条（全部页面）'))
  traces = traces.filter((item) => item.id !== 'T-2').map((item) => (
    item.id === 'T-10' ? Object.assign({}, item, { sha256: 'sha-10-new' }) : item
  ))
  findRuntimeButton(tree, '刷新 Trace').props.onClick()
  tree = await runtime.render(plugin.__test.AttributionPanel, props)
  const notice = runtimeText(tree)
  assert.ok(notice.includes('已删除的 Trace：T-2'))
  assert.ok(notice.includes('摘要变化的 Trace：T-10'))
  assert.ok(notice.includes('重新确认版本'))
  assert.ok(notice.includes('已选 1 条（全部页面）'))
  assert.ok(notice.includes('第 2 / 2 页 · 共 10 条'))
  findRuntimeButton(tree, '上一页').props.onClick()
  tree = await runtime.render(plugin.__test.AttributionPanel, props)
  assert.equal(checkboxes(tree)[1].props.checked, true)
  assert.equal(checkboxes(tree)[4].props.checked, false)
})

test('Page 把归因建议送入探索表单并保留归因绑定', async () => {
  const runtime = makeStatefulRuntime()
  const result = {
    id: 'A-1', snapshotId: 'snap-1', sourceId: 'source-1',
    summary: '归因结果', createdAt: '2026-12-01T00:00:00Z', trust: 'recorded-evidence',
    regions: [{
      region: 'diagnose.routing_hints', target_kind: 'skill',
      files: ['skills/diagnose/SKILL.md'],
      explanation: {
        title: '路由提示', problem: '工程师找不到对应现象',
        suggestion: '按现象分组路由提示', expectedBenefit: '减少追问',
      },
    }],
  }
  const calls = []
  const services = {
    connection: { rpc: { call: async (channel, endpoint, payload) => {
      if (endpoint !== 'rsi-prep') return { ok: true, value: {} }
      calls.push({ action: payload.action, payload: payload.payload })
      if (payload.action === 'mount') {
        return { ok: true, value: {
          ok: true, bootstrap: BOOT, proposals: [], preps: [], validationPackages: [], runs: [],
          list: { experiments: [], searches: [] },
        } }
      }
      if (payload.action === 'traces') {
        return { ok: true, value: { ok: true, traces: [], errors: [] } }
      }
      if (payload.action === 'attributions') {
        return { ok: true, value: { ok: true, results: [result], pending: [], errors: [] } }
      }
      if (payload.action === 'explore-state') {
        return { ok: true, value: {
          ok: true,
          seedFiles: [{ path: 'skills/diagnose/SKILL.md', bytes: 20, allowed: true, why: '' }],
          effective: { ok: true, params: { population: 4 }, budget: { target_runs: 4 } },
        } }
      }
      if (payload.action === 'attribution-prepare') {
        return { ok: true, value: {
          ok: true,
          draftPatch: {
            target: 'skill', component: 'diagnose.routing_hints',
            attribution: { id: 'A-1', snapshotId: 'snap-1', sourceId: 'source-1' },
            goal: '完整修改建议',
            seed: {
              kind: 'file', path: 'skills/diagnose/SKILL.md',
              text: '初始版本正文',
            },
          },
          files: [{ path: 'skills/diagnose/SKILL.md', bytes: 20, allowed: true, why: '' }],
          needsFileSelection: false,
          notice: '已读取当前检出文件作为种子，可在种子步骤调整。',
        } }
      }
      return { ok: true, value: { ok: true } }
    } } },
  }
  const { plugin } = loadPlugin(services, runtime.React)
  let tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 6)
  findRuntimeButton(tree, 'Trace 归因').props.onClick()
  tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 6)
  assert.ok(runtimeText(tree).includes('按建议创建探索实验'))
  findRuntimeButton(tree, '按建议创建探索实验').props.onClick()
  tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 8)
  const attributedTarget = findRuntimeInput(tree, (node) => node.props['aria-label'] === '优化对象')
  const attributedRegion = findRuntimeInput(tree,
    (node) => node.props['aria-label'] === '选择修改范围 路由与追问顺序')
  assert.equal(attributedTarget.props.value, 'skill')
  assert.equal(attributedTarget.props.disabled, true)
  assert.equal(attributedRegion.props.checked, true)
  assert.equal(attributedRegion.props.disabled, true)
  assert.ok(findRuntimeInput(tree, (node) => node.type === 'textarea'
    && String(node.props.value || '').includes('问题：工程师找不到对应现象')))
  assert.equal(findRuntimeInput(tree, (node) => node.props['aria-label'] === '初始版本').props.value,
    '初始版本正文')
  assert.ok(runtimeText(tree).includes('来自归因建议'))
  assert.ok(runtimeText(tree).includes('来源 source-1'))
  assert.equal(findRuntimeInput(tree, (node) => node.props['aria-label'] === '选择样本 S-EVAL')
    .props.checked, false)
  const prepareCall = calls.find((call) => call.action === 'attribution-prepare')
  assert.ok(prepareCall)
  assert.equal(prepareCall.payload.target, 'skill')
  assert.equal(prepareCall.payload.component, 'diagnose.routing_hints')
  assert.equal(prepareCall.payload.attribution.id, 'A-1')
  assert.equal(prepareCall.payload.attribution.snapshotId, 'snap-1')
  assert.equal(prepareCall.payload.attribution.sourceId, 'source-1')
})

test('归因建议的初始版本可留空由固定基线建立，不自动套用文件', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const boot = Object.assign({}, BOOT, {
    regions: BOOT.regions.concat([{
      id: 'knowledge.case_content', targetKind: 'knowledge', description: '单条 case 内容',
    }]),
  })
  const result = {
    id: 'A-1', snapshotId: 'snap-1', sourceId: 'source-1',
    regions: [{ region: 'knowledge.case_content', target_kind: 'knowledge',
      files: ['knowledge/'] }],
  }
  const region = result.regions[0]
  assert.equal(plugin.__test.validateAttributionSuggestion(result, region, boot), '')
  assert.equal(plugin.__test.attributionExploreDraft(result, region).target, 'knowledge')
  assert.equal(plugin.__test.attributionExploreDraft(result, region).seed, undefined)
  const draft = {
    attribution: { id: 'A-1', snapshotId: 'snap-1', sourceId: 'source-1' },
    target: 'knowledge', component: 'knowledge.case_content',
    goal: '问题：x',
  }
  const calls = []
  const tree = await runtime.render(plugin.__test.ExplorePanel, {
    boot, prep: async (action, payload) => {
      calls.push({ action, payload })
      if (action === 'explore-state') {
        return {
          ok: true,
          seedFiles: [
            { path: 'knowledge/case-a.yaml', bytes: 20, allowed: true, why: '' },
            { path: 'knowledge/case-b.yaml', bytes: 20, allowed: true, why: '' },
          ],
          effective: { ok: true, params: { population: 4 }, budget: { target_runs: 4 } },
        }
      }
      return { ok: true }
    },
    preps: [], list: { searches: [] }, source: {}, initialDraft: draft,
  }, 6)
  assert.ok(runtimeText(tree).includes('初始版本可以留空'))
  assert.ok(runtimeText(tree).includes('自动建立 C0'))
  assert.equal(findRuntimeInput(tree, (node) => node.props['aria-label'] === '初始版本').props.value, '')
  assert.ok(!calls.some((call) => call.action === 'seed-slice'))
})

test('Page 在归因绑定准备失败时留在归因分析并显示原因', async () => {
  const runtime = makeStatefulRuntime()
  const result = {
    id: 'A-1', snapshotId: 'snap-1', sourceId: 'source-1',
    summary: '归因结果', createdAt: '2026-12-01T00:00:00Z', trust: 'recorded-evidence',
    regions: [{
      region: 'diagnose.routing_hints', target_kind: 'skill',
      explanation: { problem: '工程师找不到对应现象' },
    }],
  }
  const services = {
    connection: { rpc: { call: async (channel, endpoint, payload) => {
      if (endpoint !== 'rsi-prep') return { ok: true, value: {} }
      if (payload.action === 'mount') {
        return { ok: true, value: {
          ok: true, bootstrap: BOOT, proposals: [], preps: [], validationPackages: [], runs: [],
          list: { experiments: [], searches: [] },
        } }
      }
      if (payload.action === 'traces') return { ok: true, value: { ok: true, traces: [], errors: [] } }
      if (payload.action === 'attributions') {
        return { ok: true, value: { ok: true, results: [result], pending: [], errors: [] } }
      }
      if (payload.action === 'attribution-prepare') {
        return { ok: true, value: {
          ok: false, errors: ['Attribution history does not match the selected reference'],
        } }
      }
      return { ok: true, value: { ok: true } }
    } } },
  }
  const { plugin } = loadPlugin(services, runtime.React)
  let tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 6)
  findRuntimeButton(tree, 'Trace 归因').props.onClick()
  tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 6)
  findRuntimeButton(tree, '按建议创建探索实验').props.onClick()
  tree = await runtime.render(plugin.__test.Page, { sessionId: 's-1' }, 6)
  assert.ok(runtimeText(tree).includes('归因建议准备失败'))
  assert.ok(runtimeText(tree).includes('Attribution history does not match'))
  assert.equal(findRuntimeButton(tree, '生成执行包'), null)
})

test('PR 追踪展示平台状态、独立验证结论和反查入口，刷新携带固定关联', async () => {
  const { plugin } = loadPlugin()
  const calls = []
  let opened = ''
  const tree = plugin.__test.PRTracking({ item: { proposalId: 'P-fixed', deliveries: [{
    pr_key: 'PR-shared', url: 'https://github.com/test/repo/pull/7', number: 7, title: '缓存修改',
    repo: 'test/repo', target_branch: 'main', state: 'merged', draft: false,
    review: 'APPROVED', ci: 'success', conflict: false, match: true, validation_applicable: false,
    base_sha: 'new-base', head_sha: 'fixed-head', proposal_ref: { base_rev: 'old-base' },
    references: [{ kind: 'proposal', id: 'P-fixed', store: '/repo/runtime' }],
    last_success_at: '2026-12-13T12:00:00Z', checked_at: '2026-12-13T12:00:00Z',
  }] }, prep: async (action, payload) => { calls.push({ action, payload }); return { ok: true, deliveries: [] } },
    onOpenProposal: id => { opened = id } })
  const text = textOf(tree)
  for (const label of ['缓存修改 #7', '已合并', '可审查', '已批准', '自动检查（CI）：通过', '新基线尚未重新验证']) assert.ok(text.includes(label), label)
  assert.ok(!text.includes('实验验证通过'))
  const buttons = []
  function walk(node) {
    if (!node || typeof node !== 'object') return
    if (Array.isArray(node)) { node.forEach(walk); return }
    if (node.type === 'button') buttons.push(node)
    walk(node.children)
  }
  walk(tree)
  buttons.find(b => textOf(b) === '刷新此 PR').props.onClick()
  buttons.find(b => textOf(b) === '查看提案：P-fixed').props.onClick()
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(opened, 'P-fixed')
  assert.equal(calls[0].action, 'proposal-prs')
  assert.equal(calls[0].payload.proposalId, 'P-fixed')
  assert.equal(calls[0].payload.prKey, 'PR-shared')
  assert.equal(calls[0].payload.refresh, true)
})

test('PR 查询失败保留平台状态并显示最后成功时间，缺失的扩展状态不推断', () => {
  const { plugin } = loadPlugin()
  const tree = plugin.__test.PRTracking({ item: { proposalId: 'P', deliveries: [{
    url: 'https://gitlab.com/test/repo/-/merge_requests/1', number: 1, repo: 'test/repo', state: 'open',
    match: null, validation_applicable: null, last_error: { message: 'permission denied' },
    last_success_at: '2026-12-13T12:00:00Z',
  }] } })
  const text = textOf(tree)
  for (const label of ['开放中', '草稿状态未知', '审查状态（Review）：未知', '自动检查（CI）：未知', 'permission denied', '最后成功查询', '尚未确认']) assert.ok(text.includes(label), label)
})

test('PR 追踪显示适配器能力与缺失原因，保留链接和历史状态', () => {
  const { plugin } = loadPlugin()
  const tree = plugin.__test.PRTracking({ item: { proposalId: 'P', deliveries: [{
    url: 'https://forge.example.invalid/team/repo/-/merge_requests/1', number: 1,
    repo: 'team/repo', state: 'open',
    capability: { platform: 'forge', platform_name: 'Forge', status_supported: true,
      status_ready: false, native_delivery_supported: false, agent_delivery_supported: true,
      reason: '未配置 token 环境变量：FORGE_TOKEN',
      install_hint: '导出只读 token 为 FORGE_TOKEN' },
    last_error: { code: 'E_NO_AUTH', message: '未配置 token 环境变量：FORGE_TOKEN' },
  }] } })
  const text = textOf(tree)
  for (const label of ['状态查询不可用', '未配置 token 环境变量：FORGE_TOKEN',
    '导出只读 token 为 FORGE_TOKEN', '链接与历史状态会保留']) assert.ok(text.includes(label), label)
})

test('从 PR 返回当前 Proposal 保留版本选择，过滤无匹配时给出准确说明', () => {
  let index = 0
  const writes = []
  const item = PROPOSALS[0]
  const React = { ...makeReact(), useState(value) {
    const slot = index++
    const overrides = { 0: 'detail', 8: item.proposalId, 9: 'E-2', 13: item }
    return [Object.hasOwn(overrides, slot) ? overrides[slot] : value, next => writes.push([slot, next])]
  } }
  const { plugin } = loadPlugin({}, React)
  const tree = plugin.__test.ProposalPanel({ proposals: [item] })
  let tracking
  function walk(node) {
    if (!node || typeof node !== 'object') return
    if (Array.isArray(node)) { node.forEach(walk); return }
    if (node.type === plugin.__test.PRTracking) tracking = node
    walk(node.children)
  }
  walk(tree)
  assert.ok(tracking)
  tracking.props.onOpenProposal(item.proposalId)
  assert.ok(!writes.some(([slot, value]) => slot === 9 && value === ''))
  const empty = plugin.__test.ProposalList({ proposals: [], emptyText: '没有符合所选 PR 状态的提案。' })
  assert.ok(textOf(empty).includes('没有符合所选 PR 状态'))
})

test('提示气泡按视口定位：贴边不出屏，靠近底部翻到上方', () => {
  const { plugin } = loadPlugin()
  const { tipPlacement } = plugin.__test
  const middle = tipPlacement({ left: 600, top: 300, width: 14, height: 14, bottom: 314 }, { width: 1200, height: 800 }, 300)
  assert.equal(middle.above, false)
  assert.equal(middle.left, 457)
  assert.equal(middle.top, 322)
  const edge = tipPlacement({ left: 10, top: 300, width: 14, height: 14, bottom: 314 }, { width: 1200, height: 800 }, 300)
  assert.equal(edge.left, 8)
  const low = tipPlacement({ left: 600, top: 740, width: 14, height: 14, bottom: 754 }, { width: 1200, height: 800 }, 300)
  assert.equal(low.above, true)
  assert.equal(low.top, 732)
  const tallLow = tipPlacement({ left: 600, top: 740, width: 14, height: 14, bottom: 754 }, { width: 1200, height: 800 }, 300, 300)
  assert.equal(tallLow.above, true)
  assert.equal(tallLow.top, 732)
  assert.equal(tallLow.maxHeight, 724)
  const tallMiddle = tipPlacement({ left: 600, top: 300, width: 14, height: 14, bottom: 314 }, { width: 1200, height: 800 }, 300, 700)
  assert.equal(tallMiddle.above, false, '上下都放不下时选空间更大的下方')
  assert.equal(tallMiddle.maxHeight, 470)
  const narrow = tipPlacement({ left: 30, top: 320, width: 14, height: 14, bottom: 334 }, { width: 320, height: 640 }, 320, 280)
  assert.ok(narrow.left >= 8 && narrow.left + narrow.width <= 312, '窄窗气泡不出左右边界')
  assert.ok(narrow.top + narrow.maxHeight <= 640 - 8, '最大高度给底部留出边距')
  const lowerNarrow = tipPlacement({ left: 300, top: 450, width: 14, height: 14, bottom: 464 }, { width: 320, height: 640 }, 320, 280)
  assert.equal(lowerNarrow.above, true, '下方空间不足时翻到上方')
  assert.ok(lowerNarrow.top - lowerNarrow.maxHeight >= 8, '上方气泡高度不超过视口上边界')
})

test('提示按钮悬停或聚焦打开、点击固定、失焦不收起、Esc 与再次点击关闭', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const Tip = plugin.__test.Tip
  const text = '是什么：候选池上限（population）。\n作用：包含初始版本。\n修改影响：调大可增加尝试次数。'
  let tree = await runtime.render(Tip, { text }, 2)
  assert.equal(tree.type, 'button')
  assert.equal(tree.props.tabIndex, 0)
  assert.equal(tree.props['aria-expanded'], false)
  const rect = { left: 600, top: 300, width: 16, height: 16, bottom: 316 }
  const node = { getBoundingClientRect: () => rect, contains: (target) => target === node }
  let prevented = 0
  const event = { currentTarget: node, key: 'Enter', preventDefault() { prevented += 1 }, stopPropagation() {} }
  tree.props.onMouseEnter(event)
  tree = await runtime.render(Tip, { text }, 2)
  assert.equal(tree.props['aria-expanded'], true)
  assert.ok(runtimeText(tree).includes('是什么：候选池上限') && runtimeText(tree).includes('修改影响：调大可增加尝试次数'))
  tree.props.onMouseLeave(event)
  tree = await runtime.render(Tip, { text }, 2)
  assert.equal(tree.props['aria-expanded'], false, '未固定的悬停提示离开即收起')
  tree.props.onFocus(event)
  tree = await runtime.render(Tip, { text }, 2)
  tree.props.onClick(event)
  tree = await runtime.render(Tip, { text }, 2)
  assert.equal(tree.props['aria-expanded'], true)
  assert.ok(JSON.stringify(tree).includes('rsi-tip-pop rsi-tip-pinned'))
  assert.ok(runtimeText(tree).includes('是什么：候选池上限'))
  tree.props.onBlur(event)
  tree = await runtime.render(Tip, { text }, 2)
  assert.equal(tree.props['aria-expanded'], true, '点击固定后失焦仍保留')
  tree.props.onKeyDown({ ...event, key: 'Escape' })
  tree = await runtime.render(Tip, { text }, 2)
  assert.equal(tree.props['aria-expanded'], false)
  tree.props.onFocus(event)
  tree = await runtime.render(Tip, { text }, 2)
  tree.props.onKeyDown(event)
  tree = await runtime.render(Tip, { text }, 2)
  assert.ok(prevented > 0 && tree.props['aria-expanded'], 'Enter 固定且不触发标签内默认动作')
  tree.props.onKeyDown(event)
  tree = await runtime.render(Tip, { text }, 2)
  assert.equal(tree.props['aria-expanded'], false, '第二次 Enter 收起')
  const loo = plugin.__test.budgetBoundaryText({ id: 'loo' })
  assert.match(loo, /会检查：评估次数[\s\S]*Worker 调用、Token 累计 当前未实现检查[\s\S]*LOO 审计不支持目标分数/)
  for (const id of ['skillopt', 'loo', 'baseline']) {
    assert.match(plugin.__test.budgetBoundaryText({ id }), /当前算法会检查：[\s\S]*Token 累计 当前未实现检查/, id)
  }
  assert.ok(!plugin.__test.BUDGET_CHECKS.skill, '内置循环标识是 skillopt，未知简称不能套用其检查表')
  assert.match(plugin.__test.budgetBoundaryText({ id: 'gepa' }), /会检查：评估次数、Worker 调用、Token 累计。/)
  assert.match(plugin.__test.budgetBoundaryText({ id: 'custom' }), /不在内置检查表/)
})

test('点击固定提示在事件对象被清空后才执行状态更新仍保留气泡', () => {
  let current = null
  let initialized = false
  const pending = []
  const React = {
    createElement(type, props, ...children) {
      return { type, props: Object.assign({}, props || {}, children.length ? { children } : {}) }
    },
    useState(initial) {
      if (!initialized) { current = initial; initialized = true }
      return [current, (next) => pending.push(next)]
    },
    useEffect() {},
  }
  const flush = () => { while (pending.length) { const next = pending.shift(); current = typeof next === 'function' ? next(current) : next } }
  const { plugin } = loadPlugin({}, React)
  const Tip = plugin.__test.Tip
  const text = '是什么：候选池上限（population）。\n作用：包含初始版本。\n修改影响：调大可增加尝试次数。'
  const rect = { left: 600, top: 300, width: 16, height: 16, bottom: 316 }
  const node = { getBoundingClientRect: () => rect, contains: (target) => target === node }
  let tree = Tip({ text })
  const hover = { currentTarget: node }
  tree.props.onMouseEnter(hover)
  flush()
  tree = Tip({ text })
  assert.equal(tree.props['aria-expanded'], true)
  assert.ok(!JSON.stringify(tree).includes('rsi-tip-pinned'))
  const click = { currentTarget: node, preventDefault() {}, stopPropagation() {} }
  tree.props.onClick(click)
  // React 派发结束后会把 SyntheticEvent.currentTarget 置空，状态更新函数再执行时不能再读它。
  click.currentTarget = null
  flush()
  tree = Tip({ text })
  assert.equal(tree.props['aria-expanded'], true)
  assert.ok(JSON.stringify(tree).includes('rsi-tip-pop rsi-tip-pinned'), '点击后固定不依赖事件对象在更新时仍存活')
  click.currentTarget = node
  tree.props.onClick(click)
  flush()
  tree = Tip({ text })
  assert.equal(tree.props['aria-expanded'], false, '再次点击关闭已固定提示')
})

test('关联归因下拉只放短名，选中后字段提示补回完整摘要', () => {
  const { plugin } = loadPlugin()
  const { shortLabel, attributionHint } = plugin.__test
  const summary = '这份材料只给了一次跑满 12 步、没有任何报错的历史日志，没有说明现象。诊断把单步 5.343 秒拆成计算 3.535 秒。'
  assert.equal(shortLabel(summary, 24), summary.slice(0, 24) + '…')
  assert.equal(shortLabel('短摘要\n第二行', 24), '短摘要')
  assert.ok(attributionHint([{ id: 'a', summary }], 'a').includes(summary))
  assert.equal(attributionHint([{ id: 'a', summary }], ''), '可选；只列出已导入的历史结果。')
})

test('列表每页十条，页数越界回落到最后一页', () => {
  const { plugin } = loadPlugin()
  const { pageSlice, Paginator, PAGE_SIZE } = plugin.__test
  const items = Array.from({ length: 23 }, (_, i) => 'item-' + i)
  assert.equal(PAGE_SIZE, 10)
  const first = pageSlice(items, 0, PAGE_SIZE)
  assert.equal(first.items.length, 10)
  assert.equal(first.pages, 3)
  assert.equal(first.total, 23)
  const last = pageSlice(items, 9, PAGE_SIZE)
  assert.equal(last.page, 2)
  assert.deepEqual(last.items, ['item-20', 'item-21', 'item-22'])
  const pager = Paginator({ page: 0, pages: 3, total: 23, setPage() {} })
  assert.ok(textOf(pager).includes('第 1 / 3 页 · 共 23 条'))
  assert.equal(pager.children[0].props.disabled, true)
  assert.equal(pager.children[2].props.disabled, false)
  assert.equal(Paginator({ page: 0, pages: 1, total: 4, setPage() {} }), null)
})

test('提案一览只渲染当前页，翻页按钮带出页数', () => {
  const { plugin } = loadPlugin()
  const proposals = Array.from({ length: 12 }, (_, i) => ({
    proposalId: 'P-' + i, name: '提案 ' + i, versionCount: 0, head: '', files: [],
  }))
  const tree = plugin.__test.ProposalList({ proposals })
  const rows = []
  function walk(node) {
    if (!node || typeof node !== 'object') return
    if (Array.isArray(node)) { node.forEach(walk); return }
    if (node.props && node.props.className === 'rsi-proposal-block') rows.push(node)
    walk(node.children)
  }
  walk(tree)
  assert.equal(rows.length, 10)
  assert.ok(textOf(tree).includes('第 1 / 2 页 · 共 12 条'))
})

test('历史归因结果两卡一页，后面的卡片不提前渲染', () => {
  let index = 0
  const results = Array.from({ length: 5 }, (_, i) => ({
    id: 'A-' + i, summary: '归因 ' + i, createdAt: '2026-12-01T00:00:00Z', regions: [],
  }))
  const React = { ...makeReact(), useState(value) {
    return [index++ === 2 ? { results, pending: [], errors: [] } : value, () => {}]
  } }
  const { plugin } = loadPlugin({}, React)
  const tree = plugin.__test.AttributionPanel({ prep: async () => ({ ok: true, traces: [], results: [], pending: [] }) })
  const text = textOf(tree)
  assert.ok(text.includes('第 1 / 3 页 · 共 5 条'))
  assert.ok(text.includes('归因 0'))
  assert.ok(text.includes('归因 1'))
  assert.ok(!text.includes('归因 2'))
})

test('资源管理恢复接入算法与样本入口，样本每页五条', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const samples = Array.from({ length: 7 }, (_, index) => ({
    id: 'S-' + String(index + 1), purpose: 'evaluation', status: 'active',
    sourceKind: 'core', path: 'samples/S-' + String(index + 1) + '.yaml',
    title: '样本 ' + String(index + 1),
  }))
  const boot = Object.assign({}, BOOT, { samples })
  const props = { boot, preps: [], validationPackages: [], prep: async () => ({ ok: true }) }
  let tree = await runtime.render(plugin.__test.ResourcesPanel, props, 2)
  let text = runtimeText(tree)
  assert.ok(text.includes('接入样本'))
  assert.ok(text.includes('接入算法'))
  assert.ok(text.includes('python scripts/evolve.py sample new'))
  assert.ok(text.includes('第 1 / 2 页 · 共 7 条'))
  assert.ok(text.includes('S-1'))
  assert.ok(!text.includes('S-6'))
  findRuntimeButton(tree, '下一页').props.onClick()
  tree = await runtime.render(plugin.__test.ResourcesPanel, props, 3)
  text = runtimeText(tree)
  assert.ok(text.includes('第 2 / 2 页 · 共 7 条'))
  assert.ok(text.includes('S-6'))
  assert.ok(text.includes('S-7'))
  assert.ok(!text.includes('S-1'))
  const algorithmInput = findRuntimeInput(tree,
    (node) => node.props['aria-label'] === '接入算法')
  assert.ok(algorithmInput)
  setRuntimeValue(algorithmInput, 'GEPA')
  tree = await runtime.render(plugin.__test.ResourcesPanel, props, 2)
  assert.ok(runtimeText(tree).includes('GEPA'))
})

test('Candidate Diff 默认父候选对比，支持初始版本与完整原文', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const diffA = [
    'diff --git a/skills/diagnose/SKILL.md b/skills/diagnose/SKILL.md',
    '--- a/skills/diagnose/SKILL.md',
    '+++ b/skills/diagnose/SKILL.md',
    '@@ -1 +1 @@',
    '-old route',
    '+new route',
    '',
  ].join('\n')
  const diffB = [
    'diff --git a/scripts/src_fetch.py b/scripts/src_fetch.py',
    '--- a/scripts/src_fetch.py',
    '+++ b/scripts/src_fetch.py',
    '@@ -1 +1 @@',
    '-timeout = 30',
    '+timeout = 10',
    '',
  ].join('\n')
  const data = {
    candidateId: 'c1', searchScore: 0.8,
    snapshot: { id: 'c1', parentIds: ['seed'], files: ['skills/diagnose/SKILL.md', 'scripts/src_fetch.py'] },
    content: { text: '', files: {
      'skills/diagnose/SKILL.md': 'new route\n',
      'scripts/src_fetch.py': 'timeout = 10\n',
    } },
    diffs: {
      basis: 'files', label: '文件差异',
      parent: { available: true, candidateId: 'seed', fileCount: 2, added: 2, deleted: 2,
        files: [
          { path: 'skills/diagnose/SKILL.md', added: 1, deleted: 1, diff: diffA },
          { path: 'scripts/src_fetch.py', added: 1, deleted: 1, diff: diffB },
        ] },
      initial: { available: true, candidateId: 'seed', fileCount: 2, added: 2, deleted: 2,
        files: [
          { path: 'skills/diagnose/SKILL.md', added: 1, deleted: 1, diff: diffA },
        ] },
    },
  }
  let tree = await runtime.render(plugin.__test.CandidateChanges, { data }, 2)
  let text = runtimeText(tree)
  assert.ok(text.includes('共修改 2 个文件'))
  assert.ok(text.includes('+2 -2'))
  assert.ok(text.includes('放大查看'))
  assert.ok(text.includes('复制差异'))
  assert.ok(text.includes('查看完整原文'))
  const version = findRuntimeInput(tree,
    (node) => node.props['aria-label'] === '对比版本')
  assert.equal(version.props.value, 'parent')
  setRuntimeValue(version, 'initial')
  tree = await runtime.render(plugin.__test.CandidateChanges, { data }, 2)
  const selection = findRuntimeInput(tree, (node) => node.props['aria-label'] === '对比版本')
  selection.props.onChange({ target: { value: 'initial' } })
  tree = await runtime.render(plugin.__test.CandidateChanges, { data }, 2)
  assert.ok(runtimeText(tree).includes('初始版本 seed'))
})

test('最长运行时间按分钟小时换算，空值不产生上限', async () => {
  const { plugin } = loadPlugin()
  assert.equal(plugin.__test.budgetSeconds('2', 'hours'), 7200)
  assert.equal(plugin.__test.budgetSeconds('1.5', 'minutes'), 90)
  assert.equal(plugin.__test.budgetSeconds('', 'minutes'), '')
  assert.equal(plugin.__test.budgetSeconds('0', 'minutes'), '')
  const runtime = makeStatefulRuntime()
  const { plugin: hooked } = loadPlugin({}, runtime.React)
  const tree = await runtime.render(hooked.__test.ExplorePanel, {
    boot: BOOT, preps: [], list: { searches: [] },
    prep: async () => ({ ok: true, seedFiles: [], effective: { ok: true, params: {}, budget: {} } }),
  }, 4)
  const input = findRuntimeInput(tree, (node) => node.props['aria-label'] === '最长运行时间')
  const unit = findRuntimeInput(tree, (node) => node.props['aria-label'] === '最长运行时间单位')
  assert.ok(input)
  assert.equal(unit.props.value, 'minutes')
  for (const label of ['最多评估次数（target_runs）', '最多 Worker 调用（worker_calls）', '最多累计 Token（tokens）']) {
    assert.ok(findRuntimeInput(tree, (node) => node.props['aria-label'] === label), label + ' 即使推荐为空也保留可编辑字段')
  }
  const budgetText = runtimeText(tree)
  assert.ok(budgetText.includes('评估 未设置 · Worker 调用 未设置 · 累计 Token 未设置 · 最长运行时间未设置 · 目标分数未设置'))
  assert.ok(budgetText.includes('预算口径：评估次数、Worker 调用、Token 是派发下一动作前的边界检查，不中断已在执行的请求'))
  assert.ok(budgetText.includes('当前算法会检查：评估次数、Worker 调用、Token 累计。'))
  assert.ok(budgetText.includes('来源：未设置上限；当前配方、全局策略和本次覆盖均未填写'))
})

test('探索实验按资产类别跨类别选择，算法与配方分层', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const boot = Object.assign({}, BOOT, {
    loops: BOOT.loops.map(loop => ({ ...loop, paramHelp: {
      population: { label: '候选总数上限', description: '包含初始版本', impact: '调大可增加尝试次数' },
    } })),
    targets: BOOT.targets.concat([{ id: 'tooling', description: '分析工具' }]),
    regions: BOOT.regions.concat([{
      id: 'tooling.source_fetch', targetKind: 'tooling', description: '源码抓取工具',
    }]),
  })
  const props = {
    boot, preps: [], list: { searches: [] },
    prep: async (action) => action === 'explore-state'
      ? { ok: true, seedFiles: [], effective: { ok: true, params: { population: 4 }, budget: {} } }
      : { ok: true },
  }
  let tree = await runtime.render(plugin.__test.ExplorePanel, props, 4)
  assert.ok(!runtimeText(tree).includes('Analyzers'))
  assert.ok(runtimeText(tree).includes('当前登记源码获取工具与源码仓库登记表，不包含全部分析器'))
  const tooling = findRuntimeInput(tree,
    (node) => node.props['aria-label'] === '选择资产类别 工具脚本')
  tooling.props.onChange({ target: { checked: true } })
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  assert.equal(findRuntimeInput(tree,
    (node) => node.props['aria-label'] === '选择修改范围 源码获取工具').props.checked, true)
  assert.ok(runtimeText(tree).includes('候选总数上限（population）'))
  const renderedTree = JSON.stringify(tree)
  assert.ok(renderedTree.includes('包含初始版本') && renderedTree.includes('调大可增加尝试次数'))
  const population = () => findRuntimeInput(tree, (node) => node.props['aria-label'] === 'population')
  assert.equal(population().props.value, 4)
  population().props.onChange({ target: { value: '8' } })
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  assert.equal(population().props.value, 8)
  const recipe = findRuntimeInput(tree, (node) => node.props['aria-label'] === '运行配方')
  recipe.props.onChange({ target: { value: recipe.props.value ? '' : 'gepa-default' } })
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 4)
  assert.equal(population().props.value, 4)
  const skills = findRuntimeInput(tree,
    (node) => node.props['aria-label'] === '选择资产类别 诊断技能')
  skills.props.onChange({ target: { checked: true } })
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  assert.equal(findRuntimeInput(tree,
    (node) => node.props['aria-label'] === '选择修改范围 路由与追问顺序').props.checked, true)
  assert.equal(findRuntimeInput(tree,
    (node) => node.props['aria-label'] === '选择修改范围 源码获取工具').props.checked, true)
  assert.ok(findRuntimeInput(tree, (node) => node.props['aria-label'] === '搜索算法'))
  assert.ok(findRuntimeInput(tree, (node) => node.props['aria-label'] === '运行配方'))
})

test('实验参数逐项显示来源，本次覆盖与配方或全局策略分开', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  assert.equal(plugin.__test.configSourceName('loops.registry 默认'), '算法注册默认')
  assert.equal(plugin.__test.configSourceName('recipe:gepa-default'), '配方 gepa-default')
  assert.equal(plugin.__test.configSourceName('policy.experiment.loops.gepa.params'),
    '全局策略（policy.experiment.loops.gepa.params）')
  assert.equal(plugin.__test.configSourceName('循环默认（未显式配置）'), '未显式配置的循环默认值')
  assert.equal(plugin.__test.configSourceText({
    source: 'policy.experiment.loops.gepa.params',
    layers: [
      { source: 'loops.registry 默认', value: 4 },
      { source: 'policy.experiment.loops.gepa.params', value: 4 },
    ],
  }, false), '来源：全局策略（policy.experiment.loops.gepa.params）；生效链：算法注册默认 4 → 全局策略（policy.experiment.loops.gepa.params） 4')
  const boot = Object.assign({}, BOOT, {
    defaults: { target: 'skill', loop: 'gepa', recipe: 'gepa-default' },
  })
  const props = {
    boot, preps: [], list: { searches: [] },
    prep: async (action) => action === 'explore-state'
      ? {
        ok: true, seedFiles: [], effective: {
          ok: true,
          params: { population: 4, cost_increase_ratio: 0.1 },
          budget: { target_runs: 12 },
          paramDetail: [
            { key: 'population', effective: 4, source: 'recipe:gepa-default',
              layers: [{ source: 'loops.registry 默认', value: 4 }, { source: 'recipe:gepa-default', value: 4 }] },
            { key: 'cost_increase_ratio', effective: 0.1, source: 'loops.registry 默认',
              layers: [{ source: 'loops.registry 默认', value: 0.1 }] },
          ],
          budgetDetail: [
            { key: 'target_runs', effective: 12, source: 'recipe:gepa-default',
              layers: [{ source: 'recipe:gepa-default', value: 12 }] },
          ],
        },
      }
      : { ok: true },
  }
  let tree = await runtime.render(plugin.__test.ExplorePanel, props, 4)
  let text = runtimeText(tree)
  assert.ok(text.includes('生效顺序：先取算法注册默认；选配方时叠加该配方，未选配方时叠加全局策略；最后叠加本次实验覆盖。'))
  assert.ok(text.includes('来源：配方 gepa-default；生效链：算法注册默认 4 → 配方 gepa-default 4'))
  assert.ok(text.includes('来源：算法注册默认；生效链：算法注册默认 0.1'))
  assert.ok(text.includes('来源：配方 gepa-default；生效链：配方 gepa-default 12'))
  assert.ok(text.includes('覆盖只写入当前执行包，不修改配方或全局配置'))

  setRuntimeValue(findRuntimeInput(tree, (node) => node.props['aria-label'] === 'population'), '2')
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  text = runtimeText(tree)
  assert.ok(text.includes('来源：本次实验覆盖；覆盖：算法注册默认 4 → 配方 gepa-default 4'))
  setRuntimeValue(findRuntimeInput(tree, (node) => node.props['aria-label'] === '最多评估次数（target_runs）'), '3')
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  text = runtimeText(tree)
  assert.ok(text.includes('来源：本次实验覆盖；覆盖：配方 gepa-default 12'))
})

test('全局配置使用独立的保存动作', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const prep = async () => ({
    ok: true, document: { experiment: { loops: {} } }, text: '', path: 'sleuth.config.yaml',
    sha256: 'abcdef1234567890',
  })
  const tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep }, 4)
  const text = runtimeText(tree)
  assert.ok(text.includes('生成执行包不会改动这里'))
  assert.ok(findRuntimeButton(tree, '保存全局配置'))
})

function configBackend(initialText, initialDocument) {
  const state = { text: initialText, document: initialDocument, sha256: 'sha-current' }
  const calls = []
  const prep = async (action, payload = {}) => {
    calls.push({ action, payload })
    if (action === 'read') {
      return { ok: true, kind: 'global', path: 'sleuth.config.yaml', exists: true,
        text: state.text, document: state.document, sha256: state.sha256 }
    }
    if (action === 'config-render') {
      if (payload.document) {
        const name = payload.document.deployment.name
        return { ok: true, text: '# 重排\ndeployment:\n  name: "' + name + '"\n', document: payload.document }
      }
      if (/schema: \[/.test(payload.text)) {
        return { ok: false, errors: ['YAML 不是有效的配置对象，请在原文里修正'] }
      }
      const match = payload.text.match(/name: "([^"]*)"/)
      return { ok: true, text: payload.text, document: { deployment: { name: match ? match[1] : '' } } }
    }
    if (action === 'save') {
      if (payload.expectedSha !== state.sha256) {
        return { ok: false, conflict: true, errors: ['文件在打开后被其他进程改过；先刷新再保存。'] }
      }
      if ('document' in payload) {
        state.document = payload.document
        state.text = '# 重排\ndeployment:\n  name: "' + payload.document.deployment.name + '"\n'
      } else {
        state.text = payload.text
        state.document = { deployment: { name: payload.text.match(/name: "([^"]*)"/)[1] } }
      }
      state.sha256 = 'sha-saved'
      return { ok: true, saved: 'sleuth.config.yaml', sha256: state.sha256, backup: '.s2-replay/evolve/workspace/backups/old-sleuth.config.yaml' }
    }
    if (action === 'validate') return { ok: true }
    return { ok: true, backups: [], total: 0 }
  }
  return { prep, calls, state }
}

test('配置表单切到原文会带上未保存编辑，原文改后返回表单会重新解析', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const backend = configBackend('# 原始注释\ndeployment:\n  name: ""\n', { deployment: { name: '' } })
  let tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 4)
  assert.ok(runtimeText(tree).includes('保存前请确认：表单保存会重排 YAML，不保留原注释'))
  let input = findRuntimeInput(tree, (node) => node.type === 'input' && node.props.className === 'rsi-input')
  assert.equal(input.props.value, '')
  setRuntimeValue(input, '表单修改')
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 2)
  assert.equal(findRuntimeInput(tree, (node) => node.type === 'input' && node.props.className === 'rsi-input').props.value, '表单修改')
  findRuntimeButton(tree, '按原文编辑').props.onClick()
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 4)
  const serialized = backend.calls.filter((call) => call.action === 'config-render' && call.payload.document)
  assert.equal(serialized.length, 1)
  assert.equal(serialized[0].payload.document.deployment.name, '表单修改')
  assert.ok(findRuntimeInput(tree, (node) => node.type === 'textarea').props.value.includes('表单修改'))
  assert.ok(runtimeText(tree).includes('已把表单当前的编辑转成原文'))
  assert.ok(runtimeText(tree).includes('不含原有注释'))
  findRuntimeButton(tree, '保存全局配置').props.onClick()
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 4)
  let saveCall = backend.calls.filter((call) => call.action === 'save').pop()
  assert.ok(saveCall.payload.text.includes('表单修改'))
  assert.ok(!('document' in saveCall.payload))
  assert.ok(runtimeText(tree).includes('已保存：sleuth.config.yaml'))

  const textarea = findRuntimeInput(tree, (node) => node.type === 'textarea')
  setRuntimeValue(textarea, 'deployment:\n  name: "原文修改"\n# 原文注释\n')
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 2)
  findRuntimeButton(tree, '返回字段表单').props.onClick()
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 4)
  const parsed = backend.calls.filter((call) => call.action === 'config-render' && call.payload.text).pop()
  assert.ok(parsed.payload.text.includes('原文修改'))
  assert.equal(findRuntimeInput(tree, (node) => node.type === 'input' && node.props.className === 'rsi-input').props.value, '原文修改')
  assert.ok(runtimeText(tree).includes('已按原文解析为字段，尚未保存'))
  assert.ok(runtimeText(tree).includes('不保留原文里的注释'))
  findRuntimeButton(tree, '保存全局配置').props.onClick()
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 4)
  saveCall = backend.calls.filter((call) => call.action === 'save').pop()
  assert.equal(saveCall.payload.document.deployment.name, '原文修改')
  assert.ok(!('text' in saveCall.payload))
  assert.equal(findRuntimeInput(tree, (node) => node.type === 'input' && node.props.className === 'rsi-input').props.value, '原文修改')
})

test('配置原文未改字段时来回切换保留原注释，解析提示不误称原文保存会丢注释', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const original = '# 保留注释\ndeployment:\n  name: "原值"\n'
  const backend = configBackend(original, { deployment: { name: '原值' } })
  let tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 4)
  findRuntimeButton(tree, '按原文编辑').props.onClick()
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 2)
  assert.equal(findRuntimeInput(tree, (node) => node.type === 'textarea').props.value, original)
  assert.ok(runtimeText(tree).includes('仍是打开或保存时的原文'))
  assert.ok(runtimeText(tree).includes('保存原文会保留其中的注释'))
  assert.equal(backend.calls.filter((call) => call.action === 'config-render').length, 0)
  assert.ok(runtimeText(tree).includes('保存前请确认：原文模式保存会按当前文本写入并保留其中的注释'))

  findRuntimeButton(tree, '解析原文').props.onClick()
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 4)
  assert.ok(findRuntimeInput(tree, (node) => node.type === 'textarea'), '解析原文后仍停留在原文模式')
  assert.ok(runtimeText(tree).includes('已按原文解析为字段，仍停留在原文模式'))
  assert.ok(runtimeText(tree).includes('保存原文会保留注释'))
  assert.ok(!runtimeText(tree).includes('下一步保存会重排 YAML，注释不保留'))

  setRuntimeValue(findRuntimeInput(tree, (node) => node.type === 'textarea'), 'schema: [\n')
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 2)
  findRuntimeButton(tree, '返回字段表单').props.onClick()
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 4)
  assert.ok(findRuntimeInput(tree, (node) => node.type === 'textarea'), '原文无效时留在原文模式修正')
  assert.ok(runtimeText(tree).includes('YAML 不是有效的配置对象'))

  setRuntimeValue(findRuntimeInput(tree, (node) => node.type === 'textarea'), '# 另一注释\ndeployment:\n  name: "新值"\n')
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 2)
  findRuntimeButton(tree, '返回字段表单').props.onClick()
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 4)
  assert.equal(findRuntimeInput(tree, (node) => node.type === 'input' && node.props.className === 'rsi-input').props.value, '新值')
  assert.ok(runtimeText(tree).includes('已按原文解析为字段，尚未保存'))
})

test('全局配置可从备份列表确认恢复，冲突时不覆盖当前内容', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const backend = configBackend('deployment:\n  name: "当前"\n', { deployment: { name: '当前' } })
  backend.prep = (base => async (action, payload = {}) => {
    if (action === 'config-backups') {
      backend.calls.push({ action, payload })
      return { ok: true, kind: 'global', currentSha: backend.state.sha256, total: 2, backups: [
        { name: '20261219T121520862740-sleuth.config.yaml', path: '.s2-replay/evolve/workspace/backups/20261219T121520862740-sleuth.config.yaml', sha256: 'backup-new-sha', bytes: 120 },
        { name: '20261219T121517353790-sleuth.config.yaml', path: '.s2-replay/evolve/workspace/backups/20261219T121517353790-sleuth.config.yaml', sha256: 'backup-old-sha', bytes: 110 },
      ] }
    }
    if (action === 'config-restore') {
      backend.calls.push({ action, payload })
      if (payload.expectedSha !== backend.state.sha256) {
        return { ok: false, conflict: true, errors: ['当前配置在打开后被其他进程改过；先刷新再恢复。'] }
      }
      backend.state.document = { deployment: { name: '已恢复' } }
      backend.state.text = 'deployment:\n  name: "已恢复"\n'
      backend.state.sha256 = 'sha-restored'
      return { ok: true, saved: 'sleuth.config.yaml', sha256: 'sha-restored', restored: payload.name,
        backup: '.s2-replay/evolve/workspace/backups/20261219T122000000000-sleuth.config.yaml' }
    }
    return base(action, payload)
  })(backend.prep)
  let tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 4)
  assert.ok(runtimeText(tree).includes('配置备份（2）'))
  assert.ok(runtimeText(tree).includes('2026-12-19 12:15:20.862740'))
  assert.ok(runtimeText(tree).includes('恢复此备份（12-19 12:15）'))
  findRuntimeButton(tree, '恢复此备份').props.onClick()
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 2)
  assert.ok(runtimeText(tree).includes('确认用这份备份覆盖当前全局配置？'))
  assert.equal(backend.calls.filter((call) => call.action === 'config-restore').length, 0)
  findRuntimeButton(tree, '取消恢复').props.onClick()
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 2)
  assert.ok(!runtimeText(tree).includes('确认用这份备份覆盖当前全局配置？'))
  assert.equal(backend.calls.filter((call) => call.action === 'config-restore').length, 0)

  findRuntimeButton(tree, '恢复此备份').props.onClick()
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 2)
  findRuntimeButton(tree, '确认恢复这份备份').props.onClick()
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 5)
  const restoreCall = backend.calls.filter((call) => call.action === 'config-restore').pop()
  assert.equal(JSON.stringify(restoreCall.payload), JSON.stringify({
    kind: 'global', name: '20261219T121520862740-sleuth.config.yaml',
    backupSha: 'backup-new-sha', expectedSha: 'sha-current',
  }))
  assert.equal(findRuntimeInput(tree, (node) => node.type === 'input' && node.props.className === 'rsi-input').props.value, '已恢复')
  assert.ok(runtimeText(tree).includes('已恢复备份 2026-12-19 12:15:20.862740'))
  assert.ok(runtimeText(tree).includes('恢复前的当前配置另存为'))
  assert.ok(runtimeText(tree).includes('需要时可再恢复'))

  backend.state.sha256 = 'sha-external'
  const readsBeforeConflict = backend.calls.filter((call) => call.action === 'read').length
  findRuntimeButton(tree, '恢复此备份').props.onClick()
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 2)
  findRuntimeButton(tree, '确认恢复这份备份').props.onClick()
  tree = await runtime.render(plugin.__test.ConfigPanel, { boot: BOOT, prep: backend.prep }, 5)
  assert.ok(runtimeText(tree).includes('当前配置在打开后被其他进程改过；先刷新再恢复。'))
  assert.equal(findRuntimeInput(tree, (node) => node.type === 'input' && node.props.className === 'rsi-input').props.value, '已恢复')
  assert.equal(backend.calls.filter((call) => call.action === 'read').length, readsBeforeConflict)
})

test('监控长时间无更新仍显示阶段，不变成状态未知', () => {
  const { plugin } = loadPlugin()
  const display = plugin.__test.monitorDisplayStatus
  const base = {
    status: 'running', stale: true, secondsSinceUpdate: 9000,
    agentSession: { running: true, active: true },
  }
  assert.equal(display(Object.assign({}, base, { currentAction: { kind: 'evaluate' } })), 'waiting_result')
  assert.equal(display(Object.assign({}, base, { currentAction: { kind: 'reflect' } })), 'running')
  assert.equal(display(Object.assign({}, base, {
    secondsSinceUpdate: 100, agentSession: { running: false, active: true },
    currentAction: { kind: 'reflect' },
  })), 'waiting_agent')
  assert.notEqual(display(Object.assign({}, base, {
    stale: true, active: false, agentSession: { running: false, active: false },
    currentAction: { kind: 'evaluate' },
  })), 'unknown')
})

test('搜索样本不列出 test/holdout；固定 train 算法切换时移出 regression', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const boot = Object.assign({}, BOOT, {
    loops: BOOT.loops.map((loop) => Object.assign({}, loop, { fixedRoles: [] })).concat([
      { id: 'reapo', kind: 'search', targets: ['skill'], roles: ['train'],
        fixedRoles: ['train'], params: {}, description: '按失败反馈改写提示词' },
    ]),
    recipes: BOOT.recipes.concat([
      { id: 'reapo-default', loop: 'reapo', description: 'ReAPO 默认配方', params: {} },
    ]),
    samples: BOOT.samples.concat([
      { id: 'S-REG', purpose: 'regression', status: 'active', path: 'samples/S-REG.yaml', title: '回归样本' },
      { id: 'S-CAND', purpose: 'regression', status: 'candidate', path: 'samples/S-CAND.yaml', title: '候选样本' },
    ]),
  })
  const prep = async (action) => {
    if (action === 'explore-state') {
      return { ok: true, seedFiles: [], effective: { ok: true, params: {}, budget: { target_runs: 4 } } }
    }
    if (action === 'scope-preview') {
      return { ok: true, revision: 'rev', count: 1, totalBytes: 10, files: [{ path: 'skills/diagnose/SKILL.md', bytes: 10 }] }
    }
    return { ok: true }
  }
  const props = { boot, prep, preps: [], list: { searches: [] }, source: {} }
  let tree = await runtime.render(plugin.__test.ExplorePanel, props, 4)
  assert.ok(findRuntimeInput(tree, (node) => node.props['aria-label'] === '选择样本 S-EVAL'), '评估用途样本仍可选')
  assert.ok(findRuntimeInput(tree, (node) => node.props['aria-label'] === '选择样本 S-REG'), 'GEPA 可选回归样本')
  assert.equal(findRuntimeInput(tree, (node) => node.props['aria-label'] === '选择样本 S-TEST'), null,
    'test 用途样本不能进入搜索角色')
  assert.equal(findRuntimeInput(tree, (node) => node.props['aria-label'] === '选择样本 S-CAND'), null,
    '未启用的候选样本不能进入搜索角色')
  assert.ok(runtimeText(tree).includes('测试和封存用途的样本不会列在搜索可选项中'))
  assert.ok(runtimeText(tree).includes('候选和已退休样本也不会列出'))
  toggleRuntimeCheckbox(findRuntimeInput(tree, (node) => node.props['aria-label'] === '选择样本 S-EVAL'), true)
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  toggleRuntimeCheckbox(findRuntimeInput(tree, (node) => node.props['aria-label'] === '选择样本 S-REG'), true)
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  assert.equal(findRuntimeInput(tree, (node) => node.props['aria-label'] === '选择样本 S-REG').props.checked, true)
  const algorithm = findRuntimeInput(tree, (node) => node.props['aria-label'] === '搜索算法')
  algorithm.props.onChange({ target: { value: 'reapo' } })
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 4)
  assert.equal(findRuntimeInput(tree, (node) => node.props['aria-label'] === '选择样本 S-REG'), null,
    '切换 ReAPO 后 regression 不再出现在可选项中')
  assert.ok(runtimeText(tree).includes('已选 1 条'), '用途仍可用的已选样本保留在 eval 角色')
  assert.ok(runtimeText(tree).includes('已从搜索角色移出 1 条不适用于新算法的样本'))
  assert.ok(runtimeText(tree).includes('新算法要求 训练样本 角色，请在对应样本区重新确认'))
  assert.ok(runtimeText(tree).includes('此算法只从训练样本里取固定训练集'))
  assert.ok(runtimeText(tree).includes('搜索算法已从「GEPA · 候选池与反思改进」切为「ReAPO · 按失败反馈改写提示词」'))
  assert.ok(runtimeText(tree).includes('运行配方由「不指定配方（算法注册默认 + 全局策略）」改为「reapo-default」'))
})

test('样本列表用短标题保留选择框，查看详情显示来源、类型与输入预览且不展开答案', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const longTitle = 'Mamba 模型 + mamba_cache_mode=align 配置下推理抛 TypeError，最后两个实参重复，回归由 v0.20.2 分支引入，整段原始标题不应占满列表且不应在行内完整铺开-END'
  const items = [
    { id: 'S-LONG', purpose: 'regression', status: 'active', objectType: 'diagnosis', sourceKind: 'core',
      path: 'eval/samples/S-LONG.yaml', title: longTitle },
    { id: 'S-EVAL', purpose: 'evaluation', status: 'active', objectType: 'case', sourceKind: 'runtime',
      path: '.s2-replay/evolve/samples/S-EVAL.yaml', title: '评估样本' },
    { id: 'S-RETIRED', purpose: 'regression', status: 'retired', title: '已退休样本' },
  ]
  const requests = []
  const changes = []
  let answerRead
  const props = {
    items, selected: ['S-EVAL'], loop: { id: 'gepa', roles: ['eval'] },
    onChange: (ids) => { changes.push(ids) },
    prep: (action, payload) => {
      requests.push({ action, payload })
      return new Promise((resolve) => { answerRead = resolve })
    },
  }
  let tree = await runtime.render(plugin.__test.SampleChecks, props, 3)

  const findRow = (label) => {
    let found = null
    walkRuntime(tree, (node) => {
      if (node.$$el && node.props['data-sample-row'] === label) found = node
    })
    return found
  }
  const findButton = (ariaLabel) => {
    let found = null
    walkRuntime(tree, (node) => {
      if (node.$$el && node.type === 'button' && node.props['aria-label'] === ariaLabel) found = node
    })
    return found
  }
  const findDetail = (id) => {
    let found = null
    walkRuntime(tree, (node) => {
      if (node.$$el && node.props['data-sample-detail'] === id) found = node
    })
    return found
  }

  assert.ok(findRuntimeInput(tree, (node) => node.props['aria-label'] === '选择样本 S-LONG'), '长标题样本仍有选择框')
  assert.equal(findRuntimeInput(tree, (node) => node.props['aria-label'] === '选择样本 S-RETIRED'), null, '已退休样本不列出')
  const compact = plugin.__test.sampleCompactTitle(longTitle)
  assert.ok(compact.endsWith('…') && compact.length <= 33, '短标题应有省略号并限制长度')
  const longRow = findRow('S-LONG')
  assert.ok(longRow, '应渲染带样本编号的紧凑行')
  const checkLabel = longRow.props.children[0]
  assert.equal(checkLabel.type, 'label', '勾选框与短标题应在一个 label 内，点标题仍可切换选择')
  assert.equal(checkLabel.props.className, 'rsi-check rsi-sample-check')
  const labelText = runtimeText(checkLabel)
  assert.ok(labelText.includes('S-LONG') && labelText.includes(compact), '行内显示编号与短标题')
  assert.ok(labelText.includes('回归 · 已启用'), '行内保留用途与状态')
  assert.ok(!labelText.includes(longTitle), '行内不铺出完整长标题')
  const titleLine = checkLabel.props.children[1].props.children[0]
  assert.equal(titleLine.props.className, 'rsi-sample-line')
  assert.equal(titleLine.props.title, longTitle, '完整标题保留为悬停文本')
  assert.equal(findRuntimeInput(tree, (node) => node.props['aria-label'] === '选择样本 S-EVAL').props.checked, true)

  const openButton = findButton('查看样本详情 S-LONG')
  assert.ok(openButton, '每个样本有独立的详情按钮')
  assert.equal(openButton.props['aria-expanded'], false)
  openButton.props.onClick()
  tree = await runtime.render(plugin.__test.SampleChecks, props, 2)
  assert.equal(requests.length, 1)
  assert.equal(requests[0].action, 'read', '详情应通过现有 read 动作读取')
  assert.equal(requests[0].payload.kind, 'sample')
  assert.equal(requests[0].payload.id, 'S-LONG')
  assert.deepEqual(changes, [], '查看详情不应改动样本选择')
  assert.ok(runtimeText(tree).includes('正在读取样本 S-LONG 的详情…'), '读取中给出状态')
  assert.equal(findButton('查看样本详情 S-LONG').props.disabled, true, '读取中禁用同一行的重复读取')

  const detailSample = {
    id: 'S-LONG', status: 'active', purpose: 'regression', objectType: 'diagnosis', origin: 'core',
    source: 'https://github.com/example/issues/10097',
    path: 'eval/samples/S-LONG.yaml', version: '未记录',
    input: {
      phenomenon: '完整现象描述：推理抛出 TypeError',
      environment: 'Ascend 910B',
      evidence: { case: 'CASE-1', references: ['https://example.test/ref'] },
    },
    expectedKeys: ['case', 'confidence', 'resolution'],
    expected: { resolution: 'SECRET_ANSWER_SHOULD_NOT_RENDER' },
    rubric: { secret: 'SECRET_RUBRIC_SHOULD_NOT_RENDER' },
    contentDigest: 'digest-should-not-render', answerAccess: '可查看',
  }
  answerRead({ ok: true, kind: 'sample', sample: detailSample })
  tree = await runtime.render(plugin.__test.SampleChecks, props, 3)
  const detail = findDetail('S-LONG')
  assert.ok(detail, '读取成功后显示样本详情卡')
  assert.equal(detail.props['aria-label'], '样本详情 S-LONG')
  const detailText = runtimeText(detail)
  for (const expected of [
    '样本 ID S-LONG', '来源 https://github.com/example/issues/10097',
    '类型 诊断回放', '用途/状态 回归 / 已启用',
    '适用对象 历史 issue 回放：把现象重新跑一遍诊断。',
    '版本 未记录', '路径 eval/samples/S-LONG.yaml',
    '输入预览', '期望字段 case、confidence、resolution',
  ]) {
    assert.ok(detailText.includes(expected), '详情应显示：' + expected)
  }
  let inputPreview = null
  walkRuntime(detail, (node) => {
    if (node.$$el && node.type === 'pre' && node.props.className === 'rsi-pre') inputPreview = node
  })
  assert.ok(inputPreview, '详情应有输入预览区域')
  assert.deepEqual(JSON.parse(runtimeText(inputPreview)), detailSample.input, '输入预览应展示完整输入对象')
  assert.ok(!detailText.includes('SECRET_ANSWER_SHOULD_NOT_RENDER'), '普通详情不展示答案')
  assert.ok(!detailText.includes('SECRET_RUBRIC_SHOULD_NOT_RENDER'), '普通详情不展示 rubric')
  assert.ok(!detailText.includes('digest-should-not-render'), '普通详情不铺出摘要')
  assert.equal(findButton('收起样本详情 S-LONG').props['aria-expanded'], true)

  findButton('收起样本详情 S-LONG').props.onClick()
  tree = await runtime.render(plugin.__test.SampleChecks, props, 2)
  assert.equal(findDetail('S-LONG'), null, '收起后不再显示详情卡')
  assert.equal(findButton('查看样本详情 S-LONG') !== null, true)
  toggleRuntimeCheckbox(findRuntimeInput(tree, (node) => node.props['aria-label'] === '选择样本 S-LONG'), true)
  assert.equal(changes.length, 1)
  assert.deepEqual(Array.from(changes[0]), ['S-EVAL', 'S-LONG'], '查看和收起详情后勾选仍只提交选择变化')
})

test('样本详情读取失败给出原因，切换样本忽略过期结果并可重试', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const items = [
    { id: 'S-A', purpose: 'evaluation', status: 'active', title: '样本 A' },
    { id: 'S-B', purpose: 'evaluation', status: 'active', title: '样本 B' },
  ]
  const pending = []
  const props = {
    items, selected: [], loop: { id: 'gepa', roles: ['eval'] }, onChange: () => {},
    prep: (action, payload) => new Promise((resolve, reject) => {
      pending.push({ id: payload.id, resolve, reject })
    }),
  }
  const findButton = (tree, ariaLabel) => {
    let found = null
    walkRuntime(tree, (node) => {
      if (node.$$el && node.type === 'button' && node.props['aria-label'] === ariaLabel) found = node
    })
    return found
  }
  const findDetailId = (tree) => {
    let found = null
    walkRuntime(tree, (node) => {
      if (node.$$el && node.props['data-sample-detail']) found = node.props['data-sample-detail']
    })
    return found
  }

  let tree = await runtime.render(plugin.__test.SampleChecks, props, 2)
  findButton(tree, '查看样本详情 S-A').props.onClick()
  tree = await runtime.render(plugin.__test.SampleChecks, props, 2)
  findButton(tree, '查看样本详情 S-B').props.onClick()
  tree = await runtime.render(plugin.__test.SampleChecks, props, 2)
  assert.deepEqual(pending.map((item) => item.id), ['S-A', 'S-B'], '切换读取不会取消已发出的请求，但只有最新请求可写入')

  pending[1].resolve({ ok: true, sample: { id: 'S-B', purpose: 'evaluation', status: 'active',
    objectType: 'trace', source: 'field-a', input: { title: '样本 B' }, version: '未记录', expectedKeys: [] } })
  tree = await runtime.render(plugin.__test.SampleChecks, props, 3)
  assert.equal(findDetailId(tree), 'S-B')
  assert.ok(runtimeText(tree).includes('类型 工作轨迹'))
  assert.equal(findButton(tree, '查看样本详情 S-A').props.disabled, false, '前一读取被替换后行按钮恢复')

  pending[0].resolve({ ok: true, sample: { id: 'S-A', purpose: 'evaluation', status: 'active',
    objectType: 'diagnosis', source: 'field-b', input: { title: '样本 A' }, version: '未记录', expectedKeys: [] } })
  tree = await runtime.render(plugin.__test.SampleChecks, props, 3)
  assert.equal(findDetailId(tree), 'S-B', '过期的 S-A 响应不能覆盖正在查看的 S-B')
  assert.ok(!runtimeText(tree).includes('field-b'))

  findButton(tree, '查看样本详情 S-A').props.onClick()
  tree = await runtime.render(plugin.__test.SampleChecks, props, 2)
  pending[2].reject(new Error('读取权限不足'))
  tree = await runtime.render(plugin.__test.SampleChecks, props, 3)
  assert.equal(findDetailId(tree), null, '读取失败时不显示旧详情或半份数据')
  const failedText = runtimeText(tree)
  assert.ok(failedText.includes('样本 S-A 的详情读取失败：读取权限不足'), '失败原因指向具体样本')
  assert.equal(findButton(tree, '查看样本详情 S-A').props.disabled, false, '失败后可再次点击重试')

  findButton(tree, '查看样本详情 S-A').props.onClick()
  tree = await runtime.render(plugin.__test.SampleChecks, props, 2)
  pending[3].resolve({ ok: true, sample: { id: 'S-A', purpose: 'evaluation', status: 'active',
    objectType: 'diagnosis', source: 'field-b', input: { title: '样本 A' }, version: '未记录', expectedKeys: [] } })
  tree = await runtime.render(plugin.__test.SampleChecks, props, 3)
  assert.equal(findDetailId(tree), 'S-A', '重试成功后显示正确样本')
})

test('探索实验把读取接口传给样本列表，样本详情的读取沿用同一 prep', () => {
  const { plugin } = loadPlugin()
  const prep = async () => ({ ok: true })
  const tree = plugin.__test.ExplorePanel({
    boot: BOOT, prep, preps: [], list: { searches: [] }, source: {},
  })
  const lists = []
  const scan = (node) => {
    if (Array.isArray(node)) { node.forEach(scan); return }
    if (!node || typeof node !== 'object') return
    if (node.type === plugin.__test.SampleChecks) lists.push(node)
    scan(node.children)
  }
  scan(tree)
  assert.ok(lists.length > 0, '探索实验应渲染样本列表')
  for (const list of lists) {
    assert.equal(list.props.prep, prep, '探索实验的每个样本列表都应收到页面 prep，详情按钮不能落回未接线提示')
  }
})

test('切换对象或范围会说明目标、范围与种子的变化，不静默改写', async () => {
  const { plugin } = loadPlugin()
  const boot = Object.assign({}, BOOT, {
    targets: BOOT.targets.concat([{ id: 'tooling', description: '分析工具' }]),
    regions: BOOT.regions.concat([{
      id: 'tooling.source_fetch', targetKind: 'tooling', description: '源码抓取工具',
    }]),
  })
  const before = {
    target: 'tooling', scopeRegions: ['tooling.source_fetch'],
    seed: { kind: 'inline', text: '手工初始版本' },
  }
  const after = {
    target: 'skill', scopeRegions: ['tooling.source_fetch', 'diagnose.routing_hints'], seed: {},
  }
  const notice = plugin.__test.scopeChangeNotice(boot, before, after)
  assert.ok(notice.includes('优化对象已从「分析工具」切为「诊断说明与流程」'))
  assert.ok(notice.includes('修改范围由 1 个可改方面改为 2 个：新增 1 个（路由与追问顺序）'))
  assert.ok(notice.includes('原初始版本（种子）已清空；开始时会按固定 Git 基线重新建立 C0'))
  assert.equal(plugin.__test.scopeChangeNotice(boot, after, after), '')

  const loopBoot = Object.assign({}, BOOT, {
    loops: BOOT.loops.concat([{
      id: 'reapo', kind: 'search', targets: ['skill'], roles: ['train'],
      fixedRoles: ['train'], params: {}, description: '固定训练角色',
    }]),
    recipes: BOOT.recipes.concat([{ id: 'reapo-default', loop: 'reapo', params: {} }]),
    samples: BOOT.samples.concat([{
      id: 'S-REG', purpose: 'regression', status: 'active', path: 'samples/S-REG.yaml', title: '回归样本',
    }]),
  })
  const plan = plugin.__test.loopChangePlan(loopBoot, {
    loop: 'gepa', recipe: 'gepa-default', override: { params: { population: 2 }, budget: {} },
    samples: { eval: ['S-EVAL', 'S-REG'] },
  }, 'reapo')
  assert.equal(plan.loop, 'reapo')
  assert.equal(plan.recipe, 'reapo-default')
  assert.deepEqual(JSON.parse(JSON.stringify(plan.override)), {})
  assert.deepEqual(Array.from(plan.samples.eval), ['S-EVAL'])
  assert.ok(plan.notes.join(' ').includes('搜索算法已从「GEPA · 候选池与反思改进」切为「ReAPO · 按失败反馈改写提示词」'))
  assert.ok(plan.notes.join(' ').includes('运行配方由「gepa-default」改为「reapo-default」'))
  assert.ok(plan.notes.join(' ').includes('已清空本次修改过的算法参数和预算覆盖'))
  assert.ok(plan.notes.join(' ').includes('已从搜索角色移出 1 条'))

  const runtime = makeStatefulRuntime()
  const { plugin: hooked } = loadPlugin({}, runtime.React)
  const uiBoot = Object.assign({}, boot, {
    loops: BOOT.loops.map(loop => Object.assign({}, loop, { targets: ['skill', 'tooling', 'knowledge'] })),
  })
  const props = {
    boot: uiBoot, preps: [], list: { searches: [] },
    prep: async (action) => action === 'explore-state'
      ? { ok: true, seedFiles: [], effective: { ok: true, params: { population: 4 }, budget: {} } }
      : { ok: true },
  }
  let tree = await runtime.render(hooked.__test.ExplorePanel, props, 4)
  assert.equal(findRuntimeInput(tree, node => node.props['aria-label'] === '优化对象').props.value, 'skill')
  toggleRuntimeCheckbox(findRuntimeInput(tree, node => node.props['aria-label'] === '选择资产类别 诊断技能'), false)
  tree = await runtime.render(hooked.__test.ExplorePanel, props, 2)
  let text = runtimeText(tree)
  assert.ok(text.includes('诊断说明与流程'))
  assert.ok(text.includes('修改范围由 2 个可改方面改为 0 个：移除 2 个'))
  assert.ok(text.includes('诊断说明与流程'))
  toggleRuntimeCheckbox(findRuntimeInput(tree, node => node.props['aria-label'] === '选择资产类别 工具脚本'), true)
  tree = await runtime.render(hooked.__test.ExplorePanel, props, 2)
  assert.equal(findRuntimeInput(tree, node => node.props['aria-label'] === '优化对象').props.value, 'tooling')
  assert.ok(runtimeText(tree).includes('优化对象已从「诊断说明与流程」切为「分析工具」'))
  assert.ok(runtimeText(tree).includes('修改范围由 0 个可改方面改为 1 个：新增 1 个（源码获取工具）'))
  setRuntimeValue(findRuntimeInput(tree, node => node.props['aria-label'] === '初始版本'), '手工初始版本')
  tree = await runtime.render(hooked.__test.ExplorePanel, props, 2)
  toggleRuntimeCheckbox(findRuntimeInput(tree, node => node.props['aria-label'] === '选择修改范围 路由与追问顺序'), true)
  tree = await runtime.render(hooked.__test.ExplorePanel, props, 2)
  assert.equal(findRuntimeInput(tree, node => node.props['aria-label'] === '优化对象').props.value, 'skill')
  assert.equal(findRuntimeInput(tree, node => node.props['aria-label'] === '搜索算法').props.value, 'gepa')
  text = runtimeText(tree)
  assert.ok(text.includes('优化对象已从「分析工具」切为「诊断说明与流程」'))
  assert.ok(text.includes('修改范围由 1 个可改方面改为 2 个：新增 1 个（路由与追问顺序）'))
  assert.ok(text.includes('原初始版本（种子）已清空'))
  assert.ok(text.includes('本次选择已改变'), '变更说明应出现在对象与范围卡片内')
  assert.ok(text.includes('多改法与不同样本优势'), '搜索算法保持可用，不被范围变更静默清空')
})

test('切换目标后不支持新对象的算法会改用可用算法并说明', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const boot = Object.assign({}, BOOT, {
    targets: BOOT.targets.concat([{ id: 'tooling', description: '分析工具' }]),
    regions: BOOT.regions.concat([{
      id: 'tooling.source_fetch', targetKind: 'tooling', description: '源码抓取工具',
    }]),
    loops: BOOT.loops.map(loop => Object.assign({}, loop, { targets: ['skill', 'tooling'] })).concat([{
      id: 'reapo', kind: 'search', targets: ['skill'], roles: ['train'], fixedRoles: ['train'], params: {},
    }]),
    recipes: BOOT.recipes.concat([{ id: 'reapo-default', loop: 'reapo', params: {} }]),
  })
  const props = {
    boot, preps: [], list: { searches: [] },
    prep: async (action) => action === 'explore-state'
      ? { ok: true, seedFiles: [], effective: { ok: true, params: {}, budget: {} } }
      : { ok: true },
  }
  let tree = await runtime.render(plugin.__test.ExplorePanel, props, 4)
  setRuntimeValue(findRuntimeInput(tree, node => node.props['aria-label'] === '搜索算法'), 'reapo')
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 3)
  assert.equal(findRuntimeInput(tree, node => node.props['aria-label'] === '搜索算法').props.value, 'reapo')
  setRuntimeValue(findRuntimeInput(tree, node => node.props['aria-label'] === '优化对象'), 'tooling')
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 3)
  const text = runtimeText(tree)
  assert.equal(findRuntimeInput(tree, node => node.props['aria-label'] === '优化对象').props.value, 'tooling')
  assert.equal(findRuntimeInput(tree, node => node.props['aria-label'] === '搜索算法').props.value, 'gepa')
  assert.equal(findRuntimeInput(tree, node => node.props['aria-label'] === '运行配方').props.value, 'gepa-default')
  assert.ok(text.includes('优化对象已从「诊断说明与流程」切为「分析工具」'))
  assert.ok(text.includes('修改范围由 2 个可改方面改为 1 个：新增 1 个（源码获取工具）；移除 2 个（路由与追问顺序、知识检索策略）'))
  assert.ok(text.includes('原搜索算法「ReAPO · 按失败反馈改写提示词」不支持新优化对象，已切为「GEPA · 候选池与反思改进」'))
})

test('样本预检按当前算法计算角色、可用数量和失效选择', () => {
  const { plugin } = loadPlugin()
  const checkSamples = plugin.__test.sampleDraftCheck
  const boot = Object.assign({}, BOOT, {
    loops: BOOT.loops.concat([{
      id: 'reapo', kind: 'search', targets: ['skill'], roles: ['train'],
      fixedRoles: ['train'], params: {}, description: '固定训练角色',
    }]),
    samples: [
      { id: 'S-EVAL', purpose: 'evaluation', status: 'active', title: '评估样本' },
      { id: 'S-REG', purpose: 'regression', status: 'active', title: '回归样本' },
      { id: 'S-RET', purpose: 'evaluation', status: 'retired', title: '已停用样本' },
      { id: 'S-TEST', purpose: 'test', status: 'active', title: '测试样本' },
      { id: 'S-CAND', purpose: 'regression', status: 'candidate', title: '候选样本' },
    ],
  })
  const ready = checkSamples(boot, { loop: 'gepa', samples: { eval: ['S-EVAL'] } })
  assert.deepEqual(JSON.stringify(ready.messages), '[]')
  assert.equal(ready.available, 2)
  assert.equal(ready.missing.length, 0)

  const empty = checkSamples(boot, { loop: 'gepa', samples: { eval: [] } })
  assert.equal(empty.messages.length, 1)
  assert.ok(empty.messages[0].includes('缺少「评估样本」'))
  assert.ok(empty.messages[0].includes('勾选至少一条可用样本'))
  assert.ok(!empty.messages[0].includes('ExperimentSpec'))

  const invalid = checkSamples(boot, { loop: 'gepa', samples: { eval: ['S-EVAL', 'S-RET', 'S-UNKNOWN'] } })
  assert.equal(invalid.invalid, 2)
  assert.equal(invalid.messages.length, 1)
  assert.ok(invalid.messages[0].includes('已选的 2 条样本不适用于当前算法、已停用或不存在'))
  assert.ok(invalid.messages[0].includes('清空已选'))
  assert.ok(invalid.messages[0].includes('S-RET 未启用（当前状态：已退休）'))
  assert.ok(invalid.messages[0].includes('S-UNKNOWN 不存在'))

  const candidate = checkSamples(boot, { loop: 'gepa', samples: { eval: ['S-CAND'] } })
  assert.equal(candidate.invalid, 1)
  assert.ok(candidate.messages[0].includes('S-CAND 未启用（当前状态：候选）'))
  assert.ok(candidate.messages[0].includes('清空已选'))
  assert.equal(candidate.available, 2, '候选样本不计入可用样本')

  const none = checkSamples(Object.assign({}, boot, {
    samples: boot.samples.filter((item) => item.id !== 'S-EVAL'),
  }), { loop: 'reapo', samples: {} })
  assert.deepEqual(JSON.stringify(none.roles), JSON.stringify(['train', 'eval']))
  assert.equal(none.available, 0)
  assert.equal(none.missing.length, 2)
  assert.ok(none.messages.every((message) => message.includes('当前样本池没有可用于当前算法的样本')))
  assert.ok(none.messages.every((message) => message.includes('或改用 GEPA')))
})

test('清空样本后立即禁用开始并就地说明，修改草稿会清除旧提交错误', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const calls = []
  const prep = async (action) => {
    calls.push(action)
    if (action === 'explore-state') {
      return { ok: true, seedFiles: [], effective: { ok: true, params: { population: 4 }, budget: { target_runs: 4 } } }
    }
    if (action === 'scope-preview') {
      return { ok: true, revision: 'rev', count: 1, totalBytes: 10,
        files: [{ path: 'skills/diagnose/SKILL.md', bytes: 10 }] }
    }
    if (action === 'generate') {
      return { ok: false, errors: ['样本文件暂时不可读；请检查样本目录后重试。'] }
    }
    return { ok: true }
  }
  const props = { boot: BOOT, prep, preps: [], list: { searches: [] }, source: {} }
  let tree = await runtime.render(plugin.__test.ExplorePanel, props, 4)
  const evalBox = () => findRuntimeInput(tree, (node) => node.props['aria-label'] === '选择样本 S-EVAL')
  assert.equal(evalBox().props.checked, true, '默认推荐已选中可用评估样本')
  assert.equal(findRuntimeButton(tree, '开始实验').props.disabled, false)
  findRuntimeButton(tree, '开始实验').props.onClick()
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 4)
  assert.ok(runtimeText(tree).includes('样本文件暂时不可读'))
  assert.equal(calls.filter((action) => action === 'generate').length, 1)

  toggleRuntimeCheckbox(evalBox(), false)
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  const text = runtimeText(tree)
  assert.ok(!text.includes('样本文件暂时不可读'), '草稿改变后旧提交错误不应继续显示')
  assert.ok(text.includes('还不能开始：请先补齐本次实验需要的样本。'))
  assert.ok(text.includes('缺少「评估样本」'))
  assert.ok(text.indexOf('还不能开始：请先补齐本次实验需要的样本。') > text.indexOf('03 搜索与评估'))
  assert.ok(text.indexOf('还不能开始：请先补齐本次实验需要的样本。') < text.indexOf('高级算法设置'),
    '样本错误应靠近样本角色区，而不是只出现在表单底部')
  assert.equal(findRuntimeButton(tree, '开始实验').props.disabled, true)
  assert.equal(findRuntimeButton(tree, '生成执行包').props.disabled, true)
  findRuntimeButton(tree, '开始实验').props.onClick()
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  assert.equal(calls.filter((action) => action === 'generate').length, 1, '缺少样本时处理器也不应调用后端')

  toggleRuntimeCheckbox(evalBox(), true)
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  assert.ok(!runtimeText(tree).includes('还不能开始：请先补齐本次实验需要的样本。'))
  assert.equal(findRuntimeButton(tree, '开始实验').props.disabled, false)
  assert.equal(findRuntimeButton(tree, '生成执行包').props.disabled, false)
})

test('范围预览重算期间不沿用旧文件数，加载与超限错误都禁用开始', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const calls = []
  let releaseSecond
  let previewCalls = 0
  const prep = async (action) => {
    calls.push(action)
    if (action === 'explore-state') {
      return { ok: true, seedFiles: [], effective: { ok: true, params: { population: 4 }, budget: { target_runs: 4 } } }
    }
    if (action === 'scope-preview') {
      previewCalls += 1
      if (previewCalls === 1) {
        return { ok: true, revision: 'rev', count: 1, totalBytes: 10,
          files: [{ path: 'skills/diagnose/SKILL.md', bytes: 10 }],
          limits: { files: 100, bytes: 524288 } }
      }
      return new Promise((resolve) => { releaseSecond = resolve })
    }
    if (action === 'generate') return { ok: true }
    return { ok: true }
  }
  const props = { boot: BOOT, prep, preps: [], list: { searches: [] }, source: {} }
  let tree = await runtime.render(plugin.__test.ExplorePanel, props, 4)
  assert.ok(runtimeText(tree).includes('将授权并纳入初始版本 1 个文件'))
  assert.ok(runtimeText(tree).includes('自动初始版本上限：最多 100 个文件、512 KiB'))
  assert.equal(findRuntimeButton(tree, '开始实验').props.disabled, false)

  const scopeBox = findRuntimeInput(tree, (node) => String(node.props['aria-label'] || '').startsWith('选择修改范围 ')
    && node.props.checked === true)
  toggleRuntimeCheckbox(scopeBox, false)
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 3)
  let text = runtimeText(tree)
  assert.ok(text.includes('正在计算将授权的文件数与大小…'), '重算时应说明正在统计新范围')
  assert.ok(!text.includes('将授权并纳入初始版本 1 个文件'), '不能把旧范围的文件数当成新范围结果')
  assert.equal(findRuntimeButton(tree, '开始实验').props.disabled, true)
  assert.equal(findRuntimeButton(tree, '生成执行包').props.disabled, true)

  const limitError = '所选范围会纳入 434 个文件，共 4.5 MiB（4718592 字节），超过自动初始版本上限：'
    + '最多 100 个文件、512 KiB（524288 字节）。请在“高级设置”的“排除文件或目录”中填写要排除的文件或子目录。'
  releaseSecond({ ok: false, error: { message: limitError } })
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 3)
  text = runtimeText(tree)
  assert.ok(text.includes(limitError), '超限后应就地显示实际大小、限制和缩小范围的方法')
  assert.ok(!text.includes('正在计算将授权的文件数与大小…'))
  assert.equal(findRuntimeButton(tree, '开始实验').props.disabled, true)
  assert.equal(findRuntimeButton(tree, '生成执行包').props.disabled, true)
  assert.equal(calls.filter((action) => action === 'generate').length, 0)
})

test('切到只接受固定训练角色的算法后样本被移出，旧错误清除且无可用样本时禁用', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const calls = []
  const boot = Object.assign({}, BOOT, {
    loops: BOOT.loops.concat([{
      id: 'reapo', kind: 'search', targets: ['skill'], roles: ['train'],
      fixedRoles: ['train'], params: {}, description: '按失败反馈改写提示词',
    }]),
    recipes: BOOT.recipes.concat([{ id: 'reapo-default', loop: 'reapo', params: {} }]),
    samples: [{ id: 'S-REG', purpose: 'regression', status: 'active', title: '回归样本' }],
  })
  const prep = async (action) => {
    calls.push(action)
    if (action === 'explore-state') {
      return { ok: true, seedFiles: [], effective: { ok: true, params: { population: 4 }, budget: { target_runs: 4 } } }
    }
    if (action === 'scope-preview') {
      return { ok: true, revision: 'rev', count: 1, totalBytes: 10,
        files: [{ path: 'skills/diagnose/SKILL.md', bytes: 10 }] }
    }
    if (action === 'generate') return { ok: false, errors: ['缺少 eval 角色样本；ExperimentSpec 校验失败'] }
    return { ok: true }
  }
  const props = { boot, prep, preps: [], list: { searches: [] }, source: {} }
  let tree = await runtime.render(plugin.__test.ExplorePanel, props, 4)
  assert.equal(findRuntimeInput(tree, (node) => node.props['aria-label'] === '选择样本 S-REG').props.checked, true)
  findRuntimeButton(tree, '开始实验').props.onClick()
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 4)
  assert.ok(runtimeText(tree).includes('缺少 eval 角色样本'))
  setRuntimeValue(findRuntimeInput(tree, (node) => node.props['aria-label'] === '搜索算法'), 'reapo')
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 3)
  const text = runtimeText(tree)
  assert.ok(!text.includes('缺少 eval 角色样本'))
  assert.ok(!text.includes('ExperimentSpec 校验失败'))
  assert.ok(text.includes('已从搜索角色移出 1 条不适用于新算法的样本'))
  assert.ok(text.includes('缺少「训练样本」'))
  assert.ok(text.includes('缺少「评估样本」'))
  assert.ok(text.includes('当前样本池没有可用于当前算法的样本'))
  assert.ok(text.includes('或改用 GEPA'))
  assert.equal(findRuntimeInput(tree, (node) => node.props['aria-label'] === '选择样本 S-REG'), null)
  assert.equal(findRuntimeButton(tree, '开始实验').props.disabled, true)
  assert.equal(findRuntimeButton(tree, '生成执行包').props.disabled, true)
  findRuntimeButton(tree, '开始实验').props.onClick()
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  assert.equal(calls.filter((action) => action === 'generate').length, 1,
    '没有适用样本时不应再次提交生成或启动')
})

test('慢请求中同一任务连点开始只生成并启动一次', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const calls = []
  let releaseGenerate = null
  let releaseRunStart = null
  const prep = (action) => {
    calls.push(action)
    if (action === 'explore-state') {
      return Promise.resolve({ ok: true, seedFiles: [], effective: { ok: true, params: { population: 4 }, budget: { target_runs: 4 } } })
    }
    if (action === 'generate') {
      return new Promise((resolve) => {
        releaseGenerate = () => resolve({ ok: true, id: 'prep-1', traceName: '实验',
          dir: '.s2-replay/evolve/workspace/prep/prep-1', task: '运行 arms init。' })
      })
    }
    if (action === 'run-start') {
      return new Promise((resolve) => {
        releaseRunStart = () => resolve({ ok: true, run: { prepId: 'prep-1' } })
      })
    }
    if (action === 'run-session') return Promise.resolve({ ok: true, sessionId: 'sess-1' })
    return Promise.resolve({ ok: true })
  }
  const props = { boot: BOOT, prep, preps: [], list: { searches: [] },
    source: { root: '/repo', base: '/repo/.s2-replay/evolve' } }
  const tree = await runtime.render(plugin.__test.ExplorePanel, props, 4)
  const start = findRuntimeButton(tree, '开始实验')
  assert.ok(start)
  assert.equal(start.props.disabled, false)
  start.props.onClick()
  start.props.onClick()
  start.props.onClick()
  await new Promise((resolve) => setTimeout(resolve, 20))
  assert.equal(calls.filter((action) => action === 'generate').length, 1,
    '慢生成请求未返回前，重复点击不应再次提交生成')
  assert.equal(calls.filter((action) => action === 'run-start').length, 0)
  let next = await runtime.render(plugin.__test.ExplorePanel, props, 1)
  assert.ok(runtimeText(next).includes('正在启动…'))
  releaseGenerate()
  await new Promise((resolve) => setTimeout(resolve, 20))
  next = await runtime.render(plugin.__test.ExplorePanel, props, 2)
  assert.equal(calls.filter((action) => action === 'run-start').length, 1)
  releaseRunStart()
  next = await runtime.render(plugin.__test.ExplorePanel, props, 6)
  assert.equal(calls.filter((action) => action === 'generate').length, 1)
  assert.equal(calls.filter((action) => action === 'run-start').length, 1)
  assert.equal(calls.filter((action) => action === 'run-session').length, 1)
  assert.ok(runtimeText(next).includes('已创建 Agent 会话并提交运行指令'))
})

const GUIDE_LOOPS = [
  {
    id: 'baseline', kind: 'control', targets: ['skill'], roles: ['eval'], fixedRoles: [],
    supportsFiles: true, params: {}, description: '只评 seed，不提案。',
  },
  {
    id: 'gepa', kind: 'search', targets: ['skill'], roles: ['eval'], fixedRoles: [],
    supportsFiles: true, params: { population: 4 }, description: '根据失败反馈尝试多个改法。',
  },
  {
    id: 'loo', kind: 'audit', targets: ['skill'], roles: ['audit'], fixedRoles: [],
    supportsFiles: false, params: {}, description: '逐条比较保留与去掉规则的效果。',
  },
  {
    id: 'reapo', kind: 'search', targets: ['skill'], roles: ['train'], fixedRoles: ['train'],
    supportsFiles: false, params: { rounds: 3 }, description: '按失败反馈改写提示词。',
  },
  {
    id: 'rrsi', kind: 'search', targets: ['skill', 'tooling', 'knowledge'], roles: ['train'], fixedRoles: ['train'],
    supportsFiles: false, params: {}, description: '退火预算与信用分配。',
  },
  {
    id: 'skillopt', kind: 'search', targets: ['skill', 'tooling', 'knowledge'], roles: ['train', 'dev'], fixedRoles: [],
    supportsFiles: false, params: { epochs: 3, max_steps: null }, description: '小批反思与开发集验证。',
  },
]

test('算法对照行从注册表枚举，说明样本角色、停止条件与多文件支持', () => {
  const { plugin } = loadPlugin()
  const guide = plugin.__test.LOOP_GUIDE
  const rows = plugin.__test.loopGuideRows(Object.assign({}, BOOT, { loops: GUIDE_LOOPS }))
  assert.deepEqual(Array.from(rows, (row) => row.id), ['baseline', 'gepa', 'loo', 'reapo', 'rrsi', 'skillopt'])
  assert.deepEqual(Object.keys(guide).sort(), ['baseline', 'gepa', 'loo', 'reapo', 'rrsi', 'skillopt'])

  const byId = Object.fromEntries(rows.map((row) => [row.id, row]))
  assert.equal(byId.gepa.label, 'GEPA · 候选池与反思改进')
  assert.equal(byId.gepa.kind, '搜索循环')
  assert.ok(byId.gepa.when.includes('失败反馈'))
  assert.ok(byId.gepa.how.includes('反思'))
  assert.ok(byId.gepa.stop.includes('population'))
  assert.equal(byId.gepa.sample, '评估样本')
  assert.equal(byId.gepa.multi, '支持联合修改多个已授权文件。')
  assert.deepEqual(byId.gepa.roles, ['eval'])
  assert.equal(byId.gepa.supportsFiles, true)

  assert.equal(byId.reapo.kind, '搜索循环')
  assert.equal(byId.reapo.sample, '训练样本；固定只用 训练样本，不接受替换角色')
  assert.deepEqual(byId.reapo.fixedRoles, ['train'])
  assert.ok(byId.reapo.stop.includes('rounds'))
  assert.equal(byId.reapo.multi, '只支持单文本候选。')
  assert.equal(byId.rrsi.sample, '训练样本；固定只用 训练样本，不接受替换角色')
  assert.ok(byId.rrsi.stop.includes('筛查'))
  assert.equal(byId.skillopt.sample, '训练样本 + 开发样本')
  assert.equal(byId.skillopt.supportsFiles, false)
  assert.ok(byId.skillopt.stop.includes('epochs') && byId.skillopt.stop.includes('max_steps'))
  assert.ok(byId.skillopt.when.includes('开发样本'))

  assert.equal(byId.baseline.kind, '对照臂')
  assert.equal(byId.baseline.sample, '评估样本')
  assert.ok(byId.baseline.when.includes('不产生新候选'))
  assert.ok(byId.baseline.stop.includes('所有样本'))
  assert.equal(byId.baseline.supportsFiles, true)
  assert.ok(byId.baseline.multi.includes('不改文件'))
  assert.equal(byId.loo.kind, '审计循环')
  assert.equal(byId.loo.sample, '审计样本')
  assert.ok(byId.loo.when.includes('不产生新改法'))
  assert.ok(byId.loo.stop.includes('审计预算'))
  assert.equal(byId.loo.supportsFiles, false)
  assert.ok(byId.loo.multi.includes('不改完整文件'))

  const fallback = plugin.__test.loopGuideRows({
    loops: [{ id: 'newloop', kind: 'search', roles: ['eval'], supportsFiles: false, description: '注册表里的新循环说明' }],
  })[0]
  assert.equal(fallback.label, 'newloop')
  assert.equal(fallback.when, '注册表里的新循环说明')
  assert.equal(fallback.how, '注册表里的新循环说明')
  assert.equal(fallback.stop, '按预算上限、目标分数或人工停止。')
  assert.equal(fallback.multi, '只支持单文本候选。')
  assert.equal(fallback.sample, '评估样本')
})

test('新建实验页默认折叠展示全部算法对照、基线/LOO用途与GEPA示例', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const boot = Object.assign({}, BOOT, {
    loops: GUIDE_LOOPS,
    recipes: [
      { id: 'gepa-default', loop: 'gepa', description: 'GEPA 默认配方', params: { population: 4 } },
      { id: 'reapo-default', loop: 'reapo', description: 'ReAPO 默认配方', params: {} },
      { id: 'rrsi-default', loop: 'rrsi', description: 'RRSI 默认配方', params: {} },
      { id: 'skillopt-fast', loop: 'skillopt', description: 'SkillOpt 默认配方', params: {} },
    ],
  })
  const props = {
    boot, preps: [], list: { searches: [] },
    prep: async (action) => action === 'explore-state'
      ? { ok: true, seedFiles: [], effective: { ok: true, params: { population: 4 }, budget: { target_runs: 4 } } }
      : { ok: true },
  }
  const tree = await runtime.render(plugin.__test.ExplorePanel, props, 4)
  let guideNode = null
  let table = null
  const detailsNodes = []
  walkRuntime(tree, (node) => {
    if (!node.$$el) return
    if (node.type === 'details') detailsNodes.push(node)
    if (node.props['data-guide'] === 'algorithm-guide') guideNode = node
    if (node.type === 'table' && node.props['aria-label'] === '全部注册算法对照表') table = node
  })
  assert.ok(guideNode, '新建探索页应渲染算法对照卡')
  assert.ok(!guideNode.props.open, '算法对照卡默认折叠，不挤占首屏表单')
  assert.ok(!detailsNodes.some((node) => node.props.open === true), '默认不应展开其他折叠卡')
  const summaryNode = guideNode.props.children.find((child) => child && child.type === 'summary')
  assert.equal(runtimeText(summaryNode).trim(), '算法对照与 GEPA 示例（含基线与逐条规则留一审计）')

  const text = runtimeText(guideNode)
  assert.ok(text.includes('全部 6 个算法'))
  assert.ok(table, '应有带无障碍名称的算法对照表')
  const tableText = runtimeText(table)
  for (const heading of ['算法', '适合什么任务', '如何产生候选', '所需样本', '循环自身何时停', '多文件']) {
    assert.ok(tableText.includes(heading), '表头应包含 ' + heading)
  }
  const rows = []
  walkRuntime(table, (node) => {
    if (node.$$el && node.type === 'tr' && node.props['data-loop']) rows.push(node)
  })
  assert.deepEqual(rows.map((node) => node.props['data-loop']), ['baseline', 'gepa', 'loo', 'reapo', 'rrsi', 'skillopt'])
  const rowText = Object.fromEntries(rows.map((node) => [node.props['data-loop'], runtimeText(node)]))
  for (const [id, row] of Object.entries(rowText)) {
    assert.ok(row.includes(id), '行内应显示注册表 id ' + id)
  }
  const tagsOf = (id) => {
    const tags = []
    walkRuntime(rows.find((node) => node.props['data-loop'] === id), (node) => {
      if (node.$$el && node.props.className === 'rsi-tag') tags.push(runtimeText(node))
    })
    return tags
  }
  assert.ok(rowText.gepa.includes('GEPA · 候选池与反思改进'))
  assert.deepEqual(tagsOf('gepa'), ['当前'])
  assert.deepEqual(tagsOf('baseline'), [], '当前标记只跟随正在选的搜索算法')
  assert.ok(rowText.baseline.includes('对照臂') && rowText.baseline.includes('可读多文件基线'))
  assert.ok(rowText.gepa.includes('population') && rowText.gepa.includes('支持联合修改多个已授权文件'))
  assert.ok(rowText.loo.includes('LOO · 逐条规则留一审计') && rowText.loo.includes('审计样本') && rowText.loo.includes('不改完整文件'))
  assert.ok(rowText.reapo.includes('固定只用 训练样本，不接受替换角色') && rowText.reapo.includes('rounds') && rowText.reapo.includes('只支持单文本候选'))
  assert.ok(rowText.rrsi.includes('退火预算与信用分配') && rowText.rrsi.includes('筛查'))
  assert.ok(rowText.skillopt.includes('SkillOpt · 小批反思与验证') && rowText.skillopt.includes('训练样本 + 开发样本') && rowText.skillopt.includes('max_steps'))

  assert.ok(text.includes('当前新建实验表单会单独要求勾选「评估样本」'))
  assert.ok(text.includes('目标分数、各项预算与人工停止控制'))
  assert.ok(text.includes('基线与 LOO：不是普通搜索算法'))
  assert.ok(text.includes('基线对照（baseline）和逐条规则留一审计（LOO）不会出现在那里'))
  assert.ok(text.includes('不产生新候选') && text.includes('加一条未改动基线对照臂（control）') && text.includes('会增加评估消耗'))
  assert.ok(text.includes('不生成新改法') && text.includes('本页不提供 LOO 的启动入口'))
  assert.ok(text.includes('GEPA 示例：失败反馈怎样留下各有长处的候选'))
  assert.ok(text.includes('不是本次运行的结果，也不是真实评分'))
  assert.ok(text.includes('S1、S2、S3') && text.includes('C1') && text.includes('C2') && text.includes('Pareto'))
  assert.ok(text.includes('正式验证要在独立流程重跑，探索分不能替代它'))

  const select = findRuntimeInput(tree, (node) => node.props['aria-label'] === '搜索算法')
  const values = (select.props.children || []).map((option) => option.props.value)
  assert.deepEqual(values, ['gepa', 'reapo', 'rrsi', 'skillopt'], '普通搜索下拉仍只列出搜索循环，不含对照与审计')
})

test('执行包搜索按多个关键词同时命中，覆盖类型、策略、损坏状态与空查询', () => {
  const { plugin } = loadPlugin()
  const prep = {
    id: 'pkg-d12', traceName: 'd12 预算工具实验', kind: 'experiment',
    target: 'skill', loop: 'gepa', recipe: 'gepa-default', status: 'ready',
  }
  assert.equal(plugin.__test.prepMatchesQuery(prep, ''), true)
  assert.equal(plugin.__test.prepMatchesQuery(prep, '   '), true)
  assert.equal(plugin.__test.prepMatchesQuery(prep, 'd12 gepa'), true)
  assert.equal(plugin.__test.prepMatchesQuery(prep, 'D12 GEPA'), true)
  assert.equal(plugin.__test.prepMatchesQuery(prep, '探索 gepa-default ready'), true)
  assert.equal(plugin.__test.prepMatchesQuery(prep, 'd12 不存在'), false)
  assert.equal(plugin.__test.prepMatchesQuery(prep, 'gepa skillopt'), false)
  assert.equal(plugin.__test.prepMatchesQuery(null, ''), true)

  const policy = { id: 'pol-1', kind: 'policy', policy: 'route-policy', status: 'ready' }
  assert.equal(plugin.__test.prepMatchesQuery(policy, '提案策略 route-policy'), true)
  assert.equal(plugin.__test.prepMatchesQuery(policy, '探索实验'), false)

  const broken = { id: 'val-9', kind: 'validation', proposalId: 'P-9', broken: true }
  assert.equal(plugin.__test.prepMatchesQuery(broken, '损坏 P-9'), true)
  assert.equal(plugin.__test.prepMatchesQuery(broken, '已损坏 broken 验证'), true)
  assert.equal(plugin.__test.prepMatchesQuery(broken, '损坏 探索'), false)
})

test('资源管理搜索执行包重置分页，过滤本地与验证包，清空后恢复完整列表', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const preps = Array.from({ length: 12 }, (_, index) => {
    const number = String(index + 1).padStart(2, '0')
    return {
      id: 'pkg-' + number, traceName: 'trace-' + number, kind: 'experiment',
      target: 'skill', loop: 'gepa', status: 'ready',
    }
  })
  const validationPackages = [
    { id: 'val-1', name: '路由验证包', kind: 'validation', proposalId: 'P-1', status: 'ready', completedRuns: 1, expectedRuns: 2 },
    { id: 'val-2', name: '预算验证包', kind: 'validation', proposalId: 'P-2', status: 'broken', broken: true, completedRuns: 0, expectedRuns: 1 },
  ]
  const props = { boot: BOOT, preps, validationPackages, prep: async () => ({ ok: true }) }
  let tree = await runtime.render(plugin.__test.ResourcesPanel, props, 3)
  let text = runtimeText(tree)
  const search = () => findRuntimeInput(tree, (node) => node.props['aria-label'] === '搜索执行包')
  const count = () => {
    let found = null
    walkRuntime(tree, (node) => {
      if (node.$$el && node.props['data-prep-count']) found = node
    })
    return found
  }
  assert.ok(search(), '资源页应有执行包搜索框')
  assert.ok(text.includes('trace-01'))
  assert.ok(!text.includes('trace-11'))
  assert.equal(count().props['data-prep-count'], '12/12')
  assert.equal(count().props['data-validation-count'], '2/2')

  findRuntimeButton(tree, '下一页').props.onClick()
  tree = await runtime.render(plugin.__test.ResourcesPanel, props, 3)
  text = runtimeText(tree)
  assert.ok(text.includes('第 2 / 2 页 · 共 12 条'))
  assert.ok(text.includes('trace-11'))
  assert.ok(!text.includes('trace-01'))

  setRuntimeValue(search(), '实验')
  tree = await runtime.render(plugin.__test.ResourcesPanel, props, 3)
  text = runtimeText(tree)
  assert.equal(count().props['data-prep-count'], '12/12', '类型文本“实验”应命中全部实验执行包')
  assert.equal(count().props['data-validation-count'], '0/2')
  assert.ok(text.includes('第 1 / 2 页 · 共 12 条'), '搜索后应回到第一页')
  assert.ok(text.includes('trace-01'))
  assert.ok(!text.includes('trace-11'))
  assert.ok(text.includes('没有匹配的验证执行包；试试其他关键词。'))
  assert.ok(!text.includes('还没有验证执行包。'))

  setRuntimeValue(search(), 'trace-01 gepa')
  tree = await runtime.render(plugin.__test.ResourcesPanel, props, 3)
  text = runtimeText(tree)
  assert.equal(count().props['data-prep-count'], '1/12')
  assert.ok(text.includes('trace-01'))
  assert.ok(!text.includes('trace-02'))
  assert.ok(!text.includes('下一页'), '单个命中项不应再显示分页')
  assert.ok(text.includes('多个关键词须同时命中。'))

  setRuntimeValue(search(), '路由')
  tree = await runtime.render(plugin.__test.ResourcesPanel, props, 3)
  text = runtimeText(tree)
  assert.equal(count().props['data-prep-count'], '0/12')
  assert.equal(count().props['data-validation-count'], '1/2')
  assert.ok(text.includes('没有匹配的本地执行包；试试其他关键词。'))
  assert.ok(text.includes('路由验证包'))
  assert.ok(!text.includes('预算验证包'))
  assert.equal(findRuntimeButton(tree, '在探索实验恢复'), null)
  assert.ok(findRuntimeButton(tree, '在验证实验恢复'))

  setRuntimeValue(search(), '损坏')
  tree = await runtime.render(plugin.__test.ResourcesPanel, props, 3)
  text = runtimeText(tree)
  assert.equal(count().props['data-validation-count'], '1/2')
  assert.ok(text.includes('预算验证包'))
  assert.ok(!text.includes('路由验证包'))

  setRuntimeValue(search(), '不存在关键词')
  tree = await runtime.render(plugin.__test.ResourcesPanel, props, 3)
  text = runtimeText(tree)
  assert.equal(count().props['data-prep-count'], '0/12')
  assert.equal(count().props['data-validation-count'], '0/2')
  assert.ok(text.includes('没有匹配的本地执行包；试试其他关键词。'))
  assert.ok(text.includes('没有匹配的验证执行包；试试其他关键词。'))
  assert.equal(findRuntimeButton(tree, '在探索实验恢复'), null)
  assert.equal(findRuntimeButton(tree, '在验证实验恢复'), null)

  setRuntimeValue(search(), '')
  tree = await runtime.render(plugin.__test.ResourcesPanel, props, 3)
  text = runtimeText(tree)
  assert.equal(count().props['data-prep-count'], '12/12')
  assert.equal(count().props['data-validation-count'], '2/2')
  assert.ok(text.includes('trace-01'))
  assert.ok(!text.includes('trace-11'), '清空搜索后回到第一页')
  assert.ok(!text.includes('多个关键词须同时命中。'))
})

test('资源管理恢复执行包时把草稿和版本信息交给探索实验，失败时留在资源页提示', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const draft = {
    experimentName: 'pkg-01-reuse', target: 'skill', component: 'diagnose.routing_hints',
    scopeRegions: ['diagnose.routing_hints'],
    scopeInclude: ['skills/diagnose/SKILL.md'],
    scopeExclude: ['skills/diagnose/references/old.md'],
    maxSeconds: 3600, targetScore: 0.85,
  }
  const version = {
    baseRev: 'old0123456789abcdef0123456789abcdef01234567',
    currentRev: 'new9876543210abcdef9876543210abcdef98765432',
    changed: true,
  }
  const calls = []
  const opened = []
  const props = {
    boot: BOOT,
    preps: [{ id: 'pkg-01', traceName: '历史实验', kind: 'experiment', target: 'skill', status: 'ready' }],
    validationPackages: [],
    prep: async (action, payload) => {
      calls.push({ action, payload })
      if (action === 'prep-load') {
        return {
          ok: true, draft,
          package: {
            id: 'pkg-01', traceName: '历史实验',
            dir: '.s2-replay/evolve/workspace/prep/pkg-01',
            task: '执行恢复后的实验', version,
          },
          prep: { traceName: '历史实验' },
        }
      }
      return { ok: true }
    },
    onOpenExplore: (restoredDraft, restoredPackage) => opened.push([restoredDraft, restoredPackage]),
  }
  let tree = await runtime.render(plugin.__test.ResourcesPanel, props, 2)
  const button = findRuntimeButton(tree, '在探索实验恢复')
  assert.ok(button)
  button.props.onClick()
  tree = await runtime.render(plugin.__test.ResourcesPanel, props, 4)
  const loads = calls.filter((call) => call.action === 'prep-load')
  assert.equal(loads.length, 1)
  assert.equal(loads[0].payload.id, 'pkg-01')
  assert.equal(opened.length, 1)
  assert.deepEqual(opened[0][0], draft, '恢复的字段、范围与预算沿用后端返回的草稿')
  assert.deepEqual(opened[0][1].version, version, '版本信息须随执行包交给探索实验')
  assert.equal(opened[0][1].id, 'pkg-01')

  const failedRuntime = makeStatefulRuntime()
  const { plugin: failedPlugin } = loadPlugin({}, failedRuntime.React)
  let failedOpened = 0
  const failedProps = Object.assign({}, props, {
    prep: async () => ({ ok: false, error: { message: '执行包已损坏，无法恢复' } }),
    onOpenExplore: () => { failedOpened += 1 },
  })
  let failedTree = await failedRuntime.render(failedPlugin.__test.ResourcesPanel, failedProps, 2)
  findRuntimeButton(failedTree, '在探索实验恢复').props.onClick()
  failedTree = await failedRuntime.render(failedPlugin.__test.ResourcesPanel, failedProps, 4)
  assert.ok(runtimeText(failedTree).includes('执行包已损坏，无法恢复'))
  assert.equal(failedOpened, 0, '恢复失败不应切换探索实验')
})

test('执行包子页搜索重置分页、保留恢复和指令操作', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const preps = Array.from({ length: 12 }, (_, index) => {
    const number = String(index + 1).padStart(2, '0')
    return {
      id: 'pkg-' + number, traceName: 'exec-' + number, kind: 'experiment',
      target: 'skill', loop: 'gepa', status: 'ready', createdAt: '2026-12-01T01:00:00Z',
    }
  })
  const restored = []
  const agent = []
  const props = {
    preps,
    onRestore: (id) => restored.push(id),
    onAgent: (item) => agent.push(item.id),
  }
  let tree = await runtime.render(plugin.__test.ExecPackages, props, 3)
  const search = () => findRuntimeInput(tree, (node) => node.props['aria-label'] === '搜索执行包')
  const count = () => {
    let found = null
    walkRuntime(tree, (node) => {
      if (node.$$el && node.props['data-exec-count']) found = node
    })
    return found
  }
  assert.ok(search())
  assert.equal(count().props['data-exec-count'], '12/12')
  assert.ok(runtimeText(tree).includes('exec-01'))
  assert.ok(!runtimeText(tree).includes('exec-11'))

  findRuntimeButton(tree, '下一页').props.onClick()
  tree = await runtime.render(plugin.__test.ExecPackages, props, 3)
  assert.ok(runtimeText(tree).includes('第 2 / 2 页 · 共 12 条'))
  assert.ok(runtimeText(tree).includes('exec-11'))
  assert.ok(!runtimeText(tree).includes('exec-01'))

  setRuntimeValue(search(), 'exec-01 gepa')
  tree = await runtime.render(plugin.__test.ExecPackages, props, 3)
  assert.equal(count().props['data-exec-count'], '1/12')
  assert.ok(runtimeText(tree).includes('exec-01'))
  assert.ok(!runtimeText(tree).includes('exec-02'))
  assert.ok(!runtimeText(tree).includes('下一页'))
  findRuntimeButton(tree, '恢复').props.onClick()
  findRuntimeButton(tree, '指令').props.onClick()
  assert.deepEqual(restored, ['pkg-01'])
  assert.deepEqual(agent, ['pkg-01'])

  setRuntimeValue(search(), '不存在关键词')
  tree = await runtime.render(plugin.__test.ExecPackages, props, 3)
  assert.equal(count().props['data-exec-count'], '0/12')
  assert.ok(runtimeText(tree).includes('没有匹配的执行包；试试其他关键词。'))
  assert.equal(findRuntimeButton(tree, '恢复'), null)
  assert.equal(findRuntimeButton(tree, '指令'), null)

  setRuntimeValue(search(), '')
  tree = await runtime.render(plugin.__test.ExecPackages, props, 3)
  assert.equal(count().props['data-exec-count'], '12/12')
  assert.ok(runtimeText(tree).includes('exec-01'))
  assert.ok(!runtimeText(tree).includes('exec-11'), '清空搜索后回到第一页')
})

test('版本变化提示写明两份提交、恢复边界与不恢复旧运行状态', () => {
  const { plugin } = loadPlugin()
  const notice = plugin.__test.restoreVersionNotice
  assert.equal(notice(null), '这个执行包没有记录生成时的提交，无法判断版本是否变化。')
  assert.equal(notice({ baseRev: '', currentRev: 'new9876543210' }),
    '这个执行包没有记录生成时的提交，无法判断版本是否变化。')
  assert.equal(notice({ baseRev: 'old0123456789abcdef' }),
    '执行包基于提交 old012345678…；当前检出没有可核对的 Git 版本。')
  assert.equal(notice({ baseRev: 'old0123456789abcdef', currentRev: 'old0123456789abcdef' }), '')
  assert.equal(notice({ baseRev: 'old0123456789abcdef', currentRev: 'old0123456789abcdef', changed: false }), '')

  const changed = notice({
    baseRev: 'old0123456789abcdef0123456789abcdef01234567',
    currentRev: 'new9876543210abcdef9876543210abcdef98765432',
    changed: true,
  })
  assert.ok(changed.includes('版本已变化：执行包基于提交 old012345678…；当前检出 new987654321…。'))
  assert.ok(changed.includes('恢复的是当时保存的字段、文件范围、样本、参数与预算；'))
  assert.ok(changed.includes('不会恢复旧运行状态或会话。'))
  assert.ok(changed.includes('重新生成仍以提交 old012345678… 为初始基线。'))
})

test('探索实验恢复历史执行包时显示版本变化，版本一致不提示', async () => {
  const draft = {
    experimentName: '历史实验',
    target: 'skill', component: 'diagnose.routing_hints',
    goal: '问题：工程师找不到对应现象',
    scopeRegions: ['diagnose.routing_hints'],
    goalScope: ['diagnose.routing_hints'],
    scopeInclude: ['skills/diagnose/SKILL.md'],
    scopeExclude: ['skills/diagnose/references/old.md'],
    override: { params: { population: 7 }, budget: { target_runs: 9 } },
    maxSeconds: 3600, targetScore: 0.85,
    runId: 'run-old-123', sessionId: 'sess-old-456',
  }
  const version = {
    baseRev: 'old0123456789abcdef0123456789abcdef01234567',
    currentRev: 'new9876543210abcdef9876543210abcdef98765432',
    changed: true,
  }
  const exploreProps = {
    boot: BOOT, preps: [], list: { searches: [] },
    source: { root: '/repo', base: '/repo/.s2-replay/evolve' },
    prep: async (action) => action === 'explore-state'
      ? { ok: true, seedFiles: [], effective: { ok: true, params: { population: 7 }, budget: { target_runs: 9 } } }
      : { ok: true },
    initialDraft: draft,
    initialPackage: {
      id: 'prep-old', traceName: '历史实验',
      dir: '.s2-replay/evolve/workspace/prep/prep-old',
      task: '执行历史实验', version,
      runId: 'run-old-123', sessionId: 'sess-old-456',
    },
  }
  function restoreAlerts(tree) {
    const alerts = []
    walkRuntime(tree, (node) => {
      if (node.$$el && node.props['aria-label'] === '版本变化提示') alerts.push(node)
    })
    return alerts
  }
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  let tree = await runtime.render(plugin.__test.ExplorePanel, exploreProps, 6)
  let alerts = restoreAlerts(tree)
  assert.equal(alerts.length, 1, '版本变化的恢复执行包应显示提示')
  assert.equal(alerts[0].props['data-restore-version'], 'changed')
  let alertText = runtimeText(alerts[0])
  assert.ok(alertText.includes('版本已变化'))
  assert.ok(alertText.includes('old012345678') && alertText.includes('new987654321'))
  assert.ok(alertText.includes('字段、文件范围、样本、参数与预算'))
  assert.ok(alertText.includes('不会恢复旧运行状态或会话'))
  assert.ok(runtimeText(tree).includes('已恢复的执行包'))
  assert.ok(!runtimeText(tree).includes('run-old-123'), '旧运行身份不进入恢复后的页面')
  assert.ok(!runtimeText(tree).includes('sess-old-456'))

  const sameRuntime = makeStatefulRuntime()
  const { plugin: samePlugin } = loadPlugin({}, sameRuntime.React)
  const sameProps = Object.assign({}, exploreProps, {
    initialPackage: Object.assign({}, exploreProps.initialPackage, {
      id: 'prep-same',
      version: { baseRev: version.baseRev, currentRev: version.baseRev, changed: false },
    }),
  })
  tree = await sameRuntime.render(samePlugin.__test.ExplorePanel, sameProps, 6)
  assert.equal(restoreAlerts(tree).length, 0, '版本一致不显示变化提示')
  assert.ok(!runtimeText(tree).includes('版本已变化'))
  assert.ok(runtimeText(tree).includes('已恢复的执行包'))

  const unverifiedRuntime = makeStatefulRuntime()
  const { plugin: unverifiedPlugin } = loadPlugin({}, unverifiedRuntime.React)
  const unverifiedProps = Object.assign({}, exploreProps, {
    initialPackage: Object.assign({}, exploreProps.initialPackage, {
      id: 'prep-unverified',
      version: { baseRev: version.baseRev, currentRev: '', changed: true },
    }),
  })
  tree = await unverifiedRuntime.render(unverifiedPlugin.__test.ExplorePanel, unverifiedProps, 6)
  alerts = restoreAlerts(tree)
  assert.equal(alerts.length, 1)
  assert.equal(alerts[0].props['data-restore-version'], 'unverified')
  assert.ok(runtimeText(alerts[0]).includes('执行包基于提交 old012345678…；当前检出没有可核对的 Git 版本。'))
})

test('探索实验从执行包子页恢复时显示版本提示，新建与生成入口保持可用', async () => {
  const runtime = makeStatefulRuntime()
  const { plugin } = loadPlugin({}, runtime.React)
  const draft = {
    experimentName: '旧包名称', target: 'skill', component: 'diagnose.routing_hints',
    goal: '问题：工程师找不到对应现象',
    scopeRegions: ['diagnose.routing_hints'],
    goalScope: ['diagnose.routing_hints'],
    scopeInclude: ['skills/diagnose/SKILL.md'],
    scopeExclude: ['skills/diagnose/references/old.md'],
    override: { params: { population: 7 }, budget: { target_runs: 9 } },
    maxSeconds: 3600, targetScore: 0.85,
  }
  const version = {
    baseRev: 'old0123456789abcdef0123456789abcdef01234567',
    currentRev: 'new9876543210abcdef9876543210abcdef98765432',
    changed: true,
  }
  const calls = []
  const props = {
    boot: BOOT, source: {}, list: { searches: [] },
    preps: [{ id: 'prep-old', traceName: '历史实验', kind: 'experiment', target: 'skill', loop: 'gepa', status: 'ready' }],
    prep: async (action, payload) => {
      calls.push({ action, payload })
      if (action === 'explore-state') {
        return { ok: true, seedFiles: [], effective: { ok: true, params: { population: 7 }, budget: { target_runs: 9 } } }
      }
      if (action === 'prep-load') {
        return {
          ok: true, draft,
          package: {
            id: 'prep-old', traceName: '历史实验',
            dir: '.s2-replay/evolve/workspace/prep/prep-old',
            task: '执行历史实验', version,
          },
          prep: { traceName: '历史实验' },
        }
      }
      return { ok: true }
    },
  }
  let tree = await runtime.render(plugin.__test.ExplorePanel, props, 5)
  assert.ok(runtimeText(tree).includes('实验设置'))
  findRuntimeButton(tree, '执行包 1').props.onClick()
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 5)
  assert.ok(runtimeText(tree).includes('本地执行包'))
  const restoreButton = findRuntimeButton(tree, '恢复')
  assert.ok(restoreButton)
  restoreButton.props.onClick()
  tree = await runtime.render(plugin.__test.ExplorePanel, props, 6)
  const text = runtimeText(tree)
  assert.ok(text.includes('已恢复的执行包'))
  let alert = null
  walkRuntime(tree, (node) => {
    if (node.$$el && node.props['aria-label'] === '版本变化提示') alert = node
  })
  assert.ok(alert, '从执行包子页恢复也要显示版本提示')
  assert.equal(alert.props['data-restore-version'], 'changed')
  assert.ok(runtimeText(alert).includes('版本已变化'))
  assert.ok(text.includes('开始实验'))
  assert.ok(findRuntimeButton(tree, '开始实验'), '恢复后仍可从当前草稿开始新实验')
  assert.ok(findRuntimeButton(tree, '生成执行包'))
  assert.ok(findRuntimeButton(tree, '执行包 1'), '执行包入口仍可回到列表')
})

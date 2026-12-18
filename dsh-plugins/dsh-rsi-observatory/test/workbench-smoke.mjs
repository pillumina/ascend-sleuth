// 工作台端到端冒烟：不启浏览器，用最小 React 替身跑真实客户端组件，
// 经 dev/serve.mjs 的 RPC 读真实运行数据，并按按钮/输入的 on* 处理器模拟交互。
//
// 跑法（先起 dev 替身）：
//   node dsh-plugins/dsh-rsi-observatory/dev/serve.mjs --port 8777
//   node dsh-plugins/dsh-rsi-observatory/test/workbench-smoke.mjs --base-url http://127.0.0.1:8777
//
// 它不证明排版与真实浏览器事件；证明的是四个一级入口的首屏、真实数据、
// 关键点击路径与「新建对话并填入指令」的服务调用。

import { readFileSync, unlinkSync, appendFileSync } from 'node:fs'
import path from 'node:path'
import vm from 'node:vm'

const option = (name, fallback) => {
  const index = process.argv.indexOf(name)
  return index >= 0 && process.argv[index + 1] ? process.argv[index + 1] : fallback
}

const BASE_URL = option('--base-url', 'http://127.0.0.1:8777').replace(/\/+$/, '')
const ROOT = option('--root', process.cwd())

const failures = []
let passed = 0
function check(ok, label, detail) {
  if (ok) {
    passed += 1
    process.stdout.write('  ok   ' + label + '\n')
    return
  }
  failures.push(label + (detail ? ' —— ' + detail : ''))
  process.stdout.write('  FAIL ' + label + (detail ? ' —— ' + detail : '') + '\n')
}
function section(title) { process.stdout.write('\n' + title + '\n') }
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

// ---- 最小 React 替身：组件按位置分槽，hooks 与 effect 依赖按槽保存 ----------

function makeRuntime() {
  const components = new Map()
  let counters = new Map()
  let currentStore = null
  let dirty = false

  function storeFor(key) {
    if (!components.has(key)) components.set(key, { hooks: [], deps: [], effects: [], cursor: 0 })
    return components.get(key)
  }

  function begin(key) {
    currentStore = storeFor(key)
    currentStore.cursor = 0
  }

  function slot() {
    return currentStore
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
      const store = slot()
      const index = store.cursor++
      if (!(index in store.hooks)) {
        store.hooks[index] = typeof initial === 'function' ? initial() : initial
      }
      return [store.hooks[index], (next) => {
        store.hooks[index] = typeof next === 'function' ? next(store.hooks[index]) : next
        dirty = true
      }]
    },
    useMemo(fn) {
      const store = slot()
      const index = store.cursor++
      if (!(index in store.hooks)) store.hooks[index] = fn()
      return store.hooks[index]
    },
    useEffect(fn, deps) {
      const store = slot()
      const index = store.cursor++
      const prev = store.deps[index]
      const same = prev && Array.isArray(deps) && deps.length === prev.length
        && deps.every((item, offset) => Object.is(item, prev[offset]))
      if (same) return
      store.deps[index] = deps
      store.effects.push(fn)
    },
    useCallback(fn, deps) {
      const store = slot()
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
      for (const fn of queue) {
        const cleanup = fn()
        if (typeof cleanup === 'function') store.cleanups = [cleanup]
      }
    }
  }

  async function render(component, props, rounds = 5) {
    let tree = null
    for (let round = 0; round < rounds; round += 1) {
      counters = new Map()
      dirty = false
      begin('Page:0')
      tree = component(props)
      currentStore = null
      runEffects()
      await delay(round === 0 ? 1800 : 700)
    }
    counters = new Map()
    dirty = false
    begin('Page:0')
    tree = component(props)
    currentStore = null
    return tree
  }

  return { React, render }
}

// ---- 加载客户端并捕获 main 组件 --------------------------------------------

function loadClient(services) {
  const source = readFileSync(new URL('../lib/client.js', import.meta.url), 'utf8')
  let definition = null
  const documentStub = {
    head: { appendChild() {} },
    createElement() { return { dataset: {}, textContent: '', remove() {}, setAttribute() {} } },
  }
  const context = vm.createContext({
    window: { __ModuleLoader__: { load(value) { definition = value } } },
    document: documentStub,
    navigator: { clipboard: { writeText() { return Promise.resolve() } } },
    console,
    setInterval() { return 1 },
    clearInterval() {},
  })
  vm.runInContext(source, context, { filename: 'client.js' })
  const runtime = makeRuntime()
  const plugin = definition.factory(() => runtime.React)
  const registered = {}
  const slots = {
    inject(name, register) { registered[name] = register(); return () => {} },
    register(meta, component) { return { meta, component } },
  }
  plugin.apply({
    get(name) {
      if (name === 'slots') return slots
      return services[name]
    },
    effect(fn) { const dispose = fn(); return () => { if (typeof dispose === 'function') dispose() } },
  })
  return { plugin, Page: registered.main.component, render: runtime.render }
}

// ---- DOM 行走与交互 --------------------------------------------------------

function walk(node, visit) {
  if (node === null || node === undefined) return
  if (Array.isArray(node)) { node.forEach((item) => walk(item, visit)); return }
  if (typeof node === 'string' || typeof node === 'number') return
  if (!node.$$el && !node.props) return
  visit(node)
  walk(node.props && node.props.children, visit)
}

function textOf(node) {
  if (node === null || node === undefined) return ''
  if (Array.isArray(node)) return node.map(textOf).join(' ')
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (node.$$el) {
    if (node.type === 'input' || node.type === 'textarea') {
      return node.props.value === undefined ? '' : String(node.props.value)
    }
    if (node.type === 'select') {
      return String(node.props.value === undefined ? '' : node.props.value)
        + ' ' + textOf(node.props.children)
    }
    return textOf(node.props.children)
  }
  return ''
}

function findButton(tree, text) {
  let found = null
  walk(tree, (node) => {
    if (found || !node.$$el) return
    if (node.type !== 'button' && !(node.props && node.props.role === 'button')) return
    if (textOf(node).indexOf(text) >= 0) found = node
  })
  return found
}

function findAllButtons(tree, text) {
  const found = []
  walk(tree, (node) => {
    if (!node.$$el) return
    if (node.type !== 'button' && !(node.props && node.props.role === 'button')) return
    if (textOf(node).indexOf(text) >= 0) found.push(node)
  })
  return found
}

function findInput(tree, predicate) {
  let found = null
  walk(tree, (node) => {
    if (found || !node.$$el) return
    if ((node.type === 'input' || node.type === 'textarea' || node.type === 'select') && predicate(node)) {
      found = node
    }
  })
  return found
}

function findAllInputs(tree, predicate) {
  const found = []
  walk(tree, (node) => {
    if (!node.$$el) return
    if ((node.type === 'input' || node.type === 'textarea' || node.type === 'select')
      && predicate(node)) found.push(node)
  })
  return found
}

function setValue(node, value) {
  if (!node || typeof node.props.onChange !== 'function') return false
  node.props.onChange({ target: { value } })
  return true
}

function findVersionButton(tree) {
  let last = null
  walk(tree, (node) => {
    if (node.$$el && node.type === 'button'
      && String((node.props && node.props.className) || '').indexOf('rsi-tree-btn') >= 0) {
      last = node
    }
  })
  return last
}

function click(node) {
  if (!node || typeof node.props.onClick !== 'function') return false
  node.props.onClick({ preventDefault() {}, stopPropagation() {} })
  return true
}

function setChecked(node, checked) {
  if (!node || typeof node.props.onChange !== 'function') return false
  node.props.onChange({ target: { checked } })
  return true
}

async function main() {
  const serviceCalls = []
  const rpcCalls = []
  const services = {
    connection: {
      rpc: {
        call: async (channel, endpoint, payload) => {
          const url = BASE_URL + channel + '/' + endpoint
          const response = await fetch(url, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              type: 'client-request', rpcId: String(Date.now()), method: endpoint,
              payload: payload === undefined ? {} : payload,
            }),
          })
          const body = await response.json()
          rpcCalls.push({ endpoint, payload })
          if (process.argv.includes('--debug')) {
            process.stdout.write('DEBUG rpc ' + endpoint + ' ' + JSON.stringify(payload).slice(0, 80)
              + ' -> ' + JSON.stringify(body.result).slice(0, 120) + '\n')
          }
          return body.result
        },
      },
    },
    uiWorkspace: {
      startSession(id, options) { serviceCalls.push({ type: 'session', id, prompt: options.prompt }) },
    },
    workspaces: {
      list: { getSnapshot() { return { items: [{ workspaceId: 'dev', path: ROOT }] } } },
    },
  }
  const loaded = loadClient(services)
  const { Page } = loaded

  async function rpc(endpoint, payload) {
    const result = await services.connection.rpc.call('/rsi-observatory', endpoint, payload || {})
    if (!result || result.ok === false) {
      throw new Error(endpoint + ': ' + JSON.stringify(result))
    }
    return result.value
  }
  const proposalsPayload = await rpc('rsi-proposals', { sessionId: '' })
  const prepsPayload = await rpc('rsi-prep', { sessionId: '', action: 'preps', payload: {} })
  const tracesPayload = await rpc('rsi-prep', { sessionId: '', action: 'traces', payload: {} })
  const bootPayload = await rpc('rsi-prep', { sessionId: '', action: 'bootstrap', payload: {} })
  const proposals = proposalsPayload.proposals || []
  const testProposal = proposals.find((item) => item.versionCount > 1 && item.hasCandidate)
    || proposals.find((item) => item.hasCandidate) || proposals[0]
  const testPrep = (prepsPayload.preps || []).find((item) => item.traceName && item.traceName !== item.id)
  const testTrace = (tracesPayload.traces || [])[0]
  const evaluationSamples = (bootPayload.samples || []).filter((item) => item.purpose === 'evaluation')
  const testSample = evaluationSamples.find((item) => item.status === 'active') || evaluationSamples[0]
  if (!testProposal) throw new Error('运行时没有提案，无法验收提案管理与验证实验')
  if (!testTrace) throw new Error('运行时没有 Trace，无法验收归因分析')
  if (!testPrep) throw new Error('运行时没有带短名的执行包，无法验收探索实验')
  if (!testSample) throw new Error('运行时没有评估样本，无法验收验证实验')

  async function draw(rounds) {
    return loaded.render(Page, { sessionId: '' }, rounds)
  }

  section('顶部导航与探索实验')
  let tree = await draw()
  if (process.argv.includes('--debug')) {
    process.stdout.write('DEBUG explore text: ' + textOf(tree).slice(0, 1200) + '\n')
  }
  for (const label of ['实验', '实验监控', '提案与交付', '分析', '资源']) {
    check(textOf(tree).indexOf(label) >= 0, '顶部有 ' + label)
  }
  check(textOf(tree).indexOf('新建探索实验') >= 0, '实验首页有新建探索入口')
  check(textOf(tree).indexOf('实验监控') >= 0, '实验首页有独立监控入口')
  const monitorTab = findButton(tree, '实验监控')
  check(click(monitorTab), '切到实验监控')
  tree = await draw(8)
  check(textOf(tree).indexOf('Candidate Tree') >= 0, '实验监控显示候选树')
  check(textOf(tree).indexOf('seed') >= 0 && textOf(tree).indexOf('c1') >= 0,
    '候选树列出初始版本与派生候选')
  check(textOf(tree).indexOf('评估完成') >= 0, '实验监控显示逐次执行事件')
  check(textOf(tree).indexOf('等待评估结果') >= 0, '实验监控显示运行状态')
  const backExperiments = findButton(tree, '实验')
  check(click(backExperiments), '从实验监控回到实验')
  tree = await draw()
  let exploreNav = findButton(tree, '新建与探索')
  check(click(exploreNav), '切到新建与探索')
  tree = await draw()

  section('探索实验：首次加载后直接生成')
  const exploreRegion = findInput(tree, (node) => node.type === 'input'
    && node.props.type === 'checkbox'
    && node.props['aria-label'] === '选择修改范围 diagnose.routing_hints')
  const exploreLoop = findInput(tree, (node) => node.type === 'select'
    && node.props['aria-label'] === '搜索算法')
  const exploreRecipe = findInput(tree, (node) => node.type === 'select'
    && node.props['aria-label'] === '运行配方')
  check(Boolean(exploreRegion), '首屏有修改范围')
  check(Boolean(exploreLoop) && exploreLoop.props.value === 'gepa',
    '异步加载配置后采用默认搜索循环')
  check(Boolean(exploreRecipe) && exploreRecipe.props.value === 'gepa-default',
     '异步加载配置后采用默认搜索配方')
  if (exploreRegion) setChecked(exploreRegion, true)
  tree = await draw()
  const exploreSample = findInput(tree, (node) => node.type === 'input'
    && node.props.type === 'checkbox' && node.props['aria-label'] === '选择样本 ' + testSample.id)
  check(Boolean(exploreSample), '首次加载后可选评估样本')
  if (exploreSample) setChecked(exploreSample, true)
  tree = await draw()
  const exploreSeed = findInput(tree, (node) => node.type === 'textarea'
    && node.props['aria-label'] === '初始版本')
  check(Boolean(exploreSeed), '首屏有初始版本输入')
  if (exploreSeed) setValue(exploreSeed, '首次加载后的初始正文')
  tree = await draw()
  const generateExplore = findButton(tree, '生成执行包')
  check(Boolean(generateExplore), '有生成执行包按钮')
  if (generateExplore) click(generateExplore)
  tree = await draw(8)
  check(textOf(tree).indexOf('执行包已生成') >= 0, '首次加载后直接生成成功')
  const startExplore = findButton(tree, '新建对话并填入指令')
  check(click(startExplore), '探索生成后直接新建对话，无需切到执行包列表')
  check(serviceCalls.some((call) => call.type === 'session'
    && call.prompt.includes('执行受控实验')
    && call.prompt.includes('experiment arms init')
    && call.prompt.includes('workspace/prep/')), '探索对话填入执行包路径和完整任务')
  const exploreGenerate = rpcCalls.filter((call) => call.endpoint === 'rsi-prep'
    && call.payload && call.payload.action === 'generate').slice(-1)[0]
  check(Boolean(exploreGenerate), '记录了探索生成请求')
  if (exploreGenerate) {
    const draft = exploreGenerate.payload.payload.draft
    check(draft.loop === 'gepa' && draft.recipe === 'gepa-default',
      '生成请求带默认算法', JSON.stringify({ loop: draft.loop, recipe: draft.recipe }))
    check(Array.isArray(draft.samples.eval) && draft.samples.eval.includes(testSample.id),
      '生成请求带评估样本')
    check(draft.seed && draft.seed.text === '首次加载后的初始正文',
      '生成请求带初始正文')
  }

  section('探索实验：执行包与配置')
  let packagesTab = findButton(tree, '执行包')
  check(click(packagesTab), '切到执行包')
  tree = await draw()
  check(textOf(tree).indexOf(testPrep.traceName) >= 0, '执行包列表显示可读 Trace 短名')
  check(textOf(tree).indexOf('恢复') >= 0, '执行包有恢复入口')
  let configTab = findButton(tree, '配置管理')
  check(click(configTab), '切到配置管理')
  tree = await draw()
  check(textOf(tree).indexOf('全局配置') >= 0, '配置管理区分全局配置')
  check(textOf(tree).indexOf('本次实验配置') < 0, '配置管理仅保留全局配置')
  check(textOf(tree).indexOf('evolution') >= 0 || textOf(tree).indexOf('schema') >= 0,
    '配置字段来自真实 YAML')

  section('归因分析')
  let attributionTab = findButton(tree, 'Trace 归因')
  check(click(attributionTab), '切到 Trace 归因')
  tree = await draw()
  check(textOf(tree).indexOf(testTrace.id) >= 0, '列出真实 Trace')
  check(textOf(tree).indexOf('历史归因结果') >= 0, '显示历史归因入口')
  check(textOf(tree).indexOf('Agent 推断，需要人复核') >= 0 || textOf(tree).indexOf('Trace 里记录的归因') >= 0,
    '历史归因带可信程度')
  check(textOf(tree).indexOf('第 1 / 3 页 · 共 11 条') >= 0, 'Trace 列表每页 5 条并显示总数')
  let traceBoxes = findAllInputs(tree, node => node.props.type === 'checkbox')
  check(traceBoxes.length === 5, 'Trace 第一页只显示 5 条')
  setChecked(traceBoxes[1], true)
  tree = await draw()
  click(findButton(tree, '下一页'))
  tree = await draw()
  traceBoxes = findAllInputs(tree, node => node.props.type === 'checkbox')
  setChecked(traceBoxes[0], true)
  tree = await draw()
  click(findButton(tree, '下一页'))
  tree = await draw()
  check(textOf(tree).indexOf('第 3 / 3 页 · 共 11 条') >= 0, 'Trace 第三页显示 1 条')
  traceBoxes = findAllInputs(tree, node => node.props.type === 'checkbox')
  check(traceBoxes.length === 1, 'Trace 末页只有 1 条')
  setChecked(traceBoxes[0], true)
  tree = await draw()
  check(textOf(tree).indexOf('已选 3 条（全部页面）') >= 0, '翻页保留勾选并显示全部页面总数')
  unlinkSync(path.join(ROOT, 'traces', 'smoke-trace-10.yaml'))
  appendFileSync(path.join(ROOT, 'traces', 'smoke-trace.yaml'), '\n# refreshed\n')
  click(findButton(tree, '刷新 Trace'))
  tree = await draw()
  check(textOf(tree).indexOf('已删除的 Trace：smoke-trace-10') >= 0, '刷新后提示已删除的 Trace')
  check(textOf(tree).indexOf('摘要变化的 Trace：smoke-trace') >= 0, '刷新后提示摘要变化的 Trace')
  check(textOf(tree).indexOf('重新确认版本') >= 0, '刷新后要求重新确认版本')
  check(textOf(tree).indexOf('已选 1 条（全部页面）') >= 0, '刷新后保留未变化的选择')
  check(textOf(tree).indexOf('第 2 / 2 页 · 共 10 条') >= 0, '刷新后页码回落到有效页')
  const suggestionButtons = findAllButtons(tree, '按建议创建探索实验')
  check(suggestionButtons.length >= 2, '两条归因建议各有探索入口')
  click(suggestionButtons[1])
  tree = await draw()
  const suggestedRegion = findInput(tree, node => node.type === 'input'
    && node.props.type === 'checkbox'
    && node.props['aria-label'] === '选择修改范围 diagnose.verification_checklist')
  const suggestedTarget = findInput(tree, node => node.props['aria-label'] === '优化对象')
  const suggestedSeed = findInput(tree, node => node.props['aria-label'] === '初始版本')
  check(Boolean(suggestedTarget) && suggestedTarget.props.value === 'skill', '归因建议带入目标')
  check(Boolean(suggestedRegion) && suggestedRegion.props.checked === true,
    '归因建议带入对应修改范围')
  check(Boolean(suggestedSeed) && String(suggestedSeed.props.value).includes('路由提示与追问顺序'),
    '归因建议读取对应初始版本')
  check(textOf(tree).indexOf('来自归因建议') >= 0, '探索表单标明归因来源')
  check(textOf(tree).indexOf('Trace 只作归因证据') >= 0, 'Trace 不会自动成为评估样本')

  section('提案管理')
  let proposalTab = findButton(tree, '提案与交付')
  check(click(proposalTab), '切到提案与交付')
  tree = await draw()
  check(textOf(tree).indexOf('提案一览') >= 0, '有提案一览')
  check(textOf(tree).indexOf(testProposal.name) >= 0, '列出真实提案')
  const proposalRow = findButton(tree, testProposal.name)
  check(click(proposalRow), '打开提案详情')
  tree = await draw()
  const listTab = findButton(tree, '提案一览')
  check(click(listTab), '回到提案一览查看版本')
  tree = await draw()
  check(textOf(tree).indexOf('版本按记录顺序编号') >= 0, '版本树声明不推断父子关系')
  check(textOf(tree).indexOf('v1') >= 0, '显示版本节点')
  if (testProposal.versionCount > 1) {
    check(textOf(tree).indexOf('v2') >= 0, '显示第二个记录版本')
  }
  const versionNode = findVersionButton(tree)
  check(click(versionNode), '点击版本节点进入对比')
  tree = await draw()
  check(textOf(tree).indexOf('Baseline（提案原始版本）') >= 0, '对比默认 Baseline')
  check(textOf(tree).indexOf('这是记录里的 Baseline→当前版本补丁') >= 0
    || textOf(tree).indexOf('由记录里的候选正文计算出的差异') >= 0, '显示记录补丁')
  check(textOf(tree).indexOf('--- a/') >= 0 || textOf(tree).indexOf('@@') >= 0,
    '补丁含文件头或 hunk')
  const detailTab = findButton(tree, '提案详情')
  check(click(detailTab), '切到提案详情')
  tree = await draw()
  check(textOf(tree).indexOf('Summary') >= 0 || textOf(tree).indexOf('Unnamed') >= 0,
    '提案详情有 Summary')
  check(textOf(tree).indexOf('未记录') >= 0, '缺失字段标未记录')
  check(click(findButton(tree, '创建 PR')), '从详情创建 PR 任务')
  tree = await draw()
  const prTarget = findInput(tree, node => node.props['aria-label'] === '目标仓库')
  check(prTarget && prTarget.props.value === 'https://git.example.com/team/project.git', '本地自动检测任意平台目标仓库')
  const prRemote = findInput(tree, node => node.props['aria-label'] === '目标远端')
  check(Boolean(prRemote) && textOf(prRemote).includes('company'), '目标列表包含当前仓库其他远端')
  if (prRemote) setValue(prRemote, 'company')
  tree = await draw()
  check(findInput(tree, node => node.props['aria-label'] === '目标分支').props.value === 'trunk', '切换远端自动带入对应默认分支')
  check(click(findButton(tree, '生成 PR 指令')), '无需填写标题正文生成 PR 指令')
  tree = await draw()
  check(textOf(tree).includes('PR 任务已生成') && textOf(tree).includes('新建对话并填入指令'), '真实准备桥返回新对话与复制指令入口')
  check(textOf(tree).includes('https://git.company.example/team/project.git'), '指令提交到选中的其他远端')

  check(click(findButton(tree, '派生新提案')), '从提案详情派生新提案')
  tree = await draw()
  const derivedRequirement = findInput(tree, (node) => node.props['aria-label'] === '改动要求')
  check(derivedRequirement && derivedRequirement.props.value === '' && textOf(tree).includes('补充要求（选填）'), '派生提案无需填写改动要求')
  check(!findInput(tree, (node) => node.props['aria-label'] === '提案修改范围'), '派生提案自动沿用修改范围')
  check(click(findButton(tree, '生成提案任务')), '留空要求生成派生任务')
  tree = await draw(8)
  check(textOf(tree).includes('父提案快照：') && textOf(tree).includes('previous.json'), '派生任务指令引用父提案完整快照')

  const generateTab = findButton(tree, '生成提案')
  check(click(generateTab), '切到生成提案')
  tree = await draw()
  check(textOf(tree).includes('从搜索候选生成'), '生成提案默认提供候选来源')
  const proposalSource = findInput(tree, (node) => node.props['aria-label'] === '提案来源')
  check(Boolean(proposalSource), '可切换到手工提出改动')
  if (proposalSource) setValue(proposalSource, 'manual')
  tree = await draw()
  const nameInput = findInput(tree, (node) => node.type === 'input'
    && node.props['aria-label'] === 'Proposal 名称')
  const requirementInput = findInput(tree, (node) => node.type === 'textarea'
    && node.props['aria-label'] === '改动要求')
  const regionSelect = findInput(tree, (node) => node.type === 'select'
    && node.props['aria-label'] === '提案修改范围')
  check(Boolean(nameInput && requirementInput && regionSelect), '生成提案表单齐全')
  if (nameInput) setValue(nameInput, 'smoke-proposal-' + Date.now())
  if (requirementInput) setValue(requirementInput, '冒烟：把路由提示按现象分组')
  if (regionSelect) setValue(regionSelect, 'diagnose.routing_hints')
  tree = await draw()
  const createProposal = findButton(tree, '生成提案任务')
  check(Boolean(createProposal), '有生成提案任务按钮')
  if (createProposal) click(createProposal)
  tree = await draw(8)
  check(textOf(tree).indexOf('查看完整指令') >= 0, '提案任务给出完整指令')

  section('验证实验')
  let experimentsTab = findButton(tree, '实验')
  check(click(experimentsTab), '回到实验')
  tree = await draw()
  let validationTab = findButton(tree, '运行与验证')
  check(click(validationTab), '切到运行与验证')
  tree = await draw()
  check(textOf(tree).indexOf('选择已有 Proposal') >= 0, '从已有 Proposal 选择')
  check(textOf(tree).indexOf('评分与约束') >= 0, '显示评分机制')
  check(textOf(tree).indexOf('硬约束') >= 0, '显示约束')
  check(textOf(tree).indexOf('不配置随机种子或搜索算法') >= 0, '不要求 Seed 与搜索算法')
  const proposalSelect = findInput(tree, (node) => node.type === 'select'
    && node.props['aria-label'] === '选择已有 Proposal')
  check(Boolean(proposalSelect), '提案下拉包含真实提案')
  if (proposalSelect) {
    setValue(proposalSelect, testProposal.proposalId)
    tree = await draw()
    const sampleBox = findInput(tree, (node) => node.type === 'input'
      && node.props.type === 'checkbox' && node.props['aria-label'] === '选择样本 ' + testSample.id)
    check(Boolean(sampleBox), '有评估样本可选')
    if (sampleBox) setChecked(sampleBox, true)
    tree = await draw()
    const idInput = findInput(tree, (node) => node.type === 'input'
      && node.props['aria-label'] === '执行包 id')
    if (process.argv.includes('--debug')) {
      process.stdout.write('DEBUG idInput ' + Boolean(idInput) + ' value=' + (idInput && idInput.props.value) + '\n')
    }
    if (idInput) setValue(idInput, 'smoke-validation-' + Date.now())
    tree = await draw()
    const generateButton = findButton(tree, '生成验证执行包')
    check(Boolean(generateButton), '有生成验证执行包按钮')
    if (generateButton) click(generateButton)
    tree = await draw(10)
    check(textOf(tree).indexOf('执行包已生成') >= 0, '生成验证执行包')
    const start = findButton(tree, '新建对话并填入指令')
    check(Boolean(start), '有新建对话入口')
    if (start) click(start)
    await delay(100)
    check(serviceCalls.some((call) => call.type === 'session'
      && String(call.prompt).indexOf('experiment flow') >= 0), '新建对话填入验证指令')
  }

  section('实验记录、证据与对比')
  let recordsTab = findButton(tree, '实验记录')
  check(Boolean(recordsTab), '验证实验有实验记录入口')
  if (recordsTab) click(recordsTab)
  tree = await draw()
  check(textOf(tree).indexOf('按 eventId 定位') >= 0, '记录按 eventId 定位')
  const recordButton = findButton(tree, '冒烟验证 A')
  check(Boolean(recordButton), '记录列表有验证记录')
  if (recordButton) click(recordButton)
  tree = await draw(8)
  check(textOf(tree).indexOf('预期：路由命中提升') >= 0, '详情展示提案预期')
  check(textOf(tree).indexOf('判定：通过') >= 0, '详情展示已有判定')
  check(textOf(tree).indexOf('评分定义') >= 0, '详情展示评分定义')
  const sampleButton = findButton(tree, '查看样本')
  check(Boolean(sampleButton), '详情有样本入口')
  if (sampleButton) click(sampleButton)
  tree = await draw(6)
  check(textOf(tree).indexOf('当前内容摘要') >= 0, '样本显示当前内容摘要')
  check(textOf(tree).indexOf('实验时内容摘要') >= 0, '样本区分实验时摘要')
  const judgeButton = findButton(tree, '按摘要校验并查看判定文件')
  check(Boolean(judgeButton), '详情有判定文件入口')
  if (judgeButton) click(judgeButton)
  tree = await draw(6)
  check(textOf(tree).indexOf('摘要一致') >= 0, '判定文件按摘要校验后预览')
  const backButton = findButton(tree, '返回实验记录')
  if (backButton) click(backButton)
  tree = await draw()
  const compareTab = findButton(tree, '实验对比')
  check(Boolean(compareTab), '验证实验有实验对比入口')
  if (compareTab) click(compareTab)
  tree = await draw(8)
  check(textOf(tree).indexOf('可比性结论') >= 0, '对比先给可比性结论')
  check(textOf(tree).indexOf('统计判断') >= 0, '对比展示统计判断')
  const paretoTab = findButton(tree, '帕累托（多实验）')
  check(Boolean(paretoTab), '对比内有帕累托模式')
  if (paretoTab) click(paretoTab)
  tree = await draw(6)
  const boxes = findAllInputs(tree, (node) => node.type === 'input'
    && node.props.type === 'checkbox'
    && String(node.props['aria-label'] || '').indexOf('选择帕累托记录 ') === 0
    && !node.props.disabled)
  for (const box of boxes.slice(0, 20)) setChecked(box, true)
  tree = await draw(10)
  check(textOf(tree).indexOf('跨实验帕累托前沿') >= 0, '帕累托模式展示前沿')
  check(textOf(tree).indexOf('越高越好') >= 0 || textOf(tree).indexOf('越低越好') >= 0,
    '帕累托展示指标方向')
  check(textOf(tree).indexOf('未进入前沿的记录') >= 0
    || textOf(tree).indexOf('没有可进入前沿') >= 0, '帕累托展示排除项')

  section('资源管理')
  let resourcesTab = findButton(tree, '资源')
  check(click(resourcesTab), '切到资源')
  tree = await draw()
  check(textOf(tree).indexOf('样本') >= 0, '资源管理列出样本')
  check(textOf(tree).indexOf('算法') >= 0, '资源管理列出算法')
  check(textOf(tree).indexOf('本地执行包') >= 0, '资源管理列出执行包')

  process.stdout.write('\n' + String(passed) + ' passed, ' + String(failures.length) + ' failed\n')
  if (failures.length) {
    for (const item of failures) process.stdout.write('  FAIL ' + item + '\n')
    process.exitCode = 1
  }
}

main().catch((error) => {
  console.error(error)
  process.exitCode = 1
})

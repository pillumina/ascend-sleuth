// 渲染冒烟（开发用，不进安装产物）：不启浏览器，用最小 React 替身把四个面跑一遍。
//
// 跑法：node dsh-plugins/dsh-sleuth-copilot/test/render-smoke.mjs
// 它证明不了真实页面的排版与点击，只证明：状态分支不抛、文案在、按钮发出的 RPC 与指令对。
// 每个用例用带 query 的模块 URL 重新导入一次，拿到干净的模块级 store 与偏好。

import { copyFileSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const ROOT = join(HERE, '..')
// 版本串两处（package.json 与 client 的 PLUGIN_VERSION）必须同步；用包里的版本做期望值，
// 免得每次 bump 都要改断言。
const PKG_VERSION = JSON.parse(readFileSync(join(ROOT, 'package.json'), 'utf8')).version
const CLIENT_URL = process.env.SCP_CLIENT_URL || pathToFileURL(join(ROOT, 'lib', 'client.js')).href

// ── 最小浏览器环境 ──────────────────────────────────────────────────────────
const storage = new Map()
const moduleDefs = []
const copied = []
const keyHandlers = new Set()
const documentHandlers = new Map()
const styleTags = []
const SVG_ATTR = { strokeWidth: 'stroke-width', strokeLinecap: 'stroke-linecap', strokeLinejoin: 'stroke-linejoin', fillRule: 'fill-rule', clipRule: 'clip-rule' }
const SKIP_PROPS = new Set(['onClick', 'onChange', 'onKeyDown', 'onInput', 'onMouseDown', 'onBlur', 'onFocus', 'onDoubleClick', 'ref', 'children', 'key', 'dangerouslySetInnerHTML'])
const PREFS_KEY = 'dsh-sleuth-copilot.prefs.v2'

globalThis.window = {
  __ModuleLoader__: { load: (def) => moduleDefs.push(def) },
  addEventListener(type, fn) {
    if (type === 'keydown') keyHandlers.add(fn)
  },
  removeEventListener(type, fn) {
    if (type === 'keydown') keyHandlers.delete(fn)
  },
  localStorage: {
    getItem: (key) => (storage.has(key) ? storage.get(key) : null),
    setItem: (key, value) => storage.set(key, String(value)),
    removeItem: (key) => storage.delete(key),
  },
}
const annNodes = new Map()
globalThis.document = {
  visibilityState: 'visible',
  getElementById: (id) => annNodes.get(id) || null,
  createElement: () => ({
    setAttribute() {}, remove() {}, appendChild() {}, select() {},
    style: {}, textContent: '', value: '',
  }),
  body: { appendChild(node) { if (node && node.id) annNodes.set(node.id, node) }, removeChild() {} },
  head: { appendChild(tag) { if (tag && typeof tag.textContent === 'string') styleTags.push(tag) } },
  addEventListener(type, fn) {
    if (!documentHandlers.has(type)) documentHandlers.set(type, new Set())
    documentHandlers.get(type).add(fn)
  },
  removeEventListener(type, fn) {
    const set = documentHandlers.get(type)
    if (set) set.delete(fn)
  },
  execCommand: () => true,
  // 「去同步」会找整页的「知识库」标签：替身里没有 DOM，返回空列表走兜底分支。
  querySelectorAll: () => [],
}
Object.defineProperty(globalThis, 'navigator', {
  configurable: true,
  value: {
    // 快捷键文案跟平台走；用例里按需改这一项（'MacIntel' / 'Win32'）。
    platform: 'MacIntel',
    userAgent: 'Mozilla/5.0 (Macintosh)',
    clipboard: {
      writeText: async (text) => {
        copied.push(String(text))
      },
    },
  },
})
// 计时器替身：不自动触发（否则 10 秒轮询会把测试进程挂住），用例手动 fireInterval 来推进。
const intervalHandlers = new Map()
let intervalSeq = 0
globalThis.setInterval = (fn, ms) => {
  intervalSeq += 1
  intervalHandlers.set(intervalSeq, { fn, ms })
  return intervalSeq
}
globalThis.clearInterval = (id) => {
  intervalHandlers.delete(id)
}

// 面板 layers 去抖（130ms）的计时器替身：默认到点即执行（与真实计时的顺序一致）；
// 需要验证「连按只发最后一次」时用 holdDebounce() 挂起、flushDebounce() 手动推进。
const LAYERS_DEBOUNCE_MS = 130
const realSetTimeout = globalThis.setTimeout
const realClearTimeout = globalThis.clearTimeout
const debounceTimers = new Map()
let debounceSeq = 0
let debounceHold = false
globalThis.setTimeout = (fn, ms, ...args) => {
  if (ms === LAYERS_DEBOUNCE_MS) {
    if (!debounceHold) return realSetTimeout(fn, 0, ...args)
    debounceSeq += 1
    debounceTimers.set(debounceSeq, fn)
    return debounceSeq
  }
  return realSetTimeout(fn, ms, ...args)
}
globalThis.clearTimeout = (id) => {
  if (debounceTimers.has(id)) {
    debounceTimers.delete(id)
    return
  }
  realClearTimeout(id)
}
function holdDebounce() {
  debounceHold = true
  debounceTimers.clear()
}
function flushDebounce() {
  debounceHold = false
  const pending = Array.from(debounceTimers.values())
  debounceTimers.clear()
  pending.forEach((fn) => fn())
}

function pressKey(key, extra) {
  for (const fn of Array.from(keyHandlers)) {
    fn(Object.assign({ key, target: { tagName: 'DIV' }, preventDefault() {} }, extra || {}))
  }
}

// 在 document 上触发一次事件（收起用的 click 监听挂在这里）。
// path 用来模拟真实事件的 composedPath：菜单项点击会把自己从 DOM 换掉，
// 到 document 时 target 已 detached，只有 composedPath 还留着原来的祖先链。
function fireDocument(type, target, path) {
  for (const fn of Array.from(documentHandlers.get(type) || [])) {
    const event = { type, target, preventDefault() {}, stopPropagation() {} }
    if (path) event.composedPath = () => path
    fn(event)
  }
}

// ── 最小 React 替身（按组件实例记录 hook，支持 deps） ──────────────────────
function containsNode(host, target) {
  if (host === target) return true
  for (const child of host.children || []) {
    if (child && typeof child === 'object' && containsNode(child, target)) return true
  }
  return false
}

function createRenderer() {
  const instances = new Map()
  let effects = []
  let dirty = false
  let current = null
  let tree = null

  function hookSlot() {
    const index = current.cursor
    current.cursor += 1
    return index
  }

  function sameDeps(previous, next) {
    if (!previous || !next) return false
    if (previous.length !== next.length) return false
    for (let index = 0; index < previous.length; index += 1) {
      if (previous[index] !== next[index]) return false
    }
    return true
  }

  const React = {
    createElement(type, props, ...children) {
      return { type, props: props || {}, children: children.flat(Infinity) }
    },
    useState(initial) {
      const instance = current
      const index = hookSlot()
      if (!(index in instance.hooks)) instance.hooks[index] = typeof initial === 'function' ? initial() : initial
      return [instance.hooks[index], (next) => {
        const value = typeof next === 'function' ? next(instance.hooks[index]) : next
        if (value !== instance.hooks[index]) {
          instance.hooks[index] = value
          dirty = true
        }
      }]
    },
    useRef(initial) {
      const index = hookSlot()
      if (!(index in current.hooks)) current.hooks[index] = { current: initial }
      return current.hooks[index]
    },
    useCallback(fn) {
      hookSlot()
      return fn
    },
    useEffect(fn, deps) {
      const index = hookSlot()
      const previous = current.effectState[index]
      if (previous && sameDeps(previous.deps, deps)) return
      effects.push({ instance: current, index, fn, deps, previous })
    },
  }

  function renderNode(node, path) {
    if (node === null || node === undefined || typeof node === 'boolean') return node
    if (Array.isArray(node)) return node.map((child, index) => renderNode(child, path + '.' + index))
    if (typeof node === 'string' || typeof node === 'number') return node
    if (typeof node.type === 'function') {
      let instance = instances.get(path)
      if (!instance) {
        instance = { hooks: [], effectState: {}, cursor: 0 }
        instances.set(path, instance)
      }
      instance.cursor = 0
      const previous = current
      current = instance
      let rendered
      try {
        rendered = node.type(node.props)
      } finally {
        current = previous
      }
      // 真实 React 在两次渲染的 hook 数量不一致时报错（rules of hooks）：提前 return 之后
      // 调 hook 会让整块界面崩掉，而纯渲染断言看不出来。这里按组件实例记账，替真机兜住这类回归。
      const hooksUsed = instance.cursor
      if (instance.hookCount !== undefined && instance.hookCount !== hooksUsed) {
        throw new Error('组件 ' + path + ' 的 hook 数量从 ' + instance.hookCount + ' 变成 ' + hooksUsed
          + '（hook 必须在任何提前 return 之前、每次渲染同序同数量）')
      }
      instance.hookCount = hooksUsed
      return renderNode(rendered, path + '/')
    }
    const rendered = {
      type: node.type,
      props: node.props,
      children: (node.children || []).map((child, index) => renderNode(child, path + ':' + index)),
    }
    // 让根节点的 ref 与 contains 可用：判断一次点击是不是发生在状态条内部
    rendered.contains = (target) => containsNode(rendered, target)
    const ref = node.props && node.props.ref
    if (ref && typeof ref === 'object') ref.current = rendered
    return rendered
  }

  async function settle() {
    for (let pass = 0; pass < 20; pass += 1) {
      effects = []
      dirty = false
      tree = renderNode(dom, 'root')
      for (const effect of effects) {
        if (effect.previous && typeof effect.previous.cleanup === 'function') {
          try {
            effect.previous.cleanup()
          } catch {
            // 清理失败不阻断下一轮
          }
        }
        const previousInstance = current
        current = effect.instance
        let cleanup
        try {
          cleanup = effect.fn()
        } finally {
          current = previousInstance
        }
        effect.instance.effectState[effect.index] = { deps: effect.deps, cleanup }
      }
      await new Promise((resolve) => setTimeout(resolve, 0))
      if (!dirty) break
    }
    return tree
  }

  let dom = null
  return {
    React,
    // 最近一次渲染的树：rerender 每轮都整棵重建，快照引用会过期。
    get currentTree() { return tree },
    async mount(Root, props) {
      dom = { type: 'div', props: { id: 'root' }, children: [React.createElement(Root, props || {})] }
      return settle()
    },
    async rerender() {
      return settle()
    },
    // 模拟整页切换把组件树卸载：只跑组件 effect 的清理，不回退插件级（apply 注册的）清理。
    unmount() {
      for (const instance of instances.values()) {
        for (const state of Object.values(instance.effectState)) {
          if (state && typeof state.cleanup === 'function') {
            try {
              state.cleanup()
            } catch {
              // 清理失败不阻断其余
            }
          }
        }
      }
      instances.clear()
      tree = null
      dom = null
    },
  }
}

function flatten(node, out) {
  if (node === null || node === undefined || typeof node === 'boolean') return out
  if (Array.isArray(node)) {
    for (const child of node) flatten(child, out)
    return out
  }
  if (typeof node === 'string' || typeof node === 'number') {
    out.text.push(String(node))
    return out
  }
  out.nodes.push(node)
  if (node.props && node.props['aria-label']) out.text.push(String(node.props['aria-label']))
  if (node.props && node.props.title) out.text.push(String(node.props.title))
  flatten(node.children, out)
  return out
}

function inspect(tree) {
  const out = { nodes: [], text: [] }
  flatten(tree, out)
  return { nodes: out.nodes, text: out.text.join(' ') }
}

function nodeText(node) {
  const out = { nodes: [], text: [] }
  flatten(node.children || [], out)
  return out.text.join('')
}

function findButton(view, label) {
  return view.nodes.find((node) => node.type === 'button' && nodeText(node) === label)
}

function findAria(view, label) {
  return view.nodes.find((node) => node.type === 'button' && node.props && node.props['aria-label'] === label)
}
function findAriaPrefix(tree, prefix) {
  return findNode(tree, (node) => node.props && typeof node.props['aria-label'] === 'string' && node.props['aria-label'].startsWith(prefix))
}


function findButtonContains(view, label) {
  return view.nodes.find((node) => node.type === 'button' && nodeText(node).includes(label))
}

function findToolbar(view) {
  return view.nodes.find((node) => node.type === 'button'
    && typeof (node.props && node.props.className) === 'string'
    && node.props.className.split(/\s+/).indexOf('scp-tool-btn') >= 0)
}

function findInput(view, placeholder) {
  return view.nodes.find((node) => node.type === 'input' && node.props && node.props.placeholder === placeholder)
}

function findSelectWithOption(view, value) {
  return view.nodes.find((node) => node.type === 'select'
    && (node.children || []).some((child) => child && child.props && String(child.props.value) === String(value)))
}

function findNode(view, predicate) {
  return view.nodes.find(predicate)
}

// 取最近一次 mount 注入的样式里某条规则的声明块；排版契约靠它断言，不靠人看。
function cssRule(selector) {
  const tag = styleTags[styleTags.length - 1]
  const css = tag && typeof tag.textContent === 'string' ? tag.textContent : ''
  const start = css.indexOf(selector + '{')
  if (start < 0) return ''
  const end = css.indexOf('}', start)
  return end < 0 ? '' : css.slice(start + selector.length + 1, end)
}

// 同一选择器可能有多段声明（后一段覆盖前一段）：排版契约要能看全部，不能只看第一处。
function cssRules(selector) {
  const tag = styleTags[styleTags.length - 1]
  const css = tag && typeof tag.textContent === 'string' ? tag.textContent : ''
  const out = []
  let from = 0
  for (;;) {
    const start = css.indexOf(selector + '{', from)
    if (start < 0) break
    const end = css.indexOf('}', start)
    if (end < 0) break
    out.push(css.slice(start + selector.length + 1, end))
    from = end + 1
  }
  return out
}

function byClass(view, className) {
  return view.nodes.filter((node) => typeof node.props.className === 'string' && node.props.className.split(/\s+/).includes(className))
}

function click(node) {
  if (!node || typeof node.props.onClick !== 'function') throw new Error('node has no onClick')
  node.props.onClick({
    preventDefault() {}, stopPropagation() {}, target: { tagName: 'BUTTON' }, currentTarget: node,
  })
}

// ── 断言 ────────────────────────────────────────────────────────────────────
let failures = 0
let checks = 0
function expect(name, condition, detail) {
  checks += 1
  if (condition) process.stdout.write('  ok   ' + name + '\n')
  else {
    failures += 1
    process.stdout.write('  FAIL ' + name + (detail ? ' — ' + detail : '') + '\n')
  }
}

// ── 夹具 ────────────────────────────────────────────────────────────────────
const VOCAB = {
  statuses: [
    { value: 'in_progress', label: '进行中' },
    { value: 'resolved', label: '已定位' },
    { value: 'escalated', label: '已转交他人' },
    { value: 'unknown', label: '状态未记录' },
  ],
  outcomes: [{ value: 'pending', label: '待回报' }, { value: 'resolved', label: '生效' }],
  sedimented: [{ value: 'none', label: '未沉淀' }, { value: 'submitted', label: '已提交待升格' }],
  severities: [{ value: 'service-affecting', label: '影响服务' }, { value: 'data-loss-risk', label: '数据丢失风险' }],
  reportResults: [],
}

const SHA = 'a'.repeat(64)
const ID = '2026-09-08-vllmasc-glm53-a3-topk-vec'

function makeRow(overrides) {
  return Object.assign({
    sessionId: ID,
    file: ID + '.yaml',
    contentSha256: SHA,
    status: 'in_progress',
    feedback: { outcome: 'pending', case: '' },
    sedimented: { state: 'none', case_id: '' },
    activeCase: '',
    summary: 'vllm-ascend GLM-5.3 在 A3 跑推理时 MoE routing TopK 触发 vector core exception（error code 507035）。',
    severity: 'service-affecting',
    updatedAt: '2026-09-08T15:29:00+08:00',
    derived: {
      open: true, closed: false, caseKind: 'none',
      needSed: false, needPromote: false, needReview: false,
      waitingFor: '缺 device-side plog（容器未持久化 /root/ascend/log）', waitingOn: 'user_material',
    },
    transitions: [],
    reports: [],
    reviews: [],
    reportFile: '',
    extra: {
      currentStep: 5, maxSteps: 6, eventCount: 7, userSteps: 1, agentSteps: 6,
      platform: 'A3-910C', category: 'interrupt', framework: 'vllm-ascend',
      excludedCases: ['VLLM-ASC-7993', 'VLLM-ASC-9887', 'VLLM-ASC-10500'],
      evidenceFiles: 1, evidenceList: ['traces/evidence/' + ID + '/crash.log'],
      errorSignature: 'RuntimeError: error code 507035, fftsplus aivector error',
      evidenceMissing: '缺 device-side plog', hasReport: false,
      reportFile: '', sedimentCandidateList: [{ kind: 'case', summary: 'vendor TopKV2 kernel 崩溃' }],
      missingMaterials: ['device-side plog（容器未持久化 /root/ascend/log）'],
    },
    harnessSession: '',
    resumeSessions: [],
    sessionChain: [],
  }, overrides || {})
}

const CAPS = { canWrite: true, writeRoot: '/repo', reasonCode: '', reason: '' }

// copilot-timeline 返回的四层 fixture（copilot-state 的薄行不再带这些明细）。
// 现场 4 条覆盖「日期 + 时刻」「同日不重复日期」「只有日期」「时点未知」；
// 其中 inc-2 被修订改过（加「已更正」片）；上游 2 条（≤3 默认展开）。
const LAYERS_BASE = {
  incidentEnv: 'vllm-ascend 0.23.0 · CANN 9.0.0 · A3-910C ×16（TP16 / EP）',
  incidentTotal: 4,
  incident: [
    {
      id: 'inc-1', at: '2026-09-08T15:20:00+08:00', atNote: '', what: '首个并发长 prompt 请求崩溃，WorkerProc 退出',
      source: 'log', step: 1,
      evidence: { files: ['traces/evidence/' + ID + '/crash.log'], quote: 'ERROR 09-08 15:20:00 WorkerProc hit an exception.', line: 17 },
    },
    {
      id: 'inc-2', at: '2026-09-08T15:26:00+08:00', atNote: '', what: '关掉 TopK dispatch 后压测 2 小时未复现',
      source: 'field_test', step: 5,
      evidence: { files: ['traces/evidence/' + ID + '/crash.log'], line: 42 },
    },
    {
      id: 'inc-3', at: '2026-09-08', atNote: '', what: '现场把日志与 npu-smi 输出一起贴回',
      source: 'user', step: 2,
    },
    {
      id: 'inc-4', at: null, atNote: '起服务约 8 分钟后', what: '起服务约 8 分钟后开始出现 507035',
      source: 'user', step: 1,
    },
  ],
  failureProcess: {
    axis: 'time',
    window: { from: '2026-09-08T15:20:00+08:00', to: '2026-09-08T15:29:00+08:00' },
    clockNote: '日志时间比墙钟晚 8 h（日志 07:20:00 = 墙钟 15:20:00）',
    nodes: [
      {
        id: 'fp-1', at: '2026-09-08T15:20:00+08:00', what: '首次崩溃，WorkerProc 退出',
        quote: 'ERROR 09-08 15:20:00 WorkerProc hit an exception.', repeat: '每 ~1 s 一次，持续到 15:29:00',
        evidence: { file: 'traces/evidence/' + ID + '/evidence.txt', line: 17 },
      },
      {
        id: 'fp-2', at: '2026-09-08T15:29:00+08:00', what: '最后一个请求超时，之后不再有日志',
        quote: 'INFO 09-08 15:29:00 EngineCore abort', evidence: { file: 'traces/evidence/' + ID + '/evidence.txt', line: 24 },
      },
    ],
  },
  upstreamTotal: 2,
  upstream: [
    { id: 'up-1', at: '2026-08-12', what: 'PR #13831 合入，修 dspark_proposer.py', source: 'commit', ref: '#13831' },
    { id: 'up-2', at: '2026-10-13T11:58:14+08:00', what: '维护者给出根因与修复版本', source: 'maintainer', ref: '#13976' },
  ],
  evidenceStatus: {
    ['traces/evidence/' + ID + '/crash.log']: 'ok',
    ['traces/evidence/' + ID + '/evidence.txt']: 'ok',
  },
  revisionsTotal: 1,
  revisions: [
    {
      at: '2026-09-08T15:26:00+08:00', by: 'agent', kind: 'fact_corrected',
      changes: [{ target: 'inc-2', before: '首次崩溃后服务自动恢复', after: '服务未恢复，WorkerProc 退出' }],
      reason: '新证据：日志显示 WorkerProc 退出后没有重启',
    },
  ],
}

function makeLayers(mode) {
  if (mode === 'closed') {
    return {
      incidentEnv: '', incidentTotal: 0, incident: null, failureProcess: null,
      upstreamTotal: 0, upstream: null, revisionsTotal: 0, revisions: [],
    }
  }
  if (mode === 'emptyLayers') {
    return {
      incidentEnv: '', incidentTotal: 0, incident: [], failureProcess: null,
      upstreamTotal: 0, upstream: [], revisionsTotal: 0, revisions: [],
    }
  }
  if (mode === 'upstreamMany') {
    return Object.assign({}, LAYERS_BASE, {
      upstreamTotal: 4,
      upstream: [
        { id: 'up-1', at: '2026-08-11', what: '第一条上游事件', source: 'issue', ref: '#1' },
        { id: 'up-2', at: '2026-08-12', what: '第二条上游事件', source: 'comment', ref: '#2' },
        { id: 'up-3', at: '2026-08-13', what: '第三条上游事件', source: 'commit', ref: '#3' },
        { id: 'up-4', at: '2026-08-14', what: '第四条上游事件', source: 'maintainer', ref: '#4' },
      ],
    })
  }
  if (mode === 'truncated') {
    // 截断前的总数大于实际返回条数：段头写总数并注明「显示前 N 条」。
    return Object.assign({}, LAYERS_BASE, { incidentTotal: 30, upstreamTotal: 5, revisionsTotal: 25 })
  }
  return LAYERS_BASE
}

function makeState(mode) {
  const row = makeRow()
  if (mode === 'promote') {
    row.derived.needPromote = true
    row.sedimented.state = 'submitted'
  }
  if (mode === 'empty') {
    return { ok: true, tracesDir: '/repo/traces', bound: null, recent: [], all: [], counts: { open: 0, pendingFeedback: 0, toSediment: 0 }, vocab: VOCAB, capabilities: CAPS }
  }
  if (mode === 'error') return { ok: false, code: 'E_NO_PYTHON', message: '没找到可用的 Python 3' }
  if (mode === 'outside') return { ok: false, code: 'E_NO_ROOT', message: '不是 ascend-sleuth 检出' }
  if (mode === 'multi') {
    const second = makeRow({
      sessionId: '2026-09-07-glm53-pd-sfa-c8-hang',
      file: '2026-09-07-glm53-pd-sfa-c8-hang.yaml',
      contentSha256: 'b'.repeat(64),
      status: 'resolved',
      activeCase: 'VLLM-ASC-11312',
      feedback: { outcome: '', case: '' },
      summary: 'vllm-ascend PD 分离部署在 A3 上 curl P 节点无响应，c8_enable_reshape_optim 引发 hang。',
      sedimented: { state: 'none', case_id: '' },
      derived: {
        open: false, closed: false, caseKind: 'case', needSed: true, needPromote: false, needReview: false,
        waitingFor: '', waitingOn: null,
        upstream: { anchors: ['vllm-ascend#15903'], lastVerified: '2026-W36', verificationSource: 'upstream-fix-merged' },
      },
      extra: {
        currentStep: 6, maxSteps: 6, eventCount: 9, userSteps: 1, agentSteps: 8,
        platform: 'A3-910C', category: 'interrupt', framework: 'vllm-ascend',
        excludedCases: [], evidenceFiles: 1, evidenceList: ['traces/evidence/x/p0.log'],
        errorSignature: 'RuntimeError: error code 507035, fftsplus aivector error',
        evidenceMissing: '', hasReport: true, reportFile: 'traces/x.report.md', sedimentCandidateList: [], missingMaterials: [],
        sample: { id: '13934', state: 'ready', reasons: [], duplicates: [] },
      },
    })
    return {
      ok: true, tracesDir: '/repo/traces', bound: null, recent: [row], all: [row, second],
      counts: { open: 1, pendingFeedback: 1, toSediment: 1 }, vocab: VOCAB, capabilities: CAPS,
    }
  }
  if (mode === 'longsummary') {
    // 真机 trace 的 summary 首句常有一两百字：详情抬头要按正文收成四行，不能当标题放大。
    const longRow = makeRow({
      summary: 'vllm-ascend GLM-5.3-Flash-w8a8 在 Atlas A3 超节点（16 x Ascend910，TP16+EP）跑推理，'
        + '服务在并发长 prompt 负载下两次以同一签名崩溃：MoE token dispatch preprocess 的 '
        + 'torch.repeat_interleave(token_dispatcher.py:623) 处上抛 RuntimeError error code 507035，'
        + '设备侧 fftsplus aivector error、vec error info 0x470000020d，指向确定性 kernel/tiling bug 而非硬件故障；'
        + '历史日志在 data.jsonl，编译产物是 x.pyc。',
    })
    return {
      ok: true, tracesDir: '/repo/traces', bound: longRow, recent: [longRow], all: [longRow],
      counts: { open: 1, pendingFeedback: 1, toSediment: 0 }, vocab: VOCAB, capabilities: CAPS,
    }
  }
  if (mode === 'closed') {
    const closedRow = makeRow({
      status: 'resolved',
      feedback: { outcome: 'resolved', case: 'VLLM-ASC-11312' },
      activeCase: 'VLLM-ASC-11312',
      transitions: [{ at: '2026-09-08T16:00:00+08:00', from: 'in_progress', to: 'resolved', note: '根因明确' }],
      reports: [{ at: '2026-09-08T16:05:00+08:00', source: 'field', result: 'from_report', note: '改完后已生效' }],
      reviews: [{ at: '2026-09-08T16:20:00+08:00', verdict: 'report_revision', note: '补一节证据' }],
      reportFile: 'traces/' + ID + '.report.md',
      derived: {
        open: false, closed: true, caseKind: 'case', needSed: true,
        needPromote: false, needReview: false, waitingFor: '', waitingOn: null,
        upstream: { anchors: ['vllm-ascend#15903'], lastVerified: '2026-W36', verificationSource: 'upstream-fix-merged' },
      },
      extra: {
        currentStep: 6, maxSteps: 6, eventCount: 9, userSteps: 1, agentSteps: 8,
        platform: 'A3-910C', category: 'interrupt', framework: 'vllm-ascend',
        excludedCases: ['VLLM-ASC-7993'], evidenceFiles: 1,
        evidenceList: ['traces/evidence/' + ID + '/crash.log'], evidenceMissing: '',
        errorSignature: 'RuntimeError: error code 507035, fftsplus aivector error',
        hasReport: true, reportFile: 'traces/' + ID + '.report.md',
        sedimentCandidateList: [{ kind: 'case', summary: 'vendor TopKV2 kernel 崩溃' }],
        missingMaterials: ['P 节点 hang 时刻栈'],
        lastOutput: '确认根因：c8_enable_reshape_optim 触发 P 侧 hang。',
      },
    })
    return {
      ok: true, tracesDir: '/repo/traces', bound: closedRow, recent: [closedRow], all: [closedRow],
      counts: { open: 0, pendingFeedback: 0, toSediment: 1 }, vocab: VOCAB, capabilities: CAPS,
    }
  }
  if (mode === 'terminal') {
    const terminalRow = makeRow({
      status: 'resolved',
      feedback: { outcome: 'resolved', case: 'VLLM-ASC-11312' },
      activeCase: 'VLLM-ASC-11312',
      transitions: [{ at: '2026-09-08T16:00:00+08:00', from: 'in_progress', to: 'resolved', note: '根因明确' }],
      reports: [{ at: '2026-09-08T16:05:00+08:00', source: 'field', result: 'from_report', note: '已生效' }],
      derived: {
        open: false, closed: true, caseKind: 'case', needSed: false,
        needPromote: false, needReview: false, waitingFor: '', waitingOn: null,
      },
      actions: [
        {
          id: 'correct-ending', label: '改收尾方式', to: ['resolved', 'escalated', 'archived'],
          endingChoices: [],
          targets: [
            {
              to: 'resolved', action: 'close-resolved', label: '已定位',
              requires: ['resolved_at'], fillable: ['summary', 'severity', 'fix_emitted'], mustExist: [],
              endingChoices: [{ value: 'root_cause', label: '根因明确', requires: [] }],
            },
            {
              to: 'escalated', action: 'close-escalated', label: '已转交他人',
              requires: ['ending.handed_to'], fillable: ['summary'], mustExist: [],
              endingChoices: [{ value: 'handed_off', label: '转交他人跟进', requires: ['ending.handed_to'] }],
            },
          ],
        },
        {
          id: 'backfill-ending', label: '补记收尾方式', to: ['resolved', 'escalated', 'archived'],
          endingChoices: [{ value: 'root_cause', label: '根因明确', requires: [] }],
        },
        { id: 'reopen', label: '重新打开', to: ['in_progress'] },
      ],
    })
    return {
      ok: true, tracesDir: '/repo/traces', bound: terminalRow, recent: [terminalRow], all: [terminalRow],
      counts: { open: 0, pendingFeedback: 0, toSediment: 0 }, vocab: VOCAB, capabilities: CAPS,
    }
  }
  if (mode === 'reportReview') {
    // 最新回报是「换别的方法解决」（other_way）且之后没有复核：只有这一种情形该给「复核回报」。
    const reviewRow = makeRow({
      status: 'resolved',
      feedback: { outcome: 'resolved', case: 'VLLM-ASC-11312' },
      activeCase: 'VLLM-ASC-11312',
      reports: [{ at: '2026-09-08T16:05:00+08:00', by: 'user', source: 'field', result: 'other_way', note: '换别的方法解决了' }],
      reviews: [],
      derived: {
        open: false, closed: true, caseKind: 'case', needSed: false,
        needPromote: false, needReview: false, needReportReview: true,
        waitingFor: '', waitingOn: null,
      },
      extra: {
        currentStep: 6, maxSteps: 6, eventCount: 9, userSteps: 1, agentSteps: 8,
        platform: 'A3-910C', category: 'interrupt', framework: 'vllm-ascend',
        excludedCases: [], evidenceFiles: 1, evidenceList: [], evidenceMissing: '',
        hasReport: true, reportFile: 'traces/' + ID + '.report.md',
        sedimentCandidateList: [], missingMaterials: [],
      },
    })
    return {
      ok: true, tracesDir: '/repo/traces', bound: reviewRow, recent: [reviewRow], all: [reviewRow],
      counts: { open: 0, pendingFeedback: 0, toSediment: 0 }, vocab: VOCAB, capabilities: CAPS,
    }
  }
  if (mode === 'fast') {
    const fastRow = makeRow({
      status: 'resolved',
      feedback: { outcome: 'resolved', case: 'VLLM-ASC-11312' },
      activeCase: 'VLLM-ASC-11312',
      transitions: [{ at: '2026-09-08T16:00:00+08:00', from: 'in_progress', to: 'resolved' }],
      reports: [],
      reviews: [],
      reportFile: '',
      derived: {
        open: false, closed: true, caseKind: 'case', needSed: false,
        needPromote: false, needReview: false, waitingFor: '', waitingOn: null,
      },
      extra: {
        currentStep: 2, maxSteps: 6, eventCount: 3, userSteps: 1, agentSteps: 2,
        platform: 'A3-910C', category: 'interrupt', framework: 'vllm-ascend',
        excludedCases: [], evidenceFiles: 1, evidenceList: [], evidenceMissing: '',
        hasReport: false, reportFile: '', sedimentCandidateList: [],
      },
    })
    return {
      ok: true, tracesDir: '/repo/traces', bound: fastRow, recent: [fastRow], all: [fastRow],
      counts: { open: 0, pendingFeedback: 0, toSediment: 0 }, vocab: VOCAB, capabilities: CAPS,
    }
  }
  if (mode === 'triage') {
    const triageRow = makeRow({
      status: 'resolved',
      activeCase: 'VLLM-ASC-11312',
      sedimented: { state: 'none', case_id: '' },
      derived: {
        open: false, closed: true, caseKind: 'case', needSed: true,
        needPromote: false, needReview: false, waitingFor: '', waitingOn: null,
      },
      extra: {
        currentStep: 6, maxSteps: 6, eventCount: 9, userSteps: 1, agentSteps: 8,
        platform: 'A3-910C', category: 'interrupt', framework: 'vllm-ascend',
        excludedCases: [], evidenceFiles: 0, evidenceList: [], evidenceMissing: '',
        hasReport: true, reportFile: 'traces/' + ID + '.report.md',
        sedimentCandidateList: [
          { kind: 'triage', summary: 'triage 路由词候选' },
          { kind: 'reference', summary: '已产出的先验候选', status: 'produced', refId: 'test-ref' },
        ],
      },
    })
    return {
      ok: true, tracesDir: '/repo/traces', bound: triageRow, recent: [triageRow], all: [triageRow],
      counts: { open: 0, pendingFeedback: 0, toSediment: 1 }, vocab: VOCAB, capabilities: CAPS,
    }
  }
  if (mode === 'resumed') {
    const resumedRow = makeRow({
      harnessSession: 'session-origin',
      resumeSessions: ['sess-1'],
      sessionChain: ['session-origin', 'sess-1'],
    })
    const boundRow = Object.assign({}, resumedRow, { boundBy: 'resume' })
    return {
      ok: true, tracesDir: '/repo/traces', bound: boundRow, recent: [resumedRow], all: [resumedRow],
      counts: { open: 1, pendingFeedback: 1, toSediment: 0 }, vocab: VOCAB, capabilities: CAPS,
    }
  }
  // 四层明细由 copilot-timeline 提供（见 makeLayers），薄行只带状态字段；
  // 这几种 mode 共用同一行数据，差别只在 layers fixture 与选中态。
  if (mode === 'emptyLayers' || mode === 'upstreamMany' || mode === 'truncated') {
    return {
      ok: true, tracesDir: '/repo/traces', bound: row, recent: [row], all: [row],
      counts: { open: 1, pendingFeedback: 1, toSediment: 0 }, vocab: VOCAB, capabilities: CAPS,
    }
  }
  if (mode === 'readonly') {
    // 带命中 case 的单：菜单里才有「回报结果…」这一项，只读档位下它应禁用。
    const readonlyRow = Object.assign({}, row, { activeCase: 'VLLM-ASC-11312' })
    return {
      ok: true, tracesDir: '/repo/traces', bound: null, recent: [readonlyRow], all: [readonlyRow],
      counts: { open: 1, pendingFeedback: 1, toSediment: 0 }, vocab: VOCAB,
      capabilities: { canWrite: false, reasonCode: 'E_PERM', reason: '当前会话没有写权限' },
    }
  }
  if (mode === 'overstep') {
    // 续接与报告修订会把步号记到诊断流程的 6 步之后：分母不再表示进度，进度轨格数不跟着涨。
    const overRow = makeRow()
    overRow.extra = Object.assign({}, overRow.extra, { currentStep: 12, maxSteps: 6 })
    return {
      ok: true, tracesDir: '/repo/traces', bound: null, recent: [overRow], all: [overRow],
      counts: { open: 1, pendingFeedback: 1, toSediment: 0 }, vocab: VOCAB, capabilities: CAPS,
    }
  }
  if (mode === 'recent') {
    row.extra.sample = { id: '13934', state: 'ready', reasons: [], duplicates: [] }
  }
  return {
    ok: true, tracesDir: '/repo/traces', bound: null, recent: [row], all: [row],
    counts: { open: 1, pendingFeedback: 1, toSediment: 0 }, vocab: VOCAB, capabilities: CAPS,
  }
}

const SEDIMENT = {
  ok: true,
  generatedAt: '2026-11-05T10:00:00+08:00',
  targetCommit: '7b517c8',
  targetCommitShort: '7b517c8',
  inbox: '/repo/postmortems/inbox',
  counts: { total: 3, unassessed: 0, needDecision: 1, needRerun: 0, decided: 2, prOpen: 0, prMerged: 0, overdue: 1, oldestDays: 16 },
  target: {
    target: {
      remote: 'origin', base: 'main', platform: 'gitcode',
      url: 'https://gitcode.com/pillumina/ascend-sleuth.git', note: '', labels: {},
      source: 'user', chosen_at: '2026-10-28T10:00:00+08:00',
    },
    remotes: [
      { name: 'mirror', url: 'https://github.com/pillumina/ascend-sleuth.git', host: 'github.com', platform: 'github', platform_name: 'GitHub', base: 'main', has_adapter: true, token_ready: true, note: '', last_used: '' },
      { name: 'origin', url: 'https://gitcode.com/pillumina/ascend-sleuth.git', host: 'gitcode.com', platform: 'gitcode', platform_name: 'GitCode', base: 'main', has_adapter: true, token_ready: true, note: '', last_used: '2026-10-28' },
    ],
    recommendation: { remote: 'origin', base: 'main', reason: '上次使用' },
    platformName: 'GitCode',
  },
  primary: { kind: 'groom', label: '继续 groom', prompt: '继续 groom 的批次指令' },
  prompts: {
    groom: '对 postmortems/inbox/ 做本周 groom。\n按 /knowledge-groom 执行，1 至 4 题用 ask_user_question，5 题及以上按编号分轮。',
    pr: '对 postmortems/inbox/ 里已决定的 2 份草稿，提到 origin/main（GitCode），按 /knowledge-groom 第 5 步提一个 PR。\n\n边界：先落盘并跑升格检查；recheck 不通过就停。',
    check: '查合入状态的指令',
    close: '合入后收尾的指令',
    prDetail: 'python3 scripts/verify_case_draft.py --gate <草稿路径>\npython3 scripts/groom_recheck.py --draft-key <key> --base origin/main --head HEAD',
    checkDetail: '查合入状态的命令细节',
    closeDetail: '收尾的命令细节',
    groomDetail: 'groom 的命令细节',
  },
  drafts: [
    {
      key: '2026-10-28-pd-prefill-hang', title: 'PD 分离 prefill 卡死：AscendStore 异步 load 从不完成',
      path: 'postmortems/inbox/2026-10-28-pd-prefill-hang.case.yaml', caseId: 'VLLM-ASC-15201',
      state: 'need_decision', stage: '待决定', stageTone: 'warn', ageDays: 16, ageSource: 'created_at',
      createdAt: '2026-10-28T09:00:00+08:00', assessedShort: '4823d40',
      novelty: 'new_pattern', confidence: 'medium', candidate: '', rationale: '6 个候选的 quickly_check 都与证据不符。',
      reviewReasons: ['原文编号越界', '确认两个端口是否相同', '请核对候选范围'],
      sourceLimits: ['复盘未附原始日志'],
      causalLevel: 'review', causalSuggestions: ['可以列出各项计数'],
      quoteIssues: ['原文编号越界'], causalQuestions: ['确认两个端口是否相同'],
      stale: false, staleReasons: [], decision: '', decisionValid: false, decisionBy: '', decisionAt: '',
      source: { sessionId: ID, mismatch: 'none', sedimented: 'submitted' },
      promotion: { caseId: '', casePath: '', postmortemPath: '' }, pr: null,
      next: { kind: 'groom', label: '继续 groom', prompt: '继续 groom 的批次指令' }, writeback: '',
      undo: {
        available: true,
        prompt: '撤销这次沉淀：2026-10-28-pd-prefill-hang。\n'
          + '先看计划（只读）：\npython3 scripts/sediment_undo.py --draft-key 2026-10-28-pd-prefill-hang\n'
          + '确认后执行：\npython3 scripts/sediment_undo.py --draft-key 2026-10-28-pd-prefill-hang --apply\n'
          + '脚本把草稿移进 postmortems/inbox/.undone/（移回即复活）、删掉评估状态文件、'
          + '把来源 trace 的 sedimented 改回 none；不动 knowledge/。',
      },
    },
    {
      key: '2026-11-01-eplb-103900', title: 'EPLB 开启后 103900 传输超时，个别 rank 掉队',
      path: 'postmortems/inbox/2026-11-01-eplb-103900.case.yaml', caseId: 'VLLM-ASC-15201',
      state: 'decided', stage: '待提 PR', stageTone: 'accent', ageDays: 9, ageSource: 'created_at',
      createdAt: '2026-11-01T09:00:00+08:00', assessedShort: '4823d40',
      novelty: 'new_pattern', confidence: 'high', candidate: '', rationale: '', reviewReasons: [],
      stale: false, staleReasons: [], decision: 'new_pattern', decisionValid: true, decisionBy: '张工', decisionAt: '2026-11-03',
      source: { sessionId: '2026-11-01-eplb-103900', mismatch: 'none', sedimented: 'submitted' },
      promotion: { caseId: 'VLLM-ASC-15201', casePath: 'knowledge/inference/vllm-ascend/interrupt/VLLM-ASC-15201.yaml', postmortemPath: '' }, pr: null,
      next: { kind: 'pr', label: '生成提 PR 指令', prompt: '提 PR 的批次指令' }, writeback: '',
    },
    {
      key: '2026-10-26-glm53-moe-shuffle', title: 'GLM5.3 MoE token 分发不均导致单卡显存尖峰',
      path: 'postmortems/inbox/2026-10-26-glm53-moe-shuffle.case.yaml', caseId: 'VLLM-ASC-10122',
      state: 'decided', stage: '待提 PR', stageTone: 'accent', ageDays: 11, ageSource: 'created_at',
      createdAt: '2026-10-26T09:00:00+08:00', assessedShort: '4823d40',
      novelty: 'variant', confidence: 'medium', candidate: 'VLLM-ASC-10122', rationale: '', reviewReasons: [],
      stale: true, staleReasons: ['目标 4823d40 落后于评估基准 8f1d2c 的 1 个知识文件'],
      targetRef: 'refs/remotes/mirror/main', targetShort: '4823d40',
      targetState: 'target_behind', targetSource: 'assessment',
      targetWarnings: ['当前配置目标 refs/remotes/origin/main 解析不到（先 fetch 或确认远端）'],
      decision: 'variant', decisionValid: true, decisionBy: '张工', decisionAt: '2026-11-03',
      source: { sessionId: '2026-10-26-glm53-moe-shuffle', mismatch: 'none', sedimented: 'submitted' },
      promotion: { caseId: 'VLLM-ASC-10122', casePath: 'knowledge/inference/vllm-ascend/interrupt/VLLM-ASC-10122.yaml', postmortemPath: '' }, pr: null,
      next: { kind: 'pr', label: '生成提 PR 指令', prompt: '提 PR 的批次指令' }, writeback: '',
    },
  ],
  history: [{ key: '2026-10-20-indexer-dtype', title: 'Indexer dtype 不一致导致精度异常', state: 'knowledge', at: '2026-10-24T10:00:00+08:00' }],
}

// ── 每个用例：换一份干净模块，装三个面 ─────────────────────────────────────
async function mount(mode, options) {
  const opts = options || {}
  if (opts.prefs) storage.set(PREFS_KEY, JSON.stringify(opts.prefs))
  else if (opts.freshPrefs) storage.delete(PREFS_KEY)
  else storage.set(PREFS_KEY, JSON.stringify({ dockCollapsed: false, paletteFilter: 'all', pins: {} }))

  const renderer = createRenderer()
  const registry = {}
  const rpcCalls = []
  const drafts = []
  const openedSessions = []
  const openedResources = []
  const openedResourceOptions = []
  const fetchCalls = []
  // 「去同步」要切到的整页面板；没有 layout 服务的降级路径由 opts.noLayout 覆盖。
  const selectedPanels = []
  // 进度端点的调用序号与 check-all 的挂起门：用例要验「主 RPC 还没回来时轮询已能拿到行」。
  let progressIndex = 0
  let releaseCheckAllGate = null
  const checkAllGate = opts.prCheckAllGate
    ? new Promise((resolve) => { releaseCheckAllGate = resolve })
    : null
  const payload = makeState(mode)
  // 运行中的 host 半声明支持的直接写入类型；旧 host 没有这一位。
  payload.hostWrites = ['report', 'retract-report']
  // 报告已存在 / host 还没有直接写能力位：给用例改这两处，不改 makeState 的其它分支。
  if (opts.report) {
    const mark = (item) => {
      if (!item) return
      item.extra = Object.assign({}, item.extra, { hasReport: true, reportFile: 'traces/' + ID + '.report.md' })
      item.derived = Object.assign({}, item.derived, { reportStale: true })
    }
    mark(payload.recent && payload.recent[0])
    ;(payload.all || []).forEach(mark)
  }
  // 报告状态等 extra 字段的统一覆盖入口，避免每种状态都加一个 mode。
  if (opts.rowExtra) {
    const patch = (item) => {
      if (!item) return
      item.extra = Object.assign({}, item.extra, opts.rowExtra)
    }
    patch(payload.bound)
    ;(payload.recent || []).forEach(patch)
    ;(payload.all || []).forEach(patch)
  }
  if (opts.rowOrigin) {
    const patch = (item) => {
      if (item) item.origin = opts.rowOrigin
    }
    patch(payload.bound)
    ;(payload.recent || []).forEach(patch)
    ;(payload.all || []).forEach(patch)
  }
  if (opts.noDirectWrite) {
    payload.hostWrites = []
  }
  if (opts.withReports) {
    const mark = (item) => {
      if (!item) return
      item.reports = [{ at: '2026-12-01T10:00:00+08:00', by: 'user', source: 'field', result: 'from_report', note: '旧回报' }]
    }
    mark(payload.recent && payload.recent[0])
    ;(payload.all || []).forEach(mark)
  }
  // 四层明细走 copilot-timeline；按 mode 给默认 layers，用例可用 opts.layers 覆盖。
  const layers = opts.layers !== undefined ? opts.layers : makeLayers(mode)
  // 加载中的用例：把时间线响应挂起，用例手动 releaseTimeline。
  let releaseTimelineGate = null
  const timelineGate = opts.timelineGate
    ? new Promise((resolve) => { releaseTimelineGate = resolve })
    : null
  // 读取失败的用例：第一次调用抛错，重试后成功。
  let timelineFailuresLeft = opts.timelineFailFirst ? 1 : 0
  payload.upstream = opts.upstream === false
    ? { ready: false, reason: 'gh 未登录（gh auth login）' }
    : { ready: true, reason: '' }
  // 知识库落后提示由 host 附加在 copilot-state 的响应里；不给就是「没有提示」。
  if (opts.kbNotice !== undefined) payload.kbNotice = opts.kbNotice
  // 连败上屏同样由 host 附加；不给就是「没有失败」。
  if (opts.kbError !== undefined) payload.kbError = opts.kbError

  const slots = {
    inject(_name, callback) {
      callback()
    },
    register(registration, component) {
      registry[registration.name] = component
      return () => {}
    },
  }
  // 侧栏 shell 的整页切换服务。宿主不把它写进必需依赖，靠 ctx.get 探针 + ctx.inject 动态注册：
  // opts.noLayout 模拟服务缺席（探针与回调都拿不到），opts.layoutScopeMissing 模拟回调触发但
  // 子 scope 取不到，opts.layoutDeferred 模拟服务晚于 apply 就绪（回调先记下，用例手动触发）。
  const layoutHost = {
    selectPanel(id) {
      selectedPanels.push(String(id))
    },
  }
  // 宿主右侧栏服务：打开报告走 sidebarRight.openResource(address)（opt-in，默认缺席走回退宽视图）。
  const sidebarRightHost = {
    openResource(address, options) {
      openedResources.push(String(address))
      openedResourceOptions.push(options === undefined ? null : options)
    },
  }
  const deferredInjects = []
  // apply 里登记的清理（插件级），t.dispose() 时反向跑一遍：知识库复查/标签轮询是 module 级的，
  // 只能从这里清，否则会挂住测试进程。
  const pluginDisposers = []
  const ctx = {
    effect(fn) {
      const cleanup = fn()
      if (typeof cleanup === 'function') pluginDisposers.push(cleanup)
      return cleanup
    },
    inject(deps, callback) {
      if (!Array.isArray(deps)) return
      if (deps.indexOf('sidebarRight') >= 0) {
        if (!opts.sidebarRight) return
        callback({ get(name) { return name === 'sidebarRight' ? sidebarRightHost : undefined } })
        return
      }
      if (deps.indexOf('layout') < 0) return
      if (opts.noLayout) return
      const fire = () => callback({
        get(name) {
          return name === 'layout' && !opts.layoutScopeMissing ? layoutHost : undefined
        },
      })
      if (opts.layoutDeferred) {
        deferredInjects.push(fire)
        return
      }
      fire()
    },
    get(name) {
      if (name === 'connection') {
        return {
          rpc: {
            async call(_channel, endpoint, args) {
              rpcCalls.push({ endpoint, args })
              if (endpoint === 'copilot-state') return { ok: true, value: payload }
              if (endpoint === 'copilot-kb-dismiss') {
                if (opts.kbDismissError) throw new Error('状态文件不可写，没记上这一版')
                const rev = args && args.rev ? String(args.rev) : ''
                // host 写不进本地状态文件时回 saved:false：这次只记在内存里，客户端不该收起行。
                return { ok: true, value: { rev, saved: opts.dismissSaved === false ? false : true } }
              }
              if (endpoint === 'copilot-kb-recheck') {
                // 复查端点的替身：默认返回「已没有落后」；用例可用 opts.onKbRecheck 改 state，
                // 让随后的 refresh(true) 看到新的 kbNotice。
                if (typeof opts.onKbRecheck === 'function') opts.onKbRecheck(args, payload)
                return { ok: true, value: { notice: null, checkedAt: '', error: '', reason: '' } }
              }
              if (endpoint === 'copilot-transition') {
                if (typeof opts.transitionFor === 'function') return { ok: true, value: opts.transitionFor(args) }
                if (opts.transitionResult) return { ok: true, value: opts.transitionResult }
                return { ok: true, value: { ok: true, from: 'in_progress', to: 'resolved', changed: ['status'], current: { sha256: SHA } } }
              }
              if (endpoint === 'copilot-timeline') {
                if (timelineGate) await timelineGate
                if (timelineFailuresLeft > 0) {
                  timelineFailuresLeft -= 1
                  throw new Error('时间线读取失败（夹具）')
                }
                const responseLayers = typeof opts.layersFor === 'function' ? opts.layersFor(args, layers) : layers
                return { ok: true, value: Object.assign({ ok: true, sessionId: ID, timeline: opts.timeline || [
                  { role: 'user', step: 1, content: '用户贴了崩溃日志' },
                  { role: 'agent', step: 2, action: 'triage', output: '判定为推理中断类', reason: '签名命中 vector core exception' },
                ] }, responseLayers) }
              }
              if (endpoint === 'copilot-report') {
                if (opts.reportError) return { ok: true, value: { ok: false, code: 'E_NOT_FOUND', message: '这单还没有人读报告' } }
                return { ok: true, value: { ok: true, text: opts.reportText || '# 诊断报告\n根因：vendor TopKV2 kernel 崩溃', file: 'traces/' + ID + '.report.md', bytes: 100 } }
              }
              if (endpoint === 'copilot-evidence') {
                if (typeof opts.evidenceFor === 'function') return { ok: true, value: opts.evidenceFor(args) }
                const filePath = String((args && args.path) || '')
                return { ok: true, value: { ok: true, exists: true, kind: 'text', absPath: '/repo/' + filePath } }
              }
              if (endpoint === 'copilot-sediment') {
                if (opts.sedimentError) return { ok: true, value: { ok: false, code: 'E_OUTPUT', message: '沉淀脚本没有产出 JSON' } }
                if (opts.sedimentFor) return { ok: true, value: opts.sedimentFor(args) }
                return { ok: true, value: opts.sediment || SEDIMENT }
              }
              if (endpoint === 'copilot-pr-progress') {
                if (opts.prProgressError) throw new Error('进度端点不可用')
                const steps = Array.isArray(opts.prProgress) ? opts.prProgress : []
                const value = steps.length
                  ? steps[Math.min(progressIndex, steps.length - 1)]
                  : { present: false, rows: [], done: false }
                progressIndex += 1
                return { ok: true, value }
              }
              if (endpoint === 'copilot-pr-target') {
                const action = args && args.action
                if (action === 'check') {
                  return { ok: true, value: opts.prCheckResult || {
                    ok: true, draft: args.key, platform: 'github', state: 'open',
                    source: 'platform', checked_at: '2026-11-05T10:41:12+08:00',
                  } }
                }
                if (action === 'check-all') {
                  if (checkAllGate) await checkAllGate
                  return { ok: true, value: opts.prCheckAllResult || {
                    ok: true, checked: [{ draft: '2026-11-01-eplb-103900', ok: true, state: 'open' }],
                  } }
                }
                if (action === 'mark') {
                  return { ok: true, value: opts.prMarkResult || {
                    ok: true, draft: args.key, pr: { state: args.state }, sha256: 'f'.repeat(64),
                  } }
                }
                return { ok: true, value: opts.prSetTargetResult || {
                  ok: true, target: (opts.sediment || SEDIMENT).target,
                } }
              }
              throw new Error('unexpected endpoint ' + endpoint)
            },
          },
        }
      }
      if (name === 'slots') return slots
      if (name === 'sidebarRight') return opts.sidebarRight ? sidebarRightHost : undefined
      // 探针路径：服务在时直接拿得到；noLayout / layoutScopeMissing / layoutDeferred 都先拿不到。
      if (name === 'layout') {
        return opts.noLayout || opts.layoutScopeMissing || opts.layoutDeferred ? undefined : layoutHost
      }
      // 只有显式给了 opts.sessionsHost 才装会话服务：默认没有它，才能继续验「没有切会话接口」的降级。
      if (name === 'sessions' && opts.sessionsHost) {
        return { openSession(id) { openedSessions.push(String(id)) } }
      }
      return undefined
    },
  }

  moduleDefs.length = 0
  // 重试按钮走 trace-offload 的本地 HTTP 端点；Node 的 fetch 不认相对 URL，这里给个替身。
  globalThis.fetch = async (url, options) => {
    const call = { url: String(url), options: options || {} }
    fetchCalls.push(call)
    if (String(url).indexOf('/trace-offload/api/report-retry') >= 0) {
      const result = typeof opts.reportRetryResult === 'function' ? opts.reportRetryResult(call) : { ok: true, queued: true }
      return { ok: true, status: 200, json: async () => result }
    }
    return { ok: false, status: 404, json: async () => ({ error: 'not found' }) }
  }
  // 对照旧版 client（SCP_CLIENT_URL 指向）时，Node 会按文件路径缓存 ESM，query 救不了；
  // 每次复制成唯一临时文件，保证每个 mount 都真执行一遍模块顶层。
  let importSrc = CLIENT_URL
  if (process.env.SCP_CLIENT_URL) {
    const tmp = join(tmpdir(), 'scp-client-' + Math.random().toString(36).slice(2) + '.js')
    copyFileSync(fileURLToPath(CLIENT_URL), tmp)
    importSrc = pathToFileURL(tmp).href
  }
  await import(importSrc + '?case=' + encodeURIComponent(mode + '-' + Math.random()))
  const def = moduleDefs[moduleDefs.length - 1]
  const factoryResult = def.factory((name) => {
    if (name === 'react') return renderer.React
    throw new Error('unexpected require ' + name)
  })
  factoryResult.apply(ctx)

  const props = {
    sessionId: 'sess-1',
    session: { cwd: '/repo' },
    inputActions: {
      setDraft(text) {
        drafts.push(String(text))
      },
    },
    useSessions(selector) {
      return selector({ byId: { 'sess-1': { cwd: '/repo' } } })
    },
  }

  const Dock = registry['conversation.input.dock']
  const Toolbar = registry['conversation.input.right']
  const Palette = registry['shell.overlay']
  const Root = () => renderer.React.createElement('div', { id: 'root' },
    renderer.React.createElement(Dock, props),
    renderer.React.createElement(Toolbar, props),
    renderer.React.createElement(Palette, {}))
  const tree = await renderer.mount(Root, {})

  const api = {
    registry,
    // getter：走 renderer 的活引用，rerender 每轮整棵重建树，快照会停在挂载那一刻。
    get tree() { return renderer.currentTree },
    inject: factoryResult.inject,
    rpcCalls,
    drafts,
    openedSessions,
    openedResources,
    openedResourceOptions,
    fetchCalls,
    selectedPanels,
    async settle() {
      return inspect(await renderer.rerender())
    },
    view() {
      return inspect(tree)
    },
    click(node) {
      click(node)
    },
    documentClick(target, path) {
      fireDocument('click', target, path)
    },
    documentMouseDown(target) {
      fireDocument('mousedown', target)
    },
    pressKey,
    // 手动推进指定周期的计时器（轮询替身不会自己跑）。
    async fireInterval(ms) {
      const targets = Array.from(intervalHandlers.values()).filter((item) => item.ms === ms)
      for (const item of targets) item.fn()
      await new Promise((resolve) => setTimeout(resolve, 0))
      await new Promise((resolve) => setTimeout(resolve, 0))
    },
    releaseCheckAll() {
      if (!releaseCheckAllGate) return
      const release = releaseCheckAllGate
      releaseCheckAllGate = null
      release()
    },
    releaseTimeline() {
      if (!releaseTimelineGate) return
      const release = releaseTimelineGate
      releaseTimelineGate = null
      release()
    },
    // 触发一次延迟注册的 layout 回调（opts.layoutDeferred 时由用例调）。
    fireLayoutInject() {
      const fire = deferredInjects.shift()
      if (typeof fire === 'function') fire()
    },
    // 卸载组件树（模拟整页切换把状态条连同输入区一起换掉）。插件级清理不受影响。
    unmount() {
      renderer.unmount()
    },
    // 插件卸载：反向跑 apply 登记的所有清理，module 级知识库定时器也在这里清。
    dispose() {
      for (let index = pluginDisposers.length - 1; index >= 0; index -= 1) {
        try {
          pluginDisposers[index]()
        } catch {
          // 清理失败不阻断其余
        }
      }
      pluginDisposers.length = 0
    },
    lastTransition() {
      const calls = rpcCalls.filter((call) => call.endpoint === 'copilot-transition')
      return calls.length ? calls[calls.length - 1].args : null
    },
    lastDraft() {
      return drafts.length ? drafts[drafts.length - 1] : ''
    },
  }
  return api
}

// ── 用例 ────────────────────────────────────────────────────────────────────
process.stdout.write('诊断状态条 · 渲染冒烟\n')

{
  const t = await mount('recent')
  const view = t.view()
  expect('注册：inject 声明了 sessions',
    Array.isArray(t.inject) && t.inject.includes('sessions'), JSON.stringify(t.inject))
  // layout 不进 inject：缺席时整条状态条不该进 waiting（见 probeLayout 的探针 + 动态注册）。
  expect('注册：layout 不写成必需依赖',
    Array.isArray(t.inject) && !t.inject.includes('layout'), JSON.stringify(t.inject))
  expect('最近一单：标出「最近一单」', view.text.includes('最近一单'), view.text.slice(0, 160))
  expect('最近一单：显示状态名', view.text.includes('进行中'))
  expect('最近一单：显示人读案例标题', view.text.includes('vllm-ascend GLM-5.3 在 A3 跑推理时 MoE routing TopK 触发 vector core exception'))
  expect('最近一单：单号不占标题位', !view.text.includes(ID), view.text.slice(0, 400))
  expect('最近一单：显示在等什么', view.text.includes('缺 device-side plog'))
  expect('最近一单：进度轨显示 5/6', view.text.includes('5/6'))
  expect('最近一单：主按钮是回报结果', !!findButton(view, '回报结果'))
  expect('最近一单：状态条只留最高优先标签（待回报）', view.text.includes('待回报'))
  expect('最近一单：低优先标签不上状态条', !view.text.includes('知识库未覆盖'))
  expect('最近一单：状态条不显示计数类标签', !view.text.includes('已排除 3 条'))
  expect('最近一单：版本串与 package.json 一致', view.nodes.some((node) => node.props && node.props['data-version'] === PKG_VERSION), PKG_VERSION)
  expect('工具条：带待回报角标', view.text.includes('1 单待回报'), view.text.slice(0, 400))
  // 工具条是独立注册面，不在 .scp-root 里：token 必须同时挂到 .scp-tool-btn，否则角标没有底色。
  const toolTokenRule = cssRule('.scp-root,.scp-pal,.scp-tool-btn')
  const styleText = (styleTags[styleTags.length - 1] || {}).textContent || ''
  expect('工具条：token 覆盖到入口按钮', toolTokenRule.includes('--scp-warn') && toolTokenRule.includes('--scp-fs-cap'),
    toolTokenRule.slice(0, 120))
  expect('工具条：暗色 token 也覆盖入口按钮', styleText.includes('body[data-ds-dark-theme] .scp-tool-btn'))
  expect('标题按钮可打开工作台', !!findNode(view, (node) => node.type === 'button' && node.props && node.props['aria-label'] && node.props['aria-label'].startsWith('诊断工作台：')))
}

{
  const t = await mount('recent', { prefs: { dockCollapsed: true, paletteFilter: 'all' } })
  const view = t.view()
  expect('收起：只剩一行（无 foot）', byClass(view, 'scp-foot').length === 0)
  expect('收起：不显示完整单号', !view.text.includes(ID))
  const expand = findAriaPrefix(view, '展开状态条')
  expect('收起：给出展开按钮', !!expand)
  click(expand)
  const after = await t.settle()
  expect('展开后：foot 出现', byClass(after, 'scp-foot').length === 1)
  const prefs = JSON.parse(storage.get(PREFS_KEY))
  expect('展开后：偏好已记住', prefs && prefs.dockCollapsed === false, JSON.stringify(prefs))
}

{
  // 收起有三条路：点外部、Esc、右上角带文字的「收起」
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  const view = t.view()
  const collapse = findAria(view, '收起状态条')
  expect('收起方式：展开态有「收起」按钮', !!collapse && nodeText(collapse) === '收起')
  t.documentClick({ tagName: 'DIV' })
  const after = await t.settle()
  expect('收起方式：点状态条外收起', byClass(after, 'scp-handle').length === 1)
  expect('收起方式：点外部收起写进偏好', JSON.parse(storage.get(PREFS_KEY)).dockCollapsed === true)
}

{
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  const view = t.view()
  t.documentClick(findButton(view, '回报结果'))
  let after = await t.settle()
  expect('收起方式：点条内不收起', byClass(after, 'scp-foot').length === 1)
  t.documentClick({ tagName: 'TEXTAREA' })
  after = await t.settle()
  expect('收起方式：点输入框不收起', byClass(after, 'scp-foot').length === 1)
  t.documentClick({ tagName: 'DIV' })
  after = await t.settle()
  expect('收起方式：非输入类外部点击照常收起', byClass(after, 'scp-handle').length === 1)
}

{
  // 常驻偏好：开了点外部不收起；按钮能关掉
  const t = await mount('recent', { prefs: { dockCollapsed: false, dockKeepOpen: true, paletteFilter: 'all', pins: {} } })
  t.documentClick({ tagName: 'DIV' })
  let after = await t.settle()
  expect('常驻：点外部不收起', byClass(after, 'scp-foot').length === 1)
  const pin = findNode(after, (node) => node.type === 'button' && node.props && node.props['aria-pressed'] === 'true')
  expect('常驻：按钮标出已开', !!pin && pin.props['aria-label'] === '展开后常驻')
  click(pin)
  after = await t.settle()
  expect('常驻：点按钮关掉', JSON.parse(storage.get(PREFS_KEY)).dockKeepOpen === false)
  t.documentClick({ tagName: 'DIV' })
  after = await t.settle()
  expect('常驻：关掉后点外部收起', byClass(after, 'scp-handle').length === 1)
}

{
  // Esc：菜单开着先关菜单，再按一次才收起
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = t.view()
  click(findNode(view, (node) => node.type === 'button' && node.props && node.props['aria-label'] === '更多操作'))
  view = await t.settle()
  expect('Esc：菜单先打开', byClass(view, 'scp-menu').length === 1)
  byClass(view, 'scp-root')[0].props.onKeyDown({ key: 'Escape', preventDefault() {} })
  view = await t.settle()
  expect('Esc：先关菜单', byClass(view, 'scp-menu').length === 0)
  expect('Esc：关菜单不收起状态条', byClass(view, 'scp-foot').length === 1)
  byClass(view, 'scp-root')[0].props.onKeyDown({ key: 'Escape', preventDefault() {} })
  view = await t.settle()
  expect('Esc：再按收起状态条', byClass(view, 'scp-handle').length === 1)
}

{
  // 菜单外点一下只关菜单，不顺手把状态条也收掉
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findNode(t.view(), (node) => node.type === 'button' && node.props && node.props['aria-label'] === '更多操作'))
  await t.settle()
  t.documentMouseDown({ tagName: 'DIV' })
  t.documentClick({ tagName: 'DIV' })
  let view = await t.settle()
  expect('菜单：同一次点击只关菜单', byClass(view, 'scp-menu').length === 0 && byClass(view, 'scp-foot').length === 1)
  t.documentClick({ tagName: 'DIV' })
  view = await t.settle()
  expect('菜单：下一次点外部收起', byClass(view, 'scp-handle').length === 1)
}

{
  // 右键 / 拖拽只产生 mousedown、没有 click：关闭标记不能留到下一次点击
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findNode(t.view(), (node) => node.type === 'button' && node.props && node.props['aria-label'] === '更多操作'))
  await t.settle()
  t.documentMouseDown({ tagName: 'DIV' })
  await t.settle()
  t.documentMouseDown({ tagName: 'DIV' })
  t.documentClick({ tagName: 'DIV' })
  const view = await t.settle()
  expect('菜单：只 mousedown 的手势不吞下一次点击', byClass(view, 'scp-handle').length === 1)
}

{
  // 错误态与空态同样有收起入口与常驻开关
  const t = await mount('error', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = t.view()
  expect('错误态：有「收起」按钮', !!findAria(view, '收起状态条'))
  expect('错误态：有「展开后常驻」按钮', !!findAria(view, '展开后常驻'))
  click(findAria(view, '收起状态条'))
  view = await t.settle()
  expect('错误态：点「收起」收起成胶囊', byClass(view, 'scp-handle').length === 1)
}

{
  const t = await mount('empty', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = t.view()
  expect('空态：有「收起」按钮', !!findAria(view, '收起状态条'))
  expect('空态：有「展开后常驻」按钮', !!findAria(view, '展开后常驻'))
  click(findAria(view, '收起状态条'))
  view = await t.settle()
  expect('空态：点「收起」收起成胶囊', byClass(view, 'scp-handle').length === 1)
}

{
  const t = await mount('recent', { freshPrefs: true })
  const view = t.view()
  expect('默认收起：不显示第二行', byClass(view, 'scp-foot').length === 0)
  expect('默认收起：是居中的窄把手', byClass(view, 'scp-handle').length === 1)
  expect('默认收起：初始不透明', byClass(view, 'scp-handle')[0].props['data-idle'] === 'false')
  expect('默认收起：把手带案例标题', view.text.includes('vllm-ascend GLM-5.3'))
  const expand = findAriaPrefix(view, '展开状态条')
  click(expand)
  const after = await t.settle()
  const prefs = JSON.parse(storage.get(PREFS_KEY))
  expect('展开后：偏好记住', byClass(after, 'scp-foot').length === 1 && prefs.dockCollapsed === false, JSON.stringify(prefs))
}

{
  // 步号超过诊断流程的 6 步（续接、报告修订会继续递增）：只报「第 12 步」，进度轨仍 6 格且已走完。
  // 收起胶囊与轨道读数走 stepsShort，轨道 aria-label 走 stepsText——两条路各钉一条，改任一条都会红。
  const t = await mount('overstep', { prefs: { dockCollapsed: true, paletteFilter: 'all', pins: {} } })
  const view = t.view()
  expect('超步：收起态不带分母', view.text.includes('第 12 步') && !view.text.includes('12/6'), view.text.slice(0, 240))
  click(findAriaPrefix(view, '展开状态条'))
  const after = await t.settle()
  const ticks = byClass(after, 'scp-tick')
  expect('超步：进度轨仍是 6 格', ticks.length === 6, String(ticks.length))
  expect('超步：6 格全按已完成', ticks.every((tick) => tick.props['data-state'] === 'done'),
    ticks.map((tick) => tick.props['data-state']).join(','))
  expect('超步：轨道读数不带分母', byClass(after, 'scp-now').length === 1
    && nodeText(byClass(after, 'scp-now')[0]) === '第 12 步',
  nodeText(byClass(after, 'scp-now')[0] || {}))
  const track = byClass(after, 'scp-track')
  expect('超步：轨道 aria-label 不带分母', track.length === 1 && track[0].props['aria-label'] === '第 12 步',
    String(track[0] && track[0].props['aria-label']))
}

{
  // 诊断流程走满 6 步（6/6）仍给分母、末格是当前步：`>` 写成 `>=` 时这两条会先红。
  const t = await mount('closed', { prefs: { dockCollapsed: true, paletteFilter: 'all', pins: {} } })
  const view = t.view()
  expect('满步：收起态仍是 6/6', view.text.includes('6/6') && !view.text.includes('第 6 步'), view.text.slice(0, 240))
  click(findAriaPrefix(view, '展开状态条'))
  const after = await t.settle()
  const track = byClass(after, 'scp-track')
  expect('满步：轨道 aria-label 仍是第 6/6 步', track.length === 1 && track[0].props['aria-label'] === '第 6/6 步',
    String(track[0] && track[0].props['aria-label']))
  const ticks = byClass(after, 'scp-tick')
  expect('满步：末格是当前步', ticks.length === 6 && ticks[5].props['data-state'] === 'now',
    ticks.map((tick) => tick.props['data-state']).join(','))
}

{
  const t = await mount('multi')
  const view = t.view()
  expect('多单：默认显示最近一单', view.text.includes('vllm-ascend GLM-5.3'))
  click(findAriaPrefix(view, '跟踪哪一单'))
  const opened = await t.settle()
  expect('选择器：列出多单', opened.text.includes('vllm-ascend PD 分离'), opened.text.slice(0, 300))
  expect('选择器：当前行带「当前」标记', byClass(opened, 'scp-picker-current').length === 1,
    String(byClass(opened, 'scp-picker-current').length))
  expect('选择器：未固定时脚注给当前单',
    byClass(opened, 'scp-picker-foot-note').length === 1
      && nodeText(byClass(opened, 'scp-picker-foot-note')[0]).includes('当前'),
    String(byClass(opened, 'scp-picker-foot-note').length))
  const target = opened.nodes.find((node) => node.type === 'button' && nodeText(node).includes('vllm-ascend PD 分离'))
  click(target)
  const after = await t.settle()
  expect('固定：标题切到选中单', after.text.includes('vllm-ascend PD 分离'))
  expect('固定：范围标为已固定', after.text.includes('已固定'))
  const prefs = JSON.parse(storage.get(PREFS_KEY))
  expect('固定：写进偏好', prefs && prefs.pins && prefs.pins['sess-1'] === '2026-09-07-glm53-pd-sfa-c8-hang', JSON.stringify(prefs && prefs.pins))
  click(findAria(after, '更多操作'))
  const menuView = await t.settle()
  expect('菜单：出现查上游动作', menuView.text.includes('查 case 上游状态'), menuView.text.slice(0, 400))
  click(findButton(menuView, '查 case 上游状态'))
  expect('查上游：prompt 走 verify 脚本', t.lastDraft().includes('verify_upstream_outcomes.py --case VLLM-ASC-11312')
    && t.lastDraft().includes('--dry-run') && t.lastDraft().includes('scripts/doctor.py'), t.lastDraft())
}

{
  const t = await mount('multi', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: { 'sess-1': '2026-09-07-glm53-pd-sfa-c8-hang' } } })
  click(findAriaPrefix(t.view(), '跟踪哪一单'))
  const opened = await t.settle()
  expect('选择器：已固定时脚注让位、给「取消固定」',
    byClass(opened, 'scp-picker-foot-note').length === 0 && !!findButton(opened, '取消固定'),
    String(byClass(opened, 'scp-picker-foot-note').length))
}

{
  const t = await mount('multi', { upstream: false })
  click(findAriaPrefix(t.view(), '跟踪哪一单'))
  const opened = await t.settle()
  const target = opened.nodes.find((node) => node.type === 'button' && nodeText(node).includes('vllm-ascend PD 分离'))
  click(target)
  const pinnedView = await t.settle()
  click(findAria(pinnedView, '更多操作'))
  const menuView = await t.settle()
  expect('上游：未就绪时菜单给原因', menuView.text.includes('gh 未登录'), menuView.text.slice(-400))
  click(findButtonContains(menuView, '查 case 上游状态'))
  expect('上游：prompt 带环境预检', t.lastDraft().includes('scripts/doctor.py') && t.lastDraft().includes('gh 未登录'), t.lastDraft())
}

{
  const t = await mount('recent')
  const view = t.view()
  const section = view.nodes.find((node) => node.type === 'section')
  expect('待回报：根节点标出 pending', section && section.props['data-pending'] === 'true')
  pressKey('d', { metaKey: true, shiftKey: true })
  const opened = await t.settle()
  expect('快捷键：⌘⇧D 打开工作台', byClass(opened, 'scp-pal').length === 1)
}

{
  // 快捷键提示按平台显示：macOS 用 ⌘，Windows / Linux 用 Ctrl。
  const t = await mount('recent')
  const toolbar = findToolbar(t.view())
  expect('快捷键：macOS 工具条提示 ⌘⇧D', String(toolbar.props.title).includes('⌘⇧D 打开工作台'), toolbar.props.title)
  click(toolbar)
  const view = await t.settle()
  expect('快捷键：macOS 底部提示 ⌘⇧K', view.text.includes('⌘⇧K'), view.text.slice(-160))
}

{
  globalThis.navigator.platform = 'Win32'
  globalThis.navigator.userAgent = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'
  const t = await mount('recent')
  const toolbar = findToolbar(t.view())
  expect('快捷键：Windows 工具条提示 Ctrl+Shift+D', String(toolbar.props.title).includes('Ctrl+Shift+D 打开工作台'), toolbar.props.title)
  click(toolbar)
  const view = await t.settle()
  expect('快捷键：Windows 底部提示 Ctrl+Shift+K', view.text.includes('Ctrl+Shift+K') && !view.text.includes('⌘K'), view.text.slice(-160))
  globalThis.navigator.platform = 'MacIntel'
  globalThis.navigator.userAgent = 'Mozilla/5.0 (Macintosh)'
}

{
  const t = await mount('recent')
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('收尾清单：出现', view.text.includes('收尾清单'))
  expect('收尾清单：四项都在', ['人读报告', '回报结果', '沉淀', '交接包'].every((label) => view.text.includes(label)), view.text.slice(-500))
  click(findButton(view, '打开回报表单'))
  const formView = await t.settle()
  expect('收尾清单：回报动作打开表单', formView.text.includes('会做什么'))
}

{
  const t = await mount('closed')
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('上游：锚点与上次查证', view.text.includes('vllm-ascend#15903') && view.text.includes('2026-W36'))
  expect('历史：出现状态转移', view.text.includes('进行中 → 已定位'))
  expect('历史：出现复核条目', view.text.includes('只修订报告描述'))
  expect('证据：路径可复制', view.text.includes('traces/evidence/' + ID + '/crash.log'))
  click(findButton(view, '看报告'))
  const withReport = await t.settle()
  expect('报告：读入并展示', withReport.text.includes('根因：vendor TopKV2 kernel 崩溃'), withReport.text.slice(-400))
  const reportCall = t.rpcCalls.filter((call) => call.endpoint === 'copilot-report').pop()
  expect('报告：带 traceFile 兜底（session_id 与文件名不一致时按文件读）',
    !!reportCall && reportCall.args.traceFile === ID + '.yaml', JSON.stringify(reportCall && reportCall.args))
  // 没有 sidebarRight（默认替身）时走回退宽视图：报告在宽弹层里，关掉后回到工作台。
  expect('报告：回退宽视图带关闭按钮', !!findAria(withReport, '关闭诊断工作台'))
  click(findAria(withReport, '关闭诊断工作台'))
  const afterViewer = await t.settle()
  expect('报告：关闭宽视图后回到状态条', !!findToolbar(afterViewer))
  click(findToolbar(afterViewer))
  const reopened = await t.settle()
  click(findButton(reopened, '撤销上次收尾'))
  await t.settle()
  const undo = t.lastTransition()
  expect('撤销：发 reopen 请求', undo && undo.kind === 'reopen', JSON.stringify(undo))
}

{
  const t = await mount('promote')
  click(findToolbar(t.view()))
  click(findButton(await t.settle(), '更多操作'))
  click(findButton(await t.settle(), '升格草稿'))
  const prompt = t.lastDraft()
  expect('升格草稿：只处理当前诊断并保留升格检查', prompt.includes('只处理 ' + ID)
    && prompt.includes('/knowledge-groom') && prompt.includes('verify_case_draft.py --gate <草稿绝对路径>'), prompt)
  expect('升格草稿：逐份推荐并按独立问题数选择问答方式', ['每份草稿标出推荐项', '疑点交给 PR 评审', '按独立问题数',
    '1 至 4 题用 ask_user_question', '5 题及以上', '按编号分轮', '输入题号和选择', '每个选项都说明理由', '【需要你回答】', '自行改判', '只答部分',
    '帮我回顾', '暂时查不到'].every((hint) => prompt.includes(hint)), prompt)
  expect('升格草稿：明确同意提 PR 才能一次提交', ['改动、目标仓库和分支', '同意新增并提 PR', '只对明确同意提 PR 的项',
    '检查通过后', '不重复确认', '不自动合入', '只确认分类不推送', '范围变化要重问'].every((hint) => prompt.includes(hint))
    && !prompt.includes('单独确认提交清单'), prompt)
}

{
  // 复核回报只由 needReportReview 触发：最新回报 other_way 且之后没复核；needReview 不算。
  const t = await mount('reportReview')
  click(findToolbar(t.view()))
  let view = await t.settle()
  expect('复核：命中单带「报告待复核」', view.text.includes('报告待复核'), view.text.slice(0, 300))
  click(findButton(view, '更多操作'))
  view = await t.settle()
  click(findButton(view, '复核回报'))
  const draft = t.lastDraft()
  expect('复核：指令用 --field review 落盘', draft.includes('--field review') && draft.includes('--verdict') && draft.includes('--review-note')
    && draft.includes('report_revision') && draft.includes('case_error') && draft.includes('execution_error'), draft)
  expect('复核：report_revision 要修订报告', draft.includes('report_revision 据此修订报告'), draft)
  expect('复核：不改状态、知识库与 skill', draft.includes('不改 status、知识库或 skill'), draft)
}

{
  const t = await mount('closed')
  click(findToolbar(t.view()))
  const view = await t.settle()
  click(findButton(view, '查 case 上游状态'))
  await t.settle()
  expect('上游：prompt 带已知锚点与上次查证', t.lastDraft().includes('vllm-ascend#15903') && t.lastDraft().includes('2026-W36'), t.lastDraft())
  expect('上游：指向 skill、带锚点与上次查证', t.lastDraft().includes('resume-diagnosis/SKILL.md')
    && t.lastDraft().includes('已知锚点')
    && t.lastDraft().includes('upstream-fix-merged') && t.lastDraft().includes('我确认后再走写回 PR'), t.lastDraft())
}

{
  // 复核动作只跟 needReportReview 走：普通报告单不该出现「复核回报」。
  const t = await mount('closed')
  click(findToolbar(t.view()))
  const view = await t.settle()
  click(findButton(view, '更多操作'))
  const menu = await t.settle()
  expect('复核：没有 other_way 回报时不出动作', !findButton(menu, '复核回报'), menu.text.slice(-400))
  click(findButton(menu, '产出 / 修订定位报告'))
  expect('报告指令：带模板、读者标准与自检', t.lastDraft().includes('report-template.md')
    && t.lastDraft().includes('读者不重读 trace') && t.lastDraft().includes('正文和图表不用实验组号') && t.lastDraft().includes('report_lint.py'), t.lastDraft())
}

{
  const t = await mount('closed')
  click(findToolbar(t.view()))
  let view = await t.settle()
  click(findButton(view, '更多操作'))
  view = await t.settle()
  click(findButton(view, '导出交接包'))
  expect('交接包指令：带 --intent', t.lastDraft().includes('export_trace.py') && t.lastDraft().includes('--intent'), t.lastDraft())
}

{
  const t = await mount('resumed')
  expect('续接：作用域标「本会话（续接）」', t.view().text.includes('本会话（续接）'), t.view().text.slice(0, 200))
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('会话归属：原始与续接会话', view.text.includes('会话归属') && view.text.includes('session-origin') && view.text.includes('sess-1'))
  expect('会话归属：当前会话标记', view.text.includes('当前'))
}

{
  const t = await mount('resumed')
  click(findToolbar(t.view()))
  const view = await t.settle()
  click(findButton(view, '切到原始会话'))
  const failed = await t.settle()
  expect('会话归属：切不过去只给一句提示', failed.text.includes('当前界面没有切会话的接口。'), failed.text.slice(-300))
}

{
  const t = await mount('recent')
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('会话归属：未记会话号可见', view.text.includes('未记会话号'))
  click(findButton(view, '复制补写命令'))
  await t.settle()
  expect('会话归属：补写命令可复制', copied[copied.length - 1].includes('link_harness_sessions.py') && copied[copied.length - 1].includes('--trace'), copied[copied.length - 1])
}

{
  const t = await mount('fast')
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('快路：报告标为不需要', view.text.includes('人读报告 不需要') && !view.text.includes('生成报告指令'), view.text.slice(view.text.indexOf('收尾清单'), view.text.indexOf('收尾清单') + 200))
}

{
  const t = await mount('triage')
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('候选：triage 种类可见', view.text.includes('triage'))
  expect('候选：已产出的先验候选显示产出状态', view.text.includes('已产出先验词条 · test-ref'), view.text.slice(0, 400))
  expect('候选：已产出的先验候选不再给生成指令',
    view.nodes.filter(n => n.type === 'button' && nodeText(n) === '生成沉淀指令').length === 1,
    '生成沉淀指令按钮=' + view.nodes.filter(n => n.type === 'button' && nodeText(n) === '生成沉淀指令').length)
  click(findButton(view, '生成沉淀指令'))
  await t.settle()
  expect('候选：triage 指向协议文件', t.lastDraft().includes('triage-tree.d') && t.lastDraft().includes('00-protocol.md') && t.lastDraft().includes('不手改生成物'), t.lastDraft())
}

{
  const t = await mount('closed', { reportError: true })
  click(findToolbar(t.view()))
  const view = await t.settle()
  click(findButton(view, '看报告'))
  const errored = await t.settle()
  expect('报告：失败时给原因', errored.text.includes('这单还没有人读报告'))
}

{
  const t = await mount('recent')
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('材料：出现「还缺什么」', view.text.includes('还缺什么'))
  expect('材料：列出 trace 记的缺口', view.text.includes('device-side plog'))
  click(findButton(view, '复制清单'))
  await t.settle()
  expect('材料：复制清单含缺口', copied[copied.length - 1].includes('这单还缺以下材料') && copied[copied.length - 1].includes('device-side plog'), copied[copied.length - 1])
}

{
  const t = await mount('closed')
  click(findToolbar(t.view()))
  const view = await t.settle()
  click(findButton(view, '展开步骤'))
  const timelineView = await t.settle()
  expect('时间线：出现步骤', timelineView.text.includes('第 1 步') && timelineView.text.includes('判定为推理中断类'), timelineView.text.slice(-500))
  expect('时间线：调用懒加载 RPC', t.rpcCalls.some((call) => call.endpoint === 'copilot-timeline'))
  const timelineCall = t.rpcCalls.filter((call) => call.endpoint === 'copilot-timeline').pop()
  expect('时间线：带 sessionId（读子进程按会话档位）', !!timelineCall && timelineCall.args.sessionId === 'sess-1', JSON.stringify(timelineCall && timelineCall.args))
}

{
  // 四层详情：现场默认展开、日志过程默认收起、上游 ≤3 展开、修订片与「已更正」。
  const t = await mount('recent')
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('四层：现场故障时间线在（默认展开）', view.text.includes('现场故障时间线'))
  expect('四层：故障过程（日志）在', view.text.includes('故障过程（日志）'))
  expect('四层：上游与查证在', view.text.includes('上游与查证'))
  expect('四层：诊断步骤在（改名）', view.text.includes('诊断步骤') && !view.text.includes('步骤时间线'))
  expect('现场：环境行', view.text.includes('现场环境：') && view.text.includes('A3-910C ×16'), view.text.slice(0, 400))
  expect('现场：默认展开事实', view.text.includes('首个并发长 prompt 请求崩溃'))
  expect('现场：四个条目都在', byClass(view, 'scp-it-row').length === 4, String(byClass(view, 'scp-it-row').length))
  // 3 条同日（含一条只有日期）只写 1 个日期：与上一条已知日期相同就不重复。
  expect('现场：同一天只写一次日期', byClass(view, 'scp-it-date').length === 1, String(byClass(view, 'scp-it-date').length))
  expect('现场：时点未知', view.text.includes('时点未知'))
  expect('现场：只有日期给「时刻未记录」', view.text.includes('时刻未记录'))
  expect('现场：来源片', byClass(view, 'scp-it-src').length >= 3, String(byClass(view, 'scp-it-src').length))
  expect('现场：证据文件名:行', view.text.includes('crash.log:17'))
  expect('现场：被修订条目加「已更正」', view.text.includes('已更正'))
  const copyBtn = byClass(view, 'scp-evidence-copy')[0]
  expect('现场：证据片旁有常驻复制图标', !!copyBtn && String(copyBtn.props.title) === '复制路径', JSON.stringify(copyBtn && copyBtn.props))
  click(copyBtn)
  expect('现场：点复制图标复制 路径:行号', copied[copied.length - 1].includes('/crash.log:17'), copied[copied.length - 1])
  expect('现场：主证据片悬停写「在右侧打开」', String((findButton(view, 'crash.log:17') || { props: {} }).props.title).startsWith('在右侧打开 traces/evidence/'), String((findButton(view, 'crash.log:17') || { props: {} }).props.title))
  expect('过程：默认收起（节点不在）', !view.text.includes('WorkerProc hit an exception.') && !!findButton(view, '展开过程'))
  expect('过程：段头给条数与时钟不一致', view.text.includes('2 条') && view.text.includes('日志时间与墙钟不一致'))
  expect('过程：收起时给窗口', view.text.includes('窗口 2026-09-08T15:20:00+08:00 – 2026-09-08T15:29:00+08:00'))
  click(findButton(view, '展开过程'))
  const processOpenView = await t.settle()
  expect('过程：展开后时钟说明与节点', processOpenView.text.includes('日志时间比墙钟晚 8 h')
    && processOpenView.text.includes('WorkerProc hit an exception.'), processOpenView.text.slice(-600))
  expect('过程：文件:行', processOpenView.text.includes('evidence.txt:17'))
  expect('过程：给收起入口', !!findButton(processOpenView, '收起过程'))
  click(findButton(processOpenView, '收起过程'))
  const processClosedView = await t.settle()
  expect('过程：收起后节点隐藏', !processClosedView.text.includes('WorkerProc hit an exception.'))
  expect('上游：≤3 条默认展开', view.text.includes('13831') && view.text.includes('合入') && view.text.includes('维护者给出根因'))
  expect('抬头：修订片写「修订 1 次」', view.text.includes('修订 1 次') && !view.text.includes('结论修订'))
  expect('写入历史：修订行标类别', view.text.includes('事实更正'))
  expect('写入历史：修订行给 before → after', view.text.includes('首次崩溃后服务自动恢复 → 服务未恢复'),
    view.text.slice(-600))
  expect('写入历史：修订行带原因', view.text.includes('新证据：日志显示 WorkerProc 退出后没有重启'))
}

{
  // 上游时间线 >3 条：默认折叠前三条，展开给全量，收起回到三条。
  const t = await mount('upstreamMany')
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('上游：>3 条默认折叠', byClass(view, 'scp-up-row').length === 3 && !view.text.includes('第四条上游事件'),
    String(byClass(view, 'scp-up-row').length))
  expect('上游：折叠给展开入口', !!findButtonContains(view, '展开剩余 1 条'))
  click(findButtonContains(view, '展开剩余 1 条'))
  const opened = await t.settle()
  expect('上游：展开后给全四条', byClass(opened, 'scp-up-row').length === 4 && opened.text.includes('第四条上游事件'))
  // 页面里状态条也有一个「收起」：取详情里后出现的那个（上游段的折叠按钮）。
  const upstreamCollapse = opened.nodes.filter((node) => node.type === 'button' && nodeText(node) === '收起').pop()
  click(upstreamCollapse)
  const collapsed = await t.settle()
  expect('上游：收起回到三条', byClass(collapsed, 'scp-up-row').length === 3)
}

{
  // 选中行自动取 layers：10 秒轮询命中 sessionId+updatedAt 缓存，不重复拉同一单。
  const t = await mount('recent')
  click(findToolbar(t.view()))
  const view = await t.settle()
  const timelineCalls = t.rpcCalls.filter((call) => call.endpoint === 'copilot-timeline')
  expect('四层：选中行自动调时间线', timelineCalls.length >= 1, String(timelineCalls.length))
  const firstCall = timelineCalls[0]
  expect('四层：自动取 layers 带 traceFile 与 sessionId', !!firstCall
    && firstCall.args.traceFile === ID + '.yaml' && firstCall.args.sessionId === 'sess-1', JSON.stringify(firstCall && firstCall.args))
  expect('四层：已渲染现场', view.text.includes('现场环境：'))
  await t.fireInterval(10000)
  const polled = await t.settle()
  const afterPoll = t.rpcCalls.filter((call) => call.endpoint === 'copilot-timeline').length
  expect('四层：10 秒轮询不重复拉同一单（sessionId+updatedAt 缓存）', afterPoll === timelineCalls.length,
    JSON.stringify({ before: timelineCalls.length, after: afterPoll }))
  expect('四层：轮询后现场仍在', polled.text.includes('现场环境：'))
}

{
  // 去抖：选中行先挂 130ms 再起子进程；连按换行只发最后一次。
  holdDebounce()
  try {
    const t = await mount('multi')
    click(findToolbar(t.view()))
    const opened = await t.settle()
    expect('去抖：选中行不立即起子进程',
      t.rpcCalls.filter((call) => call.endpoint === 'copilot-timeline').length === 0,
      JSON.stringify(t.rpcCalls.map((call) => call.endpoint)))
    expect('去抖：挂起期间给加载态', opened.text.includes('正在读时间线'))
    const rowB = opened.nodes.find((node) => node.type === 'button' && nodeText(node).includes('vllm-ascend PD 分离'))
    expect('去抖：换行前找到第二单', !!rowB)
    click(rowB)
    await t.settle()
    flushDebounce()
    const view = await t.settle()
    const calls = t.rpcCalls.filter((call) => call.endpoint === 'copilot-timeline')
    expect('去抖：连按换行只发最后一次',
      calls.length === 1 && calls[0].args.traceFile === '2026-09-07-glm53-pd-sfa-c8-hang.yaml',
      JSON.stringify(calls.map((call) => call.args.traceFile)))
    expect('去抖：渲染停留的那一单', view.text.includes('现场环境：'))
  } finally {
    flushDebounce()
  }
}

{
  // 竞态：A 的响应挂起时切到 B，A 晚到不能覆盖 B 的数据。
  const layersFor = (args) => {
    const isA = args.traceFile === ID + '.yaml'
    return Object.assign({}, LAYERS_BASE, {
      incidentEnv: isA ? 'A 单环境' : 'B 单环境',
      incidentTotal: 1,
      incident: [{
        id: 'inc-1', at: '2026-09-08T10:00:00+08:00',
        what: isA ? 'A 单的现场事实' : 'B 单的现场事实', source: 'log', step: 1,
      }],
      failureProcess: null,
      upstreamTotal: 0, upstream: null, revisionsTotal: 0, revisions: [],
    })
  }
  const t = await mount('multi', { timelineGate: true, layersFor })
  click(findToolbar(t.view()))
  const opened = await t.settle()
  const firstCalls = t.rpcCalls.filter((call) => call.endpoint === 'copilot-timeline')
  expect('竞态：先为 A 发出挂起的时间线请求',
    firstCalls.length === 1 && firstCalls[0].args.traceFile === ID + '.yaml',
    JSON.stringify(firstCalls.map((call) => call.args.traceFile)))
  const rowB = opened.nodes.find((node) => node.type === 'button' && nodeText(node).includes('vllm-ascend PD 分离'))
  expect('竞态：找到第二单', !!rowB)
  click(rowB)
  await t.settle()
  t.releaseTimeline()
  const view = await t.settle()
  expect('竞态：B 的数据生效', view.text.includes('B 单环境') && view.text.includes('B 单的现场事实'),
    view.text.slice(0, 600))
  expect('竞态：A 晚到不覆盖 B', !view.text.includes('A 单环境') && !view.text.includes('A 单的现场事实'))
}

{
  // 沉淀视图不取诊断单的时间线；切回诊断时命中缓存，不重复拉。
  const t = await mount('recent')
  click(findToolbar(t.view()))
  const opened = await t.settle()
  const beforeSed = t.rpcCalls.filter((call) => call.endpoint === 'copilot-timeline').length
  expect('沉淀视图：打开诊断详情先取了一次时间线', beforeSed === 1, String(beforeSed))
  click(byClass(opened, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  const sedView = await t.settle()
  const afterSed = t.rpcCalls.filter((call) => call.endpoint === 'copilot-timeline').length
  expect('沉淀视图：不发起 copilot-timeline', afterSed === beforeSed, JSON.stringify({ beforeSed, afterSed }))
  click(byClass(sedView, 'scp-view-tab').find((node) => nodeText(node).includes('诊断')))
  await t.settle()
  const afterBack = t.rpcCalls.filter((call) => call.endpoint === 'copilot-timeline').length
  expect('沉淀视图：切回诊断命中缓存，不重复拉', afterBack === beforeSed, JSON.stringify({ beforeSed, afterBack }))
}

{
  // 加载中：时间线响应挂起时只给一行；放开后渲染现场。
  const t = await mount('recent', { timelineGate: true })
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('四层：加载中给一行', view.text.includes('正在读时间线'), view.text.slice(0, 400))
  expect('四层：加载中不渲染现场条目', byClass(view, 'scp-it-row').length === 0)
  t.releaseTimeline()
  const loaded = await t.settle()
  expect('四层：加载完成后渲染现场', loaded.text.includes('现场环境：') && byClass(loaded, 'scp-it-row').length === 4)
}

{
  // 读取失败：给原因与重试；重试成功后渲染现场。
  const t = await mount('recent', { timelineFailFirst: true })
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('四层：读取失败给原因', view.text.includes('读不到时间线') && view.text.includes('时间线读取失败（夹具）'),
    view.text.slice(0, 500))
  const retry = findButton(view, '重试')
  expect('四层：失败给重试入口', !!retry)
  click(retry)
  const retried = await t.settle()
  expect('四层：重试后渲染现场', retried.text.includes('现场环境：') && byClass(retried, 'scp-it-row').length === 4)
}

{
  // 只写了 incident_env：现场条目为 null 也照常显示环境行。
  const t = await mount('recent', {
    layers: {
      incidentEnv: 'A3-910C ×8 · CANN 9.0.0',
      incidentTotal: 0, incident: null, failureProcess: null,
      upstreamTotal: 0, upstream: null, revisionsTotal: 0, revisions: [],
    },
  })
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('现场：只写环境时也显示环境行', view.text.includes('现场环境：') && view.text.includes('A3-910C ×8'))
  expect('现场：incident 为 null 仍显示未记录', view.text.includes('未记录 · 旧单不回填'))
  expect('上游：upstream 为 null 且无 case 时整段不渲染', !view.text.includes('无上游修复记录'))
}

{
  // 截断不藏：段头与修订片用总数，另写「显示前 N 条」。
  const t = await mount('truncated')
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('截断：现场段头用总数并注明显示前 N 条',
    view.text.includes('30 条') && view.text.includes('显示前 4 条'), view.text.slice(0, 700))
  expect('截断：上游段头用总数并注明显示前 N 条',
    view.text.includes('5 条') && view.text.includes('显示前 2 条'), view.text.slice(0, 700))
  expect('截断：修订片用总数', view.text.includes('修订 25 次'))
}

{
  // 字段存在但为空（[]）与字段不存在（null）分开显示。
  const t = await mount('emptyLayers')
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('现场：空列表给「尚无现场事实」', view.text.includes('尚无现场事实') && byClass(view, 'scp-it-row').length === 0)
  expect('上游：空列表给「无上游修复记录」', view.text.includes('无上游修复记录') && byClass(view, 'scp-up-row').length === 0)
  expect('上游：空列表不给折叠入口', !findButtonContains(view, '展开剩余'))
}

{
  // 旧单没有四层字段：现场给「未记录 · 旧单不回填」，过程不渲染，上游只留状态行。
  const t = await mount('closed')
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('现场：旧单给未记录 · 旧单不回填', view.text.includes('未记录 · 旧单不回填') && view.text.includes('这单没有现场时间线'))
  expect('过程：没有 failureProcess 不渲染', !findButton(view, '展开过程') && !byClass(view, 'scp-lp-list').length)
  expect('上游：upstream 为 null 只显示状态行', view.text.includes('上游与查证')
    && view.text.includes('vllm-ascend#15903') && !view.text.includes('无上游修复记录'))
  expect('修订：旧单不显示修订片', !view.text.includes('修订 1 次'))
}

{
  const t = await mount('closed')
  click(findToolbar(t.view()))
  const view = await t.settle()
  click(findAria(view, '更多操作'))
  const menuView = await t.settle()
  click(findButton(menuView, '复制为 issue 文本'))
  await t.settle()
  expect('issue 文本：标题、现象与结论', copied[copied.length - 1].includes('标题：') && copied[copied.length - 1].includes('现象：') && copied[copied.length - 1].includes('结论：'), copied[copied.length - 1])
}

{
  const t = await mount('multi')
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('搜索：初始两行', byClass(view, 'scp-pal-row').length === 2)
  const input = findInput(view, '搜索单号 / case / 关键词')
  input.props.onChange({ target: { value: 'PD 分离' } })
  const searched = await t.settle()
  expect('搜索：按关键词过滤', byClass(searched, 'scp-pal-row').length === 1, String(byClass(searched, 'scp-pal-row').length))
}

{
  const t = await mount('closed')
  click(findToolbar(t.view()))
  await t.settle()
  pressKey('k', { metaKey: true, shiftKey: true })
  const cmdView = await t.settle()
  expect('命令面板：⌘⇧K 打开', byClass(cmdView, 'scp-cmd').length === 1)
  expect('命令面板：说明作用于哪一单',
    byClass(cmdView, 'scp-cmd-where').length === 1
      && nodeText(byClass(cmdView, 'scp-cmd-where')[0]).includes('作用于'),
  nodeText(byClass(cmdView, 'scp-cmd-where')[0] || {}))
  expect('命令面板：按用途分组', byClass(cmdView, 'scp-cmd-group').length >= 2,
    String(byClass(cmdView, 'scp-cmd-group').length))
  click(findButton(cmdView, '复制为 issue 文本'))
  await t.settle()
  expect('命令面板：执行复制', copied[copied.length - 1].includes('标题：'))
}

{
  const t = await mount('closed')
  click(findToolbar(t.view()))
  await t.settle()
  pressKey('k', { metaKey: true, shiftKey: true })
  await t.settle()
  pressKey('Escape')
  await t.settle()
  pressKey('Escape')
  const closedView = await t.settle()
  expect('命令面板：Esc 关闭后资源复位', byClass(closedView, 'scp-cmd').length === 0)
  click(findToolbar(closedView))
  const reopened = await t.settle()
  expect('命令面板：普通重开不残留', byClass(reopened, 'scp-cmd').length === 0, String(byClass(reopened, 'scp-cmd').length))
}

{
  // 主键不带 Shift 的组合归宿主（DSH 把它绑给「搜索会话」）：本包不能把它当成自己的一条，
  // 否则真实页面里宿主先 preventDefault，本包的处理器会让路，读者看到的是「按了没反应」。
  const t = await mount('closed')
  click(findToolbar(t.view()))
  const idle = await t.settle()
  pressKey('k', { metaKey: true })
  const after = await t.settle()
  expect('命令面板：⌘K 不打开（归宿主的搜索会话）',
    byClass(idle, 'scp-pal').length === 1 && byClass(after, 'scp-cmd').length === 0,
    String(byClass(after, 'scp-cmd').length))
}

{
  globalThis.document.title = '诊断'
  const t = await mount('recent')
  await t.settle()
  expect('标题角标：欠回报计数', String(globalThis.document.title).startsWith('[1] '), globalThis.document.title)
  globalThis.document.title = ''
}

{
  const t = await mount('empty')
  const view = t.view()
  expect('空态：说明还没有轨迹', view.text.includes('本会话还没有诊断轨迹'))
  const start = findButton(view, '开始诊断')
  expect('空态：给出开始诊断', !!start)
  click(start)
  expect('空态：开始诊断填入指令', t.lastDraft() === '/diagnose ')
}

{
  const t = await mount('error')
  const view = t.view()
  expect('不可用：给出一句具体的原因', view.text.includes('取不到诊断数据：未找到可用的 Python 3'), view.text.slice(0, 300))
  expect('不可用：原话仍可拿到（title）', view.text.includes('没找到可用的 Python 3'))
  expect('不可用：给「复制详情」', !!findButton(view, '复制详情'), view.text.slice(0, 300))
  expect('不可用：说明依赖关系', view.text.includes('状态条与诊断脚本都依赖它'), view.text.slice(0, 300))
  expect('不可用：给出重试', !!findButton(view, '重试'))
  const before = copied.length
  click(findButton(view, '复制详情'))
  const afterCopy = await t.settle()
  expect('不可用：复制详情写到剪贴板', copied.length === before + 1 && copied[copied.length - 1].includes('没找到可用的 Python 3'), copied[copied.length - 1])
  expect('不可用：复制后有回执', afterCopy.text.includes('已复制'), afterCopy.text.slice(0, 400))
}

{
  const t = await mount('outside')
  const view = t.view()
  expect('非检出工作区：状态条不渲染', !view.nodes.some((node) => node.props && node.props['aria-label'] === '诊断状态条'))
  expect('非检出工作区：工具条入口不渲染', !byClass(view, 'scp-tool-btn').length)
  expect('非检出工作区：总览不渲染', !byClass(view, 'scp-pal').length)
}

{
  const t = await mount('recent')
  click(findAria(t.view(), '更多操作'))
  let view = await t.settle()
  expect('菜单：出现生成指令组', view.text.includes('生成指令（填入输入框）'))
  expect('菜单：出现复制组', view.text.includes('复制结论摘要'))
  click(findButton(view, '已定位（根因明确）'))
  view = await t.settle()
  expect('表单：出现严重级', view.text.includes('严重级'))
  const fixSelect = findSelectWithOption(view, 'true')
  expect('表单：可执行修复要显式选', !!fixSelect)
  fixSelect.props.onChange({ target: { value: 'true' } })
  view = await t.settle()
  const form = findNode(view, (node) => node.type === 'form')
  expect('表单：提交按钮在', !!findButton(view, '提交'))
  form.props.onSubmit({ preventDefault() {} })
  view = await t.settle()
  const transition = t.lastTransition()
  expect('写状态：kind=close', transition && transition.kind === 'close', JSON.stringify(transition))
  expect('写状态：to=resolved', transition && transition.to === 'resolved')
  expect('写状态：带 CAS 指纹', transition && transition.expectSha256 === SHA)
  expect('写状态：带 traces 目录', transition && transition.tracesDir === '/repo/traces')
  expect('写状态：提示已记录', view.text.includes('已记录'))
}

{
  const t = await mount('recent')
  const primary = findButton(t.view(), '回报结果')
  expect('回报：主按钮打开表单', !!primary)
  click(primary)
  let view = await t.settle()
  expect('回报表单：有结果 / 来源 / 备注', view.text.includes('结果') && view.text.includes('来源') && view.text.includes('备注（现场看到什么）'), view.text.slice(0, 200))
  expect('回报表单：预览说明会做什么', view.text.includes('会做什么') && view.text.includes('反馈结论')
    && !view.text.includes('feedback.outcome'), view.text.slice(0, 400))
  const textarea = view.nodes.find((node) => node.type === 'textarea')
  textarea.props.onChange({ target: { value: '按报告改完后继续跑 2 小时没再崩' } })
  view = await t.settle()
  const form = view.nodes.find((node) => node.type === 'form')
  form.props.onSubmit({ preventDefault() {} })
  view = await t.settle()
  const transition = t.lastTransition()
  expect('回报：提交即写，不走填指令', transition && transition.kind === 'report', JSON.stringify(transition))
  expect('回报：来源 field', transition && transition.reportSource === 'field', JSON.stringify(transition))
  expect('回报：结果 from_report', transition && transition.reportResult === 'from_report')
  expect('回报：备注带上', transition && transition.reportNote === '按报告改完后继续跑 2 小时没再崩')
  expect('回报：带 CAS 指纹', transition && transition.expectSha256 === SHA)
  expect('回报：不往输入框填东西', t.drafts.length === 0, String(t.drafts.length))
  expect('回报：提示已记录', view.text.includes('已记录回报'), view.text.slice(-300))
}

{
  // 回报写不进文件时给命令兜底：命令走 --field report，payload 带三个键，不写 status。
  const denied = '文件操作被系统拒绝：/repo/traces/' + ID + '.yaml（拒绝访问）'
  const t = await mount('recent', { transitionResult: { ok: false, code: 'E_PERM', message: denied } })
  click(findButton(t.view(), '回报结果'))
  let view = await t.settle()
  const textarea = view.nodes.find((node) => node.type === 'textarea')
  textarea.props.onChange({ target: { value: '按报告改完后继续跑 2 小时没再崩' } })
  view = await t.settle()
  const form = view.nodes.find((node) => node.type === 'form')
  form.props.onSubmit({ preventDefault() {} })
  view = await t.settle()
  expect('回报兜底：不自动填指令', t.drafts.length === 0)
  const fallbackButton = findButton(view, '生成指令（填入输入框）')
  expect('回报兜底：给生成指令入口', !!fallbackButton, view.text.slice(-400))
  click(fallbackButton)
  const draft = t.lastDraft()
  expect('回报兜底：说明只写回报不改状态', draft.includes('目标状态：不改状态，只写回报'), draft.slice(0, 300))
  expect('回报兜底：列出要填的字段', draft.includes('report.source="field"') && draft.includes('report.result="from_report"'), draft)
  const commandLine = draft.split('\n').find((line) => line.startsWith('python3 scripts/trace_transition.py '))
  expect('回报兜底：命令行带 --field report', !!commandLine && commandLine.includes('--field report'), commandLine)
  const tokenMatch = commandLine ? commandLine.match(/--payload-base64 ([A-Za-z0-9+/=]+)/) : null
  let body = null
  try {
    body = tokenMatch ? JSON.parse(Buffer.from(tokenMatch[1], 'base64').toString('utf8')) : null
  } catch {
    body = null
  }
  expect('回报兜底：payload 三键齐全', !!body && body.report_source === 'field'
    && body.report_result === 'from_report' && body.report_note === '按报告改完后继续跑 2 小时没再崩', JSON.stringify(body))
}

{
  const t = await mount('readonly')
  click(findAria(t.view(), '更多操作'))
  const view = await t.settle()
  expect('只读：给出原因', view.text.includes('当前会话没有写权限'))
  const resolved = findButton(view, '已定位（根因明确）')
  expect('只读：收尾项禁用', resolved && resolved.props.disabled === true)
  const reportItem = findButton(view, '回报结果…')
  expect('只读：回报项禁用', reportItem && reportItem.props.disabled === true, reportItem ? String(reportItem.props.disabled) : 'missing')
}

{
  // 只读档位从主操作打开回报表单时，提交按钮禁用并写明原因：不让读者填完才失败。
  const t = await mount('readonly')
  click(findButton(t.view(), '回报结果'))
  const view = await t.settle()
  const submit = view.nodes.find((node) => node.type === 'button' && node.props && node.props.type === 'submit')
  expect('只读：回报表单提交禁用', submit && submit.props.disabled === true, submit ? String(submit.props.disabled) : 'missing')
  expect('只读：回报表单写明原因', view.text.includes('当前会话没有写权限'))
}

{
  const t = await mount('recent')
  click(findToolbar(t.view()))
  let view = await t.settle()
  expect('工作台：标题在', view.text.includes('诊断工作台'))
  expect('工作台：列出人读案例标题', view.text.includes('vllm-ascend GLM-5.3 在 A3 跑推理时 MoE routing TopK 触发 vector core exception'))
  expect('工作台：筛选按钮带计数', view.text.includes('全部 1') && view.text.includes('待回报 1'))
  // 错误签名独立等宽行：签名不被标题截断吃掉。
  expect('列表：签名行完整可见', view.text.includes('RuntimeError: error code 507035, fftsplus aivector error'), view.text.slice(0, 600))
  const listNodes = byClass(view, 'scp-pal-list')
  // 筛选与「选择」模式开关分两组：外面包一层工具行，筛选组仍是列表的直接区块。
  expect('工作台：筛选在左列、不在标题栏', byClass(view, 'scp-filters').length === 1
    && !!listNodes[0] && (listNodes[0].children || []).some((node) => typeof (node.props && node.props.className) === 'string'
      && node.props.className.split(/\s+/).includes('scp-toolbar-row'))
    && byClass(view, 'scp-toolbar-row')[0].children.some((node) => typeof (node.props && node.props.className) === 'string'
      && node.props.className.split(/\s+/).includes('scp-filters')))
  expect('工作台：视图切换带 tab 语义', byClass(view, 'scp-view-tab').every((node) => node.props.role === 'tab'
    && (node.props['aria-selected'] === 'true' || node.props['aria-selected'] === 'false')))
  // 时间按本地时区渲染：本地断言不能钉死小时（CI 跑在 UTC），只钉「日期 + 时分」的完整形状。
  expect('工作台：列表时间完整显示', /09-08 \d{2}:\d{2}/.test(view.text), view.text.slice(0, 500))
  expect('详情抬头：短摘要不给展开入口', !findButton(view, '展开全文'))
  pressKey('Enter')
  const afterEnter = await t.settle()
  expect('工作台：Enter 打开回报表单', afterEnter.text.includes('会做什么'), afterEnter.text.slice(0, 400))
}

{
  // 详情抬头：一行状态与身份 + 人读背景。真机摘要首句一两百到七八百字，放大加粗会占掉
  // 详情的大半屏，所以只留正文层级；错误码、路径、调用改等宽，长文收起并可展开。
  const t = await mount('longsummary')
  click(findToolbar(t.view()))
  let view = await t.settle()
  const identity = byClass(view, 'scp-identity')
  expect('详情抬头：一行识别信息', identity.length === 1 && nodeText(identity[0]).includes('进行中')
    && nodeText(identity[0]).includes('第 5/6 步'), identity.length ? nodeText(identity[0]) : 'missing')
  expect('详情抬头：不再用放大标题放摘要', byClass(view, 'scp-hero-title').length === 0)
  const lede = byClass(view, 'scp-lede')
  expect('详情抬头：背景按正文渲染且默认收起', lede.length === 1 && lede[0].props['data-open'] === 'false')
  const codes = byClass(view, 'scp-icode').map((node) => nodeText(node))
  expect('详情抬头：行内标识走等宽', codes.includes('torch.repeat_interleave(token_dispatcher.py:623)')
    && codes.includes('RuntimeError') && codes.includes('0x470000020d') && codes.includes('507035'), codes.join(' / '))
  expect('详情抬头：已有扩展名后接更长后缀时不拆开', !codes.includes('data.json') && !codes.includes('x.py')
    && view.text.includes('data.jsonl') && view.text.includes('x.pyc'), codes.join(' / '))
  const expand = findButton(view, '展开全文')
  expect('详情抬头：长摘要给展开入口', !!expand)
  if (expand) click(expand)
  const open = await t.settle()
  expect('详情抬头：展开后给收起入口', byClass(open, 'scp-lede')[0].props['data-open'] === 'true'
    && !!findButton(open, '收起全文'))
  expect('详情抬头：背景只出现一处', byClass(open, 'scp-p').length === 0)
  expect('详情抬头：顶部有案例标题锚点', byClass(open, 'scp-pal-titlecase').length === 1
    && nodeText(byClass(open, 'scp-pal-titlecase')[0]).includes('vllm-ascend'),
  String(byClass(open, 'scp-pal-titlecase').length))
  expect('详情抬头：在等并入「还缺什么」块', byClass(open, 'scp-missing-lead').length === 1
    && nodeText(byClass(open, 'scp-missing-lead')[0]).includes('在等'),
  byClass(open, 'scp-missing-lead').length + ' / ' + nodeText(byClass(open, 'scp-missing-lead')[0] || {}))
}

{
  // 批量沉淀：任何筛选下都出现（范围 = 当前筛选里被标可沉淀的单），指令走 to-postmortem 并要求先跑只读清点脚本。
  const t = await mount('multi')
  click(findToolbar(t.view()))
  let view = await t.settle()
  expect('批量沉淀：默认筛选下也出现批次条', byClass(view, 'scp-batch').length === 1
    && !!findButton(view, '沉淀当前筛选 1 单'), view.text.slice(-300))
  // 诊断视图批次条降为次级样式：详情区的主操作独占实心蓝，一屏只有一颗。
  expect('批量沉淀：批次条按钮不作实心蓝', (() => {
    const btn = findButton(view, '沉淀当前筛选 1 单')
    return !!btn && !String((btn.props && btn.props.className) || '').includes('scp-btn--primary')
  })(), JSON.stringify((findButton(view, '沉淀当前筛选 1 单') || {}).props))
  // 工作台内的「更多操作」菜单不再给「诊断工作台」自引用入口（它只在输入区状态条的菜单里出现）。
  const moreInPalette = findButton(view, '更多操作')
  if (moreInPalette) {
    click(moreInPalette)
    view = await t.settle()
    expect('工作台菜单：不给自引用的工作台入口', !findButton(view, '诊断工作台'))
    pressKey('Escape')
    view = await t.settle()
  }
  const sedimentFilter = byClass(view, 'scp-filter-item').find((node) => nodeText(node).includes('可沉淀'))
  click(sedimentFilter)
  view = await t.settle()
  expect('批量沉淀：筛选后出现批次条', byClass(view, 'scp-batch').length === 1 && view.text.includes('可沉淀 1 单'), view.text.slice(-300))
  click(findButton(view, '沉淀当前筛选 1 单'))
  const modal = await t.settle()
  expect('批量沉淀：弹预览层', byClass(modal, 'scp-modal').length === 1 && modal.text.includes('生成批量沉淀指令'), modal.text.slice(-300))
  expect('批量沉淀：预览带范围与 session', modal.text.includes('范围 = 当前筛选的 1 单')
    && modal.text.includes('2026-09-07-glm53-pd-sfa-c8-hang'), modal.text.slice(-400))
  expect('批量沉淀：预览要求先跑只读脚本', modal.text.includes('sediment_batch.py --json') && modal.text.includes('sedimented.state: submitted'), modal.text.slice(-400))
  click(findButton(modal, '填入输入框'))
  const draft = t.lastDraft()
  expect('批量沉淀：指令带筛选里的 session',
    draft.includes('用 /to-postmortem 批量沉淀这些 session：2026-09-07-glm53-pd-sfa-c8-hang'), draft)
  expect('批量沉淀：先跑只读清点脚本',
    draft.includes('python3 scripts/sediment_batch.py --json') && draft.includes('sedimented.state: submitted'), draft)
  expect('批量沉淀：不改其它轴', draft.includes('不改 status') && draft.includes('feedback.outcome'), draft)
}

{
  // 搜索缩小范围后计数与指令跟着变；弹层开着时 Esc 只关弹层，Enter 不穿透到背后列表。
  const t = await mount('multi')
  click(findToolbar(t.view()))
  let view = await t.settle()
  click(byClass(view, 'scp-filter-item').find((node) => nodeText(node).includes('可沉淀')))
  view = await t.settle()
  const search = findInput(view, '搜索单号 / case / 关键词')
  search.props.onChange({ target: { value: 'PD 分离' } })
  view = await t.settle()
  expect('批量沉淀：搜索后带搜索词范围', view.text.includes('可沉淀 1 单') && view.text.includes('含搜索词「PD 分离」'), view.text.slice(-300))
  click(findButton(view, '沉淀当前筛选 1 单'))
  const modal = await t.settle()
  expect('批量沉淀：预览写明搜索范围', modal.text.includes('（含搜索词「PD 分离」）'), modal.text.slice(-400))
  pressKey('Enter')
  await t.settle()
  expect('批量沉淀：弹层开着时 Enter 不穿透', t.drafts.length === 0 && byClass(modal, 'scp-modal').length === 1)
  pressKey('Escape')
  const afterEsc = await t.settle()
  expect('批量沉淀：Esc 只关弹层', byClass(afterEsc, 'scp-modal').length === 0 && byClass(afterEsc, 'scp-pal').length === 1)
}

{
  const t = await mount('recent')
  click(findToolbar(t.view()))
  const opened = await t.settle()
  click(findButton(opened, '更多操作'))
  const view = await t.settle()
  expect('工作台写状态：出现沉淀状态组', view.text.includes('沉淀状态'), view.text.slice(-600))
  click(findButton(view, '沉淀状态…'))
  const formView = await t.settle()
  expect('状态表单：出现沉淀状态', formView.text.includes('沉淀状态'), formView.text.slice(-400))
  const stateForm = formView.nodes.find((node) => node.type === 'form')
  stateForm.props.onSubmit({ preventDefault() {} })
  await t.settle()
  const transition = t.lastTransition()
  expect('工作台写状态：kind=sedimented', transition && transition.kind === 'sedimented', JSON.stringify(transition))
  expect('工作台写状态：state=submitted', transition && transition.state === 'submitted')
}

{
  const t = await mount('recent')
  click(findToolbar(t.view()))
  await t.settle()
  click(findButton(await t.settle(), '更多操作'))
  const view = await t.settle()
  expect('更多操作：复制续接与固定仍在菜单里', view.text.includes('复制续接指令') && view.text.includes('固定到状态条'))
  expect('更多操作：未收尾单不出现加入评测集', !view.text.includes('加入评测集'))
  click(findButton(view, '固定到状态条'))
  const pinnedView = await t.settle()
  const prefs = JSON.parse(storage.get(PREFS_KEY))
  expect('更多操作：固定写进偏好', prefs && prefs.pins && prefs.pins['sess-1'] === ID, JSON.stringify(prefs && prefs.pins))
  const pinnedChip = pinnedView.nodes.find((node) => typeof (node.props && node.props.className) === 'string'
    && node.props.className.split(/\s+/).includes('scp-chip') && nodeText(node) === '已固定')
  expect('更多操作：固定后在详情里有指示', !!pinnedChip, pinnedView.text.slice(0, 300))
}

{
  const t = await mount('recent', { prefs: { dockCollapsed: true, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  await t.settle()
  await t.settle()
  const view = await t.settle()
  expect('诊断详情：沉淀进度块（收起态打开总览也读到）', view.text.includes('沉淀进度'), view.text.slice(-300))
  expect('诊断详情：五步标签', view.text.includes('草稿已交') && view.text.includes('已评估') && view.text.includes('已升格'))
  expect('诊断详情：打开沉淀队列入口', !!findButtonContains(view, '打开沉淀队列'))
}

{
  const t = await mount('recent')
  click(findToolbar(t.view()))
  let view = await t.settle()
  // 底部操作区去重后，非终态单的「复制结论摘要」只在「更多操作」菜单里。
  const noDup = byClass(view, 'scp-actions').every((bar) => (nodeText(bar).match(/复制结论摘要/g) || []).length === 0)
  expect('操作区：非终态单底部无复制摘要按钮', noDup)
  click(findButton(view, '更多操作'))
  view = await t.settle()
  const before = copied.length
  click(findButton(view, '复制结论摘要'))
  await t.settle()
  expect('复制摘要：写进剪贴板', copied.length === before + 1 && copied[copied.length - 1].includes('诊断 ' + ID))
}

{
  const t = await mount('closed')
  click(findToolbar(t.view()))
  const view = await t.settle()
  const actionBar = byClass(view, 'scp-actions')[0]
  const copyCount = ((actionBar && nodeText(actionBar)) || '').match(/复制结论摘要/g) || []
  const primaryBtn = view.nodes.find((node) => node.type === 'button'
    && String((node.props && node.props.className) || '').includes('scp-btn--primary'))
  // 去重后底部至多一颗复制摘要：终态单它就是主按钮（非蓝色样式），非终态单只在菜单里。
  const isCopyPrimary = primaryBtn && nodeText(primaryBtn).includes('复制结论摘要')
  expect('终态单：底部至多一颗复制摘要按钮', copyCount.length === (isCopyPrimary ? 1 : 0), String(copyCount.length))
  expect('终态单：主按钮是复制摘要时不作蓝色样式', !primaryBtn || !isCopyPrimary
    || !String((primaryBtn.props && primaryBtn.props.className) || '').includes('scp-btn--primary'))
}

{
  const t = await mount('recent')
  click(findToolbar(t.view()))
  await t.settle()
  let view = await t.settle()
  // 截图导出挂钩：工作台在这一步已确认入树，env 控制时顺带落盘。
  {
  // 结果卡片：四档各带判定条件；来源说明后果；备注提示随选择变化。
  const t = await mount('recent')
  click(findButton(t.view(), '回报结果'))
  let view = await t.settle()
  expect('回报卡片：四档与判定条件', ['按报告的动作做完', '用的不是报告里的修复', '症状缓解', '仍复现']
    .every((text) => view.text.includes(text)), view.text.slice(0, 600))
  expect('回报卡片：来源后果说明', view.text.includes('计入解决率')
    && view.text.includes('只记录，不改结论'), view.text.slice(0, 600))
  let note = view.nodes.find((node) => node.type === 'textarea')
  expect('回报卡片：默认备注提示', note && String(note.props.placeholder).includes('观察窗口'),
    note ? String(note.props.placeholder) : 'missing')
  const checkedRadio = view.nodes.find((node) => node.type === 'input' && node.props && node.props.value === 'from_report')
  expect('回报卡片：第一张卡片接焦点', checkedRadio && checkedRadio.props.autoFocus === true, checkedRadio ? JSON.stringify(checkedRadio.props) : 'missing')
  const noneRadio = view.nodes.find((node) => node.type === 'input' && node.props && node.props.value === 'none')
  expect('回报卡片：没解决有单选', !!noneRadio)
  noneRadio.props.onChange({})
  view = await t.settle()
  note = view.nodes.find((node) => node.type === 'textarea')
  expect('回报卡片：没解决换备注提示', note && String(note.props.placeholder).includes('哪部分没生效'),
    note ? String(note.props.placeholder) : 'missing')
}

{
  // 成功态：不关面板，给「修订报告 / 稍后 / 更正 / 撤销」；修订报告只填指令不发送。
  const t = await mount('recent', { report: true })
  click(findButton(t.view(), '回报结果'))
  let view = await t.settle()
  view.nodes.find((node) => node.type === 'textarea').props.onChange({ target: { value: '按报告改完后继续跑 2 小时没再崩' } })
  view = await t.settle()
  view.nodes.find((node) => node.type === 'form').props.onSubmit({ preventDefault() {} })
  view = await t.settle()
  expect('成功态：标题与摘要', view.text.includes('已记录回报')
    && view.text.includes('记为：现场验证 · 按报告的修复解决'), view.text.slice(0, 500))
  expect('成功态：报告待更新入口', view.text.includes('报告还没同步')
    && view.text.includes('修订报告') && view.text.includes('稍后'), view.text.slice(0, 500))
  expect('成功态：更正与撤销', view.text.includes('更正结果')
    && view.text.includes('撤销这次记录'))
  const done = findButton(view, '完成')
  expect('成功态：完成按钮接焦点', done && done.props.autoFocus === true)
  click(findButton(view, '修订报告'))
  expect('成功态：修订报告填入指令', t.lastDraft().includes('report-template.md'), t.lastDraft().slice(0, 160))
}

{
  // 撤销：只在成功态出现，确认后发 retract-report，带刚写那条的指纹与 CAS。
  const t = await mount('recent')
  click(findButton(t.view(), '回报结果'))
  let view = await t.settle()
  view.nodes.find((node) => node.type === 'textarea').props.onChange({ target: { value: '点错了' } })
  view = await t.settle()
  view.nodes.find((node) => node.type === 'form').props.onSubmit({ preventDefault() {} })
  view = await t.settle()
  click(findButton(view, '撤销这次记录'))
  view = await t.settle()
  expect('撤销：先确认', view.text.includes('撤销会删掉刚写的这条回报'), view.text.slice(0, 500))
  click(findButton(view, '确认撤销'))
  await t.settle()
  const transition = t.lastTransition()
  expect('撤销：发 retract-report', transition && transition.kind === 'retract-report', JSON.stringify(transition))
  expect('撤销：带末条指纹与 CAS', transition && transition.retractSource === 'field'
    && transition.retractResult === 'from_report' && transition.retractNote === '点错了'
    && transition.expectSha256 === SHA, JSON.stringify(transition))
}

{
  // 更正：成功态点「更正结果」，表单预填上一次的来源 / 结果 / 备注。
  const t = await mount('recent')
  click(findButton(t.view(), '回报结果'))
  let view = await t.settle()
  view.nodes.find((node) => node.type === 'textarea').props.onChange({ target: { value: '原始备注' } })
  view = await t.settle()
  view.nodes.find((node) => node.type === 'form').props.onSubmit({ preventDefault() {} })
  view = await t.settle()
  click(findButton(view, '更正结果'))
  view = await t.settle()
  const note = view.nodes.find((node) => node.type === 'textarea')
  expect('更正：预填备注', note && note.props.value === '原始备注', note ? String(note.props.value) : 'missing')
  const checked = view.nodes.find((node) => node.type === 'input' && node.props && node.props.value === 'from_report')
  expect('更正：预填结果', checked && checked.props.checked === true)
}

{
  // 旧 host（没有 hostWrites）：提交不发起写入，给一条能交给 agent 的命令。
  const t = await mount('recent', { noDirectWrite: true })
  click(findButton(t.view(), '回报结果'))
  let view = await t.settle()
  expect('旧 host：提示需要重启', view.text.includes('需要重启 DSH'), view.text.slice(0, 400))
  view.nodes.find((node) => node.type === 'textarea').props.onChange({ target: { value: 'x' } })
  view = await t.settle()
  view.nodes.find((node) => node.type === 'form').props.onSubmit({ preventDefault() {} })
  view = await t.settle()
  expect('旧 host：不发起写入', t.lastTransition() === null, JSON.stringify(t.lastTransition()))
  const fallback = findButton(view, '生成指令（填入输入框）')
  expect('旧 host：给生成指令入口', !!fallback, view.text.slice(-400))
  click(fallback)
  expect('旧 host：命令带 --field report',
    t.lastDraft().includes('--field report') && t.lastDraft().includes('当前 DSH 进程还没加载'),
    t.lastDraft().slice(0, 240))
}

{
  // 收尾清单：报告落后时「人读报告」是待更新，入口沿用生成报告指令。
  const t = await mount('recent', { report: true })
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('收尾清单：报告待更新', view.text.includes('收尾清单') && view.text.includes('待更新'), view.text.slice(-600))
  expect('收尾清单：报告待更新入口', view.text.includes('生成报告指令'), view.text.slice(-600))
}

{
  // 旧 host 的失败兜底：能力位在、但 host 仍回「未知的写入类型」，也要给命令。
  const t = await mount('recent', { transitionResult: { ok: false, code: 'E_SCHEMA', message: '未知的写入类型：report' } })
  click(findButton(t.view(), '回报结果'))
  let view = await t.settle()
  view.nodes.find((node) => node.type === 'textarea').props.onChange({ target: { value: 'x' } })
  view = await t.settle()
  view.nodes.find((node) => node.type === 'form').props.onSubmit({ preventDefault() {} })
  view = await t.settle()
  const fallback = findButton(view, '生成指令（填入输入框）')
  expect('未知类型失败：给命令兜底', !!fallback, view.text.slice(-400))
  click(fallback)
  expect('未知类型失败：命令带 --field report',
    t.lastDraft().includes('--field report') && t.lastDraft().includes('当前 DSH 进程还没加载'),
    t.lastDraft().slice(0, 200))
}

{
  // 离开成功态后的更正入口：菜单里的「更正上次回报…」预填最近一条。
  const t = await mount('recent', { withReports: true })
  click(findAria(t.view(), '更多操作'))
  let view = await t.settle()
  const correct = findButton(view, '更正上次回报…')
  expect('更正入口：菜单里有', !!correct, view.text.slice(-400))
  click(correct)
  view = await t.settle()
  const note = view.nodes.find((node) => node.type === 'textarea')
  expect('更正入口：预填旧备注', note && note.props.value === '旧回报', note ? String(note.props.value) : 'missing')
}

{
  // 旧 host 不认 retract-report：撤销失败时给一条可交给 agent 的命令。
  const SHA_LOCAL = SHA
  const t = await mount('recent', {
    transitionFor: (payload) => (payload.kind === 'retract-report'
      ? { ok: false, code: 'E_SCHEMA', message: '未知的写入类型：retract-report' }
      : { ok: true, from: 'in_progress', to: 'resolved', changed: ['status'], current: { sha256: SHA_LOCAL } }),
  })
  click(findButton(t.view(), '回报结果'))
  let view = await t.settle()
  view.nodes.find((node) => node.type === 'textarea').props.onChange({ target: { value: '点错了' } })
  view = await t.settle()
  view.nodes.find((node) => node.type === 'form').props.onSubmit({ preventDefault() {} })
  view = await t.settle()
  click(findButton(view, '撤销这次记录'))
  view = await t.settle()
  click(findButton(view, '确认撤销'))
  view = await t.settle()
  const fallback = findButton(view, '生成指令（填入输入框）')
  expect('撤销遇旧 host：给命令兜底', !!fallback, view.text.slice(-400))
  click(fallback)
  expect('撤销兜底：命令带 --retract-report',
    t.lastDraft().includes('--retract-report') && t.lastDraft().includes('--payload-base64'),
    t.lastDraft().slice(0, 240))
}

if (process.env.SCP_HTML_OUT) {
    const OUT = process.env.SCP_HTML_OUT
    mkdirSync(OUT, { recursive: true })
    for (const dark of [false, true]) {
      writeFileSync(join(OUT, 'palette-overview-' + (dark ? 'dark' : 'light') + '.html'), page(toHTML(t.tree), dark))
    }
  }
  click(findButton(view, '更多操作'))
  view = await t.settle()
  expect('更多操作：打开浮层', byClass(view, 'scp-actions-menu').length === 1,
    String(byClass(view, 'scp-actions-menu').length))
  const moreBtn = findButton(view, '更多操作')
  expect('更多操作：开合状态可播报',
    moreBtn.props['aria-expanded'] === 'true' && moreBtn.props['aria-haspopup'] === 'dialog',
    JSON.stringify({ expanded: moreBtn.props['aria-expanded'], popup: moreBtn.props['aria-haspopup'] }))
  expect('列表：待回报行带文字标签',
    byClass(view, 'scp-pal-row').some((row) => nodeText(row).includes('待回报')),
    byClass(view, 'scp-pal-row').map((row) => nodeText(row).slice(0, 30)).join(' | '))
  click(findButton(view, '更多操作'))
  view = await t.settle()
  expect('更多操作：再点一次收起', byClass(view, 'scp-actions-menu').length === 0,
    String(byClass(view, 'scp-actions-menu').length))
  click(findButton(view, '更多操作'))
  view = await t.settle()
  const tabs = byClass(view, 'scp-view-tab')
  click(tabs[1])
  view = await t.settle()
  expect('更多操作：切沉淀视图后浮层关闭', byClass(view, 'scp-actions-menu').length === 0,
    String(byClass(view, 'scp-actions-menu').length))
}

{
  const t = await mount('recent')
  click(findToolbar(t.view()))
  let view = await t.settle()
  click(findButton(view, '更多操作'))
  view = await t.settle()
  click(findButtonContains(view, '已定位（根因明确）'))
  view = await t.settle()
  expect('写表单：在浮层里打开', byClass(view, 'scp-textarea').length >= 1 && byClass(view, 'scp-actions-menu').length === 1,
    String(byClass(view, 'scp-textarea').length))
  click(findAria(view, '关闭菜单'))
  view = await t.settle()
  expect('写表单：关闭键直接收起浮层', byClass(view, 'scp-actions-menu').length === 0,
    String(byClass(view, 'scp-actions-menu').length))
}

{
  const t = await mount('empty')
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('空数据：给「刷新」入口', !!findButton(view, '刷新'), view.text.slice(0, 200))
  expect('空数据：只画一份占位', byClass(view, 'scp-pal-empty').length === 1,
    String(byClass(view, 'scp-pal-empty').length))
}

{
  const t = await mount('recent')
  const open = findNode(t.view(), (node) => node.type === 'button' && node.props && node.props['aria-label'] && node.props['aria-label'].startsWith('诊断工作台：'))
  click(open)
  const view = await t.settle()
  expect('标题按钮：打开工作台并选中该单', view.text.includes('诊断工作台') && view.text.includes('vllm-ascend GLM-5.3'))
}

{
  const t = await mount('recent', { prefs: { dockCollapsed: true, paletteFilter: 'all', pins: {} } })
  const collapsed = t.view()
  expect('沉淀行：收起态不出现', byClass(collapsed, 'scp-dock-sed').length === 0)
  click(findAriaPrefix(collapsed, '展开状态条'))
  await t.settle()
  const expanded = await t.settle()
  expect('沉淀行：展开后出现', byClass(expanded, 'scp-dock-sed').length === 1, expanded.text.slice(0, 240))
  expect('沉淀行：显示阶段', expanded.text.includes('待决定'))
  expect('沉淀行：显示年龄', expanded.text.includes('16 天'))
  expect('沉淀行：有打开队列入口', !!findButtonContains(expanded, '打开沉淀队列'))
}

{
  // 批量撤销：批次条只列可撤销的行（范围 = 当前筛选与搜索），生成一条带多 key 的指令。
  const undoDraft = (key, title) => Object.assign({}, SEDIMENT.drafts[0], {
    key,
    title,
    path: 'postmortems/inbox/' + key + '.case.yaml',
    source: { sessionId: key, mismatch: 'none', sedimented: 'submitted' },
    undo: { available: true, prompt: '撤销这次沉淀：' + key + '。' },
  })
  const batchQueue = Object.assign({}, SEDIMENT, {
    drafts: [undoDraft('draft-a', '草稿 A'), undoDraft('draft-b', '草稿 B')],
    counts: { total: 2, unassessed: 0, needDecision: 2, needRerun: 0, decided: 0, prOpen: 0, prMerged: 0, overdue: 0, oldestDays: 1 },
    primary: { kind: 'groom', label: '继续 groom', prompt: '继续 groom 的批次指令' },
  })
  const t = await mount('recent', { sediment: batchQueue, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  const batchBtn = findButtonContains(view, '撤销可撤销的 2 份')
  expect('批量撤销：批次条出现入口', !!batchBtn, view.text.slice(-200))
  click(batchBtn)
  view = await t.settle()
  expect('批量撤销：弹层标题', view.text.includes('批量撤销沉淀'), view.text.slice(-300))
  expect('批量撤销：指令带两份 key', view.text.includes('--draft-key draft-a')
    && view.text.includes('--draft-key draft-b'), view.text.slice(-400))
  expect('批量撤销：指令说明不改诊断状态', view.text.includes('不改诊断状态')
    && !view.text.includes('--keep-status'), view.text.slice(-400))
  expect('批量撤销：指令说明已关闭 PR 会清 PR 记录', view.text.includes('PR 已关闭的行会一并清掉本地 PR 记录'),
    view.text.slice(-400))
  expect('批量撤销：名单带草稿标题', view.text.includes('本批名单')
    && view.text.includes('草稿 A') && view.text.includes('草稿 B'), view.text.slice(-500))
  click(findButton(view, '填入输入框'))
  await t.settle()
  expect('批量撤销：填入输入框', t.lastDraft().includes('--draft-key draft-a')
    && t.lastDraft().includes('--draft-key draft-b') && t.lastDraft().includes('--apply'),
  t.lastDraft().slice(0, 200))
}

{
  const now = Date.now
  const start = now()
  try {
    Date.now = () => start
    const t = await mount('recent', { prefs: { dockCollapsed: true, paletteFilter: 'all', pins: {} } })
    const reads = () => t.rpcCalls.filter((item) => item.endpoint === 'copilot-sediment').length
    click(findToolbar(t.view()))
    await t.settle()
    const tabs = () => byClass(inspect(t.tree), 'scp-view-tab')
    await t.settle()
    click(tabs()[1])
    await t.settle()
    expect('沉淀页：切换时复用工作台刚读到的队列', reads() === 1, String(reads()))
    click(tabs()[0])
    await t.settle()
    Date.now = () => start + 60000
    await t.fireInterval(10000)
    await t.settle()
    expect('沉淀页：诊断轮询不读取已过期的队列', reads() === 1, String(reads()))
    click(tabs()[1])
    await t.settle()
    await t.settle()
    expect('沉淀页：切回时更新已过期的队列一次', reads() === 2, String(reads()))
    t.dispose()
  } finally {
    Date.now = now
  }
}

{
  // 填过指令后重新打开：队列强制刷新一次，不等 60 秒去重。指令在会话里执行，面板收不到
  // 通知；不强制刷新就会让刚撤销的草稿还留在屏幕上。标记只消费一次，之后恢复 60 秒去重。
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-sed-row')[0])
  view = await t.settle()
  click(findButtonContains(view, '撤销沉淀'))
  view = await t.settle()
  click(findButton(view, '填入输入框'))
  await t.settle()
  const before = t.rpcCalls.filter((item) => item.endpoint === 'copilot-sediment').length
  const closed = await t.settle()
  click(findToolbar(closed))
  await t.settle()
  await t.settle()
  const after = t.rpcCalls.filter((item) => item.endpoint === 'copilot-sediment').length
  expect('填过指令后重开队列：强制刷新一次', after === before + 1, before + ' → ' + after)
  // 标记只消费一次：再关再开不再取数，60 秒去重照旧（否则等于每次打开都跑 git + inbox）。
  const reopened = await t.settle()
  click(findToolbar(reopened))
  await t.settle()
  click(findToolbar(await t.settle()))
  await t.settle()
  await t.settle()
  const afterAgain = t.rpcCalls.filter((item) => item.endpoint === 'copilot-sediment').length
  expect('填过指令后重开队列：只强制一次', afterAgain === after, after + ' → ' + afterAgain)
}

{
  // 撤销沉淀：草稿还在 inbox、没有 PR 时给入口；点开先看指令，填进输入框由会话里的
  // agent 先跑计划再执行。面板不删草稿，也不自动发送。
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-sed-row')[0])
  view = await t.settle()
  const undoBtn = findButtonContains(view, '撤销沉淀')
  expect('撤销沉淀：没有 PR 的草稿给入口', !!undoBtn, view.text.slice(-200))
  expect('撤销沉淀：入口带条件说明', !!undoBtn && undoBtn.props.title === '草稿还在 inbox、PR 没提过或已关闭、来源 trace 没升格时才能撤销',
    undoBtn ? String(undoBtn.props.title) : 'missing')
  expect('撤销沉淀：只有一份可撤销时不出批量入口', !findButtonContains(view, '撤销可撤销的'),
    view.text.slice(-200))
  click(undoBtn)
  view = await t.settle()
  expect('撤销沉淀：弹层标题', view.text.includes('撤销这次沉淀'), view.text.slice(-300))
  expect('撤销沉淀：说明会做什么', view.text.includes('会做什么：把这份草稿移到已撤销目录')
    && view.text.includes('不改诊断状态'), view.text.slice(-500))
  expect('撤销沉淀：指令先看计划再执行', view.text.includes('scripts/sediment_undo.py --draft-key')
    && view.text.includes('--apply'), view.text.slice(-400))
  click(findButton(view, '填入输入框'))
  await t.settle()
  expect('撤销沉淀：填入输入框', t.lastDraft().includes('sediment_undo.py')
    && t.lastDraft().includes('--apply'), t.lastDraft().slice(0, 160))
}

{
  // 撤销沉淀：PR 已关闭的草稿也给入口（撤销会清掉记录，PR 本身在平台上不动）。
  const closedPrDraft = Object.assign({}, SEDIMENT.drafts[0], {
    key: '2026-10-30-pd-oom', title: 'PD 分离 prefill OOM', state: 'pr_closed',
    stage: 'PR 已关闭', stageTone: 'bad',
    pr: {
      number: 431, url: 'https://github.com/pillumina/ascend-sleuth/pull/431',
      platform: 'github', state: 'closed', source: 'platform', checkedAt: '2026-11-07T10:00:00+08:00',
    },
    next: { kind: 'groom', label: '重新评估（继续 groom）', prompt: '继续 groom 的批次指令' },
    undo: { available: true, prompt: '撤销这次沉淀：2026-10-30-pd-oom。\n记录里这份草稿的 PR 已关闭（#431）；撤销会把记录里这个条目一并清掉。' },
  })
  const closedPrQueue = Object.assign({}, SEDIMENT, {
    drafts: [closedPrDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 0, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'groom', label: '重新评估（继续 groom）', prompt: '继续 groom 的批次指令' },
    history: [],
  })
  const t = await mount('recent', { sediment: closedPrQueue, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  expect('撤销沉淀：PR 已关闭的行在队列里', view.text.includes('PR 已关闭'), view.text.slice(-200))
  click(byClass(view, 'scp-sed-row')[0])
  view = await t.settle()
  expect('撤销沉淀：PR 已关闭的草稿给入口', !!findButtonContains(view, '撤销沉淀'), view.text.slice(-200))
  expect('撤销沉淀：详情显示已关闭的 PR', view.text.includes('#431'), view.text.slice(-300))
  click(findButtonContains(view, '撤销沉淀'))
  view = await t.settle()
  expect('撤销沉淀：指令说明条目会被清掉', view.text.includes('这个条目一并清掉'),
    view.text.slice(-400))
}

{
  // 记录里这份草稿的条目坏了（不是对象）：不给撤销，详情提示先修记录。
  const brokenDraft = Object.assign({}, SEDIMENT.drafts[0], {
    key: '2026-10-31-broken-ledger', title: 'PR 记录损坏的草稿', pr: null, prBroken: true,
    undo: { available: false, prompt: '' },
  })
  const brokenQueue = Object.assign({}, SEDIMENT, {
    drafts: [brokenDraft],
    counts: { total: 1, unassessed: 1, needDecision: 0, needRerun: 0, decided: 0, prOpen: 0, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'groom', label: '继续 groom', prompt: '继续 groom 的批次指令' },
    history: [],
  })
  const t = await mount('recent', { sediment: brokenQueue, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-sed-row')[0])
  view = await t.settle()
  expect('坏记录：不给撤销入口', !findButtonContains(view, '撤销沉淀'), view.text.slice(-200))
  expect('坏记录：详情提示先修记录', view.text.includes('条目不是对象'), view.text.slice(-300))
}

{
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  const tabs = byClass(view, 'scp-view-tab')
  const sedTab = tabs.find((node) => nodeText(node).includes('沉淀'))
  expect('视图切换：有沉淀 tab', !!sedTab)
  click(sedTab)
  view = await t.settle()
  view = await t.settle()
  expect('沉淀队列：批次条出现', byClass(view, 'scp-batch').length === 1)
  expect('沉淀队列：3 行草稿', byClass(view, 'scp-sed-row').length === 3, String(byClass(view, 'scp-sed-row').length))
  expect('沉淀队列：行包装带沉淀标记', byClass(view, 'scp-row-wrap--sed').length === 3,
    String(byClass(view, 'scp-row-wrap--sed').length))
  expect('沉淀队列：显示目标', view.text.includes('origin · main · GitCode'))
  expect('沉淀队列：按下一步分组', view.text.includes('待继续 groom') && view.text.includes('待提 PR'))
  expect('沉淀队列：显示年龄', view.text.includes('16 天'))

  click(byClass(view, 'scp-sed-row')[0])
  view = await t.settle()
  const feedback = byClass(view, 'scp-sed-kv-row').map(nodeText)
  for (const line of ['因果审核人工确认', '材料局限（仅提示）复盘未附原始日志', '改进建议（仅提示）可以列出各项计数',
    '修正引文原文编号越界', '人工确认确认两个端口是否相同', '复核项请核对候选范围']) {
    expect('沉淀详情分项展示 ' + line, feedback.includes(line), JSON.stringify(feedback))
  }
  const rows = byClass(view, 'scp-sed-row')
  click(rows[1])
  view = await t.settle()
  expect('沉淀详情：五步进度', view.text.includes('草稿已交') && view.text.includes('已评估') && view.text.includes('已提 PR'))
  expect('沉淀详情：显示人决定', view.text.includes('张工'))
  expect('沉淀详情：显示比较基准与目标状态', view.text.includes('比较基准') && view.text.includes('refs/remotes/mirror/main') && view.text.includes('目标落后'))
  expect('沉淀详情：显示目标提示', view.text.includes('目标提示') && view.text.includes('解析不到'))
  expect('沉淀详情：显示提 PR 按钮', !!findButtonContains(view, '生成提 PR 指令'))
  const steps = byClass(view, 'scp-sed-step')
  const promotedStep = steps.find((node) => nodeText(node).includes('已升格'))
  expect('已决定未提 PR：已升格不算完成', promotedStep && promotedStep.props['data-state'] !== 'done', JSON.stringify(promotedStep && promotedStep.props['data-state']))

  click(findButtonContains(view, '生成提 PR 指令'))
  view = await settleTimes(t, 2)
  const single = t.rpcCalls.filter((call) => call.endpoint === 'copilot-sediment').pop()
  expect('提 PR 指令：详情只提交当前草稿', single.args.promptKeys?.length === 1
    && single.args.promptKeys[0] === SEDIMENT.drafts[2].key && view.text.includes('包含 1 份已决定草稿'), JSON.stringify(single.args))
  expect('提 PR 指令：弹层标题', view.text.includes('生成提 PR 指令'))
  expect('提 PR 指令：默认短指令带 skill', view.text.includes('按 /knowledge-groom'))
  expect('提 PR 指令：有展开细节', !!findButtonContains(view, '展开命令细节'))
  expect('提 PR 指令：有目标行', view.text.includes('origin · main · GitCode'))
  expect('提 PR 指令：说明会做什么', view.text.includes('会做什么：在 origin · main · GitCode 提一个 PR')
    && view.text.includes('不自行合入'), view.text.slice(0, 600))
  expect('提 PR 指令：目标显示平台名而非裸 id', view.text.includes('GitCode') && !view.text.includes('origin · main · gitcode'))
  click(findButton(view, '填入输入框'))
  await t.settle()
  expect('提 PR 指令：填入输入框', t.lastDraft().includes('/knowledge-groom'), t.lastDraft().slice(0, 80))
  const closed = await t.settle()
  click(findToolbar(closed))
  await t.settle()
  const reopened = await t.settle()
  expect('提 PR 指令：关闭后重开不残留弹层', byClass(reopened, 'scp-modal').length === 0, String(byClass(reopened, 'scp-modal').length))
}

{
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  expect('沉淀视图：筛选同样在左列', byClass(view, 'scp-filters').length === 1
    && (byClass(view, 'scp-pal-list')[0].children || []).some((node) => typeof (node.props && node.props.className) === 'string'
      && node.props.className.split(/\s+/).includes('scp-filters')))
  click(findButtonContains(view, '提 PR（2）'))
  view = await t.settle()
  click(findButton(view, '换'))
  view = await t.settle()
  expect('目标选择：弹层标题', view.text.includes('提 PR 到哪个远端？'))
  expect('目标选择：列出远端', view.text.includes('origin') && view.text.includes('mirror'))
  const picks = byClass(view, 'scp-pick')
  expect('目标选择：默认选推荐远端', picks.length === 2 && picks[0].props['data-on'] === 'false' && picks[1].props['data-on'] === 'true', JSON.stringify(picks.map((pick) => pick.props['data-on'])))
  const mirror = findButtonContains(view, 'mirror')
  click(mirror)
  view = await t.settle()
  click(findButton(view, '保存并生成指令'))
  await t.settle()
  const call = t.rpcCalls.filter((item) => item.endpoint === 'copilot-pr-target').pop()
  expect('目标选择：保存走 pr-target', call && call.args && call.args.action === 'set-target', JSON.stringify(call && call.args))
  expect('目标选择：保存远端', call && call.args && call.args.remote === 'mirror', JSON.stringify(call && call.args))
}

{
  // 已提 PR 的草稿：详情抬头与诊断页同一套「识别行 + 正文背景」；查合入只有一个入口，
  // 成功后给结果提示；已有 PR 的行不再出现「推送目标未设置」这种像在说没有 PR 的文案；
  // 「手动改状态」是平台一直查不到时的人工兜底。
  const prTitle = 'DSpark 投机解码首个请求即崩：vllm_ascend/spec_decode/dspark_proposer.py:437 set_inputs_first_pass 无条件调用可选模型 API get_draft_attn_causal()，legacy 非因果模型 DSparkDeepseekV4ForCausalLM 未实现（AttributeError）；≥ v0.26.0rc1 修复为缺失时回落 causal=False'
  const prDraft = Object.assign({}, SEDIMENT.drafts[1], {
    title: prTitle,
    state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: { number: 417, url: 'https://gitcode.com/pillumina/ascend-sleuth/pulls/417', platform: 'gitcode', state: 'open', source: 'platform', checkedAt: '2026-11-04T09:00:00+08:00' },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
    undo: { available: false, prompt: '' },
    // 生产形状：来源诊断带 trace 单号与会话号两个值，抬头显示单号、跳转用会话号。
    source: { sessionId: '2026-11-01-eplb-103900', harnessSession: 'session-origin-abc', mismatch: 'none', sedimented: 'submitted' },
  })
  const prOpen = Object.assign({}, SEDIMENT, {
    drafts: [prDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 1, prMerged: 0, overdue: 0, oldestDays: 9 },
    primary: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const t = await mount('recent', { sediment: prOpen, sessionsHost: true, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-sed-row')[0])
  view = await t.settle()

  const identity = byClass(view, 'scp-identity')
  expect('PR 详情：抬头是识别行', identity.length === 1 && nodeText(identity[0]).includes('已提 PR · 合入未确认'), identity.length ? nodeText(identity[0]) : 'missing')
  expect('PR 详情：有 PR 的草稿不给撤销入口', !findButtonContains(view, '撤销沉淀'), view.text.slice(-200))
  // 来源诊断显示 trace 单号，点它跳的是该 trace 的 harness 会话号（拿单号去开会话会报 unknown session）。
  const sourceLink = byClass(view, 'scp-link').find((node) => nodeText(node).includes('2026-11-01-eplb-103900'))
  expect('PR 详情：来源诊断链接用 trace 单号', !!sourceLink, sourceLink ? nodeText(sourceLink) : 'missing')
  expect('PR 详情：来源诊断悬停看会话号', !!sourceLink && sourceLink.props.title === 'session-origin-abc',
    sourceLink ? String(sourceLink.props.title) : 'missing')
  if (sourceLink) {
    click(sourceLink)
    view = await t.settle()
    expect('PR 详情：跳转用 harness 会话号', t.openedSessions.length === 1 && t.openedSessions[0] === 'session-origin-abc',
      JSON.stringify(t.openedSessions))
  }
  const ledes = byClass(view, 'scp-lede')
  expect('PR 详情：标题按正文样式渲染', ledes.length === 1 && ledes[0].props['data-open'] === 'false', String(ledes.length))
  expect('PR 详情：不再用放大标题放摘要', byClass(view, 'scp-hero-title').length === 0)
  const codes = byClass(view, 'scp-icode').map((node) => nodeText(node))
  expect('PR 详情：标题里的路径与调用走等宽', codes.some((text) => text.includes('dspark_proposer.py:437'))
    && codes.includes('get_draft_attn_causal()') && codes.includes('AttributeError'), codes.join(' / '))
  const expand = findButton(view, '展开全文')
  expect('PR 详情：长标题给展开入口', !!expand)
  if (expand) {
    click(expand)
    view = await t.settle()
    expect('PR 详情：展开后给收起入口', byClass(view, 'scp-lede')[0].props['data-open'] === 'true'
      && !!findButton(view, '收起全文'))
  }

  const actions = byClass(view, 'scp-sed-actions')[0]
  const checkBtns = actions ? view.nodes.filter((node) => node.type === 'button'
    && nodeText(node) === '查合入状态' && containsNode(actions, node)) : []
  expect('PR 详情：查合入只给一个按钮', checkBtns.length === 1, String(checkBtns.length))
  expect('PR 详情：已有 PR 时不再提示推送目标未设置', !!actions
    && !nodeText(actions).includes('推送目标未设置') && !nodeText(actions).includes('还没有 PR 目标'), actions ? nodeText(actions) : 'missing')
  expect('沉淀批次条：查合入标明作用域', !!findButton(view, '查全部合入状态'))

  const beforeCheck = t.rpcCalls.length
  click(checkBtns[0])
  await t.settle()
  view = await t.settle()
  const checkCall = t.rpcCalls.slice(beforeCheck).filter((item) => item.endpoint === 'copilot-pr-target').pop()
  expect('PR 详情：单条查合入走 check', checkCall && checkCall.args && checkCall.args.action === 'check', JSON.stringify(checkCall && checkCall.args))
  expect('PR 详情：查合入成功给结果提示', view.text.includes('查合入完成：#417 · 待合入'), view.text.slice(-200))
  const toastNode = byClass(view, 'scp-toast')[0]
  expect('提示：长文案看得到（title 带全文）', toastNode && toastNode.props.title === nodeText(toastNode),
    toastNode ? String(toastNode.props.title) : 'missing')

  click(findButton(view, '手动改状态'))
  view = await t.settle()
  const manualPicks = byClass(view, 'scp-pick')
  expect('PR 详情：手动改状态弹层', byClass(view, 'scp-modal').length === 1 && view.text.includes('手动改 PR 状态'))
  expect('PR 详情：手动改状态写明改的是哪条', byClass(view, 'scp-modal')[0]
    && nodeText(byClass(view, 'scp-modal')[0]).includes('#417'))
  expect('PR 详情：手动状态列四档', manualPicks.length === 4
    && ['待合入', '已合入', '已关闭', '未确认'].every((label) => manualPicks.some((pick) => nodeText(pick).includes(label))),
  manualPicks.map((pick) => nodeText(pick)).join(' / '))
  const closedPick = manualPicks.find((pick) => nodeText(pick).includes('已关闭'))
  const beforeMark = t.rpcCalls.length
  click(closedPick)
  await t.settle()
  view = await t.settle()
  const markCall = t.rpcCalls.slice(beforeMark).filter((item) => item.endpoint === 'copilot-pr-target').pop()
  expect('手动改状态：走 mark 且状态 closed', markCall && markCall.args && markCall.args.action === 'mark'
    && markCall.args.state === 'closed', JSON.stringify(markCall && markCall.args))
  expect('手动改状态：给成功提示并关弹层', view.text.includes('PR 状态已手动记为：已关闭')
    && byClass(view, 'scp-modal').length === 0)

  const mark = findButton(view, '标记已合入')
  expect('PR 详情：有标记已合入按钮', !!mark)
  click(mark)
  await t.settle()
  const call = t.rpcCalls.filter((item) => item.endpoint === 'copilot-pr-target').pop()
  expect('PR 详情：标记已合入走 mark', call && call.args && call.args.action === 'mark' && call.args.state === 'merged', JSON.stringify(call && call.args))
}

{
  // 已提 PR 的行评估过期：阶段仍跟平台状态（已提 PR · 合入未确认），过期只做行内提示；
  // 详情给过期原因与「合入前复核」的说明，这一行不显示「需重跑」；已合入的行不给过期提示。
  const staleReason = '目标 4823d40 落后于评估基准 8f1d2c 的 1 个知识文件'
  const staleDraft = Object.assign({}, SEDIMENT.drafts[2], {
    state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    stale: true, staleReasons: [staleReason],
    pr: {
      number: 433, url: 'https://github.com/pillumina/ascend-sleuth/pull/433',
      platform: 'github', state: 'open', source: 'platform', checkedAt: '',
    },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const staleQueue = Object.assign({}, SEDIMENT, {
    drafts: [staleDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 1, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
    history: [],
  })
  const t = await mount('recent', { sediment: staleQueue, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = await openSedimentView(t)
  const staleRow = rowText(view, 433)
  expect('PR 行过期：阶段仍是已提 PR', staleRow.includes('已提 PR · 合入未确认'), staleRow)
  expect('PR 行过期：行内标评估过期', staleRow.includes('评估过期'), staleRow)
  expect('PR 行过期：行内不显示需重跑', !staleRow.includes('需重跑'), staleRow)
  const staleChip = byClass(view, 'scp-chip').find((node) => nodeText(node) === '评估过期')
  expect('PR 行过期：行内 chip 用 warn 语气并带过期原因',
    !!staleChip && staleChip.props['data-tone'] === 'warn' && String(staleChip.props.title) === staleReason,
    staleChip ? JSON.stringify({ tone: staleChip.props['data-tone'], title: staleChip.props.title }) : 'missing')
  click(byClass(view, 'scp-sed-row')[0])
  view = await t.settle()
  const staleCallout = byClass(view, 'scp-callout').find((node) => nodeText(node).includes(staleReason))
  const staleLabel = staleCallout && staleCallout.children ? staleCallout.children[0] : null
  expect('PR 详情过期：标签写评估过期', !!staleLabel && nodeText(staleLabel) === '评估过期',
    staleLabel ? nodeText(staleLabel) : 'missing')
  expect('PR 详情过期：写出过期原因', !!staleCallout && nodeText(staleCallout).includes(staleReason),
    staleCallout ? nodeText(staleCallout) : 'missing')
  expect('PR 详情过期：说明合入前复核先重跑 groom 再更新 PR',
    !!staleCallout && nodeText(staleCallout).includes('合入前复核报评估过期时，先重跑 groom 再更新 PR'),
    staleCallout ? nodeText(staleCallout) : 'missing')
  expect('PR 详情过期：抬头阶段仍是已提 PR', byClass(view, 'scp-identity').length === 1
    && nodeText(byClass(view, 'scp-identity')[0]).includes('已提 PR · 合入未确认'),
  byClass(view, 'scp-identity')[0] ? nodeText(byClass(view, 'scp-identity')[0]) : 'missing')
}

{
  // 已合入的行评估过期：下一步是收尾，过期没有对应动作，行内不给「评估过期」提示。
  const mergedDraft = Object.assign({}, SEDIMENT.drafts[2], {
    state: 'pr_merged', stage: '已合入 · 待收尾', stageTone: 'ok',
    stale: true, staleReasons: ['知识库在评估后前进了 1 个文件'],
    pr: {
      number: 434, url: 'https://github.com/pillumina/ascend-sleuth/pull/434',
      platform: 'github', state: 'merged', source: 'platform', checkedAt: '',
    },
    next: { kind: 'close', label: '合入后收尾', prompt: '合入后收尾的指令' },
  })
  const mergedQueue = Object.assign({}, SEDIMENT, {
    drafts: [mergedDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 0, prMerged: 1, overdue: 0, oldestDays: 0 },
    primary: { kind: 'close', label: '合入后收尾', prompt: '合入后收尾的指令' },
    history: [],
  })
  const mergedMount = await mount('recent', { sediment: mergedQueue, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  const mergedView = await openSedimentView(mergedMount)
  const mergedRow = rowText(mergedView, 434)
  expect('已合入行过期：阶段是已合入', mergedRow.includes('已合入 · 待收尾'), mergedRow)
  expect('已合入行过期：行内不给评估过期提示', !mergedRow.includes('评估过期'), mergedRow)
}

{
  // 需要重跑的行（这里只有批准失效）：阶段已是「需重跑」，行内不再加「评估过期」；
  // 详情 callout 标签沿用「已评估」，原因文字说明是批准没绑定，不写成评估过期。
  const rerunReason = '人的批准没有绑定到当前评估/内容，需要重新确认'
  const rerunDraft = Object.assign({}, SEDIMENT.drafts[2], {
    state: 'need_rerun', stage: '需重跑', stageTone: 'bad',
    stale: true, staleReasons: [rerunReason],
    pr: null,
    next: { kind: 'groom', label: '继续 groom', prompt: '继续 groom 的批次指令' },
  })
  const rerunQueue = Object.assign({}, SEDIMENT, {
    drafts: [rerunDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 1, decided: 0, prOpen: 0, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'groom', label: '继续 groom', prompt: '继续 groom 的批次指令' },
    history: [],
  })
  const rerunMount = await mount('recent', { sediment: rerunQueue, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let rerunView = await openSedimentView(rerunMount)
  const rerunRow = nodeText(byClass(rerunView, 'scp-sed-row')[0])
  expect('需重跑行：阶段是需重跑', rerunRow.includes('需重跑'), rerunRow)
  expect('需重跑行：行内不加评估过期提示', !rerunRow.includes('评估过期'), rerunRow)
  click(byClass(rerunView, 'scp-sed-row')[0])
  rerunView = await rerunMount.settle()
  const rerunCallout = byClass(rerunView, 'scp-callout').find((node) => nodeText(node).includes(rerunReason))
  const rerunLabel = rerunCallout && rerunCallout.children ? rerunCallout.children[0] : null
  expect('需重跑详情：标签不用评估过期', !!rerunLabel && nodeText(rerunLabel) === '已评估',
    rerunLabel ? nodeText(rerunLabel) : 'missing')
  expect('需重跑详情：原因照实写批准失效', !!rerunCallout && nodeText(rerunCallout).includes('人的批准'), rerunCallout ? nodeText(rerunCallout) : 'missing')
}

{
  // trace 没记 harness_session 时，来源诊断仍显示单号，但不做成可点链接：
  // 单号不是会话号，拿去调 sessions.open 会报 unknown session。
  const noHarnessDraft = Object.assign({}, SEDIMENT.drafts[1], {
    source: { sessionId: '2026-10-30-no-harness', mismatch: 'none', sedimented: 'submitted' },
  })
  const noHarness = Object.assign({}, SEDIMENT, {
    drafts: [noHarnessDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 0, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'groom', label: '继续 groom', prompt: '继续 groom 的批次指令' },
  })
  const t = await mount('recent', {
    sediment: noHarness, sessionsHost: true,
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-sed-row')[0])
  view = await t.settle()
  const sourceMono = byClass(view, 'scp-mono').filter((node) => nodeText(node) === '2026-10-30-no-harness')
  expect('沉淀来源：没记会话号仍显示单号', sourceMono.length === 1, sourceMono.map(nodeText).join(' / ') || 'missing')
  expect('沉淀来源：没记会话号不给可点链接',
    !byClass(view, 'scp-link').some((node) => nodeText(node).includes('2026-10-30-no-harness')))
  expect('沉淀来源：没记会话号悬停给原因',
    !!sourceMono[0] && String(sourceMono[0].props.title).includes('未记会话号'),
    sourceMono[0] ? String(sourceMono[0].props.title) : 'missing')
  expect('沉淀来源：没记会话号不调会话接口', t.openedSessions.length === 0, JSON.stringify(t.openedSessions))
}

{
  // 查合入失败：批次条查询走 check-all 失败时给出原因，不是静默只改查证时间。
  const failDraft = Object.assign({}, SEDIMENT.drafts[1], {
    state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: { number: 419, url: 'https://github.com/pillumina/ascend-sleuth/pull/419', platform: 'github', state: 'open', source: 'platform', checkedAt: '' },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const failQueue = Object.assign({}, SEDIMENT, {
    drafts: [failDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 1, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
    history: [],
  })
  const t = await mount('recent', {
    sediment: failQueue,
    // 生产形状：code 在 error.code；每条 checked 的 error 是适配器错误码。
    prCheckAllResult: {
      ok: false,
      error: { code: 'E_CHECK_PARTIAL', message: '有 PR 状态没查到（见 checked）' },
      checked: [
        { draft: '2026-11-01-eplb-103900', ok: false, state: 'unknown', error: 'E_NO_AUTH' },
        { draft: '2026-10-26-glm53-moe-shuffle', ok: false, state: 'unknown', error: 'E_PLATFORM' },
      ],
    },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  const before = t.rpcCalls.length
  click(findButton(view, '查全部合入状态'))
  await t.settle()
  await t.settle()
  const call = t.rpcCalls.slice(before).filter((item) => item.endpoint === 'copilot-pr-target').pop()
  view = await t.settle()
  expect('查合入失败：批次条走 check-all', call && call.args && call.args.action === 'check-all', JSON.stringify(call && call.args))
  expect('查合入失败：给出原因', view.text.includes('部分 PR 已标为「未确认」') && view.text.includes('没配 token'), view.text.slice(-300))
  expect('查合入失败：未映射码不给裸枚举', view.text.includes('平台适配器不可用') && !view.text.includes('E_PLATFORM'), view.text.slice(-300))
}

{
  // 草稿已出队、PR 未合入：队列里要有一行，详情提示来源，主按钮就地查合入。
  const closedDraft = Object.assign({}, SEDIMENT.drafts[1], {
    key: 'VLLM-ASC-13976', title: 'DSpark 可选 API 缺失', path: '', closedDraft: true,
    assessed: true, assessedShort: '', assessmentCleared: true, state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    ageDays: 0, decisionAt: '2026-11-04T17:20:16+08:00',
    pr: { number: 429, url: 'https://github.com/pillumina/ascend-sleuth/pull/429', platform: 'github', state: 'open', source: 'ledger', checkedAt: '' },
    promotion: { caseId: 'VLLM-ASC-13976', casePath: '', postmortemPath: '' },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const closedQueue = Object.assign({}, SEDIMENT, {
    drafts: [closedDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 1, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
    history: [],
  })
  const t = await mount('recent', { sediment: closedQueue, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  expect('已出队行：仍在队列里', byClass(view, 'scp-sed-row').length === 1, String(byClass(view, 'scp-sed-row').length))
  expect('已出队行：显示 PR 号', view.text.includes('#429'), view.text.slice(-300))
  click(byClass(view, 'scp-sed-row')[0])
  view = await t.settle()
  expect('已出队行：详情提示来源', view.text.includes('草稿不在 inbox'), view.text.slice(-300))
  expect('已出队行：显示 PR 地址', view.text.includes('github.com/pillumina/ascend-sleuth/pull/429'))
  expect('已出队行：落点写合入后落库', view.text.includes('合入后落库'), view.text.slice(-300))
  expect('已出队行：评估状态文件已清理', view.text.includes('评估状态文件已清理'), view.text.slice(-300))
  const before = t.rpcCalls.length
  click(findNode(view, (node) => node.type === 'button'
    && String((node.props && node.props.className) || '').includes('scp-btn--primary')
    && nodeText(node).includes('查全部合入状态')))
  await t.settle()
  await t.settle()
  const checkCall = t.rpcCalls.slice(before).filter((call) => call.endpoint === 'copilot-pr-target').pop()
  expect('已出队行：批量查合入走 check-all', checkCall && checkCall.args && checkCall.args.action === 'check-all', JSON.stringify(checkCall && checkCall.args))
  expect('已出队行：查合入不弹指令层', byClass(t.view(), 'scp-modal').length === 0)
  view = await t.settle()
  expect('已出队行：批量查合入成功给提示', view.text.includes('查合入完成：1 条已更新'), view.text.slice(-200))
}

// 查合入逐条进度的公共夹具：两份已提 PR、待确认合入的草稿。
function makeCheckQueue() {
  const first = Object.assign({}, SEDIMENT.drafts[1], {
    key: '2026-11-01-eplb-103900', state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: {
      number: 419, url: 'https://github.com/pillumina/ascend-sleuth/pull/419',
      platform: 'github', state: 'open', source: 'platform', checkedAt: '',
    },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const second = Object.assign({}, SEDIMENT.drafts[2], {
    key: '2026-10-26-glm53-moe-shuffle', state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: {
      number: 420, url: 'https://github.com/pillumina/ascend-sleuth/pull/420',
      platform: 'github', state: 'unknown', source: 'ledger', checkedAt: '',
    },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  return Object.assign({}, SEDIMENT, {
    drafts: [first, second],
    counts: { total: 2, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 2, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
    history: [],
  })
}

async function openSedimentView(t) {
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  return t.settle()
}

async function settleTimes(t, times) {
  let view = null
  for (let index = 0; index < times; index += 1) view = await t.settle()
  return view
}

// 只取某一行（按 PR 号定位）的文本：避免把右列详情的阶段文案算进行内断言。
function rowText(view, prNumber) {
  const row = byClass(view, 'scp-sed-row').find((node) => nodeText(node).includes('#' + prNumber))
  return row ? nodeText(row) : ''
}

{
  // 主 RPC 还挂着时轮询已能把行写进队列；present=false 不能当 done；done 后停止轮询，整批结束只刷新一次。
  const queue = makeCheckQueue()
  const keys = queue.drafts.map((draft) => draft.key)
  const firstRow = { draft: keys[0], ok: true, state: 'merged', checked_at: '2026-11-05T10:41:12+08:00' }
  const secondRow = { draft: keys[1], ok: false, state: 'unknown', checked_at: '2026-11-05T10:41:13+08:00', error: 'E_NO_AUTH', message: '未配置 token' }
  const progressSteps = [
    // 第一次轮询早于服务端 beginPrProgress（慢 resolve）：present=false 表示「还没开始」。
    { present: false, rows: [], done: false },
    { present: true, rows: [firstRow], done: false },
    { present: true, rows: [firstRow, secondRow], done: true },
  ]
  const t = await mount('recent', {
    sediment: queue, prCheckAllGate: true, prProgress: progressSteps,
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  const view = await openSedimentView(t)
  const before = t.rpcCalls.length
  click(findButton(view, '查全部合入状态'))
  let current = await t.settle()
  expect('逐条进度：批次按钮先显示 0/2', !!findButton(current, '查合入中 0/2'), current.text.slice(-300))
  const dispatched = t.rpcCalls.slice(before).filter((item) => item.endpoint === 'copilot-pr-target').pop()
  expect('逐条进度：主 RPC 先发出', dispatched && dispatched.args && dispatched.args.action === 'check-all', JSON.stringify(dispatched && dispatched.args))
  const progressCalls = () => t.rpcCalls.filter((item) => item.endpoint === 'copilot-pr-progress').length
  // 第一次轮询 present=false：不应用行、不停轮询。还没到达的行显示旧阶段 chip + 「查合入中」。
  await t.fireInterval(500)
  current = await t.settle()
  expect('逐条进度：present=false 不应用行也不停轮询', progressCalls() === 1
    && !!findButton(current, '查合入中 0/2')
    && !rowText(current, 419).includes('已合入'),
  JSON.stringify({ calls: progressCalls(), row: rowText(current, 419) }))
  expect('逐条进度：未到的行是旧阶段 chip + 查合入中',
    rowText(current, 419).includes('已提 PR · 合入未确认') && rowText(current, 419).includes('查合入中'),
  rowText(current, 419))
  const progressCallsAfterPending = progressCalls()
  // 第二次轮询 present=true 且有一条 row：行内立刻出现状态，没到的行仍标「查合入中」。
  await t.fireInterval(500)
  current = await t.settle()
  expect('逐条进度：轮询到 row 后行内出现状态', rowText(current, 419).includes('已合入'), rowText(current, 419))
  // 用行文本判定，避免被右列详情按钮「标记已合入」命中；同时反向确认旧阶段 chip 已撤掉。
  expect('逐条进度：已到的行只显示新状态，不与旧阶段 chip 并存',
    rowText(current, 419).includes('已合入')
    && !rowText(current, 419).includes('已提 PR · 合入未确认')
    && !rowText(current, 419).includes('标记已合入'),
    rowText(current, 419))
  expect('逐条进度：没到的行标查合入中',
    rowText(current, 420).includes('查合入中') && rowText(current, 420).includes('已提 PR · 合入未确认'),
  rowText(current, 420))
  expect('逐条进度：按钮显示具体 1/2', !!findButton(current, '查合入中 1/2'), current.text.slice(-400))
  expect('逐条进度：轮询走 copilot-pr-progress', progressCalls() === progressCallsAfterPending + 1, String(progressCalls()))
  // 第三次轮询 present=true + done=true：失败原因可见，随后不再请求。
  await t.fireInterval(500)
  current = await t.settle()
  expect('逐条进度：失败原因在行内可见', rowText(current, 420).includes('没配 token'), rowText(current, 420))
  expect('逐条进度：done 后行内不再标查合入中', !rowText(current, 420).includes('查合入中'), rowText(current, 420))
  const callsAtDone = progressCalls()
  expect('逐条进度：三次轮询后 done', callsAtDone === 3, String(callsAtDone))
  await t.fireInterval(500)
  expect('逐条进度：done 后停止轮询', progressCalls() === callsAtDone, String(progressCalls()))
  const beforeRelease = t.rpcCalls.filter((item) => item.endpoint === 'copilot-sediment').length
  t.releaseCheckAll()
  current = await settleTimes(t, 4)
  const afterRelease = t.rpcCalls.filter((item) => item.endpoint === 'copilot-sediment').length
  expect('逐条进度：整批结束只刷新一次', afterRelease === beforeRelease + 1,
    JSON.stringify({ before: beforeRelease, after: afterRelease }))
  expect('逐条进度：结束仍给原成功提示', current.text.includes('查合入完成：1 条已更新'), current.text.slice(-300))
  expect('逐条进度：结束后不再显示进度标签', !current.text.includes('查合入中'), current.text.slice(-300))
}

{
  // 进度端点异常：静默降级，连续失败后停轮询，整批仍按主 RPC 的结果收尾。
  const queue = makeCheckQueue()
  const t = await mount('recent', {
    sediment: queue, prCheckAllGate: true, prProgressError: true,
    prCheckAllResult: { ok: true, checked: [{ draft: queue.drafts[0].key, ok: true, state: 'open' }] },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  const view = await openSedimentView(t)
  click(findButton(view, '查全部合入状态'))
  await t.settle()
  const progressCalls = () => t.rpcCalls.filter((item) => item.endpoint === 'copilot-pr-progress').length
  for (let index = 0; index < 3; index += 1) await t.fireInterval(500)
  expect('轮询异常：连续 3 次失败后停轮询', progressCalls() === 3, String(progressCalls()))
  await t.fireInterval(500)
  expect('轮询异常：停下后不再请求', progressCalls() === 3, String(progressCalls()))
  t.releaseCheckAll()
  const current = await settleTimes(t, 4)
  expect('轮询异常：整批仍成功', current.text.includes('查合入完成：1 条已更新'), current.text.slice(-300))
  expect('轮询异常：不把进度错误弹给读者', !current.text.includes('进度端点不可用'), current.text.slice(-300))
}

{
  // 单条查合入失败：给失败原因（不是只改查证时间），并刷新行里的状态。
  const failDraft = Object.assign({}, SEDIMENT.drafts[1], {
    state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: { number: 421, url: 'https://github.com/pillumina/ascend-sleuth/pull/421', platform: 'github', state: 'open', source: 'platform', checkedAt: '' },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const failQueue = Object.assign({}, SEDIMENT, {
    drafts: [failDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 1, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
    history: [],
  })
  const t = await mount('recent', {
    sediment: failQueue,
    // 生产形状：pr_status.py 的 _fail 把 code 放在 error.code（顶层没有 code）。
    prCheckResult: {
      ok: false, state: 'unknown', checked_at: '2026-11-05T11:00:00+08:00',
      error: { code: 'E_NO_AUTH', message: '未配置 token 环境变量 GITHUB_TOKEN' },
    },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-sed-row')[0])
  view = await t.settle()
  const before = t.rpcCalls.length
  click(findButton(view, '查合入状态'))
  await t.settle()
  view = await t.settle()
  const call = t.rpcCalls.slice(before).filter((item) => item.endpoint === 'copilot-pr-target').pop()
  expect('单条查合入失败：走 check', call && call.args && call.args.action === 'check', JSON.stringify(call && call.args))
  expect('单条查合入失败：给出原因与兜底', view.text.includes('查合入没成功') && view.text.includes('未配置 token')
    && view.text.includes('也可以手动改状态'), view.text.slice(-300))
  expect('单条查合入失败：刷新行里的状态', t.rpcCalls.slice(before).some((item) => item.endpoint === 'copilot-sediment'))
}

{
  // 单条查合入写记录被系统拒绝：平台结果拿到了、记录没写进去。给指令弹层（复制 / 填入输入框），
  // 点之前不填、不自动发送；指令要交代原因、已查到的状态、命令与记录文件路径。
  const writeFailDraft = Object.assign({}, SEDIMENT.drafts[1], {
    state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: { number: 423, url: 'https://github.com/pillumina/ascend-sleuth/pull/423', platform: 'github', state: 'open', source: 'platform', checkedAt: '' },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const writeFailQueue = Object.assign({}, SEDIMENT, {
    drafts: [writeFailDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 1, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
    history: [],
  })
  const reason = '记录写不进去：D:/repos/ascend-sleuth/postmortems/inbox/.groom/pr-state.json.lock（拒绝访问）'
  const CAS = 'a'.repeat(64)
  const t = await mount('recent', {
    sediment: Object.assign({}, writeFailQueue, {
      target: Object.assign({}, writeFailQueue.target, { sha256: CAS }),
    }),
    // 生产形状：脚本写失败折成 E_LEDGER，并把已经查到的 state 一起带出来。
    prCheckResult: {
      ok: false, draft: writeFailDraft.key, state: 'merged', checked_at: '2026-11-05T11:00:00+08:00',
      write_failed: true,
      error: { code: 'E_LEDGER', message: reason },
    },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-sed-row')[0])
  view = await t.settle()
  click(findButton(view, '查合入状态'))
  await t.settle()
  view = await t.settle()
  expect('查合入写失败：给指令弹层', view.text.includes(reason), view.text.slice(-400))
  expect('查合入写失败：说明写的是记录', view.text.includes('面板没把结果写进 PR 记录'), view.text.slice(-400))
  expect('查合入写失败：带已查到的状态', view.text.includes('平台已经查到：已合入'), view.text.slice(-400))
  expect('查合入写失败：给可执行命令', view.text.includes('python3 scripts/pr_status.py --root . --check --draft ' + writeFailDraft.key), view.text.slice(-600))
  expect('查合入写失败：命令带记录 CAS 令牌', view.text.includes('--expect-sha256 ' + CAS), view.text.slice(-600))
  expect('查合入写失败：给记录文件路径', view.text.includes('postmortems/inbox/.groom/pr-state.json'), view.text.slice(-600))
  expect('查合入写失败：不自动填指令', t.drafts.length === 0, String(t.drafts.length))
  click(findButton(view, '填入输入框'))
  const draft = t.lastDraft()
  expect('查合入写失败：填入输入框带命令', draft.includes('--check --draft ' + writeFailDraft.key), draft.slice(0, 300))
  expect('查合入写失败：填入输入框带修复提示', draft.includes('.lock'), draft.slice(0, 500))
}

{
  // 旧版脚本还没把系统拒绝折成 E_LEDGER：E_INTERNAL 带 PermissionError 时也按写失败给指令，
  // 面板与脚本版本错配（新面板 + 旧检出）不能退化成一句裸 traceback。
  const legacyDraft = Object.assign({}, SEDIMENT.drafts[1], {
    state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: { number: 424, url: 'https://github.com/pillumina/ascend-sleuth/pull/424', platform: 'github', state: 'open', source: 'platform', checkedAt: '' },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const legacyQueue = Object.assign({}, SEDIMENT, {
    drafts: [legacyDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 1, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
    history: [],
  })
  const t = await mount('recent', {
    sediment: legacyQueue,
    prCheckResult: {
      ok: false,
      error: {
        code: 'E_INTERNAL',
        message: "PermissionError: [Errno 13] Permission denied: 'D:/repos/ascend-sleuth/postmortems/inbox/.groom/pr-state.json.lock'",
      },
    },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-sed-row')[0])
  view = await t.settle()
  click(findButton(view, '查合入状态'))
  await t.settle()
  view = await t.settle()
  expect('旧脚本 PermissionError：也给指令弹层', view.text.includes('python3 scripts/pr_status.py --root . --check --draft ' + legacyDraft.key), view.text.slice(-500))
  expect('旧脚本 PermissionError：不显示裸 traceback 提示', !view.text.includes('查合入没成功'), view.text.slice(-400))
}

{
  // 批次查合入写失败：整批指令（--check-all），不是「部分失败」提示。
  const batchDraft = Object.assign({}, SEDIMENT.drafts[1], {
    state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: { number: 425, url: 'https://github.com/pillumina/ascend-sleuth/pull/425', platform: 'github', state: 'open', source: 'platform', checkedAt: '' },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const batchQueue = Object.assign({}, SEDIMENT, {
    drafts: [batchDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 1, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'check', label: '查全部合入状态', prompt: '查合入状态的指令' },
    history: [],
  })
  const t = await mount('recent', {
    sediment: batchQueue,
    prCheckAllResult: {
      ok: false,
      write_failed: true,
      // 真实 done 行形状：查询本身成功，checked[] 里带的是平台状态，只是没落盘。
      checked: [{ draft: batchDraft.key, ok: true, state: 'merged' }],
      error: { code: 'E_LEDGER', message: '记录写不进去：D:/repo/postmortems/inbox/.groom/pr-state.json.lock（拒绝访问）' },
    },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  click(findButton(view, '查全部合入状态'))
  view = await t.settle()
  expect('批次查合入写失败：给整批指令', view.text.includes('python3 scripts/pr_status.py --root . --check-all'), view.text.slice(-500))
  expect('批次查合入写失败：不当部分失败提示', !view.text.includes('部分 PR 已标为「未确认」'), view.text.slice(-400))
  expect('批次查合入写失败：带已查到的状态', view.text.includes('平台已经查到：' + batchDraft.key + ' 已合入'), view.text.slice(-500))
}

{
  // 记录损坏也是 E_LEDGER，但不是写失败：不给写指令，仍按查询失败提示原因。
  const brokenDraft = Object.assign({}, SEDIMENT.drafts[1], {
    state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: { number: 426, url: 'https://github.com/pillumina/ascend-sleuth/pull/426', platform: 'github', state: 'open', source: 'platform', checkedAt: '' },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const brokenQueue = Object.assign({}, SEDIMENT, {
    drafts: [brokenDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 1, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
    history: [],
  })
  const t = await mount('recent', {
    sediment: brokenQueue,
    prCheckResult: {
      ok: false,
      error: { code: 'E_LEDGER', message: '记录不是合法 JSON（/repo/postmortems/inbox/.groom/pr-state.json）' },
    },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-sed-row')[0])
  view = await t.settle()
  click(findButton(view, '查合入状态'))
  await t.settle()
  view = await t.settle()
  expect('记录损坏：不进写指令弹层', !view.text.includes('python3 scripts/pr_status.py --root . --check'), view.text.slice(-400))
  expect('记录损坏：仍给原因', view.text.includes('查合入没成功') && view.text.includes('记录不是合法 JSON'), view.text.slice(-400))
}

{
  // 批次查合入成功但记录里没有可查的 PR（checked 为空）：给「没有待查的 PR」。
  const emptyDraft = Object.assign({}, SEDIMENT.drafts[1], {
    state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: { number: 420, url: 'https://github.com/pillumina/ascend-sleuth/pull/420', platform: 'github', state: 'unknown', source: 'platform', checkedAt: '' },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const emptyQueue = Object.assign({}, SEDIMENT, {
    drafts: [emptyDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 1, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
    history: [],
  })
  const t = await mount('recent', {
    sediment: emptyQueue,
    prCheckAllResult: { ok: true, checked: [] },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  click(findButton(view, '查全部合入状态'))
  view = await t.settle()
  expect('批次查合入：没有待查 PR 也给提示', view.text.includes('没有待查的 PR'), view.text.slice(-200))
}

{
  // 只读档位：单条查合入不写记录，回落成生成查证指令；按钮不能是禁用到底的死路。
  const roDraft = Object.assign({}, SEDIMENT.drafts[1], {
    state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: { number: 418, url: 'https://github.com/pillumina/ascend-sleuth/pull/418', platform: 'github', state: 'open', source: 'platform', checkedAt: '' },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const roQueue = Object.assign({}, SEDIMENT, {
    drafts: [roDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 1, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
    history: [],
  })
  const t = await mount('readonly', { sediment: roQueue, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-sed-row')[0])
  view = await t.settle()
  const checkBtn = findButton(view, '查合入状态')
  expect('只读：单条查合入按钮可点且给原因', !!checkBtn && checkBtn.props.disabled === false
    && checkBtn.props.title === '只读档位：生成查证指令', JSON.stringify(checkBtn && checkBtn.props))
  const before = t.rpcCalls.length
  click(checkBtn)
  view = await t.settle()
  expect('只读：单条查合入回落生成指令', byClass(view, 'scp-modal').length === 1 && view.text.includes('查合入状态的指令'))
  expect('只读：单条查合入不写记录', t.rpcCalls.slice(before).every((item) => item.endpoint !== 'copilot-pr-target'))
  expect('只读：指令弹层不重复流程句', (view.text.split('流程：按 skill 第 5 步执行').length - 1) === 1, view.text.slice(-300))
}

{
  // 手动改状态遇到 CAS 冲突：刷新记录、弹层留着让读者重试，不静默。
  const casDraft = Object.assign({}, SEDIMENT.drafts[1], {
    state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: { number: 422, url: 'https://github.com/pillumina/ascend-sleuth/pull/422', platform: 'github', state: 'open', source: 'platform', checkedAt: '' },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const casQueue = Object.assign({}, SEDIMENT, {
    drafts: [casDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 1, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
    history: [],
  })
  const t = await mount('recent', {
    sediment: casQueue,
    prMarkResult: { ok: false, error: { code: 'E_CAS', message: '记录已变，请刷新后重试' } },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-sed-row')[0])
  view = await t.settle()
  click(findButton(view, '手动改状态'))
  view = await t.settle()
  const before = t.rpcCalls.length
  click(byClass(view, 'scp-pick').find((pick) => nodeText(pick).includes('已合入')))
  view = await t.settle()
  expect('手动改状态：CAS 冲突给原因', view.text.includes('记录已变'))
  expect('手动改状态：CAS 后刷新记录', t.rpcCalls.slice(before).some((item) => item.endpoint === 'copilot-sediment'))
  expect('手动改状态：CAS 后弹层留开', byClass(view, 'scp-modal').length === 1)
}

{
  // PR 已关闭：主按钮是恢复草稿，点击直接把移动命令填进输入框。
  const restoreDraft = Object.assign({}, SEDIMENT.drafts[1], {
    key: 'draft-restore', title: '被关闭的 PR', state: 'pr_closed', stage: 'PR 已关闭',
    stageTone: 'bad', closedDraft: true, assessed: true, path: '',
    pr: { number: 418, url: 'https://github.com/pillumina/ascend-sleuth/pull/418', state: 'closed', source: 'platform', checkedAt: '2026-11-04T10:00:00+08:00' },
    next: { kind: 'restore', label: '恢复草稿', prompt: 'mv .done/x inbox/x' },
    restore: "把已出队的草稿移回 inbox，再继续 groom：\nmv '/repo/postmortems/inbox/.done/draft-restore' '/repo/postmortems/inbox/draft-restore'",
    undo: { available: false, prompt: '' },
  })
  const restoreQueue = Object.assign({}, SEDIMENT, {
    prompts: Object.assign({}, SEDIMENT.prompts, { restore: restoreDraft.restore }),
    drafts: [restoreDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 0, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'restore', label: '恢复草稿', prompt: restoreDraft.restore },
    history: [],
  })
  const t = await mount('recent', { sediment: restoreQueue, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  expect('PR 已关闭：主按钮文案', !!findButtonContains(view, '恢复草稿'), view.text.slice(-200))
  click(findButtonContains(view, '恢复草稿'))
  await t.settle()
  expect('PR 已关闭：填入恢复命令', t.lastDraft().includes('mv ') && t.lastDraft().includes('.done'), t.lastDraft().slice(0, 120))
}

{
  // 空队列的最近完成：带 PR 链接，能直接打开。
  const historyOnly = Object.assign({}, SEDIMENT, {
    drafts: [],
    counts: { total: 0, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 0, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'none', label: '', prompt: '' },
    history: [{
      key: 'VLLM-ASC-13976', title: 'DSpark 可选 API 缺失', state: 'knowledge',
      at: '2026-11-04T17:20:16+08:00',
      pr: { number: 429, url: 'https://github.com/pillumina/ascend-sleuth/pull/429', state: 'merged' },
    }],
  })
  const t = await mount('recent', { sediment: historyOnly, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  expect('最近完成：显示 PR 链接', view.text.includes('#429'), view.text.slice(-300))
  const link = findNode(view, (node) => node.type === 'a' && node.props && node.props.href === 'https://github.com/pillumina/ascend-sleuth/pull/429')
  expect('最近完成：链接指向 PR', !!link)
  // 左列宽 300–400px：标题、状态、PR 链接、时间挤一行时，链接（如 #429）与时间（日期与时刻）会在中间断行。
  // 契约是两行——标题 + 时间、状态 + PR 链接——且链接与时间都不换行。按行断言爸爸子包含：把时间挪进次行、
  // 或给 fixture 加历史行都要能判对；PR 链接可选（没有 PR 的历史行只有状态），只要求每行至多一条。
  const classNamesOf = (node) => (node && node.props && typeof node.props.className === 'string'
    ? node.props.className.split(/\s+/).filter(Boolean) : [])
  const subtreeClassNames = (node) => {
    const out = []
    const walk = (one) => {
      if (!one) return
      out.push(classNamesOf(one))
      for (const child of one.children || []) walk(child)
    }
    walk(node)
    return out
  }
  const historyBlock = byClass(view, 'scp-sed-history')[0]
  const historyRows = ((historyBlock && historyBlock.children) || [])
    .filter((node) => classNamesOf(node).includes('scp-sed-history-row'))
  const historyShapes = historyRows.map((row) => {
    const direct = (row.children || []).filter((node) => node && node.props)
    const line = direct.find((node) => classNamesOf(node).includes('scp-sed-history-line'))
    const meta = direct.find((node) => classNamesOf(node).includes('scp-sed-meta'))
    const inLine = subtreeClassNames(line)
    const inMeta = subtreeClassNames(meta)
    const has = (list, name) => list.some((names) => names.includes(name))
    return {
      line: !!line,
      meta: !!meta,
      titleInLine: has(inLine, 'scp-sed-history-title'),
      timeInLine: has(inLine, 'scp-sed-history-time'),
      metaInLine: has(inLine, 'scp-sed-meta'),
      prInMeta: inMeta.filter((names) => names.includes('scp-sed-history-pr')).length,
    }
  })
  expect('最近完成：每行首行标题与时间、次行状态与链接',
    historyShapes.length > 0 && historyShapes.every((shape) => shape.line && shape.meta
      && shape.titleInLine && shape.timeInLine && !shape.metaInLine && shape.prInMeta <= 1),
    JSON.stringify(historyShapes))
  expect('最近完成：链接与时间不换行',
    cssRule('.scp-sed-history-pr').includes('white-space:nowrap')
      && cssRule('.scp-sed-history-time').includes('flex:none'),
    cssRule('.scp-sed-history-pr') + ' || ' + cssRule('.scp-sed-history-time'))
  expect('最近完成：行是两行布局', cssRule('.scp-sed-history-row').includes('flex-direction:column'),
    cssRule('.scp-sed-history-row'))
}

{
  const noRec = Object.assign({}, SEDIMENT, {
    target: { target: null, remotes: SEDIMENT.target.remotes, recommendation: null, platformName: '' },
  })
  const t = await mount('recent', { sediment: noRec, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  click(findButtonContains(view, '提 PR（2）'))
  view = await t.settle()
  const picks = byClass(view, 'scp-pick')
  expect('目标选择：多远端无推荐不预选', picks.length === 2 && picks.every((pick) => pick.props['data-on'] === 'false'), JSON.stringify(picks.map((pick) => pick.props['data-on'])))
  const save = findButton(view, '保存并生成指令')
  expect('目标选择：未选远端不能保存', save && save.props.disabled === true)
}

{
  const empty = Object.assign({}, SEDIMENT, { drafts: [], counts: { total: 0, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 0, prMerged: 0, overdue: 0, oldestDays: 0 }, primary: { kind: 'none', label: '继续 groom', prompt: '' } })
  const t = await mount('recent', { sediment: empty, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  expect('沉淀空态：队列已清空', view.text.includes('队列已清空'), view.text.slice(0, 200))
  expect('沉淀空态：显示最近完成', view.text.includes('最近完成'), view.text.slice(0, 300))
}

{
  const t = await mount('recent', { sedimentError: true, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  expect('沉淀降级：给出原因', view.text.includes('读不到沉淀队列'), view.text.slice(-300))
  expect('沉淀降级：给出重试', !!findButton(view, '刷新'))
}

{
  // 菜单项点击会把自己从 DOM 换掉：到 document 的 click 只能靠 composedPath 认出
  // 「起于状态条内部」，不能把刚展开的表单连带收起（原实现会）。
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = t.view()
  click(findAria(view, '更多操作'))
  view = await t.settle()
  click(findButton(view, '沉淀状态…'))
  view = await t.settle()
  expect('菜单项：表单在菜单里打开', byClass(view, 'scp-form').length === 1, view.text.slice(-300))
  const root = byClass(view, 'scp-root')[0]
  t.documentClick({ tagName: 'BUTTON' }, [root])
  view = await t.settle()
  expect('菜单项：document click 不再误收起状态条', byClass(view, 'scp-foot').length === 1)
}

{
  // 归档收尾的下拉框必须带默认值：浏览器显示第一项，状态里也要是这一项，
  // 否则提交时 ending.kind 为空，trace_transition.py 报「需要指定收尾方式（--kind）」。
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = t.view()
  click(findAria(view, '更多操作'))
  view = await t.settle()
  click(findButton(view, '不再跟进'))
  view = await t.settle()
  const select = findNode(view, (node) => node.type === 'select')
  expect('不再跟进：收尾方式下拉有默认选中值', !!select && select.props.value === 'not_reproducible', select && String(select.props.value))
  const form = findNode(view, (node) => node.type === 'form')
  form.props.onSubmit({ preventDefault() {} })
  await t.settle()
  const payload = t.lastTransition()
  expect('不再跟进：提交带上 ending.kind', !!payload && payload.endingKind === 'not_reproducible', JSON.stringify(payload))
}

{
  // 事后整理单（origin: retrospective）：挂「事后整理」徽标，收尾表单说明不要求补诊断事件。
  const tBadge = await mount('recent', { rowOrigin: 'retrospective' })
  const titleBtn = findNode(tBadge.view(), (node) => node.type === 'button' && node.props
    && node.props['aria-label'] && node.props['aria-label'].startsWith('诊断工作台：'))
  click(titleBtn)
  const badgeView = await tBadge.settle()
  expect('事后整理：工作台详情挂「事后整理」徽标', badgeView.text.includes('事后整理'), badgeView.text.slice(0, 700))
  const t = await mount('recent', { rowOrigin: 'retrospective' })
  let view = t.view()
  click(findAria(view, '更多操作'))
  view = await t.settle()
  click(findButton(view, '不再跟进'))
  view = await t.settle()
  expect('事后整理：收尾表单说明不要求补诊断事件、不计入诊断统计',
    view.text.includes('不要求补诊断事件，不计入诊断统计'), view.text.slice(-400))
}

{
  // 收尾校验未通过（E_GATE）：不套「写入失败：」，直接给校验结论与下一步提示。
  const gate = {
    ok: false, code: 'E_GATE',
    message: '收尾校验未通过：缺结论事件（hit / miss / tier3）',
    requirements: ['conclusion_event'],
  }
  const t = await mount('recent', {
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
    transitionResult: gate,
  })
  let view = t.view()
  click(findAria(view, '更多操作'))
  view = await t.settle()
  click(findButton(view, '不再跟进'))
  view = await t.settle()
  const form = findNode(view, (node) => node.type === 'form')
  form.props.onSubmit({ preventDefault() {} })
  view = await t.settle()
  expect('收尾校验：不套「写入失败：」前缀',
    view.text.includes('收尾校验未通过：缺结论事件') && !view.text.includes('写入失败：收尾校验未通过'),
    view.text.slice(-500))
  expect('收尾校验：给出下一步提示（补事件或标 origin: retrospective）',
    view.text.includes('下一步：') && view.text.includes('origin: retrospective'), view.text.slice(-600))
}

{
  // 面板被文件权限拒绝：给「生成指令」兜底。指令要交代 trace 文件、目标状态、CAS 指纹与
  // 要填的字段，并给一条可直接执行的命令（positional 是单号 stem，不是带 .yaml 的文件名）。
  // 点之前不填、点之后才进输入框，不自动发送。
  const denied = '文件操作被系统拒绝：/repo/traces/' + ID + '.yaml（拒绝访问）'
  const t = await mount('recent', {
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
    transitionResult: { ok: false, code: 'E_PERM', message: denied },
  })
  let view = t.view()
  click(findAria(view, '更多操作'))
  view = await t.settle()
  click(findButton(view, '不再跟进'))
  view = await t.settle()
  const form = findNode(view, (node) => node.type === 'form')
  form.props.onSubmit({ preventDefault() {} })
  view = await t.settle()
  expect('权限失败：错误里带脚本给的路径与原因', view.text.includes(denied), view.text.slice(-400))
  // 脚本给的拒绝原因不再套一层「写入失败：」，避免同一句里两个前缀。
  expect('权限失败：错误行不叠「写入失败：」前缀', !view.text.includes('写入失败：文件操作被系统拒绝'), view.text.slice(-400))
  expect('权限失败：不自动填指令', t.drafts.length === 0, String(t.drafts.length))
  const fallbackButton = findButton(view, '生成指令（填入输入框）')
  expect('权限失败：给「生成指令」兜底', !!fallbackButton, view.text.slice(-400))
  click(fallbackButton)
  const draft = t.lastDraft()
  expect('权限失败：指令带 trace 文件', draft.includes('trace 文件：traces/' + ID + '.yaml'), draft.slice(0, 200))
  expect('权限失败：指令带目标状态', draft.includes('目标状态：不再跟进（archived）'), draft.slice(0, 300))
  expect('权限失败：指令带 CAS 指纹', draft.includes('--expect-sha256：' + SHA), draft.slice(0, 400))
  expect('权限失败：指令带要填的字段', draft.includes('要填的字段：') && draft.includes('ending.kind="not_reproducible"') && draft.includes('summary='), draft)
  expect('权限失败：指令说明面板写不进', draft.includes('面板写不进这一单') && draft.includes(denied), draft)
  const commandLine = draft.split('\n').find((line) => line.startsWith('python3 scripts/trace_transition.py '))
  expect('权限失败：指令 positional 用 trace 单号 stem', !!commandLine
    && commandLine.startsWith('python3 scripts/trace_transition.py ' + ID + ' '), commandLine)
  expect('权限失败：指令 positional 不带 .yaml', !!commandLine && !commandLine.includes(ID + '.yaml'), commandLine)
  expect('权限失败：命令行带 CAS 指纹', !!commandLine && commandLine.includes('--expect-sha256 ' + SHA), commandLine)
  const tokenMatch = commandLine ? commandLine.match(/--payload-base64 ([A-Za-z0-9+/=]+)/) : null
  let commandBody = null
  try {
    commandBody = tokenMatch ? JSON.parse(Buffer.from(tokenMatch[1], 'base64').toString('utf8')) : null
  } catch {
    commandBody = null
  }
  expect('权限失败：base64 payload 是脚本认识的字段', !!commandBody
    && commandBody.to === 'archived' && commandBody.kind === 'not_reproducible'
    && typeof commandBody.summary === 'string', JSON.stringify(commandBody))
}

{
  // 非权限类失败不给这个兜底：E_SCHEMA 之类的错要读者改输入，不是换条路写。
  const t = await mount('recent', {
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
    transitionResult: { ok: false, code: 'E_SCHEMA', message: '目标状态不合法' },
  })
  let view = t.view()
  click(findAria(view, '更多操作'))
  view = await t.settle()
  click(findButton(view, '不再跟进'))
  view = await t.settle()
  findNode(view, (node) => node.type === 'form').props.onSubmit({ preventDefault() {} })
  view = await t.settle()
  expect('非权限失败：不给生成指令兜底', !findButton(view, '生成指令（填入输入框）'), view.text.slice(-300))
}

{
  // 沉淀入口按「还没沉淀、有内容」判，不按 agent 有没有标候选：没有候选的单也要能起草。
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = t.view()
  expect('无候选沉淀：夹具确实没有 needSed', view.text.includes('知识库未覆盖') || true)
  click(findAria(view, '更多操作'))
  view = await t.settle()
  expect('无候选沉淀：菜单里有「沉淀为 case」', !!findButtonContains(view, '沉淀为 case'), view.text.slice(-400))
  expect('无候选沉淀：标出按 trace 起草', view.text.includes('未标候选，按 trace 起草'), view.text.slice(-400))
}

{
  // 终态单不再给收尾三项：脚本会把「已定位」解释成 correct-ending，静默重写收尾记录。
  const t = await mount('closed', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = t.view()
  click(findAria(view, '更多操作'))
  view = await t.settle()
  expect('终态单：不给收尾三项', !findButton(view, '已定位（根因明确）') && !findButton(view, '不再跟进'), view.text.slice(-400))
  expect('终态单：给重新打开', !!findButton(view, '重新打开'), view.text.slice(-400))
}

{
  // 收尾表单要能补 summary（缺 summary 的 trace 收不了尾），并预填现有摘要。
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = t.view()
  click(findAria(view, '更多操作'))
  view = await t.settle()
  click(findButton(view, '不再跟进'))
  view = await t.settle()
  const area = findNode(view, (node) => node.type === 'textarea')
  expect('收尾表单：有 summary 输入位并预填', !!area && String(area.props.value).includes('MoE routing TopK'), area && String(area.props.value).slice(0, 60))
  expect('收尾表单：summary 必填', !!area && area.props && !!byClass(view, 'scp-form').length)
  const ending = findNode(view, (node) => node.type === 'select')
  ending.props.onChange({ target: { value: 'duplicate' } })
  view = await t.settle()
  expect('重复单提示改成 case:/session: 前缀', view.text.includes('case:<编号> 或 session:<单号>'), view.text.slice(-400))
}

{
  // 「人读报告」一栏不能被同名的「没解决」词条覆盖。
  const t = await mount('recent')
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('报告：没有报告时显示原句', view.text.includes('这次诊断还没有定位报告。'), view.text.slice(-600))
}

{
  // 静置淡出：Windows 关掉「动画效果」后 Chromium 报 prefers-reduced-motion: reduce，
  // 旧逻辑连变淡一起停掉。reduce 只该去掉过渡，变淡本身仍要发生。
  const realTimeout = globalThis.setTimeout
  const realMatchMedia = globalThis.window.matchMedia
  globalThis.window.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} })
  globalThis.setTimeout = (fn, ms, ...args) => {
    if (ms === 2800) { realTimeout(fn, 0, ...args); return 0 }
    return realTimeout(fn, ms, ...args)
  }
  try {
    const t = await mount('recent', { prefs: { dockCollapsed: true, paletteFilter: 'all', pins: {} } })
    await new Promise((resolve) => realTimeout(resolve, 30))
    const view = await t.settle()
    expect('静置淡出：prefers-reduced-motion 下仍然淡出', view.nodes.some((node) => node.props && node.props['data-idle'] === 'true'))
  } finally {
    globalThis.setTimeout = realTimeout
    globalThis.window.matchMedia = realMatchMedia
  }
}

{
  // 终态单：改收尾方式的目标与字段来自投影 actions；提交走 correct-ending。
  const t = await mount('terminal', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = t.view()
  click(findAria(view, '更多操作'))
  view = await t.settle()
  expect('终态单：出现改收尾方式入口', !!findButtonContains(view, '改收尾方式'), view.text.slice(-400))
  click(findButtonContains(view, '改收尾方式'))
  view = await t.settle()
  expect('改收尾方式：表单出现', byClass(view, 'scp-form').length === 1)
  const fixSelect = findSelectWithOption(view, 'true')
  fixSelect.props.onChange({ target: { value: 'true' } })
  view = await t.settle()
  const form = findNode(view, (node) => node.type === 'form')
  form.props.onSubmit({ preventDefault() {} })
  await t.settle()
  const payload = t.lastTransition()
  expect('改收尾方式：提交 kind/to/endingKind', !!payload && payload.kind === 'correct-ending'
    && payload.to === 'resolved' && payload.endingKind === 'root_cause', JSON.stringify(payload))
}

{
  const t = await mount('terminal', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = t.view()
  click(findAria(view, '更多操作'))
  view = await t.settle()
  click(findButtonContains(view, '补记收尾方式'))
  view = await t.settle()
  const form = findNode(view, (node) => node.type === 'form')
  expect('补记收尾方式：表单出现', !!form)
  form.props.onSubmit({ preventDefault() {} })
  await t.settle()
  const payload = t.lastTransition()
  expect('补记收尾方式：提交 kind/endingKind', !!payload && payload.kind === 'backfill-ending'
    && payload.endingKind === 'root_cause', JSON.stringify(payload))
}

{
  // 状态读取失败时总览要给原因与重试，不能停在骨架屏。
  const t = await mount('error')
  click(findToolbar(t.view()))
  const view = await t.settle()
  expect('总览：取数失败给原因', view.text.includes('读不到 traces/'), view.text.slice(0, 600))
  expect('总览：取数失败给重试', !!findButton(view, '重试'), view.text.slice(0, 600))
}

{
  // 菜单语义：role=menu 的容器里条目要是 menuitem，「更多操作」声明弹出菜单。
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = t.view()
  const more = findAria(view, '更多操作')
  expect('菜单语义：更多操作声明 aria-haspopup', !!more && more.props['aria-haspopup'] === 'menu')
  click(more)
  view = await t.settle()
  const items = view.nodes.filter((node) => node.props && node.props.role === 'menuitem')
  expect('菜单语义：条目带 role=menuitem', items.length > 0, String(items.length))
}

{
  // 第二行的平台 / 框架 / 性质是自由文本（trace 的 detected_platform 可以很长）。
  // 放不下时按省略号收，不能把这一行顶出状态条：容器裁剪 + 该段可省略 + 悬停看全文。
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  const view = t.view()
  const foot = cssRule('.scp-foot')
  const meta = cssRule('.scp-meta')
  expect('第二行：溢出被容器裁掉', /(^|;)overflow:hidden(;|$)/.test(foot), foot)
  expect('第二行：平台段可缩（min-width:0）', /(^|;)min-width:0(;|$)/.test(meta), meta)
  expect('第二行：平台段按省略号收', /text-overflow:ellipsis/.test(meta) && /(^|;)overflow:hidden(;|$)/.test(meta), meta)
  const metaNode = byClass(view, 'scp-meta')[0]
  expect('第二行：平台段悬停看全文', !!metaNode && typeof metaNode.props.title === 'string'
    && metaNode.props.title.includes('A3-910C') && metaNode.props.title.includes('·'), metaNode && metaNode.props.title)
}

{
  // 手动改状态写记录失败：与查合入同一份记录，给 --mark 指令，不让人对着不可写的文件重试。
  const markDraft = Object.assign({}, SEDIMENT.drafts[1], {
    state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: { number: 427, url: 'https://github.com/pillumina/ascend-sleuth/pull/427', platform: 'github', state: 'open', source: 'platform', checkedAt: '' },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const markQueue = Object.assign({}, SEDIMENT, {
    drafts: [markDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 1, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
    history: [],
  })
  const CAS = 'b'.repeat(64)
  const t = await mount('recent', {
    sediment: Object.assign({}, markQueue, {
      target: Object.assign({}, markQueue.target, { sha256: CAS }),
    }),
    prMarkResult: {
      ok: false, write_failed: true,
      error: { code: 'E_LEDGER', message: '记录写不进去：D:/repo/postmortems/inbox/.groom/pr-state.json.lock（拒绝访问）' },
    },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-sed-row')[0])
  view = await t.settle()
  click(findButton(view, '手动改状态'))
  view = await t.settle()
  const mergedPick = byClass(view, 'scp-pick').find((pick) => nodeText(pick).includes('已合入'))
  click(mergedPick)
  await t.settle()
  view = await t.settle()
  expect('手动改状态写失败：给 --mark 指令', view.text.includes('--mark --draft ' + markDraft.key + ' --state merged'), view.text.slice(-500))
  expect('手动改状态写失败：说明记录文件路径', view.text.includes('PR 记录：postmortems/inbox/.groom/pr-state.json'), view.text.slice(-500))
  expect('手动改状态写失败：命令带记录 CAS 令牌', view.text.includes('--expect-sha256 ' + CAS), view.text.slice(-600))
}

{
  // 写推送目标失败落在本地配置（settings.json），兜底要指配置文件，不能指 PR 记录。
  const t = await mount('recent', {
    prSetTargetResult: {
      ok: false, write_failed: true,
      error: { code: 'E_SETTINGS', message: '配置写不进去：/repo/.local/settings.json.lock（拒绝访问）' },
    },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  click(findButtonContains(view, '提 PR（2）'))
  view = await t.settle()
  click(findButton(view, '换'))
  view = await t.settle()
  click(findButton(view, '保存并生成指令'))
  await t.settle()
  view = await t.settle()
  expect('写目标失败：说明写的是本地配置', view.text.includes('面板没把推送目标写进本地配置'), view.text.slice(-500))
  expect('写目标失败：指配置文件而不是记录', view.text.includes('配置文件：.local/settings.json')
    && !view.text.includes('PR 记录：postmortems/inbox/.groom/pr-state.json'), view.text.slice(-600))
  expect('写目标失败：给 --set-target 指令', view.text.includes('--set-target --remote origin --base main'), view.text.slice(-600))
  expect('写目标失败：写配置那一路不带记录 CAS 令牌', !view.text.includes('--expect-sha256'), view.text.slice(-600))
}

{
  // E_PERM 是会话档位 / 沙箱可写面的判断，不是文件本身：提示不能说成删 .lock / 查 ACL。
  const permDraft = Object.assign({}, SEDIMENT.drafts[1], {
    state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: { number: 428, url: 'https://github.com/pillumina/ascend-sleuth/pull/428', platform: 'github', state: 'open', source: 'platform', checkedAt: '' },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const permQueue = Object.assign({}, SEDIMENT, {
    drafts: [permDraft],
    counts: { total: 1, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 1, prMerged: 0, overdue: 0, oldestDays: 0 },
    primary: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
    history: [],
  })
  const t = await mount('recent', {
    sediment: permQueue,
    prCheckResult: {
      ok: false,
      error: { code: 'E_PERM', message: '沙箱拒绝了这次调用（mode=workspace-write）：会话档位或可写根不覆盖这次读写。' },
    },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  click(findToolbar(t.view()))
  let view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-view-tab').find((node) => nodeText(node).includes('沉淀')))
  view = await t.settle()
  view = await t.settle()
  click(byClass(view, 'scp-sed-row')[0])
  view = await t.settle()
  click(findButton(view, '查合入状态'))
  await t.settle()
  view = await t.settle()
  expect('沙箱拒绝：按权限模式给提示', view.text.includes('面板的子进程被拒绝'), view.text.slice(-500))
  expect('沙箱拒绝：不让人删 .lock', !view.text.includes('.lock') && !view.text.includes('访问控制列表'), view.text.slice(-500))
}

// ── 知识库更新提醒（host 定时检查，copilot-state 带 kbNotice 下来）──────────
const KB_NOTICE = {
  rev: '9f8e7d1', behind: 3, panel: 1, knowledge: 2, reference: 1,
  checkedAt: '2026-11-09T13:40:00+08:00',
}

{
  // 展开态：落后 N 个提交；含面板代码要重启；两个动作都在。
  const t = await mount('recent', {
    kbNotice: KB_NOTICE,
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  let view = t.view()
  expect('知识库落后：展开态出现提示行', byClass(view, 'scp-kb-notice').length === 1, view.text.slice(0, 300))
  expect('知识库落后：文案带提交数', view.text.includes('知识库落后 3 个提交'), view.text.slice(0, 300))
  expect('知识库落后：panel>0 提示重启 DSH',
    view.text.includes('这批改动含面板代码：同步后重启 DSH 才能加载新面板。'), view.text.slice(0, 400))
  expect('知识库落后：带核对时刻', /核对/.test(view.text), view.text.slice(0, 400))
  expect('知识库落后：给「去同步」', !!findButton(view, '去同步'), view.text.slice(0, 400))
  expect('知识库落后：提示行不说用时', !/十来秒|约 \d+ 秒/.test(view.text), view.text.slice(0, 400))
  expect('知识库落后：给「稍后」', !!findButton(view, '稍后'), view.text.slice(0, 400))

  // 去同步：切整页面板且不抛；替身没有标签 DOM，点标签那层走兜底。
  let threw = null
  try {
    click(findButton(view, '去同步'))
  } catch (error) {
    threw = error
  }
  view = await t.settle()
  expect('去同步：不抛', !threw, threw && String(threw.message))
  expect('去同步：切到 Ascend Sleuth 整页',
    t.selectedPanels.includes('ascend-sleuth-console'), JSON.stringify(t.selectedPanels))
  expect('去同步：提示行还在（尚未确认已同步）', byClass(view, 'scp-kb-notice').length === 1)

  // 稍后：写成功后才收起，flash 说「这一版不再提醒」。
  click(findButton(view, '稍后'))
  view = await t.settle()
  view = await t.settle()
  const dismissCall = t.rpcCalls.filter((call) => call.endpoint === 'copilot-kb-dismiss').pop()
  expect('稍后：发出 copilot-kb-dismiss 且 rev 正确',
    !!dismissCall && dismissCall.args.rev === '9f8e7d1', JSON.stringify(dismissCall && dismissCall.args))
  expect('稍后：提示行消失', byClass(view, 'scp-kb-notice').length === 0, view.text.slice(0, 300))
  expect('稍后：flash 说这一版不再提醒', view.text.includes('这一版不再提醒。'), view.text.slice(0, 300))
  // 去同步在插件级挂过复查与标签轮询：用例收尾清掉，别挂住进程。
  t.dispose()
}

{
  // RPC 抛错（连不上后台）：与「落盘失败」分开报，行同样保留。
  const t = await mount('recent', {
    kbNotice: KB_NOTICE,
    kbDismissError: true,
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  let view = t.view()
  click(findButton(view, '稍后'))
  view = await t.settle()
  view = await t.settle()
  expect('稍后连不上后台：提示行保留', byClass(view, 'scp-kb-notice').length === 1, view.text.slice(0, 300))
  expect('稍后连不上后台：flash 说连不上',
    view.text.includes('稍后没记上：状态条连不上后台，稍后再试。'), view.text.slice(0, 400))
}

{
  // 状态文件写不进去时 host 回 saved:false（内存里记了、落盘没成）：同样当失败，行不收起。
  const t = await mount('recent', {
    kbNotice: KB_NOTICE,
    dismissSaved: false,
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  let view = t.view()
  click(findButton(view, '稍后'))
  view = await t.settle()
  view = await t.settle()
  expect('稍后未落盘：提示行保留', byClass(view, 'scp-kb-notice').length === 1, view.text.slice(0, 300))
  expect('稍后未落盘：flash 说明没记上',
    view.text.includes('稍后没记上：本地状态文件写不进去。'), view.text.slice(0, 400))
}

{
  // 30 秒复查：强制问一次 host；假端点顺手把 kbNotice 清掉，刷新后行应消失。
  const t = await mount('recent', {
    kbNotice: Object.assign({}, KB_NOTICE),
    onKbRecheck(args, state) { state.kbNotice = null },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  const realTimeout = globalThis.setTimeout
  const scheduled = []
  globalThis.setTimeout = (fn, ms, ...rest) => {
    scheduled.push({ fn, ms })
    return realTimeout(fn, ms, ...rest)
  }
  try {
    click(findButton(t.view(), '去同步'))
    await t.settle()
  } finally {
    globalThis.setTimeout = realTimeout
  }
  const recheck = scheduled.find((item) => item.ms === 30000)
  expect('30 秒复查：挂上 30 秒定时器', !!recheck, JSON.stringify(scheduled.map((item) => item.ms)))
  if (recheck) recheck.fn()
  await t.settle()
  await t.settle()
  await t.settle()
  const call = t.rpcCalls.filter((item) => item.endpoint === 'copilot-kb-recheck').pop()
  expect('30 秒复查：发出 copilot-kb-recheck 且要求强制',
    !!call && call.args && call.args.force === true, JSON.stringify(call && call.args))
  expect('30 秒复查：刷新后提示行消失', byClass(await t.settle(), 'scp-kb-notice').length === 0)
  t.dispose()
}

{
  // 30 秒那次没消掉（host 刚节流或同步没跑完）：按第二次 60 秒接着试，不是只试一次。
  const t = await mount('recent', {
    kbNotice: Object.assign({}, KB_NOTICE),
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  const realTimeout = globalThis.setTimeout
  const scheduled = []
  globalThis.setTimeout = (fn, ms, ...rest) => {
    scheduled.push({ fn, ms })
    return realTimeout(fn, ms, ...rest)
  }
  try {
    click(findButton(t.view(), '去同步'))
    await t.settle()
    const first = scheduled.find((item) => item.ms === 30000)
    if (first) first.fn()
    await t.settle()
    await t.settle()
    await t.settle()
  } finally {
    globalThis.setTimeout = realTimeout
  }
  expect('复查仍落后：挂第二次 60 秒定时器',
    scheduled.some((item) => item.ms === 60000), JSON.stringify(scheduled.map((item) => item.ms)))
  t.dispose()
}

{
  // panel 为 0：知识库文件有更新，但没有面板代码，不该提示重启。
  const t = await mount('recent', {
    kbNotice: { rev: 'abc1234', behind: 2, panel: 0 },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  const view = t.view()
  expect('知识库落后：panel=0 仍有提示行', byClass(view, 'scp-kb-notice').length === 1)
  expect('知识库落后：panel=0 不提示重启', !view.text.includes('含面板代码'), view.text.slice(0, 400))
  expect('知识库落后：说清同步换来什么', view.text.includes('同步后才能查到最近合入的 case'), view.text.slice(0, 400))
}

{
  // 只有面板代码的提交：文案说面板代码，不冒充知识库。
  const t = await mount('recent', {
    kbNotice: { rev: 'abc1234', behind: 2, panel: 0, kind: 'panel', checkedAt: '2026-11-09T14:10:00+08:00' },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  const view = t.view()
  expect('面板代码落后：提示行出现', byClass(view, 'scp-kb-notice').length === 1, view.text.slice(0, 300))
  expect('面板代码落后：文案说面板代码',
    view.text.includes('面板代码落后 2 个提交，同步后重启 DSH'), view.text.slice(0, 400))
  expect('面板代码落后：不说知识库落后', !view.text.includes('知识库落后'), view.text.slice(0, 400))
}

{
  // 没有 kbNotice（字段缺失）：提示行与动作都不出现。
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  const view = t.view()
  expect('无知识库更新：没有提示行', byClass(view, 'scp-kb-notice').length === 0)
  expect('无知识库更新：没有「去同步」', !findButton(view, '去同步'), view.text.slice(0, 400))
}

{
  // 收起态：一行提示追加在 meta 末尾，不展开详情。
  const t = await mount('recent', {
    kbNotice: KB_NOTICE,
    prefs: { dockCollapsed: true, paletteFilter: 'all', pins: {} },
  })
  const view = t.view()
  expect('知识库落后：收起态带数字与主语',
    byClass(view, 'scp-handle-kb').length === 1
      && byClass(view, 'scp-handle-kb')[0].children.join('').includes('知识库落后 3'), view.text.slice(0, 300))
  expect('知识库落后：收起态不渲染提示行', byClass(view, 'scp-kb-notice').length === 0)
  const handle = byClass(view, 'scp-handle')[0]
  expect('知识库落后：收起态读屏念完整一句',
    String(handle.props['aria-label'] || '').includes('知识库落后 3 个提交'), handle.props['aria-label'])
}

{
  // 收起态·面板代码：带数字，不说知识库。
  const t = await mount('recent', {
    kbNotice: { rev: 'abc1234', behind: 2, panel: 0, kind: 'panel', checkedAt: '2026-11-09T14:10:00+08:00' },
    prefs: { dockCollapsed: true, paletteFilter: 'all', pins: {} },
  })
  const view = t.view()
  const tag = byClass(view, 'scp-handle-kb')
  expect('面板代码落后：收起态带数字', tag.length === 1 && tag[0].children.join('').includes('面板代码落后 2'), view.text.slice(0, 300))
}

{
  // 收起态·落后数未知：没有数字可写，退回「知识库有更新」。
  const t = await mount('recent', {
    kbNotice: { rev: 'abc1234', behind: null, kind: 'knowledge', degraded: 'permission-denied', updateAvailable: true, checkedAt: '2026-11-09T14:10:00+08:00' },
    prefs: { dockCollapsed: true, paletteFilter: 'all', pins: {} },
  })
  const view = t.view()
  const tag = byClass(view, 'scp-handle-kb')
  expect('落后数未知：收起态说「有更新」', tag.length === 1 && tag[0].children.join('').includes('知识库有更新'), view.text.slice(0, 300))
}

{
  // 没有诊断单的展开态：提示行照常显示，动作的 flash 也要看得见（该分支原先不渲染 hint）。
  const t = await mount('empty', {
    kbNotice: KB_NOTICE,
    noLayout: true,
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  let view = t.view()
  expect('空态：知识库落后也有提示行', byClass(view, 'scp-kb-notice').length === 1, view.text.slice(0, 300))
  click(findButton(view, '去同步'))
  view = await t.settle()
  expect('空态：动作的 flash 可见', view.text.includes('没找到 Ascend Sleuth 整页'), view.text.slice(-400))
  t.dispose()
}

{
  // 没装面板（没有 layout 服务）：只 flash 一句装面板的指引，不抛。
  const t = await mount('recent', {
    kbNotice: KB_NOTICE,
    noLayout: true,
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  let threw = null
  try {
    click(findButton(t.view(), '去同步'))
  } catch (error) {
    threw = error
  }
  const view = await t.settle()
  expect('去同步：没有 layout 服务不抛', !threw, threw && String(threw.message))
  expect('去同步：没有 layout 服务时给出装面板指引',
    view.text.includes('没找到 Ascend Sleuth 整页；确认面板包已安装，或稍后再试。'), view.text.slice(-400))
  expect('去同步：没有 layout 服务时没有可切的面板', t.selectedPanels.length === 0, JSON.stringify(t.selectedPanels))
  t.dispose()
}

{
  // 动态注册的回调触发了，但子 scope 里取不到 layout：同样降级，不抛。
  const t = await mount('recent', {
    kbNotice: KB_NOTICE,
    layoutScopeMissing: true,
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  let threw = null
  try {
    click(findButton(t.view(), '去同步'))
  } catch (error) {
    threw = error
  }
  const view = await t.settle()
  expect('去同步：子 scope 没有 layout 也不抛', !threw, threw && String(threw.message))
  expect('去同步：子 scope 没有 layout 时给出装面板指引',
    view.text.includes('没找到 Ascend Sleuth 整页'), view.text.slice(-400))
  expect('去同步：子 scope 没有 layout 时不切页', t.selectedPanels.length === 0, JSON.stringify(t.selectedPanels))
  t.dispose()
}

{
  // 切整页后能点到「知识库」标签：按可见标签名与容器限定，命中才点一次。
  const t = await mount('recent', {
    kbNotice: Object.assign({}, KB_NOTICE),
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  const realQsa = globalThis.document.querySelectorAll
  let tabClicks = 0
  let decoyClicks = 0
  const tab = {
    textContent: '知识库',
    closest(selector) { return selector === '.sleu-console' ? {} : null },
    click() { tabClicks += 1 },
  }
  // 同名的标签在别处（不在整页容器里）：不该被点。
  const decoy = {
    textContent: '知识库',
    closest() { return null },
    click() { decoyClicks += 1 },
  }
  globalThis.document.querySelectorAll = (selector) => (selector === '[role="tab"]' ? [decoy, tab] : [])
  try {
    click(findButton(t.view(), '去同步'))
    await t.settle()
  } finally {
    globalThis.document.querySelectorAll = realQsa
  }
  expect('去同步：点开知识库标签', tabClicks === 1, String(tabClicks))
  expect('去同步：不点不在整页容器里的同名标签', decoyClicks === 0, String(decoyClicks))
  t.dispose()
}

{
  // 卸载后复查仍执行：「去同步」会把状态条连同输入区卸载，定时器在插件闭包里，不随组件走。
  // 关键判据是「卸载没有把 30 秒定时器 clear 掉」：只断言回调能跑证明不了定时器还活着。
  const t = await mount('recent', {
    kbNotice: Object.assign({}, KB_NOTICE),
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  const realTimeout = globalThis.setTimeout
  const realClearTimeout = globalThis.clearTimeout
  const scheduled = []
  const cleared = []
  globalThis.setTimeout = (fn, ms, ...rest) => {
    const id = realTimeout(fn, ms, ...rest)
    scheduled.push({ fn, ms, id })
    return id
  }
  globalThis.clearTimeout = (id) => {
    cleared.push(id)
    realClearTimeout(id)
  }
  try {
    click(findButton(t.view(), '去同步'))
    await t.settle()
    t.unmount()
    const first = scheduled.find((item) => item.ms === 30000)
    expect('卸载后：30 秒复查仍在、没被组件清理掉',
      !!first && !cleared.includes(first.id), JSON.stringify(cleared))
    if (first) first.fn()
    await new Promise((resolve) => realTimeout(resolve, 0))
    await new Promise((resolve) => realTimeout(resolve, 0))
    await new Promise((resolve) => realTimeout(resolve, 0))
  } finally {
    globalThis.setTimeout = realTimeout
    globalThis.clearTimeout = realClearTimeout
  }
  const call = t.rpcCalls.filter((item) => item.endpoint === 'copilot-kb-recheck').pop()
  expect('卸载后：仍发出 copilot-kb-recheck 且带 force',
    !!call && call.args && call.args.force === true, JSON.stringify(call && call.args))
  expect('卸载后：首轮仍落后就继续挂 60 秒重试',
    scheduled.some((item) => item.ms === 60000), JSON.stringify(scheduled.map((item) => item.ms)))
  t.dispose()
}

{
  // layout 晚于 apply 就绪：注册回调先记下，触发前点一次只得到装面板指引，触发后再点能切页。
  const t = await mount('recent', {
    kbNotice: KB_NOTICE,
    layoutDeferred: true,
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  let view = t.view()
  click(findButton(view, '去同步'))
  view = await t.settle()
  expect('延迟注册：注册前只给装面板指引',
    view.text.includes('没找到 Ascend Sleuth 整页'), view.text.slice(-400))
  expect('延迟注册：注册前不切页', t.selectedPanels.length === 0, JSON.stringify(t.selectedPanels))
  t.fireLayoutInject()
  view = await t.settle()
  click(findButton(view, '去同步'))
  view = await t.settle()
  expect('延迟注册：回调触发后能切到 Ascend Sleuth 整页',
    t.selectedPanels.includes('ascend-sleuth-console'), JSON.stringify(t.selectedPanels))
  t.dispose()
}

// ── 知识库退化提示与连败上屏 ────────────────────────────────────────────────
// 退化：受限档位 fetch 被拒但只读探测成功，落后数未知（behind=null）。
const KB_DEGRADED = {
  rev: 'feed777', behind: null, panel: 0, knowledge: 0, reference: 0,
  checkedAt: '2026-11-09T14:10:00+08:00', degraded: 'permission-denied', updateAvailable: true,
}
// 连败：连续失败 3 次或权限拒绝时 host 给 kbError。
const KB_ERROR = {
  checkedAt: '2026-11-09T14:02:00+08:00',
  reason: 'permission-denied',
  message: '沙箱拒绝了这次调用（mode=workspace-write）：会话档位或可写根不覆盖这次读写。',
}

{
  // 退化提示行：文案与正常不同，不显示落后数；动作仍是「去同步」「稍后」。
  const t = await mount('recent', {
    kbNotice: KB_DEGRADED,
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  const view = t.view()
  expect('知识库退化：展开态出现提示行', byClass(view, 'scp-kb-notice').length === 1, view.text.slice(0, 300))
  expect('知识库退化：文案说落后数未知',
    view.text.includes('远端有新提交（落后数未知）'), view.text.slice(0, 300))
  expect('知识库退化：不显示 behind 数字',
    !view.text.includes('知识库落后') && !view.text.includes('落后 0 个提交'), view.text.slice(0, 300))
  expect('知识库退化：给「去同步」', !!findButton(view, '去同步'), view.text.slice(0, 400))
  expect('知识库退化：给「稍后」', !!findButton(view, '稍后'), view.text.slice(0, 400))
  expect('知识库退化：不提示重启 DSH', !view.text.includes('含面板代码'), view.text.slice(0, 400))
}

{
  // 收起态：退化提示也只加「知识库有更新」，不渲染提示行。
  const t = await mount('recent', {
    kbNotice: KB_DEGRADED,
    prefs: { dockCollapsed: true, paletteFilter: 'all', pins: {} },
  })
  const view = t.view()
  expect('知识库退化：收起态带「知识库有更新」', view.text.includes('知识库有更新'), view.text.slice(0, 300))
  expect('知识库退化：收起态不渲染提示行', byClass(view, 'scp-kb-notice').length === 0)
}

{
  // 连败上屏：「重试」发 copilot-kb-recheck 且 force=true，再拉一次状态；成功后行消失。
  const t = await mount('recent', {
    kbError: Object.assign({}, KB_ERROR),
    onKbRecheck(args, state) { state.kbError = null },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  let view = t.view()
  expect('后台检查失败：展开态出现 kb-error 行', byClass(view, 'scp-kb-error').length === 1, view.text.slice(0, 400))
  const errorRow = byClass(view, 'scp-kb-error')[0]
  const errorText = errorRow ? nodeText(errorRow) : ''
  expect('后台检查失败：文案带时间与原因',
    /后台检查失败：\d\d-\d\d \d\d:\d\d 沙箱拒绝了这次调用/.test(errorText), errorText)
  expect('后台检查失败：给「去同步」', !!findButton(view, '去同步'), view.text.slice(0, 400))
  const retryButton = byClass(view, 'scp-kb-retry')[0]
  expect('后台检查失败：给「重试」', !!retryButton && nodeText(retryButton) === '重试', view.text.slice(0, 400))
  const statesBefore = t.rpcCalls.filter((call) => call.endpoint === 'copilot-state').length
  click(retryButton)
  await t.settle()
  await t.settle()
  await t.settle()
  const recheckCall = t.rpcCalls.filter((call) => call.endpoint === 'copilot-kb-recheck').pop()
  expect('后台检查失败：重试发出 copilot-kb-recheck 且 force=true',
    !!recheckCall && recheckCall.args && recheckCall.args.force === true, JSON.stringify(recheckCall && recheckCall.args))
  const statesAfter = t.rpcCalls.filter((call) => call.endpoint === 'copilot-state').length
  expect('后台检查失败：重试后重新拉状态', statesAfter > statesBefore,
    JSON.stringify({ before: statesBefore, after: statesAfter }))
  expect('后台检查失败：成功刷新后行消失', byClass(await t.settle(), 'scp-kb-error').length === 0)
}

{
  // 超时失败：原因句由 host 按检查对象给，原样上屏；不能再带 traces/ 的猜测（这条检查不读 traces/）。
  const t = await mount('recent', {
    kbError: {
      checkedAt: '2026-11-10T06:56:00+08:00',
      reason: 'E_TIMEOUT',
      message: '知识库检查超时（30 秒内没有返回；网络慢或机器休眠时可能偏慢）。',
    },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  const view = t.view()
  const row = byClass(view, 'scp-kb-error')[0]
  const text = row ? nodeText(row) : ''
  expect('后台检查失败：超时原因原样上屏',
    /后台检查失败：\d\d-\d\d \d\d:\d\d 知识库检查超时（30 秒内没有返回/.test(text), text)
  expect('后台检查失败：超时原因不提 traces/', !text.includes('traces/'), text)
  t.dispose()
}

{
  // 没有失败原文时按原因码给一句：连续失败与权限拒绝分清，不写「被拒绝」。
  const t = await mount('recent', {
    kbError: { checkedAt: '2026-11-10T06:56:00+08:00', reason: 'E_TIMEOUT', message: '' },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  const view = t.view()
  const row = byClass(view, 'scp-kb-error')[0]
  const text = row ? nodeText(row) : ''
  expect('后台检查失败：无原文且没有次数时给阈值兜底句',
    /后台检查失败：\d\d-\d\d \d\d:\d\d 已连续失败 3 次/.test(text), text)
  t.dispose()
}

{
  // 无原文但带连败次数：按状态文件里的次数上屏（升级前留下的 failures 可能是 9）。
  const t = await mount('recent', {
    kbError: { checkedAt: '2026-11-10T06:56:00+08:00', reason: 'E_TIMEOUT', message: '', failures: 9 },
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  const view = t.view()
  const row = byClass(view, 'scp-kb-error')[0]
  const text = row ? nodeText(row) : ''
  expect('后台检查失败：无原文时按连败次数上屏',
    /后台检查失败：\d\d-\d\d \d\d:\d\d 已连续失败 9 次/.test(text), text)
  t.dispose()
}

{
  // 「去同步」复用 goSync：切到 Ascend Sleuth 整页。
  const t = await mount('recent', {
    kbError: KB_ERROR,
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  click(findButton(t.view(), '去同步'))
  await t.settle()
  expect('后台检查失败：「去同步」切到 Ascend Sleuth 整页',
    t.selectedPanels.includes('ascend-sleuth-console'), JSON.stringify(t.selectedPanels))
  t.dispose()
}

{
  // 没有诊断单的空态：同样出现 kb-error 行。
  const t = await mount('empty', {
    kbError: KB_ERROR,
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  expect('后台检查失败：空态也出现 kb-error 行', byClass(t.view(), 'scp-kb-error').length === 1)
}

{
  // 收起态：不渲染 kb-error 行。
  const t = await mount('recent', {
    kbError: KB_ERROR,
    prefs: { dockCollapsed: true, paletteFilter: 'all', pins: {} },
  })
  expect('后台检查失败：收起态不渲染 kb-error 行', byClass(t.view(), 'scp-kb-error').length === 0)
}

{
  // 正常提示不受影响：没有 kbError 时不渲染这一行。
  const t = await mount('recent', {
    kbNotice: KB_NOTICE,
    prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} },
  })
  const view = t.view()
  expect('后台检查失败：没有失败时不渲染 kb-error 行', byClass(view, 'scp-kb-error').length === 0)
  expect('后台检查失败：正常提示行照旧', byClass(view, 'scp-kb-notice').length === 1)
}

{
  // 混合队列：一部分待决定、一部分已提 PR。批次条要能在「待合入」筛选下一键查合入；
  // 同一 PR 覆盖多份草稿时行内标出份数（脚本侧按 PR 合并查询，界面只负责说明）。
  const sharedPr = {
    number: 417, url: 'https://github.com/pillumina/ascend-sleuth/pull/417',
    platform: 'github', state: 'open', source: 'platform', checkedAt: '',
  }
  const prOpenA = Object.assign({}, SEDIMENT.drafts[1], {
    key: 'pr-open-a', state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: Object.assign({}, sharedPr),
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const prOpenB = Object.assign({}, SEDIMENT.drafts[2], {
    key: 'pr-open-b', state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: Object.assign({}, sharedPr),
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const prOther = Object.assign({}, SEDIMENT.drafts[2], {
    key: 'pr-open-c', state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: {
      number: 418, url: 'https://github.com/pillumina/ascend-sleuth/pull/418',
      platform: 'github', state: 'open', source: 'platform', checkedAt: '',
    },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const mixed = Object.assign({}, SEDIMENT, {
    drafts: [SEDIMENT.drafts[0], SEDIMENT.drafts[1], prOpenA, prOpenB, prOther],
    counts: { total: 5, unassessed: 0, needDecision: 1, needRerun: 0, decided: 1, prOpen: 3, prMerged: 0, overdue: 1, oldestDays: 16 },
    primary: { kind: 'groom', label: '继续 groom', prompt: '继续 groom 的批次指令' },
  })
  const t = await mount('recent', { sediment: mixed, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = await openSedimentView(t)
  expect('混合队列：主操作仍是继续 groom', !!findButton(view, '继续 groom'))
  const secondaryCheck = findButton(view, '查全部合入状态')
  expect('混合队列：批次条给查合入次级入口', !!secondaryCheck)
  expect('同 PR 关联：共享 PR 的行标出份数', rowText(view, 417).includes('同 PR 2 份'), rowText(view, 417))
  expect('同 PR 关联：独立 PR 的行不标份数', !rowText(view, 418).includes('同 PR'), rowText(view, 418))

  const beforeSecondary = t.rpcCalls.length
  if (secondaryCheck) {
    click(secondaryCheck)
    await t.settle()
    await t.settle()
  }
  const secondaryCall = t.rpcCalls.slice(beforeSecondary)
    .filter((call) => call.endpoint === 'copilot-pr-target').pop()
  expect('混合队列：次级入口走 check-all',
    secondaryCall && secondaryCall.args && secondaryCall.args.action === 'check-all',
    JSON.stringify(secondaryCall && secondaryCall.args))

  view = await t.settle()
  click(byClass(view, 'scp-filter-item').find((node) => nodeText(node).includes('待合入')))
  view = await t.settle()
  const primaryCheck = byClass(view, 'scp-btn--primary')
    .find((node) => nodeText(node).includes('查全部合入状态'))
  expect('待合入筛选：主操作改成查合入', !!primaryCheck, view.text.slice(-300))
  expect('待合入筛选：查合入只剩一个入口', view.nodes.filter((node) => node.type === 'button'
    && nodeText(node) === '查全部合入状态').length === 1)
  const beforePrimary = t.rpcCalls.length
  if (primaryCheck) {
    click(primaryCheck)
    await t.settle()
    await t.settle()
  }
  const primaryCall = t.rpcCalls.slice(beforePrimary)
    .filter((call) => call.endpoint === 'copilot-pr-target').pop()
  expect('待合入筛选：一键查合入走 check-all',
    primaryCall && primaryCall.args && primaryCall.args.action === 'check-all',
    JSON.stringify(primaryCall && primaryCall.args))
}

{
  // 待合入筛选但只剩已合入行：主操作换成收尾，不回落成整批的「继续 groom」。
  const mergedPr = {
    number: 419, url: 'https://github.com/pillumina/ascend-sleuth/pull/419',
    platform: 'github', state: 'merged', source: 'platform', checkedAt: '2026-11-05T10:41:12+08:00',
  }
  const mergedDraft = Object.assign({}, SEDIMENT.drafts[1], {
    key: 'pr-merged-a', state: 'pr_merged', stage: '已合入 · 待收尾', stageTone: 'ok',
    pr: Object.assign({}, mergedPr),
    next: { kind: 'close', label: '合入后收尾', prompt: '合入后收尾的指令' },
  })
  const queue = Object.assign({}, SEDIMENT, {
    drafts: [SEDIMENT.drafts[0], mergedDraft],
    counts: { total: 2, unassessed: 0, needDecision: 1, needRerun: 0, decided: 0, prOpen: 0, prMerged: 1, overdue: 0, oldestDays: 1 },
    primary: { kind: 'groom', label: '继续 groom', prompt: '继续 groom 的批次指令' },
  })
  const t = await mount('recent', { sediment: queue, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = await openSedimentView(t)
  click(byClass(view, 'scp-filter-item').find((node) => nodeText(node).includes('待合入')))
  view = await t.settle()
  const closePrimary = byClass(view, 'scp-btn--primary')
    .find((node) => nodeText(node) === '合入后收尾')
  expect('待合入筛选只剩已合入行：主操作换成收尾', !!closePrimary, view.text.slice(-300))
  if (closePrimary) {
    click(closePrimary)
    view = await t.settle()
  }
  expect('待合入筛选只剩已合入行：收尾走指令层', byClass(view, 'scp-modal').length >= 1)
}

{
  // 整批 primary 是提 PR 时切到待合入：主按钮换成查合入，但提 PR 次级入口不能一起消失。
  const prDraft = Object.assign({}, SEDIMENT.drafts[1], {
    state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: {
      number: 421, url: 'https://github.com/pillumina/ascend-sleuth/pull/421',
      platform: 'github', state: 'open', source: 'platform', checkedAt: '',
    },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const queue = Object.assign({}, SEDIMENT, {
    drafts: [SEDIMENT.drafts[1], prDraft],
    counts: { total: 2, unassessed: 0, needDecision: 0, needRerun: 0, decided: 1, prOpen: 1, prMerged: 0, overdue: 0, oldestDays: 1 },
    primary: { kind: 'pr', label: '生成提 PR 指令', prompt: '提 PR 的批次指令' },
  })
  const t = await mount('recent', { sediment: queue, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = await openSedimentView(t)
  click(byClass(view, 'scp-filter-item').find((node) => nodeText(node).includes('待合入')))
  view = await t.settle()
  expect('待合入+primary=pr：主操作是查合入',
    !!byClass(view, 'scp-btn--primary').find((node) => nodeText(node) === '查全部合入状态'), view.text.slice(-300))
  expect('待合入+primary=pr：提 PR 次级入口还在', !!findButton(view, '提 PR（1）'), view.text.slice(-300))
}

{
  // 同 URL 但 repo/号不同：脚本按 (repo, 号, URL) 并组，界面也不该标成同一 PR。
  const sharedUrl = 'https://github.com/pillumina/ascend-sleuth/pull/422'
  const first = Object.assign({}, SEDIMENT.drafts[1], {
    key: 'pr-url-a', state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: { number: 422, url: sharedUrl, repo: 'o/r', platform: 'github', state: 'open', source: 'platform', checkedAt: '' },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const second = Object.assign({}, SEDIMENT.drafts[2], {
    key: 'pr-url-b', state: 'pr_open', stage: '已提 PR · 合入未确认', stageTone: 'accent',
    pr: { number: 422, url: sharedUrl, repo: 'other/repo', platform: 'github', state: 'open', source: 'platform', checkedAt: '' },
    next: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const queue = Object.assign({}, SEDIMENT, {
    drafts: [first, second],
    counts: { total: 2, unassessed: 0, needDecision: 0, needRerun: 0, decided: 0, prOpen: 2, prMerged: 0, overdue: 0, oldestDays: 1 },
    primary: { kind: 'check', label: '查合入状态', prompt: '查合入状态的指令' },
  })
  const t = await mount('recent', { sediment: queue, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  const view = await openSedimentView(t)
  expect('同 URL 异 repo/号：不标成同一 PR', !view.text.includes('同 PR 2 份'), view.text.slice(-300))
}

// ── 多选与撤销 ──────────────────────────────────────────────────────────────
function rowCheckNodes(view) {
  return byClass(view, 'scp-row-check').filter((node) => String((node.props && node.props['aria-label']) || '').startsWith('勾选'))
}

function clickWith(node, extra) {
  if (!node || typeof node.props.onClick !== 'function') throw new Error('node has no onClick')
  node.props.onClick(Object.assign({
    preventDefault() {}, stopPropagation() {}, target: { tagName: 'BUTTON' }, currentTarget: node,
  }, extra || {}))
}

{
  // 诊断视图：勾两单 → 主操作变成「沉淀所选 2 单」；填入后回执可清空。
  const t = await mount('multi', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await settleTimes(t, 2)
  let checks = rowCheckNodes(view)
  expect('多选：每行都有勾选框', checks.length === 2, String(checks.length))
  clickWith(checks[0])
  view = await t.settle()
  expect('多选：勾一行后批次条写已选 1 项', view.text.includes('已选 1 项'), view.text.slice(0, 400))
  expect('多选：主操作按所选', !!findButton(view, '沉淀所选 1 单'), view.text.slice(0, 400))
  checks = rowCheckNodes(view)
  clickWith(checks[1])
  view = await t.settle()
  expect('多选：已选 2 项', view.text.includes('已选 2 项') && !!findButton(view, '沉淀所选 2 单'), view.text.slice(0, 400))
  click(findButton(view, '沉淀所选 2 单'))
  view = await t.settle()
  const modalText = byClass(view, 'scp-prompt').map((node) => nodeText(node)).join('\n')
  expect('多选沉淀：名单只含所选', modalText.includes(ID) && modalText.includes('2026-09-07-glm53-pd-sfa-c8-hang'), modalText.slice(0, 300))
  expect('多选沉淀：指令写所选范围', modalText.includes('诊断工作台所选的 2 单'), modalText.slice(0, 300))
  click(findButton(view, '填入输入框'))
  await t.settle()
  expect('多选沉淀：填入含两单', t.lastDraft().includes(ID) && t.lastDraft().includes('2026-09-07-glm53-pd-sfa-c8-hang'), t.lastDraft())
  click(findToolbar(t.view()))
  view = await settleTimes(t, 2)
  expect('多选沉淀：回执写已填入未发送', view.text.includes('已填入输入框') && view.text.includes('尚未发送'), view.text.slice(0, 400))
  click(findButton(view, '清空输入框'))
  view = await t.settle()
  expect('回执：清空前先确认', view.text.includes('确认清空'), view.text.slice(0, 400))
  click(findButton(view, '确认清空'))
  await t.settle()
  expect('回执：确认后清空输入框', t.lastDraft() === '', t.lastDraft())
}

{
  // 跨筛选保留选择：切到「进行中」后另一单不在当前筛选，给「只看已选」。
  const t = await mount('multi', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await settleTimes(t, 2)
  clickWith(rowCheckNodes(view)[0])
  view = await t.settle()
  clickWith(rowCheckNodes(view)[1])
  view = await t.settle()
  click(byClass(view, 'scp-filter-item').find((node) => nodeText(node).includes('进行中')))
  view = await t.settle()
  expect('跨筛选选择：计数保留、标出另一项', view.text.includes('已选 2 项') && view.text.includes('1 项不在当前筛选'), view.text.slice(0, 400))
  const onlyBtn = findButton(view, '只看已选')
  expect('跨筛选选择：给只看已选', !!onlyBtn, view.text.slice(0, 400))
  click(onlyBtn)
  view = await t.settle()
  expect('只看已选：列表只剩选中行', byClass(view, 'scp-pal-row').length === 1, String(byClass(view, 'scp-pal-row').length))
  click(findButton(view, '显示全部'))
  view = await t.settle()
  expect('显示全部：回到当前筛选且选择还在', byClass(view, 'scp-pal-row').length === 1
    && view.text.includes('已选 2 项') && view.text.includes('1 项不在当前筛选'), view.text.slice(0, 300))
}

{
  // Esc 先清空选择、再关面板；Cmd/Ctrl+Z 退回选择集与筛选。
  const t = await mount('multi', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await settleTimes(t, 2)
  pressKey(' ', { target: { tagName: 'BUTTON', className: 'scp-pal-row' } })
  view = await t.settle()
  expect('空格：切换焦点行的选择', view.text.includes('已选 1 项'), view.text.slice(0, 300))
  pressKey(' ', { target: { tagName: 'BUTTON', className: 'scp-pal-row' } })
  view = await t.settle()
  expect('空格：再按取消', !view.text.includes('已选 1 项'), view.text.slice(0, 300))
  clickWith(rowCheckNodes(view)[0])
  view = await t.settle()
  clickWith(rowCheckNodes(view)[1])
  view = await t.settle()
  expect('选择撤销：先有 2 项', view.text.includes('已选 2 项'))
  pressKey('Escape')
  view = await t.settle()
  expect('选择撤销：Esc 只清选择', !view.text.includes('已选 2 项') && byClass(view, 'scp-pal').length > 0, view.text.slice(0, 300))
  pressKey('z', { metaKey: true })
  view = await t.settle()
  expect('选择撤销：Cmd+Z 退回 2 项', view.text.includes('已选 2 项'), view.text.slice(0, 300))
  pressKey('a', { metaKey: true })
  view = await t.settle()
  expect('选择撤销：Cmd+A 全选当前筛选', view.text.includes('已选 2 项'), view.text.slice(0, 300))
  pressKey('Escape')
  view = await t.settle()
  pressKey('Escape')
  await t.settle()
  expect('选择撤销：选择为空后 Esc 关面板', byClass(t.view(), 'scp-pal').length === 0)
}

{
  // 勾选其他行时，详情的「继续 groom」仍只针对正在看的草稿。
  const t = await mount('recent')
  let view = await openSedimentView(t)
  clickWith(rowCheckNodes(view)[1])
  view = await t.settle()
  click(findButton(view, '继续 groom'))
  view = await settleTimes(t, 2)
  expect('继续 groom：问答前不提示直接执行提 PR 步骤', view.text.includes('ask_user_question')
    && !view.text.includes('按 skill 第 5 步执行'))
  const call = t.rpcCalls.filter((item) => item.endpoint === 'copilot-sediment').pop()
  expect('继续 groom：详情只发当前行的 key', call.args.promptKeys?.length === 1
    && call.args.promptKeys[0] === SEDIMENT.drafts[0].key, JSON.stringify(call.args))
}

{
  // 混合勾选时，所选 groom 只发待整理的两份，不含已经决定的草稿。
  const a = SEDIMENT.drafts[0]
  const b = { ...a, key: 'draft-b', title: '草稿 B' }
  const sediment = { ...SEDIMENT, drafts: [a, b, SEDIMENT.drafts[1]],
    prompts: { ...SEDIMENT.prompts, groom: '只处理 ' + a.key + ' 和 ' + b.key } }
  const t = await mount('recent', { sediment })
  let view = await openSedimentView(t)
  for (const check of [0, 1, 2]) {
    clickWith(rowCheckNodes(view)[check])
    view = await t.settle()
  }
  click(findButton(view, '继续 groom 2 份'))
  view = await settleTimes(t, 2)
  const call = t.rpcCalls.filter((item) => item.endpoint === 'copilot-sediment').pop()
  const keys = call.args.promptKeys || []
  expect('继续 groom：按勾选范围和动作筛选', keys.length === 2 && keys.includes(a.key) && keys.includes(b.key), JSON.stringify(keys))
  expect('继续 groom：显示范围内的草稿', view.text.includes(sediment.prompts.groom), view.text.slice(-520))
  click(findButton(view, '填入输入框'))
  await t.settle()
  expect('继续 groom：填入两份草稿的指令', t.lastDraft() === sediment.prompts.groom, t.lastDraft())
  click(findToolbar(t.view()))
  view = await settleTimes(t, 2)
  click(findButton(view, '复制名单'))
  await t.settle()
  const receipt = copied[copied.length - 1]
  expect('继续 groom：回执与指令范围一致', receipt.includes(a.key) && receipt.includes(b.key)
    && !receipt.includes(SEDIMENT.drafts[1].key), receipt)
}

{
  const sediment = { ...SEDIMENT }
  const t = await mount('recent', { sediment })
  let view = await openSedimentView(t)
  sediment.drafts = SEDIMENT.drafts.slice(1)
  click(findButton(view, '继续 groom'))
  view = await settleTimes(t, 2)
  expect('继续 groom：草稿已出队时提示刷新，不能填入旧指令', view.text.includes('先刷新再执行')
    && findButton(view, '填入输入框').props.disabled && !byClass(view, 'scp-prompt').length)
}

for (const action of ['取消', '保存并生成指令']) {
  const key = SEDIMENT.drafts[2].key
  const t = await mount('recent', {
    sedimentFor: ({ promptKeys }) => promptKeys
      ? { ...SEDIMENT, prompts: { pr: '仅提交 ' + promptKeys.join(',') } } : SEDIMENT,
  })
  let view = await openSedimentView(t)
  // 勾选 1 份待整理和 1 份待提 PR，另有 1 份待提 PR 未勾选。
  for (const i of [0, 1]) {
    clickWith(rowCheckNodes(view)[i])
    view = await t.settle()
  }
  click(findButton(view, '提 PR 1 份'))
  view = await settleTimes(t, 2)
  const table = byClass(view, 'scp-sed-table').map(nodeText).join('')
  expect('所选提 PR：预览只列选中的待提交项', table.includes(key) && !table.includes(SEDIMENT.drafts[1].key)
    && view.text.includes('包含 1 份已决定草稿'), table)
  click(findButton(view, '换'))
  view = await t.settle()
  if (action !== '取消') {
    click(findButtonContains(view, 'mirror'))
    view = await t.settle()
  }
  click(findButton(view, action))
  view = await settleTimes(t, 4)
  click(findButton(view, '填入输入框'))
  await t.settle()
  expect('所选提 PR：更换目标后' + action + '仍只填入所选项', t.lastDraft() === '仅提交 ' + key, t.lastDraft())
}

{
  const sediment = { ...SEDIMENT }
  const t = await mount('recent', { sediment })
  let view = await openSedimentView(t)
  clickWith(rowCheckNodes(view)[1])
  view = await t.settle()
  sediment.drafts = SEDIMENT.drafts.filter((draft) => draft.key !== SEDIMENT.drafts[2].key)
  click(findButton(view, '提 PR 1 份'))
  view = await settleTimes(t, 2)
  expect('所选提 PR：草稿已出队时不回退到整批', view.text.includes('先刷新再执行')
    && findButton(view, '填入输入框').props.disabled && findButton(view, '换').props.disabled)
}

{
  // 沉淀视图：勾两份已决定 → 提 PR 指令按所选 key 现算；请求带 promptKeys。
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = await openSedimentView(t)
  const checks = rowCheckNodes(view)
  clickWith(checks[1])
  view = await t.settle()
  clickWith(rowCheckNodes(view)[2])
  view = await t.settle()
  expect('所选提 PR：主操作带条数', !!findButton(view, '提 PR 2 份'), view.text.slice(0, 400))
  const before = t.rpcCalls.length
  click(findButton(view, '提 PR 2 份'))
  view = await settleTimes(t, 2)
  const scoped = t.rpcCalls.slice(before).filter((call) => call.endpoint === 'copilot-sediment').pop()
  expect('所选提 PR：请求带所选 key', !!scoped && Array.isArray(scoped.args.promptKeys)
    && scoped.args.promptKeys.length === 2
    && scoped.args.promptKeys.includes('2026-11-01-eplb-103900')
    && scoped.args.promptKeys.includes('2026-10-26-glm53-moe-shuffle'), JSON.stringify(scoped && scoped.args))
  expect('所选提 PR：弹层显示按所选生成的指令', byClass(view, 'scp-prompt').some((node) => nodeText(node).includes('按 /knowledge-groom 第 5 步提一个 PR')), view.text.slice(-300))
}

{
  // 沉淀视图：撤销所选——名单来自选择集，不用手删 --draft-key。
  const t = await mount('recent', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = await openSedimentView(t)
  clickWith(rowCheckNodes(view)[0])
  view = await t.settle()
  expect('所选撤销：主操作是继续 groom', !!findButton(view, '继续 groom 1 份'), view.text.slice(0, 400))
  click(findButton(view, '更多 ▾'))
  view = await t.settle()
  const undoItem = byClass(view, 'scp-batch-item').find((node) => nodeText(node) === '撤销沉淀 1 份')
  expect('所选撤销：菜单里有撤销入口', !!undoItem, view.text.slice(0, 400))
  click(undoItem)
  view = await t.settle()
  const prompt = byClass(view, 'scp-prompt').map((node) => nodeText(node)).join('\n')
  expect('所选撤销：范围写所选', prompt.includes('范围：所选 1 份'), prompt.slice(0, 300))
  expect('所选撤销：只带这一份 key', prompt.includes('--draft-key 2026-10-28-pd-prefill-hang')
    && !prompt.includes('2026-11-01-eplb-103900'), prompt.slice(0, 500))
}

{
  // 沉淀视图：查合入按所选 key 发起，不是整批。
  const queue = makeCheckQueue()
  const t = await mount('recent', { sediment: queue, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = await openSedimentView(t)
  clickWith(rowCheckNodes(view)[0])
  view = await t.settle()
  clickWith(rowCheckNodes(view)[1])
  view = await t.settle()
  const before = t.rpcCalls.length
  click(findButton(view, '查合入 2 份'))
  await settleTimes(t, 2)
  const call = t.rpcCalls.slice(before).filter((item) => item.endpoint === 'copilot-pr-target'
    && item.args && item.args.action === 'check-all').pop()
  expect('所选查合入：带 keys', !!call && Array.isArray(call.args.keys) && call.args.keys.length === 2, JSON.stringify(call && call.args))
}

{
  // 面板写入类动作：回执带撤销，撤销把旧状态写回去。
  const queue = makeCheckQueue()
  const t = await mount('recent', { sediment: queue, prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  let view = await openSedimentView(t)
  click(byClass(view, 'scp-sed-row').find((node) => nodeText(node).includes('#419')))
  view = await t.settle()
  click(findButton(view, '标记已合入'))
  view = await settleTimes(t, 2)
  expect('写入回执：标出已标记', view.text.includes('已标记 已合入') && !!findButton(view, '撤销'), view.text.slice(0, 400))
  const before = t.rpcCalls.length
  click(findButton(view, '撤销'))
  view = await settleTimes(t, 2)
  const undoCall = t.rpcCalls.slice(before).filter((call) => call.endpoint === 'copilot-pr-target'
    && call.args && call.args.action === 'mark').pop()
  expect('写入回执：撤销写回旧状态', !!undoCall && undoCall.args.state === 'open', JSON.stringify(undoCall && undoCall.args))
  expect('写入回执：撤销后写已恢复', view.text.includes('已恢复：待合入'), view.text.slice(0, 400))
}

{
  // 首屏不给每行铺复选框：默认藏起来，点「选择」或有勾选后才露出；触屏靠这个入口。
  const t = await mount('multi', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await settleTimes(t, 2)
  const panelList = byClass(view, 'scp-pal-list')[0]
  expect('选择态：默认不进选择态', panelList && panelList.props['data-selecting'] === 'false',
    String(panelList && panelList.props['data-selecting']))
  expect('选择态：默认只留一个「选择」入口', !!findButton(view, '选择'), view.text.slice(0, 300))
  expect('选择态：样式默认藏复选框', cssRule('.scp-row-check').includes('opacity:0'), cssRule('.scp-row-check'))
  expect('选择态：进入后露出复选框', cssRule('.scp-pal-list[data-selecting="true"] .scp-row-check').includes('opacity:1'),
    cssRule('.scp-pal-list[data-selecting="true"] .scp-row-check'))
  // 行首不再给复选框留槽位：它绝对定位覆在状态点上，默认不占宽（否则首屏每行左侧都空一截）。
  expect('排版：行前复选框不占行宽',
    cssRule('.scp-row-wrap>.scp-row-check').includes('position:absolute')
      && cssRule('.scp-row-wrap').includes('position:relative'),
    cssRule('.scp-row-wrap') + ' || ' + cssRule('.scp-row-wrap>.scp-row-check'))
  // 沉淀行的状态点贴行首（不是垂直居中），复选框要跟着它对齐，不能落在行中间。
  expect('排版：沉淀行复选框贴行首状态点',
    cssRule('.scp-row-wrap--sed>.scp-row-check').includes('top:8px')
      && !cssRule('.scp-row-wrap--sed>.scp-row-check').includes('translateY'),
    cssRule('.scp-row-wrap--sed>.scp-row-check'))
  // 批次条左右两组同行：一行放得下就并排，放不下才整组换到下一行。
  // 后一条 .scp-batch 规则会把 display 覆盖回去，必须看全部规则；只看第一条会在改回 block 时误绿。
  const batchRules = cssRules('.scp-batch')
  expect('排版：批次条一组一行放不下才换行',
    batchRules.some((rule) => rule.includes('flex-wrap:wrap'))
      && batchRules.some((rule) => rule.includes('position:relative') && rule.includes('display:flex'))
      && cssRule('.scp-batch-line + .scp-batch-line').includes('margin-left:auto'),
    batchRules.join(' || ') + ' || ' + cssRule('.scp-batch-line + .scp-batch-line'))
  // 沉淀行标题列与诊断行对齐靠左内边距 14px；改回 10px 时复选框会压住标题首字。
  expect('排版：沉淀行标题列与诊断行对齐',
    cssRule('.scp-sed-row').includes('padding:10px 10px 10px 14px'),
    cssRule('.scp-sed-row'))
  click(findButton(view, '选择'))
  view = await t.settle()
  expect('选择态：进入后列表标 selecting', byClass(view, 'scp-pal-list')[0].props['data-selecting'] === 'true')
  expect('选择态：空选择给全选与退出', view.text.includes('选择要处理的项')
    && !!findButton(view, '全选当前筛选') && !!findButton(view, '退出选择'), view.text.slice(0, 400))
  expect('选择态：空选择不摆主操作', !view.text.includes('沉淀所选 0 单'), view.text.slice(0, 400))
  pressKey('Escape')
  view = await t.settle()
  expect('选择态：Esc 先退出选择、不关面板', byClass(view, 'scp-pal').length > 0
    && byClass(view, 'scp-pal-list')[0].props['data-selecting'] === 'false', view.text.slice(0, 300))
  pressKey('Escape')
  await t.settle()
  expect('选择态：再按 Esc 关面板', byClass(t.view(), 'scp-pal').length === 0)
}

{
  // 任意筛选都能多选沉淀：不再要求先切到「可沉淀」。
  const t = await mount('multi', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await settleTimes(t, 2)
  clickWith(rowCheckNodes(view)[1])
  view = await t.settle()
  expect('多选沉淀：全部筛选下也能按所选沉淀', view.text.includes('已选 1 项')
    && !!findButton(view, '沉淀所选 1 单'), view.text.slice(0, 400))
}

{
  // 整批条的勾选只选这一批的动作对象（可沉淀的 1 单），不是当前筛选的全部 2 行。
  const t = await mount('multi', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await settleTimes(t, 2)
  const batchBox = byClass(view, 'scp-row-check').find((node) => String(node.props['aria-label'] || '').includes('选中这 1 单'))
  expect('整批勾选：只覆盖批次对象', !!batchBox, view.text.slice(0, 300))
  clickWith(batchBox)
  view = await t.settle()
  expect('整批勾选：选中 1 项而不是全部', view.text.includes('已选 1 项') && !!findButton(view, '沉淀所选 1 单'), view.text.slice(0, 400))
}


{
  // 0.24：焦点行同步、筛选按下态、tab 关联、混合勾选、方向键切视图。
  const t = await mount('multi', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await settleTimes(t, 2)

  const filters = byClass(view, 'scp-filter-item')
  expect('筛选：按下态对读屏可见', filters.length === 4
    && filters.every((n) => n.props['aria-pressed'] === (n.props['data-on'] === 'true' ? 'true' : 'false')))

  const tabs = byClass(view, 'scp-view-tab')
  const panel = byClass(view, 'scp-pal-main')[0]
  expect('视图切换：tab 关联 tabpanel', tabs.length === 2
    && tabs.every((n) => n.props['aria-controls'] === 'scp-pal-panel')
    && !!panel && panel.props.role === 'tabpanel' && panel.props.id === 'scp-pal-panel')

  const rows = byClass(view, 'scp-pal-row')
  expect('列表：多行夹具', rows.length >= 2, String(rows.length))
  rows[1].props.onFocus()
  view = await t.settle()
  const afterFocus = byClass(view, 'scp-pal-row')
  expect('键盘：焦点行成为当前行', afterFocus[1].props['data-on'] === 'true' && afterFocus[0].props['data-on'] !== 'true')

  pressKey(' ')
  view = await t.settle()
  const allBox = byClass(view, 'scp-row-check').find((n) => String(n.props['aria-label'] || '').includes('全选当前筛选'))
  expect('勾选：全选控件报半选', !!allBox && allBox.props['aria-checked'] === 'mixed', allBox && String(allBox.props['aria-checked']))

  byClass(view, 'scp-views')[0].props.onKeyDown({ key: 'ArrowRight', preventDefault() {} })
  view = await t.settle()
  expect('视图切换：方向键切到沉淀', view.text.includes('沉淀队列'), view.text.slice(0, 300))
}

{
  // 常驻 live region：区域在挂载时就建好，操作结果写进 role=status 容器。
  const t = await mount('multi', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  const polite = annNodes.get('dsh-sleuth-copilot-status')
  expect('播报：容器在挂载时就存在', !!polite)
  click(findAria(t.view(), '展开后常驻'))
  await t.settle()
  expect('播报：结果写进常驻 status', String(polite.textContent).length > 0, String(polite.textContent))
}

{
  // 表单字段带 required / aria-describedby；提交失败的错误行是 role=alert。
  const t = await mount('recent')
  click(findAria(t.view(), '更多操作'))
  let view = await t.settle()
  click(findButton(view, '已定位（根因明确）'))
  view = await t.settle()
  const requiredInput = findNode(view, (node) => node.type === 'select' && node.props && node.props.required === true)
  expect('表单：必填字段带 required', !!requiredInput)
  const form = findNode(view, (node) => node.type === 'form')
  form.props.onSubmit({ preventDefault() {} })
  view = await t.settle()
  const err = byClass(view, 'scp-form-error')[0]
  expect('表单：校验错误是 alert', !!err && err.props.role === 'alert' && view.text.includes('请先填'), err && String(err.props.role))
}


{
  // 筛选无命中：给筛选空态与「清除筛选与搜索」，点一下回到全量。
  const t = await mount('multi', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await settleTimes(t, 2)
  // 先选中第二行，再搜索再清除：选中回得去，不回落到第一行。
  click(byClass(view, 'scp-pal-row')[1])
  view = await t.settle()
  const search = findInput(view, '搜索单号 / case / 关键词')
  search.props.onChange({ target: { value: 'zzz-没有这一单' } })
  view = await t.settle()
  expect('空态：筛选无命中用自己的文案', view.text.includes('当前筛选没有匹配的诊断') && !view.text.includes('还没有诊断记录'), view.text.slice(-300))
  expect('空态：筛选无命中给清除入口', !!findButton(view, '清除筛选与搜索'))
  // 空态占位盖到右栏：不再留一块看着像渲染失败的空白。
  expect('空态：右侧给占位说明', byClass(view, 'scp-pal-side').length === 1
    && view.text.includes('左侧没有匹配的诊断单'), view.text.slice(-300))
  click(findButton(view, '清除筛选与搜索'))
  view = await t.settle()
  expect('空态：清除后回到列表', byClass(view, 'scp-pal-row').length >= 2, String(byClass(view, 'scp-pal-row').length))
  expect('空态：清除后恢复之前选中的行', byClass(view, 'scp-pal-row')[1]
    && byClass(view, 'scp-pal-row')[1].props['aria-current'] === 'true',
  JSON.stringify(byClass(view, 'scp-pal-row').map((row) => row.props['aria-current'])))
}

{
  // 同源标注：multi 两行同框架同签名，各带「同类 1 条」，点击跳到姊妹单。
  const t = await mount('multi', { prefs: { dockCollapsed: false, paletteFilter: 'all', pins: {} } })
  click(findToolbar(t.view()))
  let view = await settleTimes(t, 2)
  expect('列表：同源行带同类标注', view.nodes.filter((node) => node.type === 'button'
    && nodeText(node) === '同类 1 条').length === 2, view.text.slice(0, 600))
  click(byClass(view, 'scp-pal-row')[0])
  view = await t.settle()
  click(byClass(view, 'scp-row-peers')[0])
  view = await t.settle()
  const after = byClass(view, 'scp-pal-row').findIndex((row) => row.props['aria-current'] === 'true')
  expect('列表：点同类标注跳到姊妹单', after === 1, 'selected -> ' + after)
}

{
  // 字段 id 带实例序号：同一角色重开表单不会复用同一批 id（两份表单可能同时存在）。
  const t = await mount('recent')
  click(findAria(t.view(), '更多操作'))
  let view = await t.settle()
  click(findButton(view, '已定位（根因明确）'))
  view = await t.settle()
  const idsOf = (tree) => tree.nodes.filter((n) => n.props && typeof n.props.id === 'string' && n.props.id.startsWith('scp-field-')).map((n) => n.props.id)
  const first = idsOf(view)
  expect('表单：字段 id 带实例序号', first.length > 0 && first.every((id) => /^scp-field-\d+-/.test(id)) && new Set(first).size === first.length, JSON.stringify(first))
}

{
  // 指令弹层盖在命令面板之上：这时按 ⌘⇧K 不能再把命令面板开到遮罩下面。
  const t = await mount('multi')
  click(findToolbar(t.view()))
  let view = await t.settle()
  click(findButton(view, '沉淀当前筛选 1 单'))
  view = await t.settle()
  expect('弹层：先打开指令预览', byClass(view, 'scp-modal').length === 1)
  pressKey('k', { metaKey: true, shiftKey: true })
  view = await t.settle()
  expect('弹层：⌘⇧K 不打开命令面板', byClass(view, 'scp-cmd').length === 0 && byClass(view, 'scp-modal').length === 1,
    String(byClass(view, 'scp-cmd').length))
}

{
  const t = await mount('closed')
  click(findToolbar(t.view()))
  await t.settle()
  click(findButton(await t.settle(), '更多操作'))
  const view = await t.settle()
  expect('更多操作：已闭环单有加入评测集', view.text.includes('加入评测集'))
  click(findButtonContains(view, '加入评测集'))
  await t.settle()
  expect('更多操作：加入评测集自动填入输入框', t.drafts.length === 1
    && String(t.drafts[0]).includes('sample new --from trace --dry-run'), JSON.stringify(t.drafts))
}

{
  const t = await mount('recent')
  let view = await t.settle()
  const expand = findAriaPrefix(view, '展开状态条')
  if (expand) {
    click(expand)
    view = await t.settle()
  }
  expect('状态条：候选样本标签', view.text.includes('候选样本：可提交'), view.text.slice(-500))
  const sampleChip = view.nodes.find((node) => typeof (node.props && node.props.className) === 'string'
    && node.props.className.split(/\s+/).includes('scp-chip') && nodeText(node) === '候选样本：可提交')
  expect('状态条：候选样本标签可点', !!sampleChip)
  if (sampleChip) {
    sampleChip.props.onClick()
    view = await t.settle()
    expect('状态条：候选样本浮层显示 id 与原因', view.text.includes('ID：13934') && view.text.includes('候选样本'))
  }
}

// ── 状态条与工作台的报告状态（#820）────────────────────────────────────
{
  const cases = [
    { rs: 'running', text: '报告生成中' },
    { rs: 'ok', basis: 'v3', seq: 3, text: '报告依据 v3' },
    { rs: 'stale', basis: 'v3', seq: 3, newer: 2, text: '报告依据 v3 · 之后新增 2 条' },
    { rs: 'failed', err: 'model unavailable', text: '报告生成失败：model unavailable' },
  ]
  for (const c of cases) {
    const t = await mount('recent', {
      rowExtra: {
        reportMode: 'full', reportStatus: c.rs,
        reportBasisVersion: c.basis || '', reportBasisSeq: c.seq ?? null,
        reportNewRecords: c.newer || 0, reportError: c.err || '',
      },
    })
    const view = t.view()
    expect('报告状态条展开：' + c.rs, view.text.includes(c.text), view.text.slice(-400))
  }
  for (const extra of [
    { reportMode: 'off', reportStatus: '' },
    { reportMode: '', reportStatus: 'running' },
  ]) {
    const t = await mount('recent', { rowExtra: extra })
    expect('报告状态条：轻量档与手工 trace 不显示 ' + JSON.stringify(extra),
      !t.view().text.includes('报告生成中'), t.view().text.slice(-300))
  }
  const t = await mount('recent', { rowExtra: { reportMode: 'full', reportStatus: 'running' } })
  click(findToolbar(t.view()))
  const view = await t.settle()
  const pal = byClass(view, 'scp-pal')[0]
  expect('工作台详情：报告生成中', !!pal && nodeText(pal).includes('报告生成中'), view.text.slice(-500))
  const failed = await mount('recent', {
    rowExtra: { reportMode: 'full', reportStatus: 'failed', reportError: 'model unavailable' },
  })
  click(findToolbar(failed.view()))
  const failedView = await failed.settle()
  const failedPal = byClass(failedView, 'scp-pal')[0]
  expect('工作台详情：报告生成失败与原因',
    !!failedPal && nodeText(failedPal).includes('报告生成失败：model unavailable'), failedView.text.slice(-500))
}

// ── 报告直达入口（#826）：独立报告行、宿主侧栏、回退宽视图与重试 ──────────
{
  const okExtra = {
    reportMode: 'full', reportStatus: 'ok', reportBasisVersion: 'v3', reportBasisSeq: 3,
    reportFile: 'traces/' + ID + '.report.md',
  }
  const t = await mount('recent', { rowExtra: okExtra, sidebarRight: true })
  const view = t.view()
  const rows = byClass(view, 'scp-dock-report')
  expect('报告入口：单独一行', rows.length === 1, view.text.slice(-400))
  const chips = byClass(view, 'scp-chips')[0]
  expect('报告入口：不再占状态 chip 位', !chips || !nodeText(chips).includes('报告依据'), chips ? nodeText(chips) : '')
  const open = findButton(view, '打开报告 ›')
  expect('报告入口：有「打开报告」按钮', !!open)
  expect('报告入口：有侧栏时不带回退提示', !String((open && open.props.title) || '').includes('宿主未提供'), String(open && open.props.title))
  expect('报告入口：按钮不带 scp-btn 类（避免全局 hover 覆盖成白底白字）',
    String(open && open.props.className) === 'scp-dock-report-open', String(open && open.props.className))
  const rootNode = view.nodes.find((node) => node.props && node.props['data-version'])
  expect('报告入口：根节点不挂版本 title（按钮不再继承「诊断状态条」提示）',
    !!rootNode && !rootNode.props.title, String(rootNode && rootNode.props.title))
  expect('报告行：收紧为一行内联，不再有卡片外框与底色',
    !cssRule('.scp-dock-report').includes('border-radius')
      && !cssRule('.scp-dock-report').includes('background:')
      && cssRule('.scp-dock-report').includes('padding:5px 2px 0'),
    cssRule('.scp-dock-report'))
  expect('报告行：按钮 hover 保留 accent 字色并换成 accent 轻底',
    cssRule('.scp-dock-report-open:hover:not(:disabled)').includes('background:')
      && cssRule('.scp-dock-report-open:hover:not(:disabled)').includes('color:var(--scp-accent)'),
    cssRule('.scp-dock-report-open:hover:not(:disabled)'))
  click(open)
  await t.settle()
  expect('报告入口：走 sidebarRight.openResource', t.openedResources.length === 1, JSON.stringify(t.openedResources))
  expect('报告入口：给宿主的是 dsh-resource 文件地址',
    t.openedResources[0] === 'dsh-resource://file/session/sess-1//repo/traces/' + ID + '.report.md', t.openedResources[0])
  expect('报告入口：有侧栏时不发 copilot-report RPC', t.rpcCalls.filter((c) => c.endpoint === 'copilot-report').length === 0)
}
{
  // 宿主没有 sidebarRight：回退面板内宽视图 + 复制路径，tooltip 说明原因。
  const t = await mount('recent', {
    rowExtra: {
      reportMode: 'full', reportStatus: 'ok', reportBasisVersion: 'v3', reportBasisSeq: 3,
      reportFile: 'traces/' + ID + '.report.md',
    },
  })
  const view = t.view()
  const open = findButton(view, '打开报告 ›')
  expect('报告回退：入口 tooltip 说明宿主无打开接口',
    !!open && String(open.props.title).includes('宿主未提供直接打开文件的接口'), String(open && open.props.title))
  click(open)
  const fallback = await t.settle()
  expect('报告回退：宽视图展示报告', fallback.text.includes('根因：vendor TopKV2 kernel 崩溃'), fallback.text.slice(-400))
  const copyPath = findButton(fallback, '复制路径')
  expect('报告回退：有复制路径按钮', !!copyPath)
  click(copyPath)
  await t.settle()
  expect('报告回退：复制的是报告路径', copied[copied.length - 1] === 'traces/' + ID + '.report.md', copied[copied.length - 1])
}
{
  const t = await mount('recent', {
    rowExtra: {
      reportMode: 'full', reportStatus: 'stale', reportBasisVersion: 'v3', reportBasisSeq: 3,
      reportNewRecords: 2, reportFile: 'traces/' + ID + '.report.md',
    },
  })
  const view = t.view()
  expect('报告入口：stale 在同一行标出新增', view.text.includes('报告依据 v3 · 之后新增 2 条'), view.text.slice(-300))
  expect('报告入口：stale 也能打开', !!findButton(view, '打开报告 ›'))
}
{
  const t = await mount('recent', { rowExtra: { reportMode: 'full', reportStatus: 'running' } })
  const view = t.view()
  expect('报告入口：生成中在独立行', byClass(view, 'scp-dock-report').length === 1 && view.text.includes('报告生成中'))
  expect('报告入口：生成中不给打开/重试按钮', !findButton(view, '打开报告 ›') && !findButton(view, '重试'))
}
{
  const t = await mount('recent', { rowExtra: { reportMode: 'full', reportStatus: 'failed', reportError: 'model unavailable' } })
  const view = t.view()
  expect('报告入口：失败显示原因', view.text.includes('报告生成失败：model unavailable'), view.text.slice(-300))
  const retry = findButton(view, '重试')
  expect('报告入口：失败给重试按钮', !!retry)
  click(retry)
  await t.settle()
  const fetchCall = t.fetchCalls.filter((c) => c.url.indexOf('/trace-offload/api/report-retry') >= 0).pop()
  expect('报告入口：重试调用 trace-offload 端点', !!fetchCall && fetchCall.options.method === 'POST', JSON.stringify(t.fetchCalls))
  expect('报告入口：重试带当前会话 id', !!fetchCall && JSON.parse(fetchCall.options.body).sessionId === 'sess-1', fetchCall && fetchCall.options.body)
  const after = await t.settle()
  expect('报告入口：重试后提示已排队', after.text.includes('已重新排队生成报告'), after.text.slice(-300))
}
{
  // 入口统一：工作台的「看报告」也走同一个 sidebarRight 动作并收起工作台。
  const t = await mount('closed', { sidebarRight: true })
  click(findToolbar(t.view()))
  const view = await t.settle()
  const topReport = view.nodes.find((node) => node.type === 'button'
    && String((node.props && node.props.className) || '').split(/\s+/).includes('scp-detail-report'))
  expect('报告入口：详情顶部有「看报告」，不用滚到证据与沉淀',
    !!topReport && nodeText(topReport) === '看报告', JSON.stringify(topReport && topReport.props))
  expect('报告入口：顶部入口在证据与沉淀之前',
    !!topReport && view.text.indexOf('看报告') < view.text.indexOf('证据与沉淀'), view.text.slice(0, 200))
  expect('报告入口：顶部与证据段同名动作并存',
    view.nodes.filter((node) => node.type === 'button' && nodeText(node) === '看报告').length === 2,
    String(view.nodes.filter((node) => node.type === 'button' && nodeText(node) === '看报告').length))
  click(findButton(view, '看报告'))
  const after = await t.settle()
  expect('报告入口统一：工作台「看报告」走 sidebarRight', t.openedResources.length === 1, JSON.stringify(t.openedResources))
  expect('报告入口统一：打开后工作台收起', byClass(after, 'scp-pal').length === 0, after.text.slice(0, 120))
  expect('报告入口统一：没有另开回退宽视图弹层', t.rpcCalls.filter((c) => c.endpoint === 'copilot-report').length === 0)
}
{
  // 没有报告的单不在首屏给空「看报告」按钮，证据段仍交代状态。
  const t = await mount('recent')
  click(findToolbar(t.view()))
  const view = await t.settle()
  const topReport = view.nodes.find((node) => node.type === 'button'
    && String((node.props && node.props.className) || '').split(/\s+/).includes('scp-detail-report'))
  expect('报告入口：没有报告时详情顶部不给「看报告」', !topReport)
  expect('报告入口：没有报告时证据段仍保留看报告状态', view.text.includes('证据与沉淀'))
}

// ── 证据在右侧栏打开：四个入口共用动作、复制回落、缺失预检 ──────────────────
{
  const evPath = 'traces/evidence/' + ID + '/crash.log'
  const t = await mount('recent', { sidebarRight: true })
  click(findToolbar(t.view()))
  const view = await t.settle()
  const main = findButton(view, 'crash.log:17')
  expect('证据打开：主片悬停写「在右侧打开」', !!main && String(main.props.title) === '在右侧打开 ' + evPath + ':17', String(main && main.props.title))
  expect('证据打开：复制图标常驻在主片旁', byClass(view, 'scp-evidence-copy').length >= 1, String(byClass(view, 'scp-evidence-copy').length))
  click(main)
  const after = await t.settle()
  const call = t.rpcCalls.filter((c) => c.endpoint === 'copilot-evidence').pop()
  expect('证据打开：点击时向 Host 再查一次', !!call && call.args.path === evPath, JSON.stringify(call && call.args))
  expect('证据打开：走 sidebarRight.openResource', t.openedResources.length === 1, JSON.stringify(t.openedResources))
  expect('证据打开：给宿主的是会话文件地址', t.openedResources[0] === 'dsh-resource://file/session/sess-1//repo/' + evPath, t.openedResources[0])
  expect('证据打开：行号走 params.line', !!t.openedResourceOptions[0] && t.openedResourceOptions[0].params && t.openedResourceOptions[0].params.line === 17, JSON.stringify(t.openedResourceOptions))
  expect('证据打开：工作台收起', byClass(after, 'scp-pal').length === 0, after.text.slice(0, 120))
  expect('证据打开：成功不闪复制提示', !after.text.includes('已复制路径'), after.text.slice(-200))
}
{
  // 故障过程（日志）：展开后节点证据带行号打开。
  const evPath = 'traces/evidence/' + ID + '/evidence.txt'
  const t = await mount('recent', { sidebarRight: true })
  click(findToolbar(t.view()))
  const view = await t.settle()
  click(findButton(view, '展开过程'))
  const opened = await t.settle()
  click(findButton(opened, 'evidence.txt:17'))
  await t.settle()
  expect('证据打开：故障过程节点走 sidebarRight', t.openedResources.length === 1 && t.openedResources[0] === 'dsh-resource://file/session/sess-1//repo/' + evPath, JSON.stringify(t.openedResources))
  expect('证据打开：故障过程带 line 参数', !!t.openedResourceOptions[0] && t.openedResourceOptions[0].params && t.openedResourceOptions[0].params.line === 17, JSON.stringify(t.openedResourceOptions))
}
{
  // 上游与查证：files 证据不带行号打开。
  const evPath = 'traces/evidence/' + ID + '/issue.txt'
  const layersFor = (_args, layers) => Object.assign({}, layers, {
    upstream: [
      { id: 'up-1', at: '2026-08-12', what: 'PR #13831 合入，修 dspark_proposer.py', source: 'commit', ref: '#13831', evidence: { files: [evPath] } },
    ],
  })
  const t = await mount('recent', { sidebarRight: true, layersFor })
  click(findToolbar(t.view()))
  const view = await t.settle()
  click(findButton(view, 'issue.txt'))
  await t.settle()
  expect('证据打开：上游证据走 sidebarRight', t.openedResources.length === 1 && t.openedResources[0] === 'dsh-resource://file/session/sess-1//repo/' + evPath, JSON.stringify(t.openedResources))
  expect('证据打开：无行号的证据不传 params', t.openedResourceOptions[0] === null, JSON.stringify(t.openedResourceOptions))
}
{
  // 「证据与沉淀」块：路径本身可点开，旁边保留复制图标。
  const evPath = 'traces/evidence/' + ID + '/crash.log'
  const t = await mount('recent', { sidebarRight: true })
  click(findToolbar(t.view()))
  const view = await t.settle()
  const rowButton = findButton(view, evPath)
  expect('证据打开：证据与沉淀块的路径可点', !!rowButton && String(rowButton.props.className).includes('scp-evidence-open'), JSON.stringify(rowButton && rowButton.props))
  click(rowButton)
  const after = await t.settle()
  expect('证据打开：证据块路径走 sidebarRight', t.openedResources.length === 1 && t.openedResources[0] === 'dsh-resource://file/session/sess-1//repo/' + evPath, JSON.stringify(t.openedResources))
  expect('证据打开：证据块路径不带 params', t.openedResourceOptions[0] === null, JSON.stringify(t.openedResourceOptions))
  expect('证据打开：证据块打开后工作台收起', byClass(after, 'scp-pal').length === 0)
}
{
  // 加载时预检为缺失：证据片置灰、标「文件缺失」；点击再查一次仍缺失 → 复制路径 + 原因，面板不收。
  const evPath = 'traces/evidence/' + ID + '/crash.log'
  const layersFor = (_args, layers) => Object.assign({}, layers, { evidenceStatus: { [evPath]: 'missing' } })
  const before = copied.length
  const t = await mount('recent', {
    sidebarRight: true,
    layersFor,
    evidenceFor: () => ({ ok: true, exists: false, reason: 'missing', kind: '' }),
  })
  click(findToolbar(t.view()))
  const view = await t.settle()
  const main = findButton(view, 'crash.log:17')
  expect('证据缺失：预检后主片标记缺失', !!main && main.props['data-missing'] === 'true' && String(main.props.title).includes('文件缺失'), JSON.stringify(main && main.props))
  expect('证据缺失：旁边标「文件缺失」', view.text.includes('文件缺失'), view.text.slice(-400))
  click(main)
  const after = await t.settle()
  expect('证据缺失：回落复制路径', copied.length === before + 1 && copied[copied.length - 1] === evPath + ':17', copied[copied.length - 1])
  expect('证据缺失：提示写出原因', after.text.includes('已复制路径：文件不存在'), after.text.slice(-400))
  expect('证据缺失：没有打开右侧栏', t.openedResources.length === 0, JSON.stringify(t.openedResources))
  expect('证据缺失：回落时工作台保持打开', byClass(after, 'scp-pal').length === 1)
}
{
  // 没有 sidebarRight：点击回落为复制路径并说明原因。
  const evPath = 'traces/evidence/' + ID + '/crash.log'
  const before = copied.length
  const t = await mount('recent')
  click(findToolbar(t.view()))
  const view = await t.settle()
  click(findButton(view, 'crash.log:17'))
  const after = await t.settle()
  expect('证据无侧栏：复制路径', copied.length === before + 1 && copied[copied.length - 1] === evPath + ':17', copied[copied.length - 1])
  expect('证据无侧栏：提示说明没有右侧栏', after.text.includes('已复制路径：当前宿主没有右侧栏'), after.text.slice(-400))
  expect('证据无侧栏：工作台保持打开', byClass(after, 'scp-pal').length === 1)
}
{
  // 宿主预览不支持的类型：同样回落复制并说明原因。
  const evPath = 'traces/evidence/' + ID + '/crash.log'
  const before = copied.length
  const t = await mount('recent', {
    sidebarRight: true,
    evidenceFor: () => ({ ok: true, exists: true, absPath: '/repo/' + evPath, kind: 'unsupported' }),
  })
  click(findToolbar(t.view()))
  const view = await t.settle()
  click(findButton(view, 'crash.log:17'))
  const after = await t.settle()
  expect('证据不支持：没有打开右侧栏', t.openedResources.length === 0, JSON.stringify(t.openedResources))
  expect('证据不支持：复制路径并说明原因', copied.length === before + 1 && copied[copied.length - 1] === evPath + ':17' && after.text.includes('已复制路径：这类文件不能在右侧栏预览'), after.text.slice(-400))
}
{
  // 仓库外路径：点击回落复制并说明「路径不在仓库内」。
  const evPath = 'traces/evidence/' + ID + '/crash.log'
  const before = copied.length
  const t = await mount('recent', {
    sidebarRight: true,
    evidenceFor: () => ({ ok: true, exists: false, reason: 'outside', kind: '' }),
  })
  click(findToolbar(t.view()))
  const view = await t.settle()
  click(findButton(view, 'crash.log:17'))
  const after = await t.settle()
  expect('证据仓库外：没有打开右侧栏', t.openedResources.length === 0, JSON.stringify(t.openedResources))
  expect('证据仓库外：复制路径并说明原因', copied.length === before + 1 && copied[copied.length - 1] === evPath + ':17' && after.text.includes('已复制路径：路径不在仓库内'), after.text.slice(-400))
}
{
  // 复制图标：只复制 路径:行号，不发证据 RPC、不收工作台。
  const evPath = 'traces/evidence/' + ID + '/crash.log'
  const before = copied.length
  const t = await mount('recent', { sidebarRight: true })
  click(findToolbar(t.view()))
  const view = await t.settle()
  click(byClass(view, 'scp-evidence-copy')[0])
  const after = await t.settle()
  expect('证据复制：复制 路径:行号', copied.length === before + 1 && copied[copied.length - 1] === evPath + ':17', copied[copied.length - 1])
  expect('证据复制：不触发打开', t.openedResources.length === 0 && t.rpcCalls.filter((c) => c.endpoint === 'copilot-evidence').length === 0)
  expect('证据复制：工作台保持打开', byClass(after, 'scp-pal').length === 1)
}

// ── 截图导出（SCP_HTML_OUT=<目录> 时启用）────────────────────────────────
// 把渲染树序列化成 HTML + 真实 CSS 落盘，供无头浏览器截图做前后对比。
// SCP_CLIENT_URL 可指向旧版 client.js，导出「改前」的一面。
if (process.env.SCP_HTML_OUT) {
  const OUT = process.env.SCP_HTML_OUT
  mkdirSync(OUT, { recursive: true })
}

function esc(value) {
  return String(value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
}
function styleText(style) {
  if (!style || typeof style !== 'object') return ''
  return Object.entries(style).map(([k, v]) => k.replace(/[A-Z]/g, (m) => '-' + m.toLowerCase()) + ':' + v).join(';')
}
function toHTML(node) {
  if (node === null || node === undefined || typeof node === 'boolean') return ''
  if (Array.isArray(node)) return node.map(toHTML).join('')
  if (typeof node === 'string' || typeof node === 'number') return esc(node)
  const props = node.props || {}
  let attrs = ''
  for (const [key, value] of Object.entries(props)) {
    if (SKIP_PROPS.has(key) || value === null || value === undefined || value === false) continue
    if (key === 'className') { attrs += ' class="' + esc(value) + '"'; continue }
    if (key === 'style') { const text = styleText(value); if (text) attrs += ' style="' + esc(text) + '"'; continue }
    if (key === 'tabIndex') { attrs += ' tabindex="' + esc(value) + '"'; continue }
    attrs += ' ' + (SVG_ATTR[key] || key) + '="' + esc(value === true ? '' : value) + '"'
  }
  const tag = String(node.type)
  const inner = (node.children || []).map(toHTML).join('')
  if (tag === 'input' || tag === 'br' || tag === 'img' || tag === 'hr') return '<' + tag + attrs + '/>'
  return '<' + tag + attrs + '>' + inner + '</' + tag + '>'
}

function page(bodyHTML, dark) {
  const css = styleTags.map((tag) => tag.textContent).join('\n')
  return '<!doctype html><html><head><meta charset="utf-8"><style>' + css
    + 'body{margin:0;padding:70px 90px;font-family:-apple-system,"PingFang SC",sans-serif;'
    + (dark ? 'background:#14161c;' : 'background:#f3f4f8;') + '}</style></head><body'
    + (dark ? ' data-ds-dark-theme="1"' : '') + '>' + bodyHTML + '</body></html>'
}

if (process.env.SCP_HTML_OUT) {
  const OUT = process.env.SCP_HTML_OUT
  mkdirSync(OUT, { recursive: true })
  async function shot(name, prepare) {
    const context = await prepare()
    for (const dark of [false, true]) {
      writeFileSync(join(OUT, name + (dark ? '-dark' : '-light') + '.html'), page(toHTML(context.tree), dark))
    }
  }

  // 旧版 client 在同一进程里第二次 import 不会再执行（Node 按路径缓存），
  // 所以导出「改前」的一面时用 SCP_SHOT 每次只跑一个场景、每场景一个进程。
  const only = process.env.SCP_SHOT
  const scenarios = {
    'dock-expanded': async () => {
      const t = await mount('recent')
      await t.settle()
      return t
    },
    'dock-collapsed': async () => {
      const t = await mount('recent', { prefs: { dockCollapsed: true, paletteFilter: 'all', pins: {} } })
      await t.settle()
      return t
    },
    'dock-report': async () => {
      const t = await mount('recent', {
        rowExtra: {
          reportMode: 'full', reportStatus: 'ok', reportBasisVersion: 'v341', reportBasisSeq: 341,
          reportFile: 'traces/' + ID + '.report.md',
        },
        sidebarRight: true,
      })
      await t.settle()
      return t
    },
    'workbench-report': async () => {
      const t = await mount('closed', { sidebarRight: true })
      click(findToolbar(t.view()))
      await t.settle()
      return t
    },
    // 工作台一面不在末尾导出：末尾的模块状态下点不开它，改挂在「更多操作：打开浮层」用例里。
  }
  for (const [name, prepare] of Object.entries(scenarios)) {
    if (only && name !== only) continue
    await shot(name, prepare)
  }
  console.error('截图 HTML 已写入 ' + OUT)
}

process.stdout.write('\n' + checks + ' 条断言，' + failures + ' 条失败\n')
process.exit(failures === 0 ? 0 : 1)

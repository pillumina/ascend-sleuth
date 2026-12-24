// 统一设置页的布局与子 slot 冒烟：不需要浏览器，不需要真 DSH。
// 验证：单独装 vllm-kb / Async Trace 仍有自己的设置入口；装上面板包后只保留一个
// 「Ascend Sleuth」入口；页内是能力列表（无页签）：默认全收起、点一行原地展开且一次只展开一项、
// 记住上次展开项、只装一个插件时自动展开、状态徽标由子 plugin 通过 onStatus 上报、
// 收起只是隐藏不卸载、聚合页卸载后兜底恢复；已知能力始终列出，插件未装/未加载时保留行并
// 显示状态与补装指引（不渲染开关、不标成未启用），状态查询失败不误报未安装，补装后自动可交互。

import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const ROOT = join(HERE, '..', '..', '..')
const OPEN_KEY = 'ascend-sleuth.settings.open-capability'
const failures = []
let passed = 0
function check(ok, label, detail) {
  if (ok) { passed += 1; console.log('  ok   ' + label); return }
  failures.push(label + (detail ? ' —— ' + detail : ''))
  console.log('  FAIL ' + label + (detail ? ' —— ' + detail : ''))
}

// 展开记忆用 localStorage；Node 没有时给内存实现，并保证每个用例可清空。
const store = new Map()
const memoryStorage = {
  getItem: (key) => (store.has(key) ? store.get(key) : null),
  setItem: (key, value) => { store.set(key, String(value)) },
  removeItem: (key) => { store.delete(key) },
}
try {
  Object.defineProperty(globalThis, 'localStorage', { value: memoryStorage, configurable: true })
} catch (e) { globalThis.localStorage = memoryStorage }

function createSlots() {
  const entries = new Map()
  const declared = new Map([['settings.section', { kind: 'list', scope: 'root' }]])
  const waiters = new Set()
  const subscribers = new Map()
  const emit = (key) => { for (const fn of subscribers.get(key) || []) { try { fn() } catch {} } }
  const notifyWaiters = () => {
    for (const w of [...waiters]) { if (!w.stopped) w.sync() }
  }
  const register = (options, component) => {
    const entry = { options, component, children: Object.keys(options.children || {}) }
    const list = entries.get(options.name) || []
    list.push(entry); entries.set(options.name, list)
    for (const [key, spec] of Object.entries(options.children || {})) {
      if (declared.has(key)) throw new Error('slot already declared: ' + key)
      declared.set(key, { kind: spec.kind, scope: spec.scope })
    }
    emit(options.name)
    if (entry.children.length) notifyWaiters()
    let disposed = false
    return () => {
      if (disposed) return
      disposed = true
      const cur = entries.get(options.name) || []
      const next = cur.filter((x) => x !== entry)
      if (next.length) entries.set(options.name, next); else entries.delete(options.name)
      for (const key of entry.children) { declared.delete(key) }
      emit(options.name)
      if (entry.children.length) notifyWaiters()
    }
  }
  const inject = (key, callback) => {
    const waiter = {
      stopped: false,
      running: false,
      active: null,
      sync() {
        if (this.stopped || this.running) return
        if (declared.has(key)) {
          if (this.active === null) {
            this.running = true
            try {
              const d = callback()
              this.active = typeof d === 'function' ? d : () => {}
            } finally { this.running = false }
          }
        } else if (this.active !== null) {
          const d = this.active; this.active = null; d()
        }
      },
    }
    waiters.add(waiter)
    try { waiter.sync() } catch (e) { waiter.stopped = true; waiters.delete(waiter); throw e }
    return () => {
      if (waiter.stopped) return
      waiter.stopped = true
      waiters.delete(waiter)
      if (waiter.active !== null) { const d = waiter.active; waiter.active = null; d() }
    }
  }
  return {
    inject, register,
    entries: (key) => entries.get(key) || [],
    subscribe(key, fn) {
      if (!subscribers.has(key)) subscribers.set(key, new Set())
      subscribers.get(key).add(fn)
      return () => { subscribers.get(key).delete(fn) }
    },
    declared,
  }
}

function makeReact() {
  const state = new Map()
  const effectDeps = new Map()
  const effectCleanups = new Map()
  const callbackMemo = new Map()
  let scope = 'root'; let idx = 0
  const key = () => scope + '#' + idx++
  const React = {
    createElement(type, props, ...children) {
      if (typeof type === 'function') {
        const prev = scope; scope = type.name || 'anon'
        try { return type(Object.assign({}, props || {}, { children })) }
        finally { scope = prev }
      }
      return { type, props: Object.assign({}, props || {}, { children }), text: typeof children[0] === 'string' ? children[0] : '' }
    },
    useState(initial) {
      const k = key()
      if (!state.has(k)) state.set(k, typeof initial === 'function' ? initial() : initial)
      return [state.get(k), (next) => { state.set(k, typeof next === 'function' ? next(state.get(k)) : next) }]
    },
    useEffect(fn, deps) {
      const k = key()
      const prev = effectDeps.get(k)
      if (prev && Array.isArray(deps) && deps.length === prev.length && deps.every((v, i) => Object.is(v, prev[i]))) return
      const oldCleanup = effectCleanups.get(k)
      if (typeof oldCleanup === 'function') {
        effectCleanups.delete(k)
        try { oldCleanup() } catch (e) {}
      }
      effectDeps.set(k, deps)
      const cleanup = fn()
      if (typeof cleanup === 'function') effectCleanups.set(k, cleanup)
    },
    useCallback(fn, deps) {
      const k = key()
      const prev = callbackMemo.get(k)
      if (prev && Array.isArray(deps) && deps.length === prev.deps.length && deps.every((v, i) => Object.is(v, prev.deps[i]))) return prev.fn
      callbackMemo.set(k, { fn, deps })
      return fn
    },
  }
  return {
    React,
    begin() { idx = 0; scope = 'root' },
    reset() {
      for (const cleanup of effectCleanups.values()) { try { cleanup() } catch (e) {} }
      state.clear(); effectDeps.clear(); effectCleanups.clear(); callbackMemo.clear(); idx = 0; scope = 'root'
    },
  }
}

function walk(node, visit) {
  if (!node || typeof node !== 'object') return
  if (Array.isArray(node)) { for (const c of node) walk(c, visit); return }
  visit(node)
  const children = node.props && node.props.children
  if (Array.isArray(children)) for (const c of children) walk(c, visit)
  else if (children && typeof children === 'object') walk(children, visit)
}

function textOf(node) {
  if (node == null) return ''
  if (typeof node === 'string') return node
  if (Array.isArray(node)) return node.map(textOf).join('')
  if (typeof node === 'object') return textOf(node.props && node.props.children)
  return ''
}

function renderSettings(plugin, slots, rt, renderCalls) {
  renderCalls.length = 0
  const renderSlot = (key, owner, opts) => {
    renderCalls.push({ key, owner, opts })
    return { type: 'SLOT_CONTENT', props: { probe: key }, text: key }
  }
  rt.begin()
  return plugin.component({ renderSlot })
}

const rt = makeReact()
const ReactMock = rt.React
const styles = { insert() { return () => {} } }
const settingsSource = readFileSync(join(HERE, '..', '..', 'sleuth-console', 'settings-client.js'), 'utf8')
function makeSettingsPlugin(hostMock) {
  return new Function('React', 'styles', 'host', settingsSource)(ReactMock, styles, hostMock === undefined ? null : hostMock)
}
const settingsPlugin = makeSettingsPlugin(null)
let settingsModuleSeq = 0
async function loadClient(rel) {
  let entry = null
  global.window = { __ModuleLoader__: { load(value) { entry = value } } }
  // 每个用例用独立查询串重新执行工厂源码，避免 Node ESM 缓存；应用注册不靠模块副作用。
  await import(pathToFileURL(join(ROOT, rel)).href + '?smoke=' + (++settingsModuleSeq))
  return entry.factory((name) => { if (name === 'react') return ReactMock; throw new Error('unexpected ' + name) })
}
function labels(entries) { return entries.map((e) => e.options.label || e.options.id) }
function capsIn(tree) {
  const out = []
  walk(tree, (n) => { if (n.type === 'section' && n.props && n.props.className === 'sse-cap') out.push(n) })
  return out
}
function capById(tree, id) { return capsIn(tree).find((n) => n.props['data-id'] === id) }
function headOf(cap) {
  let out = null
  walk(cap, (n) => { if (n.type === 'button' && n.props && n.props.className === 'sse-cap-head') out = n })
  return out
}
function bodyOf(cap) {
  let out = null
  walk(cap, (n) => { if (n.type === 'div' && n.props && n.props.className === 'sse-cap-body') out = n })
  return out
}
function badgeOf(cap) {
  let out = null
  walk(cap, (n) => {
    if (n.type === 'span' && n.props && n.props.className === 'sse-badge') {
      out = { tone: n.props['data-tone'], text: textOf(n) }
    }
  })
  return out
}
function tabButtons(tree) {
  const out = []
  walk(tree, (n) => { if (n.type === 'button' && n.props && n.props.role === 'tab') out.push(n) })
  return out
}
function switchesIn(tree) {
  const out = []
  walk(tree, (n) => { if (n.type === 'button' && n.props && n.props.role === 'switch') out.push(n) })
  return out
}
function nodeByClass(tree, tag, cls) {
  let out = null
  walk(tree, (n) => { if (n.type === tag && n.props && n.props.className === cls) out = n })
  return out
}
function buttonsWithText(tree, text) {
  const out = []
  walk(tree, (n) => { if (n.type === 'button' && textOf(n).indexOf(text) >= 0) out.push(n) })
  return out
}

console.log('统一设置页冒烟')

// 1) 未安装聚合页：两个插件各自注册兜底设置项
{
  store.clear()
  const slots = createSlots()
  const vllm = await loadClient('dsh-plugins/dsh-sleuth-vllm-kb/client.js')
  const trace = await loadClient('dsh-plugins/dsh-sleuth-trace-offload/client.js')
  const ctx = { slots, inject() {} }
  vllm.apply(ctx); trace.apply(ctx)
  const secs = slots.entries('settings.section')
  check(secs.length === 2, '没有聚合页时两个插件各自注册 settings.section', JSON.stringify(labels(secs)))
  check(labels(secs).join(',') === 'vllm-kb,Async Trace', '兜底入口标签正确', JSON.stringify(labels(secs)))

  // 2) 安装聚合页：两个兜底入口撤销，两个子 slot 出现，只有一个顶层入口
  const agg = settingsPlugin.apply(ctx)
  const after = slots.entries('settings.section')
  check(after.length === 1 && after[0].options.id === 'ascend-sleuth-settings' && after[0].options.label === 'Ascend Sleuth',
    '安装聚合页后只剩一个 Ascend Sleuth 设置入口', JSON.stringify(after.map((e) => e.options)))
  check((after[0].options.children || {})['ascend-sleuth.settings.vllm-kb'] && (after[0].options.children || {})['ascend-sleuth.settings.async-trace'],
    '聚合页声明 vllm-kb 与 async-trace 两个子 slot')
  check(slots.entries('ascend-sleuth.settings.vllm-kb').length === 1 && slots.entries('ascend-sleuth.settings.async-trace').length === 1,
    '两个插件把内容注册到对应的子 slot')

  // 3) 首屏：两行都收起；没有页签；两个子面板都渲染（只是隐藏）
  const calls = []
  let tree = renderSettings(after[0], slots, rt, calls)
  check(tabButtons(tree).length === 0, '页内不再有页签')
  let caps = capsIn(tree)
  check(caps.length === 2 && caps.map((c) => c.props['data-id']).join(',') === 'vllm-kb,async-trace',
    '能力行按固定顺序显示 vllm-kb 与 Async Trace', JSON.stringify(caps.map((c) => c.props['data-id'])))
  check(caps.every((c) => c.props['data-open'] === 'false'), '首次进入两行都收起')
  check(caps.every((c) => bodyOf(c).props.hidden === true), '收起时面板隐藏但仍渲染')
  check(calls.length === 2 && calls.map((c) => c.key).join(',') === 'ascend-sleuth.settings.vllm-kb,ascend-sleuth.settings.async-trace',
    '两个子 slot 都调用了 renderSlot，互不卸载', JSON.stringify(calls.map((c) => c.key)))
  check(calls.every((c) => c.owner.embedded === true), '两个子页都以嵌入模式渲染（不重复大标题）')
  check(calls.every((c) => typeof c.owner.onStatus === 'function'), '聚合页给两个子页都传 onStatus 回调')

  // 4) 子页上报状态：徽标跟着渲染，文案由子页自己决定
  calls[0].owner.onStatus({ tone: 'off', label: '未配置' })
  calls[1].owner.onStatus({ tone: 'ok', label: '已启用 · 完整报告' })
  tree = renderSettings(after[0], slots, rt, calls)
  caps = capsIn(tree)
  check(JSON.stringify(badgeOf(capById(tree, 'vllm-kb'))) === JSON.stringify({ tone: 'off', text: '未配置' }),
    'vllm-kb 的状态徽标显示子页上报的 tone 与文案', JSON.stringify(badgeOf(capById(tree, 'vllm-kb'))))
  check(JSON.stringify(badgeOf(capById(tree, 'async-trace'))) === JSON.stringify({ tone: 'ok', text: '已启用 · 完整报告' }),
    'Async Trace 的状态徽标显示子页上报的 tone 与文案', JSON.stringify(badgeOf(capById(tree, 'async-trace'))))

  // 5) 点一行原地展开；再点另一行切换（一次只开一项）；收起不丢挂载
  headOf(capById(tree, 'async-trace')).props.onClick()
  tree = renderSettings(after[0], slots, rt, calls)
  check(capById(tree, 'async-trace').props['data-open'] === 'true' && bodyOf(capById(tree, 'async-trace')).props.hidden === false,
    '点 Async Trace 后原地展开它')
  check(capById(tree, 'vllm-kb').props['data-open'] === 'false' && bodyOf(capById(tree, 'vllm-kb')).props.hidden === true,
    '展开 Async Trace 时 vllm-kb 收起')
  check(store.get(OPEN_KEY) === 'async-trace', '展开项记入 localStorage', String(store.get(OPEN_KEY)))
  check(calls.length === 2, '展开时两个面板仍然都挂载（保留未保存的编辑）', String(calls.length))
  check(badgeOf(capById(tree, 'vllm-kb')).text === '未配置', '切换展开项不会丢状态徽标')

  headOf(capById(tree, 'vllm-kb')).props.onClick()
  tree = renderSettings(after[0], slots, rt, calls)
  check(capById(tree, 'vllm-kb').props['data-open'] === 'true' && capById(tree, 'async-trace').props['data-open'] === 'false',
    '点 vllm-kb 后切换为只展开它')
  check(store.get(OPEN_KEY) === 'vllm-kb', '切换后记住新的展开项')
  check(headOf(capById(tree, 'vllm-kb')).props['aria-expanded'] === 'true'
    && headOf(capById(tree, 'async-trace')).props['aria-expanded'] === 'false', 'aria-expanded 与展开状态一致')

  headOf(capById(tree, 'vllm-kb')).props.onClick()
  tree = renderSettings(after[0], slots, rt, calls)
  check(capsIn(tree).every((c) => c.props['data-open'] === 'false'), '再点当前展开项后全部收起')
  check(store.has(OPEN_KEY) === false, '全部收起后清掉展开记忆')
  check(calls.length === 2, '全部收起时两个面板仍挂载')
  check(badgeOf(capById(tree, 'vllm-kb')).text === '未配置', '全部收起后状态徽标仍在')

  // 6) 重新进入：恢复上次展开项
  store.set(OPEN_KEY, 'async-trace')
  rt.reset()
  tree = renderSettings(after[0], slots, rt, calls)
  check(capById(tree, 'async-trace').props['data-open'] === 'true' && capById(tree, 'vllm-kb').props['data-open'] === 'false',
    '重新进入时恢复上次展开的 Async Trace')

  // 7) 卸载聚合页：兜底恢复，子 slot 消失
  agg()
  const restored = slots.entries('settings.section')
  check(restored.length === 2 && labels(restored).join(',') === 'vllm-kb,Async Trace', '聚合页卸载后两个兜底入口恢复', JSON.stringify(labels(restored)))
  check(slots.entries('ascend-sleuth.settings.vllm-kb').length === 0 && slots.entries('ascend-sleuth.settings.async-trace').length === 0,
    '聚合页卸载后子 slot 贡献被清理')
}

// 8) 只装 Async Trace：两行都列出、已装的自动展开、未装的行给出提示；手动收起后保持收起
{
  store.clear()
  rt.reset()
  const slots = createSlots()
  const trace = await loadClient('dsh-plugins/dsh-sleuth-trace-offload/client.js')
  const ctx = { slots, inject() {} }
  trace.apply(ctx)
  const agg = settingsPlugin.apply(ctx)
  const entry = slots.entries('settings.section')[0]
  const calls = []
  let tree = renderSettings(entry, slots, rt, calls)
  let caps = capsIn(tree)
  check(caps.length === 2 && caps.map((c) => c.props['data-id']).join(',') === 'vllm-kb,async-trace',
    '只装 Async Trace 时仍列出全部已知能力', JSON.stringify(caps.map((c) => c.props['data-id'])))
  check(capById(tree, 'async-trace').props['data-open'] === 'true'
    && bodyOf(capById(tree, 'async-trace')).props.hidden === false, '只装一个插件时自动展开它')
  check(capById(tree, 'vllm-kb').props['data-state'] === 'unknown'
    && !textOf(capById(tree, 'vllm-kb')).includes('未安装'), '查询不到插件状态时未装的那行不冒充未安装')
  check(calls.length === 1 && calls[0].key === 'ascend-sleuth.settings.async-trace', '没有 vllm-kb 时不渲染空面板')
  headOf(capById(tree, 'async-trace')).props.onClick()
  tree = renderSettings(entry, slots, rt, calls)
  check(capById(tree, 'async-trace').props['data-open'] === 'false', '单项时手动收起后保持收起（不被重新展开）')
  rt.reset()
  tree = renderSettings(entry, slots, rt, calls)
  check(capById(tree, 'async-trace').props['data-open'] === 'true', '单项重新进入仍自动展开')
  agg()
}

// 9) 子插件把概览状态报给聚合页：用 mock fetch 驱动真实的两个 client，
// 只验证状态文案与 tone（页面上的徽标渲染已在上面用 onStatus 覆盖）。
const realFetch = globalThis.fetch
function mockFetch(routes) {
  globalThis.fetch = async (url) => {
    const u = String(url)
    const hit = routes.find(([prefix]) => u.indexOf(prefix) === 0)
    if (!hit) throw new Error('unexpected fetch ' + u)
    const payload = typeof hit[1] === 'function' ? hit[1]() : hit[1]
    if (payload instanceof Error) throw payload
    return { ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(payload)) }
  }
}
async function flush() {
  for (let i = 0; i < 4; i++) await Promise.resolve()
  await new Promise((resolve) => setTimeout(resolve, 0))
}
const traceStatusPayload = {
  ok: true,
  mainRoot: '/tmp/ascend-sleuth',
  config: { enabled: true, report: 'full', provider: '', model: '', python: '', maxReportAttempts: 3, reportBackoffMs: 250 },
  capabilities: {},
  stats: {},
  sessions: [],
  activeSubagents: [],
  activityLog: [],
}
async function mountTraceStatus(config) {
  rt.reset()
  const slots = createSlots()
  const trace = await loadClient('dsh-plugins/dsh-sleuth-trace-offload/client.js')
  const ctx = { slots, inject() {} }
  trace.apply(ctx)
  settingsPlugin.apply(ctx)
  mockFetch([['/trace-offload/api/status', Object.assign({}, traceStatusPayload, { config })]])
  const entry = slots.entries('ascend-sleuth.settings.async-trace')[0]
  const seen = []
  rt.begin()
  ReactMock.createElement(entry.component, { onStatus: (s) => seen.push(s) })
  await flush()
  rt.begin()
  ReactMock.createElement(entry.component, { onStatus: (s) => seen.push(s) })
  return seen[seen.length - 1] || null
}

console.log('\n子插件状态上报')
{
  const full = { enabled: true, report: 'full', provider: '', model: '', python: '', maxReportAttempts: 3, reportBackoffMs: 250 }
  let st = await mountTraceStatus(full)
  check(st && st.tone === 'ok' && st.label === '已启用 · 完整报告', 'Async Trace 开启 + 完整报告 → ok / 已启用 · 完整报告', JSON.stringify(st))
  st = await mountTraceStatus(Object.assign({}, full, { report: 'off' }))
  check(st && st.tone === 'ok' && st.label === '已启用 · 轻量档', 'Async Trace 开启 + 轻量档 → ok / 已启用 · 轻量档', JSON.stringify(st))
  st = await mountTraceStatus(Object.assign({}, full, { enabled: false }))
  check(st && st.tone === 'off' && st.label === '未启用', 'Async Trace 关闭 → off / 未启用', JSON.stringify(st))
  rt.reset()
}

const vllmBase = { endpoints: [], active: '', probe_timeout_ms: 1000, probe_ttl_ms: 30000, request_timeout_ms: 15000 }
const vllmActive = Object.assign({}, vllmBase, {
  endpoints: [{ id: 'ep-1', label: '内网知识库', base_url: 'http://10.0.0.8:8000' }],
  active: 'ep-1',
})
async function mountVllmStatus(config, tools, mutate) {
  rt.reset()
  const slots = createSlots()
  const vllm = await loadClient('dsh-plugins/dsh-sleuth-vllm-kb/client.js')
  const ctx = { slots, inject() {} }
  vllm.apply(ctx)
  settingsPlugin.apply(ctx)
  mockFetch([['/vllm-kb/api/config', Object.assign({ config }, tools === undefined ? {} : { tools })]])
  const entry = slots.entries('ascend-sleuth.settings.vllm-kb')[0]
  const seen = []
  rt.begin()
  let tree = ReactMock.createElement(entry.component, { onStatus: (s) => seen.push(s) })
  await flush()
  rt.begin()
  tree = ReactMock.createElement(entry.component, { onStatus: (s) => seen.push(s) })
  if (typeof mutate === 'function') {
    mutate(tree)
    rt.begin()
    tree = ReactMock.createElement(entry.component, { onStatus: (s) => seen.push(s) })
    await flush()
    rt.begin()
    ReactMock.createElement(entry.component, { onStatus: (s) => seen.push(s) })
  }
  return seen[seen.length - 1] || null
}

{
  let st = await mountVllmStatus(vllmBase, { retrieval: false, ocr: false })
  check(st && st.tone === 'off' && st.label === '未配置', 'vllm-kb 无生效端点 → off / 未配置', JSON.stringify(st))
  st = await mountVllmStatus(vllmActive, { retrieval: true, ocr: false })
  check(st && st.tone === 'ok' && st.label === '可用', 'vllm-kb 有生效端点 + 检索工具行开着 → ok / 可用', JSON.stringify(st))
  st = await mountVllmStatus(vllmActive, { retrieval: false, ocr: true })
  check(st && st.tone === 'ok' && st.label === '仅截图转文字', 'vllm-kb 只有 OCR 行开着 → ok / 仅截图转文字', JSON.stringify(st))
  st = await mountVllmStatus(vllmActive, { retrieval: false, ocr: false })
  check(st && st.tone === 'off' && st.label === '未启用 · 工具行关闭', 'vllm-kb 两个工具行都关着 → off / 未启用 · 工具行关闭', JSON.stringify(st))
  st = await mountVllmStatus(Object.assign({}, vllmActive, { active: 'ep-missing' }), { retrieval: true, ocr: false })
  check(st && st.tone === 'off' && st.label === '未配置', 'vllm-kb 的 active 指向不存在的端点 → off / 未配置', JSON.stringify(st))
  st = await mountVllmStatus(vllmActive, { retrieval: true, ocr: false }, (tree) => {
    let urlInput = null
    walk(tree, (n) => {
      if (n.type === 'input' && n.props && n.props.value === 'http://10.0.0.8:8000') urlInput = n
    })
    if (urlInput === null) throw new Error('没找到 base_url 输入框')
    urlInput.props.onChange({ target: { value: '' } })
  })
  check(st && st.tone === 'ok' && st.label === '可用', 'vllm-kb 改了尚未保存的草稿，概览状态仍按已保存配置（可用）', JSON.stringify(st))
  st = await mountVllmStatus(vllmActive, undefined)
  check(st && st.tone === 'warn' && st.label === '状态未知', 'vllm-kb 读不到工具行时 → warn / 状态未知（不冒充关闭）', JSON.stringify(st))
  rt.reset()
}

console.log('\n设置页的已知能力与插件缺失提示')
async function mountMissingTrace(options) {
  store.clear()
  rt.reset()
  const slots = createSlots()
  const vllm = await loadClient('dsh-plugins/dsh-sleuth-vllm-kb/client.js')
  const ctx = { slots, inject() {} }
  vllm.apply(ctx)
  const opts = options || {}
  const baseStatus = {
    ok: true, state: 'ok', profile: 'desktop', channel: 'cli',
    total: 7, ready: 1, pending_count: 1, summary: '1/7 已就绪，1 个待装', can_apply: true,
    packages: [
      { name: 'dsh-sleuth-vllm-kb', state: 'keep', kind: 'link', text: 'dsh-sleuth-vllm-kb：link 安装（指向本仓）' },
      { name: 'dsh-sleuth-trace-offload', state: 'install', kind: '未登记', text: 'dsh-sleuth-trace-offload：未装' },
    ],
    restart_pending: { active: false, packages: [] },
  }
  const status = JSON.parse(JSON.stringify(opts.status || baseStatus))
  if (opts.patch) {
    const patch = opts.patch(status)
    if (patch) Object.assign(status, patch)
  }
  const updatedStatus = JSON.parse(JSON.stringify(baseStatus))
  updatedStatus.pending_count = 0
  updatedStatus.summary = '7/7 已就绪，全部最新'
  updatedStatus.packages[1] = { name: 'dsh-sleuth-trace-offload', state: 'keep', kind: 'link', text: 'dsh-sleuth-trace-offload：link 安装（指向本仓）' }
  const hostCalls = []
  const hostMock = {
    call(endpoint, args) {
      hostCalls.push({ endpoint, args })
      if (endpoint === 'ascend-plugins-status') {
        if (opts.statusError) return Promise.reject(new Error(opts.statusError))
        return Promise.resolve(JSON.parse(JSON.stringify(status)))
      }
      if (endpoint === 'ascend-plugins-apply') {
        return Promise.resolve({
          ok: true, state: 'done', message: '已完成；刷新页面即可生效。',
          status: JSON.parse(JSON.stringify(updatedStatus)),
        })
      }
      return Promise.reject(new Error('unexpected ' + endpoint))
    },
  }
  const agg = makeSettingsPlugin(hostMock).apply(ctx)
  const entry = slots.entries('settings.section')[0]
  const calls = []
  let tree = renderSettings(entry, slots, rt, calls)
  await flush()
  tree = renderSettings(entry, slots, rt, calls)
  return { tree, slots, ctx, entry, calls, agg, hostCalls }
}

{
  const mounted = await mountMissingTrace()
  let tree = mounted.tree
  let caps = capsIn(tree)
  check(caps.length === 2 && caps.map((c) => c.props['data-id']).join(',') === 'vllm-kb,async-trace',
    '只装 vllm-kb 时设置页仍列出 Async Trace 行', JSON.stringify(caps.map((c) => c.props['data-id'])))
  let traceCap = capById(tree, 'async-trace')
  check(traceCap.props['data-state'] === 'missing', '插件状态 install → 未安装', String(traceCap.props['data-state']))
  check(JSON.stringify(badgeOf(traceCap)) === JSON.stringify({ tone: 'warn', text: '未安装' }),
    '未安装行显示「未安装」徽标', JSON.stringify(badgeOf(traceCap)))
  check(textOf(traceCap).includes('诊断报告异步生成'), 'Async Trace 行带“诊断报告异步生成”说明')
  check(textOf(traceCap).includes('知识库') && textOf(traceCap).includes('安装/更新 DSH 插件'),
    '未安装行给出知识库页与安装/更新 DSH 插件的补装指引')
  check(!textOf(traceCap).includes('未启用'), '未安装行不标成「未启用」')
  check(switchesIn(traceCap).length === 0, '未安装行不渲染开关')
  check(mounted.calls.length === 1 && mounted.calls[0].key === 'ascend-sleuth.settings.vllm-kb',
    '未安装的 Async Trace 不渲染配置面板', JSON.stringify(mounted.calls.map((c) => c.key)))
  const notice = nodeByClass(tree, 'div', 'sse-notice')
  check(notice !== null && textOf(notice).includes('默认 DSH 插件未补齐')
    && textOf(notice).includes('1/7 已就绪'), '设置页顶部提示默认 DSH 插件未补齐', notice ? textOf(notice) : 'none')
  const applyButtons = notice ? buttonsWithText(notice, '安装/更新 DSH 插件') : []
  check(applyButtons.length === 1, '顶部提示提供安装/更新入口')

  applyButtons[0].props.onClick()
  await flush()
  tree = renderSettings(mounted.entry, mounted.slots, rt, mounted.calls)
  check(mounted.hostCalls.some((c) => c.endpoint === 'ascend-plugins-apply'),
    '点击安装/更新后调用宿主插件安装端点', JSON.stringify(mounted.hostCalls.map((c) => c.endpoint)))
  check(textOf(tree).includes('已完成；刷新页面即可生效。'), '安装结果提示显示在设置页')

  // 补装后刷新/热加载：子插件注册进声明的子 slot，同一行自动转为可配置
  const trace = await loadClient('dsh-plugins/dsh-sleuth-trace-offload/client.js')
  trace.apply(mounted.ctx)
  await flush()
  tree = renderSettings(mounted.entry, mounted.slots, rt, mounted.calls)
  traceCap = capById(tree, 'async-trace')
  check(traceCap.props['data-state'] === 'ready' && headOf(traceCap) !== null,
    '插件加载后 Async Trace 行自动转为可交互', String(traceCap.props['data-state']))
  check(mounted.calls.some((c) => c.key === 'ascend-sleuth.settings.async-trace'),
    '插件加载后渲染对应的配置面板')
  check(!textOf(traceCap).includes('未安装'), '插件加载后不再显示未安装提示')
  mounted.agg()
}

{
  const mounted = await mountMissingTrace({ statusError: '端点不可达' })
  const tree = mounted.tree
  const traceCap = capById(tree, 'async-trace')
  check(traceCap !== null && traceCap.props['data-state'] === 'unknown',
    '插件状态查询失败 → 状态未知', traceCap ? String(traceCap.props['data-state']) : 'none')
  check(JSON.stringify(badgeOf(traceCap)) === JSON.stringify({ tone: 'warn', text: '状态未知' }),
    '查询失败时不显示「未安装」或「未启用」徽标', JSON.stringify(badgeOf(traceCap)))
  const txt = textOf(traceCap)
  check(!txt.includes('未安装') && !txt.includes('未启用'), '查询失败时页面文字也不误报未安装/未启用', txt)
  check(txt.includes('知识库') && txt.includes('scripts/install.py'), '查询失败时给出可核对的补装指引')
  check(switchesIn(traceCap).length === 0, '状态未知时不渲染开关')
  const notice = nodeByClass(tree, 'div', 'sse-notice')
  check(notice !== null && textOf(notice).includes('无法确认默认 DSH 插件是否齐全'),
    '状态查询失败时顶部提示无法确认，不冒充缺失', notice ? textOf(notice) : 'none')
  mounted.agg()
}

{
  let mounted = await mountMissingTrace({
    patch: (status) => {
      status.pending_count = 0
      status.summary = '1/7 已就绪，全部最新'
      status.packages[1] = { name: 'dsh-sleuth-trace-offload', state: 'keep', kind: 'link', text: '已安装' }
    },
  })
  let traceCap = capById(mounted.tree, 'async-trace')
  check(traceCap.props['data-state'] === 'not-loaded' && badgeOf(traceCap).text === '已安装 · 未加载',
    '已安装但未加载 → 明确提示刷新/重启', JSON.stringify(badgeOf(traceCap)))
  mounted.agg()

  mounted = await mountMissingTrace({
    patch: (status) => {
      status.pending_count = 0
      status.summary = '1/7 已就绪，全部最新'
      status.packages[1] = { name: 'dsh-sleuth-trace-offload', state: 'keep', kind: 'link', text: '已安装' }
      status.restart_pending = { active: true, packages: ['dsh-sleuth-trace-offload'], written_at_ms: 1,
        message: '已安装或更新 1 个插件，需完全退出并重开 DSH Desktop 生效：dsh-sleuth-trace-offload' }
    },
  })
  traceCap = capById(mounted.tree, 'async-trace')
  check(traceCap.props['data-state'] === 'restart' && badgeOf(traceCap).text === '已安装 · 待重启',
    '已安装待重启 → 显示「已安装 · 待重启」', JSON.stringify(badgeOf(traceCap)))
  mounted.agg()

  mounted = await mountMissingTrace({
    patch: (status) => {
      status.packages[1] = { name: 'dsh-sleuth-trace-offload', state: 'sync', kind: '快速', text: '版本落后' }
    },
  })
  traceCap = capById(mounted.tree, 'async-trace')
  check(traceCap.props['data-state'] === 'outdated' && badgeOf(traceCap).text === '版本落后',
    '已安装但版本落后 → 显示「版本落后」', JSON.stringify(badgeOf(traceCap)))
  mounted.agg()
  rt.reset()
}

globalThis.fetch = realFetch

console.log('\n通过 ' + passed + ' 条，失败 ' + failures.length + ' 条')
if (failures.length) { for (const f of failures) console.error('FAIL ' + f); process.exit(1) }
console.log('统一设置页冒烟通过')

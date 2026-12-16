// 统一设置页的布局与子 slot 冒烟：不需要浏览器，不需要真 DSH。
// 验证：单独装 vllm-kb / Async Trace 仍有自己的设置入口；装上面板包后只保留一个
// 「Ascend Sleuth」入口，两个页签按是否安装出现，切换不丢内容，聚合页卸载后兜底恢复。

import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const ROOT = join(HERE, '..', '..', '..')
const failures = []
let passed = 0
function check(ok, label, detail) {
  if (ok) { passed += 1; console.log('  ok   ' + label); return }
  failures.push(label + (detail ? ' —— ' + detail : ''))
  console.log('  FAIL ' + label + (detail ? ' —— ' + detail : ''))
}

function createSlots() {
  const entries = new Map()
  const declared = new Map([['settings.section', { kind: 'list', scope: 'root' }]])
  const waiters = new Set()
  const subscribers = new Map()
  let seq = 0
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
      effectDeps.set(k, deps)
      fn()
    },
  }
  return {
    React,
    begin() { idx = 0; scope = 'root' },
    reset() { state.clear(); effectDeps.clear(); idx = 0; scope = 'root' },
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

function renderSettings(plugin, slots, rt, renderCalls) {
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
const settingsPlugin = new Function('React', 'styles', settingsSource)(ReactMock, styles)
let settingsModuleSeq = 0
async function loadClient(rel) {
  let entry = null
  global.window = { __ModuleLoader__: { load(value) { entry = value } } }
  // 每个用例用独立查询串重新执行工厂源码，避免 Node ESM 缓存；应用注册不靠模块副作用。
  await import(pathToFileURL(join(ROOT, rel)).href + '?smoke=' + (++settingsModuleSeq))
  return entry.factory((name) => { if (name === 'react') return ReactMock; throw new Error('unexpected ' + name) })
}
function labels(entries) { return entries.map((e) => e.options.label || e.options.id) }
function tabsIn(tree) {
  const out = []
  walk(tree, (n) => { if (n.type === 'button' && n.props && n.props.role === 'tab') out.push(n.text || (n.props.children && n.props.children[0])) })
  return out
}
function panelsIn(tree) {
  const out = []
  walk(tree, (n) => { if (n.type === 'div' && n.props && n.props.role === 'tabpanel') out.push(n.props) })
  return out
}

console.log('统一设置页冒烟')

// 1) 未安装聚合页：两个插件各自注册兜底设置项
{
  const slots = createSlots()
  const vllm = await loadClient('dsh-plugins/dsh-sleuth-vllm-kb/client.js')
  const trace = await loadClient('dsh-plugins/dsh-sleuth-trace-offload/client.js')
  const ctx = { slots, inject() {} }
  vllm.apply(ctx); trace.apply(ctx)
  const secs = slots.entries('settings.section')
  check(secs.length === 2, '没有聚合页时两个插件各自注册 settings.section', JSON.stringify(labels(secs)))
  check(labels(secs).join(',') === 'vllm-kb,Async Trace', '兜底入口标签正确（Async Trace 已取代 Trace 外置）', JSON.stringify(labels(secs)))

  // 2) 安装聚合页：两个兜底入口撤销，两个子 slot 出现，只有一个顶层入口
  const agg = settingsPlugin.apply(ctx)
  const after = slots.entries('settings.section')
  check(after.length === 1 && after[0].options.id === 'ascend-sleuth-settings' && after[0].options.label === 'Ascend Sleuth',
    '安装聚合页后只剩一个 Ascend Sleuth 设置入口', JSON.stringify(after.map((e) => e.options)))
  check((after[0].options.children || {})['ascend-sleuth.settings.vllm-kb'] && (after[0].options.children || {})['ascend-sleuth.settings.async-trace'],
    '聚合页声明 vllm-kb 与 async-trace 两个子 slot')
  check(slots.entries('ascend-sleuth.settings.vllm-kb').length === 1 && slots.entries('ascend-sleuth.settings.async-trace').length === 1,
    '两个插件把内容注册到对应的子 slot')
  // 3) 渲染：标签、隐藏态、嵌入标记
  const calls = []
  let tree = renderSettings(after[0], slots, rt, calls)
  check(tabsIn(tree).join(',') === 'vllm-kb,Async Trace', '页签按约定显示 vllm-kb 与 Async Trace', JSON.stringify(tabsIn(tree)))
  const p1 = panelsIn(tree)
  check(p1.length === 2 && p1[0].hidden === false && p1[1].hidden === true, '默认显示 vllm-kb，Async Trace 隐藏但保持挂载', JSON.stringify(p1.map((p) => !!p.hidden)))
  check(calls.every((c) => c.owner && c.owner.embedded === true), '两个子页都以嵌入模式渲染（不重复大标题）')
  // 切换页签：调用按钮的 onClick 后再渲染（同一 ReactMock 实例保存 state）
  const traceTab = (() => { let found = null; walk(tree, (n) => { if (n.type === 'button' && n.props && n.props.role === 'tab' && (n.text === 'Async Trace')) found = n }); return found })()
  if (traceTab && typeof traceTab.props.onClick === 'function') traceTab.props.onClick()
  tree = renderSettings(after[0], slots, rt, calls)
  const p2 = panelsIn(tree)
  check(p2.length === 2 && p2[0].hidden === true && p2[1].hidden === false, '切到 Async Trace 后面板显示态正确')
  // 4) 卸载聚合页：兜底恢复，子 slot 消失
  agg()
  const restored = slots.entries('settings.section')
  check(restored.length === 2 && labels(restored).join(',') === 'vllm-kb,Async Trace', '聚合页卸载后两个兜底入口恢复', JSON.stringify(labels(restored)))
  check(slots.entries('ascend-sleuth.settings.vllm-kb').length === 0 && slots.entries('ascend-sleuth.settings.async-trace').length === 0,
    '聚合页卸载后子 slot 贡献被清理')
}

// 5) 只装 Async Trace：只有一个页签，不出现空的 vllm-kb
{
  rt.reset()
  const slots = createSlots()
  const trace = await loadClient('dsh-plugins/dsh-sleuth-trace-offload/client.js')
  const ctx = { slots, inject() {} }
  trace.apply(ctx)
  const agg = settingsPlugin.apply(ctx)
  const entry = slots.entries('settings.section')[0]
  const calls = []
  const tree = renderSettings(entry, slots, rt, calls)
  check(tabsIn(tree).join(',') === 'Async Trace', '只装 Async Trace 时只显示一个页签', JSON.stringify(tabsIn(tree)))
  check(calls.length === 1 && calls[0].key === 'ascend-sleuth.settings.async-trace', '没有 vllm-kb 时不渲染空面板')
  agg()
}

console.log('\n通过 ' + passed + ' 条，失败 ' + failures.length + ' 条')
if (failures.length) { for (const f of failures) console.error('FAIL ' + f); process.exit(1) }
console.log('统一设置页冒烟通过')

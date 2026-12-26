// 知识库 tab 冒烟（开发用，不进安装产物）：不启浏览器，用最小 React 替身把整页的
// 知识库子页跑一遍，再用假 cordis ctx 装起 lib/index.js 直接发 RPC。
//
// 跑法：node dsh-plugins/dsh-sleuth-panels/test/knowledge-tab-smoke.mjs
//
// 它证明不了真实页面的排版与点击：
//   客户端：加载中（结构先出、读数占位、重读期间锁动作）/ 默认态 / 落后态 / 开关关闭 / 空态（无远端）/ 失败态（超时、非检出、
//           脚本缺失、远端列表读不到）/ 离线授权与已关闭 / 从未核对 / 未拉取 / 合并结果三种 /
//           保存与同步发出的 RPC 与参数 / 有未保存改动时的按钮态；
//   宿主半：三条 ascend-kb-sync-* 端点的 JSON 形状（对齐 scripts/kb_sync.py 与
//           scripts/pr_status.py 的真实输出）、失败分类、缺脚本与缺配置的降级。
// 真机渲染仍要人看。

import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const ROOT = join(HERE, '..')
const CLIENT_URL = pathToFileURL(join(ROOT, 'lib', 'client.js')).href
const HOST_URL = pathToFileURL(join(ROOT, 'lib', 'index.js')).href
const CHANNEL = '/ascend-sleuth-panels'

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

// ── 最小 React 替身 ─────────────────────────────────────────────────────────
// 与 scripts/panel_render_check.js 的 mock 同一套约定：组件函数被 createElement 直接调用，
// hooks 按调用位置存在全局槽里（够跑"首屏 → 取数 → 数据态"这一条路径，不是 React 语义）。
function makeRuntime() {
  let hookIdx = 0
  let hookScope = 'root'
  const hookScopeSeen = new Set()
  const hookState = []
  const depState = []
  const hookKey = () => hookScope + '#' + hookIdx
  const hookKeyBySlot = []
  let effectQueue = []
  let dirty = false

  const React = {
    createElement(type, props, ...children) {
      if (typeof type === 'function') {
        const merged = Object.assign({}, props || {})
        if (children.length === 1) merged.children = children[0]
        else if (children.length > 1) merged.children = children
        // hook 槽按「组件身份 + 调用序」命名空间化：同一次 render 里混排两个组件
        // （如案例 ↔ 先验知识跳转链）不再互相错位。真 React 语义仍不模拟——
        // 组件重入（同一组件在同一 render 链里第二次出现）会各自重新初始化 state。
        const prevScope = hookScope
        hookScope = type.name || ('anon-' + hookScopeSeen.size)
        if (!hookScopeSeen.has(hookScope)) { hookIdx = 0; hookScopeSeen.add(hookScope) }
        else if (prevScope !== hookScope) { hookIdx = 0 }
        try {
          return type(merged)
        } finally { hookScope = prevScope }
      }
      return { $$el: true, type, props: Object.assign({}, props || {}, {
        children: children.length === 1 ? children[0] : children,
      }) }
    },
    Fragment: 'Fragment',
    memo: (component) => component,
    useState(initial) {
      const k = hookKey()
      hookIdx++
      if (!(k in hookState)) hookState[k] = typeof initial === 'function' ? initial() : initial
      return [hookState[k], (next) => {
        hookState[k] = typeof next === 'function' ? next(hookState[k]) : next
        dirty = true
      }]
    },
    useEffect(fn, deps) {
      const k = hookKey()
      hookIdx++
      const prev = depState[k]
      const same = prev && Array.isArray(deps) && deps.length === prev.length
        && deps.every((d, j) => Object.is(d, prev[j]))
      if (same) return
      depState[k] = deps
      effectQueue.push(fn)
    },
    useCallback(fn, deps) {
      const k = hookKey()
      hookIdx++
      const prev = depState[k]
      if (prev && prev.fn && Array.isArray(deps) && deps.length === prev.deps.length
        && deps.every((d, k) => Object.is(d, prev.deps[k]))) return prev.fn
      depState[k] = { fn, deps }
      return fn
    },
  }

  const tick = () => new Promise((resolve) => setImmediate(resolve))

  async function render(component, props, rounds = 10) {
    let tree = null
    for (let r = 0; r < rounds; r++) {
      hookIdx = 0
      effectQueue = []
      dirty = false
      tree = component(props)
      const queue = effectQueue.slice()
      for (const fn of queue) fn()
      await tick()
      await tick()
      if (queue.length === 0 && !dirty) break
    }
    // 最后一轮只渲染、不跑 effect：把最后一次 setState 落进树里。
    hookIdx = 0
    effectQueue = []
    tree = component(props)
    return tree
  }

  return { React, render }
}

function walk(node, visit) {
  if (node === null || node === undefined || typeof node !== 'object') return
  if (Array.isArray(node)) { node.forEach(n => walk(n, visit)); return }
  if (node.$$el) {
    visit(node)
    walk(node.props.children, visit)
  }
}
function textOf(node) {
  const out = []
  const push = (n) => {
    if (n === null || n === undefined || n === false || n === true) return
    if (Array.isArray(n)) { n.forEach(push); return }
    if (typeof n === 'string' || typeof n === 'number') { out.push(String(n)); return }
    if (n.$$el) push(n.props.children)
  }
  push(node)
  return out.join('\n')
}
function collectButtons(tree) {
  const out = []
  walk(tree, el => { if (el.type === 'button') out.push(el) })
  return out
}
function findButton(tree, needle) {
  return collectButtons(tree).filter(el => typeof el.props.onClick === 'function'
    && textOf(el).indexOf(needle) >= 0)[0] || null
}
function clickButton(tree, needle) {
  const hit = findButton(tree, needle)
  if (!hit) throw new Error('点不到「' + needle + '」；可点的有：'
    + JSON.stringify(collectButtons(tree).map(b => textOf(b).slice(0, 20))))
  hit.props.onClick({ preventDefault() {}, stopPropagation() {} })
}
// 条目视图的列表行是 div[role=button]（不是 <button>，里面还有徽标行）：按 className + 文本找。
function clickItem(tree, needle) {
  const hits = []
  walk(tree, el => {
    if (el.$$el && typeof el.props.className === 'string'
      && el.props.className.indexOf('sleu-kb-item') >= 0
      && typeof el.props.onClick === 'function' && textOf(el).indexOf(needle) >= 0) hits.push(el)
  })
  const hit = hits[0]
  if (!hit) throw new Error('点不到条目「' + needle + '」')
  hit.props.onClick({ preventDefault() {}, stopPropagation() {} })
}
function switchesOf(tree) {
  const out = []
  walk(tree, el => { if (el.type === 'button' && el.props.role === 'switch') out.push(el) })
  return out
}
function switchByLabel(tree, label) {
  return switchesOf(tree).filter(el => el.props['aria-label'] === label)[0] || null
}
function selectByLabel(tree, label) {
  return selectsOf(tree).filter(el => el.props['aria-label'] === label)[0] || null
}
function optionsOf(tree) {
  const out = []
  walk(tree, el => { if (el.type === 'option') out.push(textOf(el)) })
  return out
}
function selectsOf(tree) {
  const out = []
  walk(tree, el => { if (el.type === 'select') out.push(el) })
  return out
}
function findByProp(tree, prop, value) {
  let hit = null
  walk(tree, el => { if (el.props && String(el.props[prop]) === value) hit = el })
  return hit
}
function hasClass(tree, cls) {
  let hit = false
  walk(tree, el => {
    if (el.props && typeof el.props.className === 'string' && el.props.className.split(/\s+/).includes(cls)) hit = true
  })
  return hit
}
function countClass(tree, cls) {
  let n = 0
  walk(tree, el => {
    if (el.props && typeof el.props.className === 'string' && el.props.className.split(/\s+/).includes(cls)) n += 1
  })
  return n
}
// 提示条按版面顺序取：两条同屏时要能断言谁在上、谁带动作。
function bannersOf(tree) {
  const out = []
  walk(tree, el => {
    if (el.props && typeof el.props.className === 'string' && el.props.className.split(/\s+/).includes('sleu-kb-banner')) {
      out.push({ key: el.props.key, cls: el.props.className, text: textOf(el) })
    }
  })
  return out
}

// ── 客户端：装配整页并渲染知识库子页 ────────────────────────────────────────
const styleTags = []
const moduleDefs = []
globalThis.window = {
  __ModuleLoader__: { load: (def) => moduleDefs.push(def) },
  matchMedia: undefined,
}
globalThis.document = {
  createElement: () => ({ dataset: {}, style: {}, textContent: '', remove() {}, setAttribute() {} }),
  head: { append(tag) { styleTags.push(tag) } },
  body: { appendChild() {}, removeChild() {} },
  execCommand: () => true,
  addEventListener() {},
  removeEventListener() {},
  getElementById: () => null,
  querySelector: () => null,
}

let importSeq = 0

async function bootClient(handlers) {
  const runtime = makeRuntime()
  const registrations = []
  const calls = []
  const slots = {
    inject(name, factory) { factory(); return () => {} },
    register(options, component) { registrations.push({ options, component }); return () => {} },
  }
  const connection = {
    rpc: {
      call(channel, endpoint, payload) {
        calls.push({ channel, endpoint, payload })
        const fn = handlers[endpoint]
        return Promise.resolve({ ok: true, value: fn ? fn(payload) : { ok: true } })
      },
    },
  }
  const sessions = {
    get: () => ({ header: { cwd: ROOT } }),
    list: () => [{ header: { cwd: ROOT } }],
  }
  const ctx = {
    get(name) {
      if (name === 'slots') return slots
      if (name === 'styles') return { insert: () => () => {} }
      if (name === 'connection') return connection
      if (name === 'sessions') return sessions
      return undefined
    },
    effect(fn) { const d = fn(); return typeof d === 'function' ? d : () => {} },
    inject(deps, callback) { return callback(ctx) },
    on() { return () => {} },
  }

  await import(CLIENT_URL + '?case=' + (importSeq += 1))
  const def = moduleDefs[moduleDefs.length - 1]
  const mod = def.factory((name) => {
    if (name === 'react') return runtime.React
    throw new Error('不知名的模块：' + name)
  })
  mod.apply(ctx)
  const main = registrations.filter(r => r.options && r.options.name === 'main')[0]
  if (!main) throw new Error('整页没注册 main 席位')
  return { runtime, main, calls }
}

const minutesAgo = (n) => new Date(Date.now() - n * 60000).toISOString()
const SETTINGS_SHA = 'a'.repeat(64)

// 读端形状对齐 `scripts/kb_sync.py --show --json` + `scripts/pr_status.py --json` +
// `scripts/pr_status.py --list-targets --json`：面板把三段合进一条 RPC 的返回。
function showPayload(over) {
  const base = {
    ok: true,
    cwd: '/repo',
    config_path: '.local/settings.json',
    settings_sha256: SETTINGS_SHA,
    settings: { ok: true, data: {
      config: 'file', problem: '', path: '.local/settings.json', sha256: SETTINGS_SHA,
      sync: { remote: 'origin', branch: 'main', enabled: true, auto_merge: true, check_enabled: true, check_minutes: 30, check_full_access: true },
      target: { remote: 'origin', base: 'main' },
    } },
    sync: { ok: true, state: 'ok', error: null, data: {
      remote: 'origin', branch: 'main',
      local_rev: '1a2b3c', remote_rev: '9f8e7d',
      behind: 12, ahead: 0, skipped: false,
      surface: { knowledge: 3, routing: 0, reference: 1, methodology: 0, panel: 2, other: 0 },
      last_checked: minutesAgo(3), last_reason: '',
      enabled: true, offline: false, offline_source: '', reason: '',
      same_repo: true,
      identity_remote: 'origin', identity_url: 'git@github.com:org/repo.git',
      identity_explicit: false, identity_resolved: true,
      config: { auto_check: true, auto_merge: true, check_enabled: true, check_full_access: true, check_minutes: 30, source: 'personal', path: '.local/settings.json' },
    } },
    targets: { ok: true, data: {
      remotes: [
        { name: 'origin', url: 'git@github.com:org/repo.git', host: 'github.com', base: 'main', last_used: minutesAgo(90) },
        { name: 'gitcode', url: 'git@gitcode.com:org/repo.git', host: 'gitcode.com', base: 'main', last_used: '' },
      ],
      target: { remote: 'origin', base: 'main' },
      recommendation: { remote: 'origin', base: 'main', reason: '上次选择的目标' },
    } },
  }
  return Object.assign(base, over || {})
}

section('[知识库 · 客户端] 默认态（落后 12）')
{
  const { runtime, main, calls } = await bootClient({ 'ascend-kb-sync-show': () => showPayload() })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  const showCall = calls.filter(c => c.endpoint === 'ascend-kb-sync-show')[0]
  check(!!showCall && showCall.channel === CHANNEL, '打开知识库子页发 ascend-kb-sync-show', JSON.stringify(calls.map(c => c.endpoint)))
  check(text.indexOf('知识库') >= 0 && text.indexOf('指标') >= 0 && text.indexOf('自演进') >= 0,
    '三个 tab 的入口都在（知识库 / 指标 / 自演进）', text.slice(0, 120))
  check(text.indexOf('本机版本') >= 0 && text.indexOf('v1a2b3c') >= 0, '本机版本读数', text.slice(0, 200))
  check(text.indexOf('远端版本') >= 0 && text.indexOf('v9f8e7d') >= 0, '远端版本读数')
  check(text.indexOf('落后') >= 0 && text.indexOf('12') >= 0 && text.indexOf('个提交') >= 0, '落后提交数与单位')
  check(text.indexOf('上次核对') >= 0 && /3 分钟前/.test(text), '上次核对按相对时间给', text.slice(0, 240))
  check(text.indexOf('本次合并会带进：') >= 0 && text.indexOf('knowledge/ 3') >= 0
    && text.indexOf('references/ 1') >= 0 && text.indexOf('dsh-plugins/ 2') >= 0,
    '落后时按改动面列本次带进的目录与条数', text.slice(0, 320))
  check(text.indexOf('skills/') < 0, '改动面没有 skills 时不列 skills/', text.slice(0, 320))
  check(text.indexOf('面板代码也会更新：刷新页面加载界面改动，宿主半有改动需重启 DSH') >= 0,
    '落后时若带面板代码，按刷新/重启分档提示', text.slice(0, 320))
  check(text.indexOf('同步源') >= 0, '同步源卡片在')
  const opts = optionsOf(tree)
  check(opts.some(t => t.indexOf('origin · github.com') >= 0), '远端下拉列出名字与 host', JSON.stringify(opts).slice(0, 200))
  check(text.indexOf('上次使用：') >= 0, '同步源给「上次使用」')
  check(text.indexOf('自动检查更新') >= 0 && text.indexOf('自动合并') >= 0 && text.indexOf('提醒检查') >= 0
    && text.indexOf('后台检查用完全权限') >= 0 && text.indexOf('检查间隔') >= 0,
    '四个开关与检查间隔都在')
  check(text.indexOf('来源：个人设置') >= 0, '开关来源标「个人设置」')
  check(switchByLabel(tree, '自动检查更新') && switchByLabel(tree, '自动检查更新').props['aria-checked'] === 'true',
    '自动检查更新默认开（aria-checked=true）')
  check(switchByLabel(tree, '提醒检查') && switchByLabel(tree, '提醒检查').props['aria-checked'] === 'true',
    '提醒检查默认开（aria-checked=true）')
  check(switchByLabel(tree, '后台检查用完全权限')
    && switchByLabel(tree, '后台检查用完全权限').props['aria-checked'] === 'true',
    '后台检查用完全权限默认开（aria-checked=true）')
  check(selectByLabel(tree, '检查间隔') && selectByLabel(tree, '检查间隔').props.value === '30',
    '检查间隔默认 30 分钟')
  check(text.indexOf('.local/settings.json') >= 0 && text.indexOf('修改下次开单生效') >= 0, '页脚给配置路径与生效时点')
  check(text.indexOf('打开本页不联网') >= 0, '页脚说明打开本页不联网')
  // 归属仓：页脚常驻一行，默认 origin 未显式配置时标「默认」。
  check(text.indexOf('归属仓：origin（git@github.com:org/repo.git） · 默认') >= 0,
    '页脚常驻归属仓一行（名字 + 地址 + 默认）', text.slice(-320))
  check(!!findButton(tree, '修改'), '归属仓行给「修改」入口')
  clickButton(tree, '修改')
  const identityOpen = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const idSelect = selectsOf(identityOpen).filter(el => el.props['aria-label'] === '归属仓远端')[0]
  check(!!idSelect && optionsOf(identityOpen).some(t => t.indexOf('gitcode · gitcode.com') >= 0),
    '「修改」在同排展开远端下拉（名字 · host）', JSON.stringify(optionsOf(identityOpen)))
  check(!!findButton(identityOpen, '设为归属仓'), '展开后给「设为归属仓」按钮')

  // 保存：没有改动时禁用；改一个开关后可用，并把草稿与 CAS 指纹原样发出去。
  const saveBefore = findButton(tree, '保存')
  check(!!saveBefore && saveBefore.props.disabled === true, '没有改动时「保存」禁用')
  switchByLabel(tree, '自动检查更新').props.onClick()
  const afterToggle = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(afterToggle).indexOf('有未保存的改动') >= 0, '改动后提示未保存')
  const saveAfter = findButton(afterToggle, '保存')
  check(!!saveAfter && saveAfter.props.disabled === false, '有改动时「保存」可用')
  clickButton(afterToggle, '保存')
  const saved = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const saveCall = calls.filter(c => c.endpoint === 'ascend-kb-sync-save').pop()
  check(!!saveCall, '点「保存」发 ascend-kb-sync-save')
  check(!!saveCall && saveCall.payload.remote === 'origin' && saveCall.payload.branch === 'main',
    '保存带上远端与分支', JSON.stringify(saveCall && saveCall.payload))
  check(!!saveCall && saveCall.payload.autoCheck === false && saveCall.payload.autoMerge === true,
    '保存带上自动检查更新与自动合并的当前值', JSON.stringify(saveCall && saveCall.payload))
  check(!!saveCall && saveCall.payload.checkEnabled === true && saveCall.payload.checkMinutes === 30,
    '保存带上提醒检查与检查间隔的当前值', JSON.stringify(saveCall && saveCall.payload))
  check(!!saveCall && saveCall.payload.checkFullAccess === true,
    '保存带上后台检查用完全权限的当前值', JSON.stringify(saveCall && saveCall.payload))
  check(!!saveCall && saveCall.payload.expectSha256 === SETTINGS_SHA,
    '保存带上设置指纹（CAS）', JSON.stringify(saveCall && saveCall.payload))
  check(textOf(saved).indexOf('.local/settings.json') >= 0, '保存后仍显示配置落点')

  clickButton(saved, '立即同步')
  await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(calls.some(c => c.endpoint === 'ascend-kb-sync-merge'), '点「立即同步」发 ascend-kb-sync-merge',
    JSON.stringify(calls.map(c => c.endpoint)))
}

section('[知识库 · 客户端] 提醒检查开关与检查间隔')
{
  // 间隔从 config 读回（60），关掉提醒检查后下拉禁用；保存 payload 带这两个字段。
  const payload = showPayload()
  payload.sync.data.config = {
    auto_check: true, auto_merge: true, check_enabled: true, check_minutes: 60,
    source: 'personal', path: '.local/settings.json',
  }
  const { runtime, main, calls } = await bootClient({ 'ascend-kb-sync-show': () => payload })
  let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const checkSwitch = switchByLabel(tree, '提醒检查')
  check(!!checkSwitch && checkSwitch.props['aria-checked'] === 'true', '提醒检查按 config 回读为开',
    JSON.stringify(checkSwitch && checkSwitch.props))
  const interval = selectByLabel(tree, '检查间隔')
  check(!!interval && interval.props.value === '60' && interval.props.disabled === false,
    '检查间隔按 config 回读 60 分钟且可改', JSON.stringify(interval && interval.props))
  const minuteOpts = optionsOf(tree)
  check(minuteOpts.some(t => t.indexOf('15 分钟') >= 0) && minuteOpts.some(t => t.indexOf('30 分钟') >= 0)
    && minuteOpts.some(t => t.indexOf('60 分钟') >= 0) && minuteOpts.some(t => t.indexOf('120 分钟') >= 0),
    '检查间隔下拉给 15/30/60/120', JSON.stringify(minuteOpts))

  // 改间隔 → dirty；保存带 120。
  interval.props.onChange({ target: { value: '120' } })
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(tree).indexOf('有未保存的改动') >= 0, '改检查间隔后提示未保存')
  check(selectByLabel(tree, '检查间隔').props.value === '120', '检查间隔草稿更新为 120')
  clickButton(tree, '保存')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  let saveCall = calls.filter(c => c.endpoint === 'ascend-kb-sync-save').pop()
  check(!!saveCall && saveCall.payload.checkEnabled === true && saveCall.payload.checkMinutes === 120,
    '保存 payload 带提醒检查打开与 120 分钟', JSON.stringify(saveCall && saveCall.payload))

  // 关掉提醒检查 → 间隔下拉禁用；保存 payload checkEnabled=false。
  switchByLabel(tree, '提醒检查').props.onClick()
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(switchByLabel(tree, '提醒检查').props['aria-checked'] === 'false', '提醒检查可关（aria-checked=false）')
  check(selectByLabel(tree, '检查间隔').props.disabled === true, '提醒检查关闭时间隔下拉禁用')
  clickButton(tree, '保存')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  saveCall = calls.filter(c => c.endpoint === 'ascend-kb-sync-save').pop()
  check(!!saveCall && saveCall.payload.checkEnabled === false && saveCall.payload.checkMinutes === 120,
    '保存 payload 带提醒检查关闭', JSON.stringify(saveCall && saveCall.payload))
}

{
  // 设置里是下拉之外的整数（命令行写的 45）：照实显示并放进选项，不静默改成 30。
  const payload = showPayload()
  payload.sync.data.config = {
    auto_check: true, auto_merge: true, check_enabled: true, check_minutes: 45,
    source: 'personal', path: '.local/settings.json',
  }
  const { runtime, main } = await bootClient({ 'ascend-kb-sync-show': () => payload })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(selectByLabel(tree, '检查间隔').props.value === '45', '非预设间隔照实显示为 45')
  check(optionsOf(tree).some(t => t.indexOf('45 分钟') >= 0), '非预设间隔放进下拉选项', JSON.stringify(optionsOf(tree)))
}

section('[知识库 · 客户端] 已是最新 / 开关关闭')
{
  const payload = showPayload()
  payload.sync.data.behind = 0
  payload.sync.data.config = { auto_check: false, auto_merge: true, source: 'personal' }
  const { runtime, main } = await bootClient({ 'ascend-kb-sync-show': () => payload })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('本机与远端一致') >= 0, '落后 0 时给「一致」提示', text.slice(0, 200))
  check(switchByLabel(tree, '自动检查更新').props['aria-checked'] === 'false', '开关关闭时 aria-checked=false')
  check(switchByLabel(tree, '自动合并').props['aria-checked'] === 'true', '另一个开关保持打开')
}

section('[知识库 · 客户端] 同源校验：不是同一个仓')
{
  const payload = showPayload()
  payload.sync.data.same_repo = false
  const { runtime, main, calls } = await bootClient({
    'ascend-kb-sync-show': () => payload,
    'ascend-kb-sync-identity': () => ({ ok: true, identity: { remote: 'origin' }, sha256: SETTINGS_SHA }),
  })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('同步源与归属仓不同源') >= 0, '同源校验不一致时给一行说明', text.slice(0, 240))
  check((text.match(/同步源与归属仓不同源/g) || []).length === 1,
    '同源校验不一致只出一条提示（不再叠第二条）', text.slice(0, 320))
  check(text.indexOf('这个远端不是同一个仓') < 0, '不再有第二条重复提示')
  check(text.indexOf('把同步源设为归属仓，或把同步源换到与归属仓同源的远端。') >= 0,
    '提示里给一句可执行的下一步')
  check(!!findButton(tree, '把 origin 设为归属仓'), '提示里给「把 origin 设为归属仓」按钮')
  check(text.indexOf('归属仓：origin（git@github.com:org/repo.git） · 默认') >= 0,
    '页脚常驻归属仓一行仍读事实')
  check(text.indexOf('与同步源不同源') >= 0, '页脚这行标出与同步源不同源')
  check(text.indexOf('未知错误') < 0, '同源校验不一致不写「未知错误」')

  clickButton(tree, '把 origin 设为归属仓')
  const afterSet = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const idCall = calls.filter(c => c.endpoint === 'ascend-kb-sync-identity').pop()
  check(!!idCall && idCall.payload.remote === 'origin' && idCall.payload.expectSha256 === SETTINGS_SHA,
    '按钮发 ascend-kb-sync-identity，带上远端与 CAS 指纹', JSON.stringify(idCall && idCall.payload))
  check(textOf(afterSet).indexOf('已把 origin 设为归属仓。') >= 0, '设置成功后给一条成功提示')
}

section('[知识库 · 客户端] 归属仓解析不到')
{
  // `--show` 的读端形状：ok=true、same_repo=null，identity_explicit=true 且 identity_resolved=false
  // （reason identity-unresolved 只在合并结果里出现）。
  const payload = showPayload()
  payload.sync.data.same_repo = null
  payload.sync.data.identity_remote = 'gitcode'
  payload.sync.data.identity_url = ''
  payload.sync.data.identity_explicit = true
  payload.sync.data.identity_resolved = false
  const { runtime, main, calls } = await bootClient({
    'ascend-kb-sync-show': () => payload,
    'ascend-kb-sync-identity': () => ({ ok: true, identity: { remote: 'origin' }, sha256: SETTINGS_SHA }),
  })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('无法确定归属仓，已跳过自动合并') >= 0, '解析不到给一句原因', text.slice(0, 240))
  check(text.indexOf('改回 origin（默认），或把该远端补回来。') >= 0, '解析不到给可执行的下一步')
  check(!!findButton(tree, '改回 origin'), '解析不到给「改回 origin」按钮')
  check(text.indexOf('归属仓：gitcode（git@gitcode.com:org/repo.git）') >= 0
    && text.indexOf('解析不到') >= 0, '页脚归属仓一行标出解析不到', text.slice(-260))
  clickButton(tree, '改回 origin')
  await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const idCall = calls.filter(c => c.endpoint === 'ascend-kb-sync-identity').pop()
  check(!!idCall && idCall.payload.remote === 'origin', '「改回 origin」走同一个设置端点',
    JSON.stringify(idCall && idCall.payload))
}

section('[知识库 · 客户端] 默认 origin 不存在：不误报解析不到')
{
  // 单远端检出（同步源叫 gitcode，没有 origin）：默认 origin 解析不到但未显式配置，
  // 后端按设计放行合并；面板不能报「无法确定归属仓，已跳过自动合并」。
  const payload = showPayload()
  payload.sync.data.remote = 'gitcode'
  payload.sync.data.same_repo = null
  payload.sync.data.identity_remote = 'origin'
  payload.sync.data.identity_url = ''
  payload.sync.data.identity_explicit = false
  payload.sync.data.identity_resolved = false
  payload.sync.data.behind = 0
  payload.targets.data.remotes = [
    { name: 'gitcode', url: 'git@gitcode.com:org/repo.git', host: 'gitcode.com', base: 'main', last_used: '' },
  ]
  payload.targets.data.target = { remote: 'gitcode', base: 'main' }
  payload.targets.data.recommendation = { remote: 'gitcode', base: 'main', reason: '上次选择的目标' }
  const { runtime, main } = await bootClient({ 'ascend-kb-sync-show': () => payload })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('无法确定归属仓') < 0, '默认 origin 解析不到不报身份异常', text.slice(0, 260))
  check(!findButton(tree, '改回 origin'), '默认 origin 解析不到不给「改回 origin」')
  check(text.indexOf('解析不到') < 0, '页脚不标「解析不到」', text.slice(-260))
  check(text.indexOf('归属仓：origin（地址未知） · 默认') >= 0,
    '页脚仍如实写默认归属仓（地址未知）', text.slice(-260))
  check(text.indexOf('本机与远端一致') >= 0, '其余状态照常显示', text.slice(0, 200))
}

section('[知识库 · 客户端] 加载中：结构先出，读数占位')
{
  // 首屏读数没回来之前：页面结构照常出，读数位是占位条，提示条说「正在读取」。
  // 加载中不写「没有远端」「未记录」这类结论——那会被读成读到了坏结果。
  // 占位条按条数钉：四个读数 + 五行「来源：」+ 归属仓一行 = 10 条，少一条就是某一处漏了 pending 分支。
  let resolveShow = null
  const pendingShow = new Promise((resolve) => { resolveShow = resolve })
  const { runtime, main } = await bootClient({ 'ascend-kb-sync-show': () => pendingShow })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('正在读取本机状态') >= 0, '提示条说正在读取', text.slice(0, 200))
  check(text.indexOf('本机版本') >= 0 && text.indexOf('同步源') >= 0 && text.indexOf('自动检查更新') >= 0,
    '结构先出：读数标签、同步源卡片与开关都在', text.slice(0, 400))
  const BAD = ['本机没有配置远端', '读不到远端列表', '同步源无处可选', '未记录', '未核对', '读不出',
    '从未核对', '归属仓：读不到', '未读到配置', '读取失败', '离线部署', '读不到同步状态']
  const bad = BAD.filter(word => text.indexOf(word) >= 0)
  check(bad.length === 0, '加载中不冒充坏结论', bad.join('、') + ' | ' + text.slice(0, 400))
  check(countClass(tree, 'sleu-kb-bar') === 10, '占位条 10 条（四个读数、五行「来源：」、归属仓一行）',
    String(countClass(tree, 'sleu-kb-bar')))
  check(countClass(tree, 'sleu-kb-bspin') === 1, '提示条带一个 spinner', String(countClass(tree, 'sleu-kb-bspin')))
  check(!hasClass(tree, 'sleu-kb-skel') && !hasClass(tree, 'is-ready'),
    '不再有整块的旧骨架屏，也还没进入淡入态')
  check(!!selectByLabel(tree, '同步源远端') && !!selectByLabel(tree, '同步源分支'),
    '同步源卡片是表单态（两个下拉都在），不是空态文案')
  check(optionsOf(tree).filter(t => t === '读取中').length === 2, '两个下拉都显示「读取中」',
    JSON.stringify(optionsOf(tree)))
  check(!!findByProp(tree, 'aria-busy', 'true'), '加载中整块标 aria-busy')
  check(switchesOf(tree).every(el => el.props.disabled === true), '加载中禁用开关')
  check(selectsOf(tree).every(el => el.props.disabled === true), '加载中禁用下拉')
  check(!findButton(tree, '重试') && !findButton(tree, '立即同步'), '加载中不给动作按钮')

  resolveShow(showPayload())
  const done = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const doneText = textOf(done)
  check(doneText.indexOf('正在读取本机状态') < 0 && doneText.indexOf('v1a2b3c') >= 0,
    '读数到位后占位换成真值', doneText.slice(0, 240))
  check(countClass(done, 'sleu-kb-bar') === 0 && countClass(done, 'sleu-kb-bspin') === 0,
    '到位后没有占位条与 spinner', String(countClass(done, 'sleu-kb-bar')))
  check(hasClass(done, 'is-ready'), '到位后整块进入淡入态（is-ready）')
  check(!findByProp(done, 'aria-busy', 'true'), '到位后不再标 aria-busy')
}

section('[知识库 · 客户端] 已有读数时点「重试」：提示条给进行中反馈，动作锁住')
{
  // 远端列表读不到 → 提示条给「重试」。一次重读在宿主起三个 Python 子进程：
  // 重读期间提示条要说正在读取、已有读数留着、动作锁住，连点不到第二次。
  let resolveRetry = null
  const retryShow = new Promise((resolve) => { resolveRetry = resolve })
  let shown = 0
  const { runtime, main, calls } = await bootClient({
    'ascend-kb-sync-show': () => {
      shown += 1
      if (shown > 1) return retryShow
      const payload = showPayload()
      payload.targets = { ok: false, code: 'E_NO_SCRIPT', message: '脚本 scripts/pr_status.py 不存在' }
      return payload
    },
  })
  let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(!!findButton(tree, '重试'), '读不到远端列表时给「重试」')
  clickButton(tree, '重试')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('正在读取本机状态') >= 0, '重读期间提示条说正在读取', text.slice(0, 200))
  check(text.indexOf('v1a2b3c') >= 0 && countClass(tree, 'sleu-kb-bar') === 0,
    '重读期间已有读数留着，不回占位', text.slice(0, 240))
  check(countClass(tree, 'sleu-kb-bspin') === 1 && !!findByProp(tree, 'aria-busy', 'true'),
    '重读期间带 spinner 并标 aria-busy')
  check(!findButton(tree, '重试'), '重读期间「重试」让位，连点不到')
  check(switchesOf(tree).every(el => el.props.disabled === true)
    && selectsOf(tree).every(el => el.props.disabled === true), '重读期间开关与下拉锁住')
  const showCalls = calls.filter(c => c.endpoint === 'ascend-kb-sync-show').length
  check(showCalls === 2, '只发出一次重读', String(showCalls))

  resolveRetry(showPayload())
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const doneText = textOf(tree)
  check(doneText.indexOf('正在读取本机状态') < 0 && doneText.indexOf('落后 12 个提交') >= 0,
    '重读完成后提示条换成真实状态', doneText.slice(0, 240))
  check(!findByProp(tree, 'aria-busy', 'true') && switchesOf(tree).every(el => el.props.disabled === false),
    '重读完成后动作解锁')
}

section('[知识库 · 客户端] 首屏读取失败后点「重试」：回到加载中')
{
  // 首屏整条读取失败（调用不到端点）：提示条给原因与「重试」，不留占位条；点「重试」回到加载中。
  let resolveRetry = null
  const retryShow = new Promise((resolve) => { resolveRetry = resolve })
  let shown = 0
  const { runtime, main } = await bootClient({
    'ascend-kb-sync-show': () => {
      shown += 1
      return shown > 1 ? retryShow : Promise.reject(new Error('调用不到读取端点'))
    },
  })
  let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  let text = textOf(tree)
  check(text.indexOf('读取失败：调用不到读取端点') >= 0 && !!findButton(tree, '重试'),
    '首屏读取失败：提示条给原因与「重试」', text.slice(0, 240))
  check(countClass(tree, 'sleu-kb-bar') === 0, '失败态不留占位条', String(countClass(tree, 'sleu-kb-bar')))
  clickButton(tree, '重试')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  text = textOf(tree)
  check(text.indexOf('正在读取本机状态') >= 0 && countClass(tree, 'sleu-kb-bar') === 10,
    '点「重试」回到加载中：提示条说正在读取，读数位回到占位条', text.slice(0, 240))
  check(!findButton(tree, '重试') && switchesOf(tree).every(el => el.props.disabled === true),
    '重读期间「重试」让位，动作锁住')
  resolveRetry(showPayload())
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(tree).indexOf('v1a2b3c') >= 0 && !findByProp(tree, 'aria-busy', 'true'),
    '重读成功后读数到位、动作解锁')
}

section('[知识库 · 客户端] 首屏整条读取失败：各槽位统一说「读不到」')
{
  // 调用不到读取端点时没有任何读数可看：四个读数、来源一行、同步源卡片与归属仓一行都说
  // 「读不到」，不写「从未核对」「未记录」「读不到远端列表」这类没读到就下的结论。
  const { runtime, main } = await bootClient({
    'ascend-kb-sync-show': () => Promise.reject(new Error('调用不到读取端点')),
  })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('读取失败：调用不到读取端点') >= 0 && !!findButton(tree, '重试'),
    '提示条给这次失败的原因与「重试」', text.slice(0, 240))
  const BAD = ['从未核对', '未记录', '未核对', '读不出', '未读到配置', '读不到远端列表',
    '本机没有配置远端', '同步源无处可选']
  const bad = BAD.filter(word => text.indexOf(word) >= 0)
  check(bad.length === 0, '失败态不冒充「没核对 / 没记录 / 没有远端」', bad.join('、') + ' | ' + text.slice(0, 400))
  const unreadCount = (text.match(/读不到/g) || []).length
  check(unreadCount === 5, '四个读数与归属仓一行共 5 处说「读不到」', String(unreadCount))
  check(text.indexOf('这次没读到本机状态') >= 0, '同步源卡片说这次没读到，不指到 pr_status.py')
  const srcCount = (text.match(/来源：这次没读到/g) || []).length
  check(srcCount === 5, '五行「来源：」都说这次没读到', String(srcCount))
  check(text.indexOf('归属仓：读不到（这次读取失败）') >= 0, '归属仓一行点明这次读取失败')
  check(countClass(tree, 'sleu-kb-banner') === 1 && countClass(tree, 'sleu-kb-bar') === 0,
    '只有一条提示条，且不留占位条')
}

section('[知识库 · 客户端] 已有读数时重读失败：这次的失败单独一条，分段原因与原文留着')
{
  // 上次读到「远端列表读不到」（分段原因 + 原文 detail），点「重试」后整条读取失败：
  // 这次的失败单独一条提示条，上次读到的分段原因、下一步与原文 detail 仍在页面上。
  let shown = 0
  const { runtime, main } = await bootClient({
    'ascend-kb-sync-show': () => {
      shown += 1
      if (shown > 1) return Promise.reject(new Error('重读也失败'))
      const payload = showPayload()
      payload.targets = { ok: false, code: 'E_NO_SCRIPT', message: '脚本 scripts/pr_status.py 不存在', detail: 'raw detail' }
      return payload
    },
  })
  let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(tree).indexOf('读不到远端列表') >= 0 && textOf(tree).indexOf('raw detail') >= 0,
    '重读前：分段原因与原文 detail 在页面上')
  clickButton(tree, '重试')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  const banners = bannersOf(tree)
  check(text.indexOf('重读失败：重读也失败') >= 0 && text.indexOf('下面仍是上次读到的状态。') >= 0,
    '重读失败单独一条，并说明下面是上次读到的', text.slice(0, 400))
  check(text.indexOf('读不到远端列表：本机脚本报错。') >= 0 && text.indexOf('raw detail') >= 0
    && text.indexOf('先更新检出；脚本到位后重开本页。') >= 0,
    '上次读到的分段原因、下一步与原文 detail 仍在', text.slice(0, 600))
  check(banners.length === 2, '两条提示条：这次失败一条、上次状态一条', String(banners.length))
  check(banners.length === 2 && banners[0].text.indexOf('重读失败：重读也失败') >= 0
    && banners[0].text.indexOf('重试') >= 0 && /is-err/.test(banners[0].cls),
    '这次失败那条在最上面、按错误样式显示，并带「重试」', JSON.stringify(banners).slice(0, 360))
  check(banners.length === 2 && banners[1].text.indexOf('读不到远端列表：本机脚本报错。') >= 0
    && banners[1].text.indexOf('raw detail') >= 0 && banners[1].text.indexOf('重试') < 0,
    '下面那条是上次读到的分段原因与原文，不再重复一颗「重试」', JSON.stringify(banners).slice(0, 360))
  check(banners.length === 2 && banners[0].key === 'read-failure' && banners[1].key === 'status',
    '两条提示条各带 key（真实 React 要求数组元素带 key）', JSON.stringify(banners.map(b => b.key)))
  check(text.indexOf('读取失败：') < 0 && text.indexOf('检查本页所在目录是不是仓库根') < 0,
    '不再用首屏那条泛化提示顶掉分段原因')
  check(text.indexOf('v1a2b3c') >= 0 && text.indexOf('来源：个人设置') >= 0,
    '读数与开关来源仍是上次读到的')
}

section('[知识库 · 客户端] 落盘缓存有时间：首屏加载中先标「上次同步读数 · 刷新中」')
{
  const { runtime, main, calls } = await bootClient({
    'ascend-kb-sync-cached': () => ({ ok: true, cached: true, at: minutesAgo(3) }),
    'ascend-kb-sync-show': () => new Promise(() => {}),  // 全量读数不回：停在加载中
  })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(calls.some(c => c.endpoint === 'ascend-kb-sync-cached'), '进页先问上次读数时间',
    JSON.stringify(calls.map(c => c.endpoint)))
  check(text.indexOf('上次同步读数') >= 0 && text.indexOf('刷新中') >= 0,
    '加载中先说明有过上次读数、正在更新', text.slice(0, 300))
  check(text.indexOf('今天') >= 0 || text.indexOf('昨天') >= 0, '上次读数时间照实显示', text.slice(0, 300))
  check(countClass(tree, 'sleu-kb-bar') > 0, '读数位仍是占位条（不拿缓存时间冒充读数）')
  check(text.indexOf('v1a2b3c') < 0, '不把只有时间戳的缓存当成完整读数上屏')
}

section('[知识库 · 客户端] 没有落盘缓存：加载中不编「上次读数」')
{
  const { runtime, main } = await bootClient({
    'ascend-kb-sync-cached': () => ({ ok: true, cached: false, at: '' }),
    'ascend-kb-sync-show': () => new Promise(() => {}),
  })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('正在读取本机状态') >= 0, '没有缓存就只说正在读取', text.slice(0, 200))
  check(text.indexOf('上次同步读数') < 0 && text.indexOf('刷新中') < 0,
    '不编「上次读数 · 刷新中」', text.slice(0, 200))
}

section('[知识库 · 客户端] 落盘缓存读全量失败：各自的说法不变')
{
  const { runtime, main } = await bootClient({
    'ascend-kb-sync-cached': () => ({ ok: true, cached: true, at: minutesAgo(5) }),
    'ascend-kb-sync-show': () => Promise.reject(new Error('重读没跑起来')),
  })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('读取失败：重读没跑起来') >= 0 && !!findButton(tree, '重试'),
    '首次进页失败仍走「读取失败」那条', text.slice(0, 240))
  check(text.indexOf('上次同步读数') < 0, '读数没读到就不留「刷新中」提示', text.slice(0, 300))
}

section('[知识库 · 客户端] 条目视图：分段、列表行与徽标、状态行')
{
  const entriesPayload = () => ({
    ok: true, total: 2, page: 1, page_size: 50, count: 2, cached: false, domain: '',
    subs: [{ name: 'common', count: 1 }, { name: 'mindspeed-llm', count: 1 }],
    categories: ['interrupt', 'precision'],
    index_rev: '1778ca88', synced: true,
    rows: [
      { id: 'COMMON-X', title: '标题甲', category: 'interrupt', score: 0.6, domain: 'software', ns: 'common',
        file: 'knowledge/common/interrupt/COMMON-X.yaml', source_session: '2026-09-01-x',
        verification: 'maintainer', compat: '' },
      { id: 'MSLLM-1766', title: '外部导入的标题乙', category: 'precision', score: 0.55, domain: 'software', ns: 'mindspeed-llm',
        file: 'knowledge/training/mindspeed-llm/precision/MSLLM-1766.yaml', source_session: '', verification: '',
        compat: 'cann >=9.3.0' },
    ],
  })
  const detailPayload = () => ({
    ok: true,
    entry: {
      id: 'COMMON-X', title: '标题甲', category: 'interrupt', ns: 'common',
      file: 'knowledge/common/interrupt/COMMON-X.yaml', score: 0.6, compat: 'cann 9.2.0',
      tags: ['hccl'], platforms: ['A5-950'], symptoms: ['症状一', '症状二'],
      quickly_check: { primary: { command_template: "grep -F 'SIG' {{log_path}}", expected: 'regex:SIG', rank_selector: 'all_failed' }, fallback: null },
      diagnosis: [{ step: 1, check: '检查一？', expected: '是', fix_on_mismatch: '' }],
      root_cause: '根因甲', fix: '修复甲', severity: 'service-affecting', fix_type: 'code-patch',
      fix_side_effects: ['requires-restart'], source_session: '2026-09-01-x', verification: 'maintainer',
      investigation_quality: 'high',
    },
  })
  const listHandlers = {
    'ascend-kb-entries-list': (args) => {
      listHandlers.lastArgs = args
      return entriesPayload()
    },
    'ascend-kb-entry-detail': () => detailPayload(),
    'ascend-kb-recent-cases': () => ({ ok: true, recent: [
      { id: 'MSLLM-1945', category: 'precision', at: new Date(Date.now() - 60000).toISOString(),
        file: 'knowledge/training/precision/MSLLM-1945.yaml' },
    ] }),
  }
  listHandlers.lastArgs = null
  const { runtime, main, calls } = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-cached': () => ({ ok: true, cached: false, at: '' }),
    ...listHandlers,
  })
  let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(tree).indexOf('同步设置') >= 0 && textOf(tree).indexOf('案例') >= 0
    && textOf(tree).indexOf('先验知识') >= 0,
    '知识库 tab 有「同步设置 / 案例 / 先验知识」三个分段', textOf(tree).slice(0, 200))
  clickButton(tree, '案例')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  let text = textOf(tree)
  check(calls.some(c => c.endpoint === 'ascend-kb-entries-list'), '点开条目分段发 entries-list',
    JSON.stringify(calls.map(c => c.endpoint)))
  check(text.indexOf('COMMON-X') >= 0 && text.indexOf('标题甲') >= 0, '列表行给 id 与标题', text.slice(0, 400))
  check(text.indexOf('诊断沉淀') >= 0 && text.indexOf('外部导入') >= 0,
    '来源徽标两种都有：有 source_session 绿、缺省琥珀', text.slice(0, 500))
  check(text.indexOf('0.60') >= 0, '评分右对齐给两位小数', text.slice(0, 300))
  check(text.indexOf('最近入库') >= 0, '最近入库段有组头（默认收起，只有一行）', text.slice(0, 500))
  check(text.indexOf('MSLLM-1945') < 0, '收起时条目 id 不占视线', text.slice(0, 500))
  clickButton(tree, '最近入库')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(tree).indexOf('MSLLM-1945') >= 0, '展开后看到收尾条目', textOf(tree).slice(0, 600))
  check(text.indexOf('索引 1778ca88') >= 0 && text.indexOf('与远端一致') >= 0,
    '状态行给索引 sha 与远端一致性', text.slice(0, 600))
  check(textOf(tree).indexOf('没有命中的条目') < 0, '有数据时不显示空态')
  clickItem(tree, 'COMMON-X')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  text = textOf(tree)
  check(calls.some(c => c.endpoint === 'ascend-kb-entry-detail'), '点行发 entry-detail',
    JSON.stringify(calls.map(c => c.endpoint)))
  check(text.indexOf('复制 case id') >= 0 && text.indexOf('打开文件') >= 0, '详情给复制 id 与打开文件', text.slice(0, 400))
  check(text.indexOf('grep -F \'SIG\' {{log_path}}') >= 0 && text.indexOf('期望匹配：regex:SIG') >= 0,
    'quickly_check 的 primary 给命令与期望匹配', text.slice(0, 600))
  check(text.indexOf('根因甲') >= 0 && text.indexOf('修复甲') >= 0, '根因与修复上屏', text.slice(0, 600))
  check(text.indexOf('fix 副作用：requires-restart') >= 0, 'service-affecting 标注 fix 副作用', text.slice(0, 800))
  check(text.indexOf('命名空间') >= 0 && text.indexOf('common') >= 0, 'meta 格给命名空间', text.slice(0, 500))
  check(!!findButton(tree, '← 返回列表'), '详情给返回列表')
  clickButton(tree, '← 返回列表')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(tree).indexOf('COMMON-X') >= 0, '返回后列表原样回来', textOf(tree).slice(0, 300))
}

section('[知识库 · 客户端] 条目视图：外部导入的来源说明；索引读不到给下一步')
{
  const { runtime, main } = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-cached': () => ({ ok: true, cached: false, at: '' }),
    'ascend-kb-entries-list': () => ({ ok: false, code: 'E_NO_INDEX',
      message: 'knowledge/_index/ 下没有 *.list', hint: '先跑 python3 scripts/build_index.py 生成读侧视图' }),
    'ascend-kb-recent-cases': () => ({ ok: true, recent: [] }),
  })
  let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(tree, '案例')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('条目读不到') >= 0 && text.indexOf('build_index.py') >= 0,
    '索引读不到给原因与 build_index.py 下一步', text.slice(0, 400))
  check(text.indexOf('没有命中的条目') < 0 && (text.match(/COMMON-/g) || []).length === 0,
    '读不到索引不显示空列表', text.slice(0, 400))
}

section('[知识库 · 客户端] 条目视图：外部导入行点开给来源说明')
{
  const { runtime, main } = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-cached': () => ({ ok: true, cached: false, at: '' }),
    'ascend-kb-entries-list': () => ({
      ok: true, total: 1, page: 1, page_size: 50, count: 1, cached: false, domain: '',
      subs: [{ name: 'mindspeed-llm', count: 1 }], categories: ['precision'], index_rev: '', synced: false,
      rows: [{ id: 'MSLLM-1766', title: '外部导入的标题乙', category: 'precision', score: 0.55,
        domain: 'software', ns: 'mindspeed-llm', file: 'knowledge/training/mindspeed-llm/precision/MSLLM-1766.yaml',
        source_session: '', verification: '', compat: 'cann >=9.3.0' }],
    }),
    'ascend-kb-entry-detail': () => ({
      ok: true,
      entry: { id: 'MSLLM-1766', title: '外部导入的标题乙', category: 'precision', domain: 'software',
        ns: 'mindspeed-llm',
        file: 'knowledge/training/mindspeed-llm/precision/MSLLM-1766.yaml', score: 0.55, compat: 'cann >=9.3.0',
        tags: [], platforms: [], symptoms: ['症状一'], quickly_check: { primary: null, fallback: null },
        diagnosis: [], root_cause: '', fix: '', severity: '', fix_type: '',
        fix_side_effects: [], source_session: '', verification: '', investigation_quality: '' },
    }),
    'ascend-kb-recent-cases': () => ({ ok: true, recent: [] }),
  })
  let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(tree, '案例')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(tree).indexOf('与远端一致') < 0 && textOf(tree).indexOf('比不了远端') >= 0,
    'git 读不到时不说「一致」，如实说比不了', textOf(tree).slice(0, 500))
  clickItem(tree, 'MSLLM-1766')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('没有诊断 session') >= 0 && text.indexOf('source_session 缺省') >= 0,
    '外部导入的详情给来源说明', text.slice(0, 500))
  check(text.indexOf('—') >= 0, '缺席的 meta 字段显示占位破折号，不空着', text.slice(0, 600))
}

section('[知识库 · 客户端] 域切换：软件/硬件分轴筛选，硬件侧隐藏性质行，细分 chips 带计数')
{
  const lastArgs = { v: null }
  const mk = (domain, rows, subs) => ({
    ok: true, total: rows.length, page: 1, page_size: 50, count: 4, cached: false, domain: domain,
    subs: subs, categories: domain === 'hardware' ? [] : ['interrupt', 'precision'],
    index_rev: '1778ca88', synced: true, rows: rows,
  })
  const { runtime, main, calls } = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-cached': () => ({ ok: true, cached: false, at: '' }),
    'ascend-kb-entries-list': (args) => {
      lastArgs.v = args
      if (args && args.domain === 'hardware') {
        return mk('hardware', [
          { id: 'H-1', title: '硬件标题一', category: 'power', score: 0.7, domain: 'hardware', ns: 'power',
            file: 'knowledge/hardware/power/H-1.yaml', source_session: '', verification: '', compat: '' },
        ], [{ name: 'power', count: 2 }, { name: 'link', count: 1 }])
      }
      return mk('', [
        { id: 'COMMON-X', title: '标题甲', category: 'interrupt', score: 0.6, domain: 'software', ns: 'common',
          file: 'knowledge/common/interrupt/COMMON-X.yaml', source_session: '', verification: '', compat: '' },
        { id: 'A-3', title: '标题丙', category: 'interrupt', score: 0.4, domain: 'software', ns: 'vllm-ascend',
          file: 'knowledge/inference/vllm-ascend/interrupt/A-3.yaml', source_session: '', verification: '', compat: '' },
      ], [{ name: 'vllm-ascend', count: 131 }, { name: 'common', count: 1 }])
    },
    'ascend-kb-entry-detail': () => ({
      ok: true,
      entry: { id: 'H-1', title: '硬件标题一', category: 'power', domain: 'hardware', ns: 'power',
        file: 'knowledge/hardware/power/H-1.yaml', score: 0.7, compat: '', tags: [], platforms: [],
        symptoms: ['掉卡'], quickly_check: { primary: null, fallback: null }, diagnosis: [],
        root_cause: '', fix: '', severity: '', fix_type: '', fix_side_effects: [],
        source_session: '', verification: '', investigation_quality: '' },
    }),
    'ascend-kb-recent-cases': () => ({ ok: true, recent: [] }),
  })
  let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(tree, '案例')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  let text = textOf(tree)
  check(text.indexOf('软件侧') >= 0 && text.indexOf('硬件侧') >= 0, '域 chips：全部 / 软件侧 / 硬件侧', text.slice(0, 300))
  check(text.indexOf('vllm-ascend') >= 0 && text.indexOf('131') >= 0,
    '细分行混排框架与域，chips 带全库计数', text.slice(0, 400))
  check(!!findButton(tree, 'interrupt'), '全部视图下性质行在（作用于软件侧）')
  clickButton(tree, '硬件侧')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  text = textOf(tree)
  check(lastArgs.v && lastArgs.v.domain === 'hardware', '点硬件侧把 domain 传给 host',
    JSON.stringify(lastArgs.v))
  clickButton(tree, '案例')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const sortSel = (tr) => { let hit = null; walk(tr, el => { if (el.type === 'select' && el.props['aria-label'] === '排序方式') hit = el }); return hit }
  check(!!sortSel(tree), '案例组头有排序下拉', textOf(tree).slice(0, 200))
  const dirBtn = collectButtons(tree).filter(b => (b.props['aria-label'] === '排序方向'))[0] || null
  check(!!dirBtn && textOf(dirBtn).indexOf('倒序') >= 0, '方向按钮默认倒序', textOf(tree).slice(0, 300))
  if (dirBtn) dirBtn.props.onClick()
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(lastArgs.v && lastArgs.v.order === 'asc', '点方向按钮把 order=asc 传给 host',
    JSON.stringify(lastArgs.v))
  check(textOf(tree).indexOf('顺序') >= 0, '方向按钮文案切到顺序', textOf(tree).slice(0, 400))
  check(text.indexOf('power') >= 0 && text.indexOf('2') >= 0, '硬件侧细分行只剩域 chips', text.slice(0, 400))
  check(!findButton(tree, 'interrupt'), '硬件侧隐藏性质行（category 字段承载的是域名）')
  clickItem(tree, 'H-1')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  text = textOf(tree)
  check(text.indexOf('hardware/power') >= 0, '硬件详情的性质格写域路径，不冒充三性质', text.slice(0, 600))
  clickButton(tree, '← 返回列表')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(tree).indexOf('H-1') >= 0, '返回后硬件侧筛选保留', textOf(tree).slice(0, 300))
}

section('[知识库 · 客户端] 先验知识视图：分段、type/platform chips 带计数、搜索、详情元数据')
{
  const refPayload = () => ({
    ok: true, total: 2, page: 1, page_size: 50, count: 2, cached: false,
    types: [{ name: 'platform-fact', count: 1 }, { name: 'tool', count: 1 }],
    platforms: [{ name: 'A5-950', count: 1 }, { name: 'cross', count: 1 }],
    rows: [
      { id: 'a5-ccu', type: 'platform-fact', title: 'A5 CCU 集合通信计算加速单元',
        summary: 'CCU 硬件卸载集合通信任务，计算通信深度并行，释放 AI Core 算力',
        platforms: ['A5-950'] },
      { id: 'aoe-model-tuning', type: 'tool', title: 'AOE 模型调优',
        summary: '先子图调优再算子调优的流程，以及知识库 / om / 效果文件的产物形态。',
        platforms: ['cross'] },
    ],
  })
  const refDetail = () => ({
    ok: true,
    entry: {
      id: 'aoe-model-tuning', type: 'tool', title: 'AOE 模型调优',
      summary: '先子图调优再算子调优的流程，以及知识库 / om / 效果文件的产物形态。',
      platforms: ['cross'], frameworks: ['aoe', 'atc'], categories: ['performance'],
      related_references: ['atc-precision-mode-and-switches'],
      status: 'active', last_verified: '2026-09-15',
      content: { tool_name: 'AOE（模型调优工具）', invocation: '推理场景下用 **aoe** 命令调优',
        commands: { subgraph_tune: 'aoe --job_type=1', op_tune: 'aoe --job_type=2' },
        output_meaning: ['om 模型文件'], pitfalls: ['**顺序不能颠倒**：先子图后算子'],
        details: 'aoe 在 atc 参数基础上增加 --job_type。' },
      sources: [{ type: 'official-doc', url: 'https://gitcode.com/cann/docs/x.md',
        version: 'cann/docs master', fetched_at: '2026-09-15', verification: 'cross-checked-source' }],
      file: 'references/tools/aoe-model-tuning.yaml',
    },
  })
  const refCalls = { list: [], detail: [] }
  const { runtime, main, calls } = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-cached': () => ({ ok: true, cached: false, at: '' }),
    'ascend-kb-entries-list': () => ({ ok: true, total: 0, page: 1, page_size: 50, count: 0, cached: false, domain: '', subs: [], categories: [], rows: [] }),
    'ascend-kb-recent-cases': () => ({ ok: true, recent: [] }),
    'ascend-ref-list': (args) => { refCalls.list.push(args); return refPayload() },
    'ascend-ref-detail': (args) => { refCalls.detail.push(args); return refDetail() },
  })
  let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(tree, '先验知识')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  let text = textOf(tree)
  check(calls.some(c => c.endpoint === 'ascend-ref-list'), '切到先验知识分段发 ref-list',
    JSON.stringify(calls.map(c => c.endpoint)))
  check(text.indexOf('a5-ccu') >= 0 && text.indexOf('CCU 硬件卸载集合通信任务') >= 0,
    '列表行给 id 与 summary（summary 可扫读）', text.slice(0, 500))
  check(text.indexOf('platform-fact') >= 0 && text.indexOf('A5-950') >= 0,
    'type 与 platform 徽标上屏', text.slice(0, 500))
  check(text.indexOf('156') < 0, '夹具数据没有被别的分段计数顶替', text.slice(0, 300))
  clickItem(tree, 'aoe-model-tuning')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  text = textOf(tree)
  check(refCalls.detail.length === 1 && refCalls.detail[0].id === 'aoe-model-tuning',
    '点行发 ref-detail 并带 id（type 目录猜错时的兜底键）', JSON.stringify(refCalls.detail))
  check(text.indexOf('复制 id') >= 0 && text.indexOf('打开文件') >= 0, '详情给复制 id 与打开文件', text.slice(0, 300))
  check(text.indexOf('cross-checked-source') >= 0 && text.indexOf('2026-09-15') >= 0,
    '来源与最后验证时间上屏', text.slice(0, 600))
  check(text.indexOf('atc-precision-mode-and-switches') >= 0, '相关词条徽标上屏', text.slice(0, 700))
  check(text.indexOf('先子图调优再算子调优') >= 0, '摘要全文展开', text.slice(0, 700))
  check(text.indexOf('工具') >= 0 && text.indexOf('AOE（模型调优工具）') >= 0,
    'tool 型 content 的 tool_name 上屏', text.slice(0, 1200))
  check(text.indexOf('命令') >= 0 && text.indexOf('aoe --job_type=1') >= 0,
    'commands 渲染成代码块', text.slice(0, 1400))
  check(!!findButton(tree, '复制'), '命令代码块带一键复制', text.slice(0, 1400))
  check(text.indexOf('坑') >= 0 && text.indexOf('顺序不能颠倒') >= 0,
    'pitfalls 列表上屏', text.slice(0, 1600))
  check(text.indexOf('细节') >= 0 && text.indexOf('aoe 在 atc 参数基础上增加') < 0,
    'details 折叠段默认收起', text.slice(0, 1000))
  check(text.indexOf('原文证据') < 0, 'tool 型无 evidence 段，不渲染空折叠', text.slice(0, 1000))
  clickButton(tree, '细节')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(tree).indexOf('aoe 在 atc 参数基础上增加') >= 0, '展开后 details 可见', textOf(tree).slice(0, 1200))
  clickButton(tree, '← 返回列表')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(tree).indexOf('a5-ccu') >= 0, '返回后列表原样回来', textOf(tree).slice(0, 300))
}

section('[知识库 · 客户端] 先验知识：索引读不到给下一步，不显示空列表')
{
  const { runtime, main } = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-cached': () => ({ ok: true, cached: false, at: '' }),
    'ascend-kb-entries-list': () => ({ ok: true, total: 0, page: 1, page_size: 50, count: 0, cached: false, domain: '', subs: [], categories: [], rows: [] }),
    'ascend-kb-recent-cases': () => ({ ok: true, recent: [] }),
    'ascend-ref-list': () => ({ ok: false, code: 'E_NO_INDEX',
      message: '先验知识索引读不到（references/_summary-index.yaml）',
      hint: '先跑 python3 scripts/build_ref_summary_index.py 生成' }),
  })
  let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(tree, '先验知识')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('先验知识读不到') >= 0 && text.indexOf('build_ref_summary_index.py') >= 0,
    '索引读不到给原因与生成命令', text.slice(0, 400))
  check(text.indexOf('没有命中的词条') < 0, '读不到索引不显示空列表', text.slice(0, 400))
}

section('[知识库 · 客户端] 先验知识详情：fact 与 flow 两种 content 形态')
{
  const detailPayload = (content) => ({
    ok: true,
    entry: {
      id: 'a5-ccu', type: 'platform-fact', title: 'A5 CCU 集合通信计算加速单元',
      summary: 'CCU 硬件卸载集合通信任务。', platforms: ['A5-950'], frameworks: [], categories: [],
      related_references: [], status: 'active', last_verified: '2026-08-28',
      sources: [], file: 'references/platform-facts/a5-ccu.yaml',
      content: content,
    },
  })
  {
    const { runtime, main } = await bootClient({
      'ascend-kb-sync-show': () => showPayload(),
      'ascend-kb-sync-cached': () => ({ ok: true, cached: false, at: '' }),
      'ascend-kb-entries-list': () => ({ ok: true, total: 1, page: 1, page_size: 50, count: 1, cached: false, domain: '', subs: [], categories: [], rows: [{ id: 'a5-ccu', type: 'platform-fact', title: 'T', summary: 'S', platforms: ['A5-950'] }] }),
      'ascend-kb-recent-cases': () => ({ ok: true, recent: [] }),
      'ascend-ref-list': () => ({ ok: true, total: 1, page: 1, page_size: 50, count: 1, cached: false, types: [], platforms: [], rows: [{ id: 'a5-ccu', type: 'platform-fact', title: 'T', summary: 'S', platforms: ['A5-950'] }] }),
      'ascend-ref-detail': () => detailPayload({
        claim: 'CCU 实现**计算与通信深度并行**，释放 `AI Core` 算力',
        evidence: '白皮书 §3：『CCU 实现计算与通信的深度并行』',
        details: '与 A2 的 HCCL 软件路径行为不同。',
      }),
    })
    let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
    clickButton(tree, '先验知识')
    tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
    clickItem(tree, 'a5-ccu')
    tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
    const text = textOf(tree)
    check(text.indexOf('结论') >= 0 && text.indexOf('计算与通信深度并行') >= 0,
      'fact 型 claim 上屏（粗体标记已渲染掉星号）', text.slice(0, 800))
    check(text.indexOf('**') < 0, '不残留 Markdown 星号', text.slice(0, 800))
    check(text.indexOf('细节') >= 0 && text.indexOf('与 A2 的 HCCL 软件路径行为不同') < 0,
      'details 默认收起', text.slice(0, 900))
    check(text.indexOf('原文证据') >= 0 && text.indexOf('白皮书 §3') < 0,
      'evidence 默认收起', text.slice(0, 900))
    clickButton(tree, '细节')
    tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
    check(textOf(tree).indexOf('与 A2 的 HCCL 软件路径行为不同') >= 0, '展开后细节可见', textOf(tree).slice(0, 900))
  }
  {
    const { runtime, main } = await bootClient({
      'ascend-kb-sync-show': () => showPayload(),
      'ascend-kb-sync-cached': () => ({ ok: true, cached: false, at: '' }),
      'ascend-kb-entries-list': () => ({ ok: true, total: 1, page: 1, page_size: 50, count: 1, cached: false, domain: '', subs: [], categories: [], rows: [{ id: 'm-1', type: 'methodology', title: 'T', summary: 'S', platforms: [] }] }),
      'ascend-kb-recent-cases': () => ({ ok: true, recent: [] }),
      'ascend-ref-list': () => ({ ok: true, total: 1, page: 1, page_size: 50, count: 1, cached: false, types: [], platforms: [], rows: [{ id: 'm-1', type: 'methodology', title: 'T', summary: 'S', platforms: [] }] }),
      'ascend-ref-detail': () => detailPayload({
        flow: [
          { step: 1, name: '确认开关', action: '全局搜 seed_all 调用点', check: "grep -rn 'seed_all('", when_to_use: '已开确定性但仍不可复现' },
          { step: 2, name: '看标识', action: 'plog 搜 deterministic', check: '', when_to_use: '' },
        ],
      }),
    })
    let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
    clickButton(tree, '先验知识')
    tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
    clickItem(tree, 'm-1')
    tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
    const text = textOf(tree)
    check(text.indexOf('排查步骤') >= 0 && text.indexOf('Step 1 · 确认开关') >= 0,
      'flow 型按步骤渲染（Step N · name）', text.slice(0, 800))
    check(text.indexOf("grep -rn 'seed_all('") >= 0, 'check 上屏为命令块', text.slice(0, 900))
    check(!!findButton(tree, '复制'), '命令块带一键复制按钮', text.slice(0, 900))
    check(text.indexOf('适用：已开确定性但仍不可复现') >= 0, 'when_to_use 小字备注上屏', text.slice(0, 1000))
    check(text.indexOf('Step 2 · 看标识') >= 0, '多步骤依次渲染', text.slice(0, 1000))
  }
}

section('[知识库 · 客户端] 关联跳转：case → 先验词条 → 相关词条 → 逐层返回')
{
  // case 带 ref_knowledge：详情出「关联先验知识」chips，点击跨分段跳到先验词条；
  // 词条的 related_references / 来源案例可继续跳；返回逐层回退并恢复当时的详情。
  const refEntries = () => ({
    ok: true, total: 1, page: 1, page_size: 50, count: 1, cached: false, domain: '',
    subs: [], categories: [], index_rev: '', synced: true,
    rows: [{ id: 'ascend-determinism-triage', type: 'methodology', title: '确定性失效排查路径',
      summary: '结果不可复现时的分流路径。', domain: 'software', ns: 'methodologies',
      file: 'references/methodologies/ascend-determinism-triage.yaml',
      source_session: '', verification: '', compat: '' }],
  })
  const caseDetail = () => ({
    ok: true,
    entry: {
      id: 'COMMON-SEED-RESET-DETERMINISM', title: '确定性失效', category: 'precision',
      domain: 'software', ns: 'common', file: 'knowledge/common/precision/COMMON-SEED-RESET-DETERMINISM.yaml',
      score: 0.6, compat: '', tags: [], platforms: ['cross'], symptoms: ['不可复现'],
      quickly_check: { primary: null, fallback: null }, diagnosis: [], root_cause: '', fix: '',
      severity: '', fix_type: '', fix_side_effects: [], source_session: '', verification: '',
      investigation_quality: '',
      ref_knowledge: [{ ref: 'ascend-determinism-triage', role: 'fix-methodology' }],
    },
  })
  const refDetail = () => ({
    ok: true,
    entry: {
      id: 'ascend-determinism-triage', type: 'methodology', title: '确定性失效排查路径',
      summary: '结果不可复现时的分流路径。', platforms: ['cross'], frameworks: [], categories: ['precision'],
      related_references: ['ascend-train-precision-triage'],
      status: 'active', last_verified: '2026-09-09',
      sources: [{ type: 'case-derived', cases: ['COMMON-SEED-RESET-DETERMINISM'],
        fetched_at: '2026-09-09', verification: '', url: '', version: '' }],
      file: 'references/methodologies/ascend-determinism-triage.yaml', content: null,
    },
  })
  const detailCalls = []
  const { runtime, main, calls } = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-cached': () => ({ ok: true, cached: false, at: '' }),
    'ascend-kb-entries-list': (args) => {
      // 跳回案例时按 id 找案例行（ref→case 跳转落点）
      detailCalls.push(args)
      const rows = [{ id: 'COMMON-SEED-RESET-DETERMINISM', title: '确定性失效', category: 'precision', score: 0.6,
        domain: 'software', ns: 'common', file: 'knowledge/common/precision/COMMON-SEED-RESET-DETERMINISM.yaml',
        source_session: '', verification: '', compat: '' }]
      return { ok: true, total: 1, page: 1, page_size: 50, count: 1, cached: false,
        domain: '', subs: [], categories: ['precision'], rows: rows }
    },
    'ascend-kb-entry-detail': () => caseDetail(),
    'ascend-kb-recent-cases': () => ({ ok: true, recent: [] }),
    'ascend-ref-list': () => refEntries(),
    'ascend-ref-detail': (args) => { detailCalls.push(args); return refDetail() },
  })
  let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(tree, '案例')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  clickItem(tree, 'COMMON-SEED-RESET-DETERMINISM')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  let text = textOf(tree)
  check(text.indexOf('关联先验知识') >= 0, 'case 带关联时详情出「关联先验知识」区块', text.slice(0, 600))
  check(text.indexOf('修复方法论') >= 0, 'role 显示中文标签（fix-methodology → 修复方法论）', text.slice(0, 700))
  check(!!findButton(tree, 'ascend-determinism-triage'), '关联词条可点击')
  clickButton(tree, 'ascend-determinism-triage')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  text = textOf(tree)
  check(calls.some(c => c.endpoint === 'ascend-ref-detail'), '点击关联词条跨分段跳到先验详情',
    JSON.stringify(calls.map(c => c.endpoint)))
  check(text.indexOf('排查步骤') >= 0 || text.indexOf('确定性失效排查路径') >= 0,
    '先验词条详情打开', text.slice(0, 600))
  check(!!findButton(tree, '← 返回上一层'), '跳转后的返回键是「返回上一层」', text.slice(0, 400))
  check(!!findButton(tree, 'ascend-train-precision-triage'), '相关词条可点击（链式跳转）')
  clickButton(tree, 'ascend-train-precision-triage')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(!!findButton(tree, '← 返回上一层'), '链式跳转后仍可回退')
  clickButton(tree, '← 返回上一层')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(tree).indexOf('来源案例') >= 0, '回退一层回到词条详情（含来源案例区块）', textOf(tree).slice(0, 800))
  check(!!findButton(tree, 'COMMON-SEED-RESET-DETERMINISM'), '来源案例可点击（ref→case 跳转）')
  clickButton(tree, 'COMMON-SEED-RESET-DETERMINISM')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  text = textOf(tree)
  check(calls.some(c => c.endpoint === 'ascend-kb-entry-detail' && c.payload
    && c.payload.id === 'COMMON-SEED-RESET-DETERMINISM'),
    'ref→case 跳转发 entry-detail（带 id，host 兜底扫路径）',
    JSON.stringify(calls.filter(c => c.endpoint === 'ascend-kb-entry-detail')))
  check(text.indexOf('关联先验知识') >= 0, '跳回案例详情，关联区块仍在', text.slice(0, 700))
  clickButton(tree, '← 返回上一层')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(tree).indexOf('来源案例') >= 0, '再回退到词条详情', textOf(tree).slice(0, 800))
  clickButton(tree, '← 返回上一层')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  text = textOf(tree)
  check(text.indexOf('标题甲') >= 0 || text.indexOf('关联先验知识') >= 0 || text.indexOf('案例') >= 0,
    '栈空后回到案例列表视图', text.slice(0, 400))
  check(!findButton(tree, '← 返回上一层'), '栈空不再显示「返回上一层」')
}

section('[知识库 · 客户端] 端点报失败（ok:false）：各槽位同样说「读不到」')
{
  // 端点可达但报失败：与首屏整条读取失败同一套说法，提示条给端点自己的原因与原文。
  const { runtime, main } = await bootClient({
    'ascend-kb-sync-show': () => ({ ok: false, code: 'E_NOT_GIT', message: '当前目录不是 git 检出', detail: 'raw detail' }),
  })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('读取失败：当前目录不是 git 检出。') >= 0 && text.indexOf('raw detail') >= 0
    && !!findButton(tree, '重试'), '提示条给端点的原因、原文与「重试」', text.slice(0, 240))
  const BAD = ['从未核对', '未记录', '未核对', '读不出', '未读到配置', '读不到远端列表',
    '本机没有配置远端', '同步源无处可选']
  const bad = BAD.filter(word => text.indexOf(word) >= 0)
  check(bad.length === 0, '不冒充「没核对 / 没记录 / 没有远端」', bad.join('、') + ' | ' + text.slice(0, 400))
  check((text.match(/读不到/g) || []).length === 5 && (text.match(/来源：这次没读到/g) || []).length === 5
    && text.indexOf('这次没读到本机状态') >= 0 && text.indexOf('归属仓：读不到（这次读取失败）') >= 0,
    '四个读数、五行来源、同步源卡片与归属仓一行说法一致', text.slice(0, 600))
  check(countClass(tree, 'sleu-kb-banner') === 1, '只有一条提示条', String(countClass(tree, 'sleu-kb-banner')))
}

section('[知识库 · 客户端] 重读失败后状态提示条照常带动作；动作进行中「重试」置灰')
{
  // 已有读数（落后 12、可同步）时换会话重读失败：这次失败一条在上，状态提示条在下并带
  // 「立即同步」。同步进行中「重试」置灰，不会再起一次读取。
  const { runtime, main, calls } = await bootClient({
    'ascend-kb-sync-show': (args) => (args && args.sessionId === 's2'
      ? Promise.reject(new Error('重读也失败'))
      : showPayload()),
    'ascend-kb-sync-merge': () => new Promise(() => {}),
  })
  await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's2' })
  const banners = bannersOf(tree)
  check(banners.length === 2 && banners[0].text.indexOf('重读失败：重读也失败') >= 0
    && banners[1].text.indexOf('落后 12 个提交') >= 0 && banners[1].text.indexOf('立即同步') >= 0,
    '这次失败一条在上，状态提示条在下并带「立即同步」', JSON.stringify(banners).slice(0, 400))
  const retry = findButton(tree, '重试')
  check(!!retry && retry.props.disabled === false, '没有动作进行时「重试」可点')
  clickButton(tree, '立即同步')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's2' })
  const busyRetry = findButton(tree, '重试')
  check(!!busyRetry && busyRetry.props.disabled === true, '同步进行中「重试」置灰')
  check(calls.filter(c => c.endpoint === 'ascend-kb-sync-show').length === 2, '没有再起一次读取',
    String(calls.filter(c => c.endpoint === 'ascend-kb-sync-show').length))
}

section('[知识库 · 客户端] 换会话重读：提示条只有进行中；上一条先回来不放开锁')
{
  // 换会话时组件不重挂载 → load 换身份 → 重读：读数留着、动作锁住，提示条不带动作按钮。
  // 上一条重读还没回时又换一次：先回来的那条不能提前放开锁，也不能把旧读数写回页面。
  let resolveS2 = null
  let resolveS3 = null
  const p2 = new Promise((resolve) => { resolveS2 = resolve })
  const p3 = new Promise((resolve) => { resolveS3 = resolve })
  const rev = (local, behind) => {
    const payload = showPayload()
    payload.sync.data.local_rev = local
    payload.sync.data.behind = behind
    return payload
  }
  const { runtime, main, calls } = await bootClient({
    'ascend-kb-sync-show': (args) => {
      const sid = args && args.sessionId
      if (sid === 's2') return p2
      if (sid === 's3') return p3
      return rev('1a2b3c4d5e6f', 12)
    },
  })
  await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's2' })
  let text = textOf(tree)
  check(text.indexOf('正在读取本机状态') >= 0 && text.indexOf('v1a2b3c') >= 0,
    '换会话重读：提示条说正在读取，已有读数留着', text.slice(0, 240))
  check(!findButton(tree, '立即同步') && !findButton(tree, '重试'), '重读中的提示条不带动作按钮')
  check(!!findByProp(tree, 'aria-busy', 'true') && switchesOf(tree).every(el => el.props.disabled === true),
    '重读中整块标 aria-busy，开关锁住')

  await runtime.render(main.component, { view: 'knowledge', sessionId: 's3' })
  resolveS2(rev('bbbbbbb1234', 0))
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's3' })
  text = textOf(tree)
  check(text.indexOf('正在读取本机状态') >= 0 && text.indexOf('v1a2b3c') >= 0 && text.indexOf('vbbbbbb') < 0,
    '上一条先回来：不放开锁，也不把旧读数写回页面', text.slice(0, 240))
  check(!!findByProp(tree, 'aria-busy', 'true') && switchesOf(tree).every(el => el.props.disabled === true),
    '上一条先回来后仍锁住')

  resolveS3(rev('ccccccc1234', 0))
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's3' })
  text = textOf(tree)
  check(text.indexOf('正在读取本机状态') < 0 && text.indexOf('vccccccc') >= 0
    && text.indexOf('本机与远端一致') >= 0, '最后一条回来：读数换成新会话的，提示条换成真实状态',
    text.slice(0, 240))
  check(!findByProp(tree, 'aria-busy', 'true') && switchesOf(tree).every(el => el.props.disabled === false),
    '最后一条回来后动作解锁')
  const showCalls = calls.filter(c => c.endpoint === 'ascend-kb-sync-show').map(c => c.payload.sessionId)
  check(showCalls.join(',') === 's1,s2,s3', '三次会话各发一次读取', showCalls.join(','))
}

section('[知识库 · 客户端] 同步进行中：保留页面，不回占位')
{
  let resolveMerge = null
  const mergePromise = new Promise((resolve) => { resolveMerge = resolve })
  const { runtime, main } = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-merge': () => mergePromise,
  })
  let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(tree, '立即同步')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const busyText = textOf(tree)
  check(busyText.indexOf('读取本机状态') < 0, '同步进行中不回占位', busyText.slice(0, 200))
  check(busyText.indexOf('本机版本') >= 0 && busyText.indexOf('v1a2b3c') >= 0,
    '同步进行中已有读数还在', busyText.slice(0, 240))
  check(busyText.indexOf('同步中') >= 0, '进行中按钮文案为「同步中」', busyText.slice(-320))
  check(hasClass(tree, 'sleu-kb-spin'), '进行中按钮带 spinner', JSON.stringify(collectButtons(tree).map(b => textOf(b).slice(0, 20))))
  check(!!findByProp(tree, 'aria-busy', 'true'), '进行中整块标 aria-busy')
  check(switchByLabel(tree, '自动检查更新').props.disabled === true, '进行中禁用开关')
  check(selectsOf(tree).every(el => el.props.disabled === true), '进行中禁用下拉')
  check(!!findButton(tree, '保存') && findButton(tree, '保存').props.disabled === true, '进行中禁用保存')
  check(!findButton(tree, '设为归属仓'), '进行中不展开归属仓设置')

  resolveMerge({ ok: true, merged: false, reason_code: '', reason_text: '' })
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const doneText = textOf(tree)
  check(doneText.indexOf('已经是最新，没有要合并的提交') >= 0, '动作结束后结果提示落到页面上',
    doneText.slice(0, 240))
  check(doneText.indexOf('v1a2b3c') >= 0 && doneText.indexOf('读取本机状态') < 0,
    '动作后的刷新不再闪占位')
}

section('[知识库 · 客户端] 空态：没有远端')
{
  const payload = showPayload()
  payload.targets = { ok: true, data: { remotes: [], target: null, recommendation: null } }
  const { runtime, main } = await bootClient({ 'ascend-kb-sync-show': () => payload })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('本机没有配置远端') >= 0, '无远端时给一句说明', text.slice(0, 200))
  check(text.indexOf('git remote add origin') >= 0, '无远端时给可复制的命令')
  check(text.indexOf('同步源无处可选') >= 0, '不再显示假的同步源')
  check(text.indexOf('未知错误') < 0, '不写「未知错误」')
}

section('[知识库 · 客户端] 失败态：超时 / 非检出 / 脚本缺失')
{
  for (const item of [
    { code: 'E_TIMEOUT', want: '请求超时' },
    { code: 'E_NOT_GIT', want: '当前目录不是 git 检出' },
    { code: 'E_NO_SCRIPT', want: '当前工作目录中找不到同步脚本 scripts/kb_sync.py' },
  ]) {
    const payload = showPayload()
    payload.sync = { ok: false, code: item.code, message: '原值不该直接上屏', detail: 'raw detail' }
    const { runtime, main } = await bootClient({ 'ascend-kb-sync-show': () => payload })
    const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
    const text = textOf(tree)
    check(text.indexOf(item.want) >= 0, item.code + ' → 「' + item.want + '」', text.slice(0, 200))
    check(text.indexOf('未知错误') < 0, item.code + ' 不写「未知错误」')
    check(text.indexOf('raw detail') >= 0, item.code + ' 原文保留在 detail 行')
  check(!!findButton(tree, '重试'), item.code + ' 给「重试」入口')
  }
}

section('[知识库 · 客户端] 失败态：远端列表读不到')
{
  const payload = showPayload()
  payload.targets = { ok: false, code: 'E_NO_SCRIPT', message: '脚本 scripts/pr_status.py 不存在' }
  const { runtime, main } = await bootClient({ 'ascend-kb-sync-show': () => payload })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('读不到远端列表') >= 0, '远端列表失败时说明这一段的缺口', text.slice(0, 200))
  check(text.indexOf('本机没有配置远端') < 0, '远端列表失败不冒充「没有远端」')
  check(text.indexOf('同步源') >= 0, '同步源卡片仍在（其余读数不受影响）')
}

section('[知识库 · 客户端] 状态：离线授权 / 已关闭 / 从未核对 / 未拉取')
{
  const offline = showPayload()
  offline.sync.state = 'offline'
  offline.sync.error = { code: 'E_OFFLINE', message: '离线部署（deployment.yaml）' }
  offline.sync.data.offline = true
  offline.sync.data.offline_source = 'deployment.yaml'
  offline.sync.data.reason = 'offline'
  {
    const { runtime, main } = await bootClient({ 'ascend-kb-sync-show': () => offline })
    const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
    const text = textOf(tree)
    check(text.indexOf('离线部署（deployment.yaml）') >= 0, '离线部署给一句状态', text.slice(0, 200))
    check(text.indexOf('来源：部署声明（offline）') >= 0, '开关来源标「部署声明（offline）」')
    check(switchesOf(tree).every(el => el.props.disabled === true), '离线时三个开关都禁用')
  }
  const disabled = showPayload()
  disabled.sync.state = 'disabled'
  disabled.sync.error = { code: 'E_DISABLED', message: '同步已关闭（个人设置）' }
  disabled.sync.data.enabled = false
  disabled.sync.data.reason = 'disabled'
  disabled.sync.data.config = { auto_check: false, auto_merge: true, check_enabled: true, check_minutes: 30, source: 'personal' }
  {
    const { runtime, main } = await bootClient({ 'ascend-kb-sync-show': () => disabled })
    const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
    const text = textOf(tree)
    check(text.indexOf('已关闭（个人设置）') >= 0, '个人设置关闭时给「已关闭」状态', text.slice(0, 200))
    check(switchByLabel(tree, '自动检查更新').props['aria-checked'] === 'false', '关闭时开关显示关闭')
    // 「自动检查更新」只管自动路径：手动同步走 --merge --force，不受它拦。
    check(!!findButton(tree, '立即同步'), '已关闭仍给「立即同步」（手动同步不受这个开关影响）')
    check(text.indexOf('后台提醒检查与「立即同步」不受这个开关影响') >= 0,
      '已关闭时说明提醒检查与手动同步不受影响', text.slice(0, 320))
  }
  const never = showPayload()
  never.sync.data.last_checked = null
  never.sync.data.behind = null
  {
    const { runtime, main } = await bootClient({ 'ascend-kb-sync-show': () => never })
    const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
    const text = textOf(tree)
    check(text.indexOf('从未核对') >= 0, '从未核对时如实显示')
    check(text.indexOf('还没有核对过远端') >= 0, '从未核对时给下一步')
  }
  const unreadable = showPayload()
  unreadable.sync.data.behind = null
  unreadable.sync.data.last_checked = minutesAgo(5)
  {
    const { runtime, main } = await bootClient({ 'ascend-kb-sync-show': () => unreadable })
    const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
    const text = textOf(tree)
    check(text.indexOf('读不到落后的提交数') >= 0, '落后数读不出时明说读不出', text.slice(0, 200))
    check(text.indexOf('读不出') >= 0, '数值格写「读不出」而不是 0')
  }
  const unfetched = showPayload()
  unfetched.sync.state = 'unfetched'
  unfetched.sync.data.remote_rev = ''
  unfetched.sync.data.behind = null
  unfetched.sync.data.last_checked = null
  {
    const { runtime, main } = await bootClient({ 'ascend-kb-sync-show': () => unfetched })
    const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
    const text = textOf(tree)
    check(text.indexOf('远端分支还没拉取过（origin/main）') >= 0, '还没拉取过远端时给一句状态', text.slice(0, 200))
  }
}

section('[知识库 · 客户端] 合并前同名文件：预告与归档回执')
{
  const payload = showPayload()
  Object.assign(payload.sync.data, {
    collisions: ['proposals/signals/a.yaml'],
    collisions_archive: ['proposals/signals/a.yaml'],
    collisions_block: [],
  })
  const { runtime, main } = await bootClient({ 'ascend-kb-sync-show': () => payload })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('这次同步会先把 1 个本地未入库信号归档到 .local/kb-sync-archive/') >= 0,
    '同名文件在信号目录：横幅预告会归档', text.slice(0, 400))

  const blockedPayload = showPayload()
  Object.assign(blockedPayload.sync.data, {
    collisions: ['knowledge/a.yaml'],
    collisions_archive: [],
    collisions_block: ['knowledge/a.yaml'],
  })
  const blocked = await bootClient({ 'ascend-kb-sync-show': () => blockedPayload })
  const blockedText = textOf(await blocked.runtime.render(blocked.main.component, { view: 'knowledge', sessionId: 's1' }))
  check(blockedText.indexOf('会挡住合并：knowledge/a.yaml') >= 0,
    '自动归档目录以外的同名文件：横幅预告会挡住合并', blockedText.slice(0, 400))

  const rescued = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-merge': () => ({
      ok: true, merged: true, merged_rev: '9f8e7d', previous_rev: '1a2b3c', behind: 12,
      rescued: ['proposals/signals/a.yaml'], archive_dir: '.local/kb-sync-archive/20261204-112712',
    }),
  })
  let mergedTree = await rescued.runtime.render(rescued.main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(mergedTree, '立即同步')
  mergedTree = await rescued.runtime.render(rescued.main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(mergedTree).indexOf('已归档 1 个本地未入库信号到 .local/kb-sync-archive/20261204-112712') >= 0,
    '合并回执说清归档数量与目录', textOf(mergedTree).slice(0, 400))

  const blockedMerge = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-merge': () => ({
      ok: true, merged: false, reason_code: 'E_UNTRACKED',
      blocking_paths: ['knowledge/a.yaml'],
    }),
  })
  let blockedTree = await blockedMerge.runtime.render(blockedMerge.main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(blockedTree, '立即同步')
  blockedTree = await blockedMerge.runtime.render(blockedMerge.main.component, { view: 'knowledge', sessionId: 's1' })
  const blockedMergeText = textOf(blockedTree)
  check(blockedMergeText.indexOf('本地有 1 个未跟踪的同名文件或目录会挡住合并') >= 0,
    '会挡住合并时把文件数量说出来', blockedMergeText.slice(0, 400))
  check(blockedMergeText.indexOf('knowledge/a.yaml') >= 0 && blockedMergeText.indexOf('移走或提交') >= 0,
    '会挡住合并时给文件名与下一步', blockedMergeText.slice(0, 500))

  const truncatedPayload = showPayload()
  Object.assign(truncatedPayload.sync.data, {
    collisions: ['proposals/signals/a.yaml'],
    collisions_archive: ['proposals/signals/a.yaml'],
    collisions_block: [],
    collisions_truncated: true,
  })
  const truncatedShow = await bootClient({ 'ascend-kb-sync-show': () => truncatedPayload })
  const truncatedText = textOf(await truncatedShow.runtime.render(truncatedShow.main.component, { view: 'knowledge', sessionId: 's1' }))
  check(truncatedText.indexOf('未跟踪同名文件超过上限，本次不会自动合并') >= 0,
    '清单超限：横幅只说超限', truncatedText.slice(0, 400))
  check(truncatedText.indexOf('会先把 1 个') < 0,
    '清单超限：横幅不再预告归档', truncatedText.slice(0, 400))

  const truncatedMerge = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-merge': () => ({ ok: true, merged: false, reason_code: 'E_UNTRACKED', collisions_truncated: true }),
  })
  let truncatedTree = await truncatedMerge.runtime.render(truncatedMerge.main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(truncatedTree, '立即同步')
  truncatedTree = await truncatedMerge.runtime.render(truncatedMerge.main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(truncatedTree).indexOf('未跟踪同名文件超过上限') >= 0
    && textOf(truncatedTree).indexOf('kb_sync.py --show') >= 0,
    '清单超限：给查看清单的命令', textOf(truncatedTree).slice(0, 400))

  const archiveFailed = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-merge': () => ({
      ok: true, merged: false, reason_code: 'E_UNTRACKED',
      archive_error: 'Permission denied',
      rescued: ['proposals/signals/a.yaml'],
      archive_dir: '.local/kb-sync-archive/20261204-112712',
    }),
  })
  let failedTree = await archiveFailed.runtime.render(archiveFailed.main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(failedTree, '立即同步')
  failedTree = await archiveFailed.runtime.render(archiveFailed.main.component, { view: 'knowledge', sessionId: 's1' })
  const failedText = textOf(failedTree)
  check(failedText.indexOf('归档本地未入库信号失败') >= 0
    && failedText.indexOf('已归档 1 个本地未入库信号') >= 0,
    '归档失败：说清失败并报出已归档数量', failedText.slice(0, 400))
}

section('[知识库 · 客户端] 同步结果：成功 / 未自动合并 / 失败')
{
  const { runtime, main } = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-merge': () => ({ ok: true, merged: true, merged_rev: '9f8e7d', previous_rev: '1a2b3c', behind: 12,
      surface: { knowledge: 3, routing: 0, reference: 1, methodology: 0, panel: 2, other: 0 } }),
  })
  let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(tree, '立即同步')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('已同步到 v9f8e7d') >= 0, '成功提示给到目标版本', text.slice(0, 240))
  check(text.indexOf('原 v1a2b3c') >= 0 && text.indexOf('落后 12 个提交') >= 0, '成功提示给到原版本与差数')
  check(text.indexOf('git reset --hard ORIG_HEAD') >= 0, '成功提示给回滚命令')
  check(text.indexOf('面板代码也会更新：刷新页面加载界面改动，宿主半有改动需重启 DSH') >= 0,
    '同步带进面板代码时，成功提示按刷新/重启分档说明', text.slice(0, 320))

  const notMerged = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-merge': () => ({
      ok: true, merged: false, reason_code: 'E_AUTO_MERGE_OFF', reason_text: '自动合并已关闭',
    }),
  })
  let t2 = await notMerged.runtime.render(notMerged.main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(t2, '立即同步')
  t2 = await notMerged.runtime.render(notMerged.main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(t2).indexOf('没有自动合并：自动合并已关闭') >= 0, '未自动合并时把原因写出来',
    textOf(t2).slice(0, 240))

  const sameRepoMerge = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-merge': () => ({
      ok: true, merged: false, reason_code: 'E_SAME_REPO', reason_text: '配置远端与 origin 不同源',
    }),
  })
  let t5 = await sameRepoMerge.runtime.render(sameRepoMerge.main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(t5, '立即同步')
  t5 = await sameRepoMerge.runtime.render(sameRepoMerge.main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(t5).indexOf('同步源与归属仓不同源，未自动合并') >= 0,
    '同源校验不一致时不给合并，并写清原因', textOf(t5).slice(0, 240))
  check(!!findButton(t5, '把 origin 设为归属仓'), '同源校验不一致的提示带「设为归属仓」按钮')

  const nothing = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-merge': () => ({ ok: true, merged: false, reason_code: '', reason_text: '' }),
  })
  let t4 = await nothing.runtime.render(nothing.main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(t4, '立即同步')
  t4 = await nothing.runtime.render(nothing.main.component, { view: 'knowledge', sessionId: 's1' })
  check(textOf(t4).indexOf('已经是最新，没有要合并的提交') >= 0, '没有可合并的提交时给「已经是最新」',
    textOf(t4).slice(0, 240))

  const failed = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-merge': () => ({ ok: false, code: 'E_TIMEOUT', detail: 'stderr 原文' }),
  })
  let t3 = await failed.runtime.render(failed.main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(t3, '立即同步')
  t3 = await failed.runtime.render(failed.main.component, { view: 'knowledge', sessionId: 's1' })
  const failText = textOf(t3)
  check(failText.indexOf('同步失败：请求超时') >= 0, '同步失败按原因给中文', failText.slice(0, 240))
  check(failText.indexOf('stderr 原文') >= 0, '同步失败保留脚本原文')
  check(failText.indexOf('未知错误') < 0, '同步失败不写「未知错误」')
}

section('[知识库 · 客户端] 失败态：网络原因与 git 原始输出')
{
  const failed = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-merge': () => ({
      ok: false, code: 'E_NETWORK', message: '连不上远端（网络或代理）',
      detail: "fatal: unable to access 'https://github.com/org/repo.git/': "
        + 'Failed to connect to 127.0.0.1 port 7897: Connection refused',
    }),
  })
  let tree = await failed.runtime.render(failed.main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(tree, '立即同步')
  tree = await failed.runtime.render(failed.main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('同步失败：连不上远端') >= 0, '网络失败按原因给中文', text.slice(0, 240))
  check(text.indexOf('Failed to connect to 127.0.0.1 port 7897') >= 0,
    '网络失败显示 git 原始输出', text.slice(0, 360))
  check(text.indexOf('检查网络与代理') >= 0, '网络失败给可执行动作', text.slice(0, 360))

  // 旧脚本被失败缓存挡下：没重试，不是同步失败。
  const cached = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-kb-sync-merge': () => ({
      ok: false, code: 'E_SKIPPED', message: '10 分钟内的失败还在缓存里，本次没有重试',
      detail: 'fatal: 上一次的失败',
    }),
  })
  let cachedTree = await cached.runtime.render(cached.main.component, { view: 'knowledge', sessionId: 's1' })
  clickButton(cachedTree, '立即同步')
  cachedTree = await cached.runtime.render(cached.main.component, { view: 'knowledge', sessionId: 's1' })
  const cachedText = textOf(cachedTree)
  check(cachedText.indexOf('本次没有重试') >= 0, '缓存跳过时说明本次没有重试', cachedText.slice(0, 240))
  check(cachedText.indexOf('同步失败：') < 0, '缓存跳过不报同步失败', cachedText.slice(0, 240))
  check(cachedText.indexOf('fatal: 上一次的失败') >= 0, '缓存跳过仍带上次的原始输出', cachedText.slice(0, 360))
}

section('[知识库 · 客户端] 上次同步失败：重新打开本页仍显示原因')
{
  const payload = showPayload()
  payload.sync.data.last_reason = 'network'
  payload.sync.data.last_error = "fatal: unable to access 'https://github.com/org/repo.git/': "
    + 'Failed to connect to 127.0.0.1 port 7897: Connection refused'
  payload.sync.data.last_failure = { code: 'E_NETWORK', message: '连不上远端（网络或代理）' }
  const { runtime, main } = await bootClient({ 'ascend-kb-sync-show': () => payload })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('上次同步失败：连不上远端') >= 0, '失败原因重新打开也显示', text.slice(0, 260))
  check(text.indexOf('Failed to connect to 127.0.0.1 port 7897') >= 0,
    '失败 banner 带 git 原始输出', text.slice(0, 400))
}

section('[知识库 · 客户端] 后台检查失败：与同步失败分开说，给真实原因')
{
  const payload = showPayload()
  payload.sync.data.last_reason = 'credential'
  payload.sync.data.last_error = 'Host key verification failed.'
  payload.sync.data.last_source = 'check'
  payload.sync.data.last_failure = { code: 'E_CREDENTIAL', message: '拿不到 git 凭据（SSH 密钥或 known_hosts 读不到）' }
  const { runtime, main } = await bootClient({ 'ascend-kb-sync-show': () => payload })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('上次后台检查失败：Git 认证失败') >= 0, '后台检查失败不冒充「同步失败」', text.slice(0, 260))
  check(text.indexOf('Host key verification failed.') >= 0, '失败 banner 带 ssh 自己的原因行', text.slice(0, 420))
  check(text.indexOf('python3 scripts/kb_sync.py --merge --force') >= 0,
    '拿不到凭据时给终端核对命令', text.slice(0, 520))
}

section('[知识库 · 客户端] 提醒检查已关闭：后台检查失败只留一句说明')
{
  const payload = showPayload()
  payload.sync.data.last_reason = 'credential'
  payload.sync.data.last_error = 'Host key verification failed.'
  payload.sync.data.last_source = 'check'
  payload.sync.data.last_failure = { code: 'E_CREDENTIAL', message: '拿不到 git 凭据（SSH 密钥或 known_hosts 读不到）' }
  payload.sync.data.config = Object.assign({}, payload.sync.data.config, { check_enabled: false })
  const { runtime, main } = await bootClient({ 'ascend-kb-sync-show': () => payload })
  const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const text = textOf(tree)
  check(text.indexOf('提醒检查已关闭，上次后台检查失败') >= 0,
    '关掉提醒检查后不再用失败横幅，改为一句说明', text.slice(0, 300))
}

section('[知识库 · 客户端] 凭据失败：提示按「后台检查用完全权限」分流')
{
  const base = () => {
    const payload = showPayload()
    payload.sync.data.last_reason = 'credential'
    payload.sync.data.last_error = 'Host key verification failed.'
    payload.sync.data.last_source = 'check'
    payload.sync.data.last_failure = { code: 'E_CREDENTIAL', message: '拿不到 git 凭据（SSH 主机密钥校验失败或密钥不可用，或 https 认证失败）' }
    return payload
  }
  const offPayload = base()
  offPayload.sync.data.config = Object.assign({}, offPayload.sync.data.config, { check_full_access: false })
  const off = await bootClient({ 'ascend-kb-sync-show': () => offPayload })
  const offTree = await off.runtime.render(off.main.component, { view: 'knowledge', sessionId: 's1' })
  const offText = textOf(offTree)
  check(offText.indexOf('后台检查没开完全权限') >= 0 && offText.indexOf('「后台检查用完全权限」') >= 0,
    '没开完全权限时，提示指到开关', offText.slice(0, 620))

  const onPayload = base()
  const on = await bootClient({ 'ascend-kb-sync-show': () => onPayload })
  const onTree = await on.runtime.render(on.main.component, { view: 'knowledge', sessionId: 's1' })
  const onText = textOf(onTree)
  check(onText.indexOf('当前设置已用完全权限') >= 0 && onText.indexOf('复核 git 凭据') >= 0
    && onText.indexOf('上次失败可能发生在打开开关之前') >= 0,
    '已用完全权限仍失败时，提示去终端复核凭据并说明可能是旧失败', onText.slice(0, 680))
}

section('[知识库 · 客户端] DSH 插件块：状态、明细、安装与待重启')
{
  const pluginStatusDoc = (over) => Object.assign({
    ok: true, state: 'ok', profile: 'web', channel: 'cli', total: 7, ready: 5, pending_count: 2,
    summary: '5/7 已就绪，2 个待装', can_apply: true, apply_block_reason: '',
    packages: [
      { name: 'dsh-sleuth-panels', state: 'keep', kind: 'link', text: 'dsh-sleuth-panels：link 安装（指向本仓，仓库 0.11.30）' },
      { name: 'dsh-rsi-observatory', state: 'install', kind: '未登记', text: 'dsh-rsi-observatory：未装' },
    ],
    blocked: [],
    restart_pending: { active: false, packages: [], written_at_ms: null, message: '' },
  }, over || {})
  const base = pluginStatusDoc()
  const appliedStatus = pluginStatusDoc({
    ready: 7, pending_count: 0, summary: '已装 7/7，全部最新', can_apply: false,
    packages: base.packages.map(p => p.state === 'keep' ? p : Object.assign({}, p, {
      state: 'keep', kind: 'link', text: p.name + '：link 安装（指向本仓，仓库 1.0.0）',
    })),
    restart_pending: { active: true, packages: ['dsh-rsi-observatory'], written_at_ms: 123,
      message: '已安装或更新 1 个插件，需完全退出并重开 DSH Desktop 生效：dsh-rsi-observatory' },
  })
  const applyDoc = {
    ok: true, state: 'done',
    message: '已完成；刷新页面看是否生效，没变再完全退出并重开 DSH Desktop。',
    actions: [], failed: [], deferred: [], blocked: [], verify_failed: [], verify_error: '',
    restart: { need_restart: [], refresh_only: [], unknown: ['dsh-rsi-observatory'],
      message: '刷新页面看是否生效，没变再完全退出并重开 DSH Desktop：dsh-rsi-observatory' },
    status: appliedStatus,
  }
  const { runtime, main, calls } = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-plugins-status': () => pluginStatusDoc(),
    'ascend-plugins-apply': () => applyDoc,
  })
  let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  let text = textOf(tree)
  check(calls.some(c => c.endpoint === 'ascend-plugins-status'), '打开知识库页查插件状态',
    JSON.stringify(calls.map(c => c.endpoint)))
  check(text.indexOf('DSH 插件') >= 0 && text.indexOf('5/7 已就绪，2 个待装') >= 0, '插件块显示汇总状态', text.slice(0, 400))
  const applyBtn = findButton(tree, '安装/更新 DSH 插件')
  check(!!applyBtn && applyBtn.props.disabled === false, '有待处理项时给主按钮')
  check(text.indexOf('dsh-rsi-observatory：未装') < 0, '七个包明细默认收起')
  clickButton(tree, '七个包明细')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  text = textOf(tree)
  check(text.indexOf('dsh-rsi-observatory：未装') >= 0, '展开后看到逐包明细')
  clickButton(tree, '安装/更新 DSH 插件')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  text = textOf(tree)
  const applyCall = calls.filter(c => c.endpoint === 'ascend-plugins-apply').pop()
  check(!!applyCall && applyCall.payload.sessionId === 's1', '点主按钮发 ascend-plugins-apply',
    JSON.stringify(applyCall && applyCall.payload))
  check(text.indexOf('已装 7/7，全部最新') >= 0, '执行后状态刷新为已装齐')
  check(text.indexOf('需完全退出并重开 DSH Desktop 生效') >= 0, '待重启提示保留在插件块里', text.slice(0, 500))
  check(!!findButton(tree, '重新检查'), '已装齐后主按钮让位给「重新检查」')
}

section('[知识库 · 客户端] DSH 插件块：缺 Node / 无通道 / 部分失败')
{
  const baseStatus = (over) => Object.assign({
    ok: true, state: 'ok', profile: 'web', channel: 'cli', total: 7, ready: 5, pending_count: 2,
    summary: '5/7 已就绪，2 个待装', can_apply: true, apply_block_reason: '',
    packages: [{ name: 'dsh-rsi-observatory', state: 'install', kind: '未登记', text: 'dsh-rsi-observatory：未装' }],
    blocked: [],
    restart_pending: { active: false, packages: [], written_at_ms: null, message: '' },
  }, over || {})
  {
    const { runtime, main } = await bootClient({
      'ascend-kb-sync-show': () => showPayload(),
      'ascend-plugins-status': () => baseStatus({
        state: 'no-node', reason: '本机没有 Node（插件检查脚本要用它）',
        summary: '无法检查：本机没有 Node（插件检查脚本要用它）', total: 0, ready: 0,
        pending_count: 0, can_apply: false, packages: [],
      }),
    })
    const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
    const text = textOf(tree)
    check(text.indexOf('无法检查：本机没有 Node') >= 0, '缺 Node 时插件块直接说无法检查', text.slice(0, 400))
    check(!findButton(tree, '安装/更新 DSH 插件'), '缺 Node 时不给安装主按钮')
    check(!!findButton(tree, '重新检查'), '缺 Node 时保留「重新检查」')
  }
  {
    const { runtime, main } = await bootClient({
      'ascend-kb-sync-show': () => showPayload(),
      'ascend-plugins-status': () => baseStatus({
        channel: 'none', can_apply: false,
        apply_block_reason: '找不到 DSH 命令行，也没有运行中实例的地址与 token',
      }),
    })
    const tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
    const text = textOf(tree)
    check(text.indexOf('当前不能直接安装') >= 0 && text.indexOf('python3 scripts/install.py --no-update --no-doctor') >= 0,
      '没有安装通道时给原因与可复制的手动命令', text.slice(0, 500))
    check(!findButton(tree, '安装/更新 DSH 插件'), '没有安装通道时不给安装主按钮')
  }
  {
    const pendingDoc = baseStatus()
    const partial = {
      ok: true, state: 'partial', message: '部分插件没装成功：dsh-rsi-observatory',
      actions: [{ name: 'dsh-rsi-observatory', action: 'install', route: 'cli', ok: false, exit_code: 1,
        restart: 'none', restart_reason: '', output_tail: 'pnpm 拉取失败' }],
      failed: ['dsh-rsi-observatory'], deferred: [], blocked: [], verify_failed: [], verify_error: '',
      restart: { need_restart: [], refresh_only: [], unknown: [], message: '' },
      status: pendingDoc,
    }
    const { runtime, main } = await bootClient({
      'ascend-kb-sync-show': () => showPayload(),
      'ascend-plugins-status': () => pendingDoc,
      'ascend-plugins-apply': () => partial,
    })
    let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
    clickButton(tree, '安装/更新 DSH 插件')
    tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
    const text = textOf(tree)
    check(text.indexOf('部分插件没装成功：dsh-rsi-observatory') >= 0, '部分失败时提示失败包名', text.slice(0, 500))
    check(text.indexOf('pnpm 拉取失败') >= 0, '失败详情自动展开显示原因')
    check(text.indexOf('dsh-rsi-observatory：未装') >= 0, '失败时七个包明细自动展开')
  }
}

section('[知识库 · 客户端] 同步成功后重新检查插件状态')
{
  let statusCalls = 0
  const { runtime, main } = await bootClient({
    'ascend-kb-sync-show': () => showPayload(),
    'ascend-plugins-status': () => {
      statusCalls += 1
      return { ok: true, state: 'ok', profile: 'web', channel: 'cli', total: 7, ready: 5, pending_count: 2,
        summary: '5/7 已就绪，2 个待装', can_apply: true, apply_block_reason: '', packages: [], blocked: [],
        restart_pending: { active: false, packages: [], written_at_ms: null, message: '' } }
    },
    'ascend-kb-sync-merge': () => ({
      ok: true, merged: true, merged_rev: '9f8e7d', previous_rev: '1a2b3c', behind: 12,
      surface: { knowledge: 0, panel: 2, reference: 0, routing: 0, methodology: 0, other: 0 },
      rescued: [], blocking_paths: [],
    }),
  })
  let tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  const before = statusCalls
  clickButton(tree, '立即同步')
  tree = await runtime.render(main.component, { view: 'knowledge', sessionId: 's1' })
  check(statusCalls > before, '同步成功后重新检查插件状态', String(statusCalls) + ' / ' + String(before))
  check(textOf(tree).indexOf('面板代码也会更新：刷新页面加载界面改动，宿主半有改动需重启 DSH') >= 0,
    '同步成功提示按刷新/重启分档说明', textOf(tree).slice(0, 400))
  check(textOf(tree).indexOf('有 2 个 DSH 插件待更新，见下方插件块') >= 0,
    '同步成功且插件有变化时，提示条追加待更新提示', textOf(tree).slice(0, 500))
}

// ── 宿主半：用假 ctx 装 lib/index.js，直接走 RPC ────────────────────────────
function makeShell(plan) {
  const commands = []
  return {
    commands,
    resolve: (spec) => spec,
    run: async (spec) => {
      const command = String((spec && spec.command) || '')
      commands.push(command)
      if (/--version/.test(command)) {
        return { exitCode: 0, stdout: { text: 'Python 3.13.0' }, stderr: { text: '' }, timedOut: false }
      }
      return plan(command)
    },
  }
}
const okStdout = (text) => ({ exitCode: 0, stdout: { text }, stderr: { text: '' }, timedOut: false })
const failStdout = (exitCode, stderr, timedOut) => ({
  exitCode, stdout: { text: '' }, stderr: { text: stderr }, timedOut: !!timedOut,
})

async function bootHost(plan, fsSvc) {
  const mod = await import(HOST_URL + '?host=' + (importSeq += 1))
  const shell = makeShell(plan)
  const record = { route: null }
  const sessions = {
    get: () => ({ header: { cwd: ROOT } }),
    list: () => [{ header: { cwd: ROOT } }],
  }
  const ctx = {
    get(name) {
      if (name === 'connection') return { requestRejection: () => undefined }
      if (name === 'sessions') return sessions
      if (name === 'shell') return shell
      if (name === 'fs') return fsSvc
      return undefined
    },
    tools: { register() { return () => {} } },
    webServer: { register(route) { record.route = route; return async () => {} } },
    inject(deps, callback) { return callback(ctx) },
    effect(fn) { const d = fn(); return typeof d === 'function' ? d : () => {} },
    on() { return () => {} },
  }
  mod.apply(ctx)
  return { call: (endpoint, payload) => callRoute(record.route, endpoint, payload), shell }
}

function callRoute(route, endpoint, payload) {
  return new Promise((resolve, reject) => {
    const body = Buffer.from(JSON.stringify({
      type: 'client-request', rpcId: 'r-smoke', method: endpoint, payload: payload || {},
    }))
    const req = {
      method: 'POST',
      url: CHANNEL + '/' + endpoint,
      async *[Symbol.asyncIterator]() { yield body },
    }
    const res = {
      statusCode: 0,
      headers: {},
      setHeader() {},
      writeHead(code) { this.statusCode = code },
      end(text) {
        let parsed = null
        try { parsed = JSON.parse(String(text)) } catch (e) { parsed = null }
        resolve({ statusCode: this.statusCode || 200, parsed })
      },
    }
    Promise.resolve(route.handler(req, res)).catch(reject)
  })
}
function valueOf(out) {
  return out && out.parsed && out.parsed.result ? out.parsed.result.value : undefined
}

// 形状对齐脚本真实输出（字段名以 scripts/kb_sync.py 与 scripts/pr_status.py 为准）。
// 三个状态字段是脚本的真实取值：enabled（开关）、offline（部署声明）、reason（本次结果）；
// same_repo 是同源校验结果。`last_checked` 是面板从 last_ok_at / attempted_at 映射出的读数，
// 只出现在上面 showPayload() 的 sync.data 里，不是 `--show --json` 的原始字段。
const showDoc = {
  ok: true,
  enabled: true,
  offline: false,
  reason: '',
  remote: 'origin', branch: 'main',
  local_rev: '1a2b3c', remote_rev: '9f8e7d',
  behind: 12, ahead: 0,
  surface: { knowledge: 3, reference: 1, methodology: 0, panel: 2 },
  merge: 'none', skipped: false, config: 'file',
  same_repo: true,
  identity_remote: 'origin', identity_url: 'git@github.com:org/repo.git',
  identity_explicit: false, identity_resolved: true,
  local_rev_before: '1a2b3c', behind_before: 12,
  last_ok_at: '2026-11-04T14:30:00+08:00', attempted_at: '2026-11-04T14:30:00+08:00',
  last_reason: '', config_error: '',
}
const settingsDoc = {
  ok: true,
  ledger: {},
  sha256: null,
  settings: {
    path: '.local/settings.json', config: 'file', problem: '',
    sync: { remote: 'origin', branch: 'main', enabled: true, auto_merge: true, check_enabled: false, check_minutes: 15, check_full_access: false },
    target: { remote: 'origin', base: 'main' },
  },
  settings_sha256: SETTINGS_SHA,
}
const targetsDoc = {
  ok: true,
  target: { remote: 'origin', base: 'main' },
  remotes: [
    { name: 'origin', url: 'git@github.com:org/repo.git', host: 'github.com', base: 'main', last_used: '2026-11-04T13:00:00+08:00' },
  ],
  recommendation: { remote: 'origin', base: 'main', reason: '上次选择的目标' },
  sha256: null,
}

function defaultPlan(overrides) {
  const map = Object.assign({
    'kb_sync --show': () => okStdout(JSON.stringify(showDoc)),
    'pr_status --json': () => okStdout(JSON.stringify(settingsDoc)),
    'pr_status --list-targets': () => okStdout(JSON.stringify(targetsDoc)),
    'kb_sync --merge': () => okStdout(JSON.stringify({
      ok: true, merge: 'ff-only', local_rev: '9f8e7d', local_rev_before: '1a2b3c',
      behind_before: 12, behind: 0, reason: '',
    })),
    'pr_status --set-sync': () => okStdout(JSON.stringify({
      ok: true, sync: { remote: 'origin', branch: 'main', enabled: true, auto_merge: true },
      config: 'file', config_problem: '', settings: '.local/settings.json', sha256: 'b'.repeat(64),
    })),
    'pr_status --set-identity': () => okStdout(JSON.stringify({
      ok: true,
      identity: { remote: 'gitcode', url: 'git@gitcode.com:org/repo.git', explicit: true, resolved: true },
      sha256: 'c'.repeat(64),
    })),
    'plugins_sync --status': () => okStdout(JSON.stringify({
      state: 'ok', reason: '', detail: '', profile: 'web', channel: 'cli', total: 7, ready: 7,
      pending_count: 0, summary: '已装 7/7，全部最新', can_apply: false, apply_block_reason: '',
      packages: [], blocked: [],
      restart_pending: { active: false, packages: [], written_at_ms: null, message: '' },
    })),
    'plugins_sync --apply': () => okStdout(JSON.stringify({
      state: 'done', message: '已完成。', reason: '', detail: '', profile: 'web', channel: 'cli',
      before_summary: '', actions: [], failed: [], deferred: [], blocked: [], verify_failed: [], verify_error: '',
      restart: { need_restart: [], refresh_only: [], unknown: [], message: '' },
      status: { state: 'ok', profile: 'web', total: 7, ready: 7, pending_count: 0,
        summary: '已装 7/7，全部最新', can_apply: false, apply_block_reason: '', packages: [], blocked: [],
        restart_pending: { active: false, packages: [], written_at_ms: null, message: '' } },
    })),
  }, overrides || {})
  return (command) => {
    // `pr_status --list-targets` 也带 --json，先判更长的那个。
    if (/plugins_sync\.py --status/.test(command)) return map['plugins_sync --status'](command)
    if (/plugins_sync\.py --apply/.test(command)) return map['plugins_sync --apply'](command)
    if (/pr_status\.py --list-targets/.test(command)) return map['pr_status --list-targets'](command)
    if (/pr_status\.py --set-sync/.test(command)) return map['pr_status --set-sync'](command)
    if (/pr_status\.py --set-identity/.test(command)) return map['pr_status --set-identity'](command)
    if (/pr_status\.py --json/.test(command)) return map['pr_status --json'](command)
    if (/kb_sync\.py --cached/.test(command)) return map['kb_sync --cached'](command)
    if (/kb_sync\.py --show/.test(command)) return map['kb_sync --show'](command)
    if (/kb_sync\.py --merge/.test(command)) return map['kb_sync --merge'](command)
    return failStdout(1, 'unexpected command: ' + command)
  }
}

section('[知识库 · host] DSH 插件状态与更新端点')
{
  const host = await bootHost(defaultPlan())
  const st = valueOf(await host.call('ascend-plugins-status', { sessionId: 's1' }))
  check(st && st.ok === true && st.state === 'ok' && st.summary === '已装 7/7，全部最新',
    '状态端点转出插件状态', JSON.stringify(st))
  const statusCmd = host.shell.commands.filter(c => c.includes('plugins_sync.py')).pop() || ''
  check(/plugins_sync\.py --status --json --host-start-ms \d+/.test(statusCmd),
    '状态端点走 --status --json 并带宿主启动时间', statusCmd)
  const ap = valueOf(await host.call('ascend-plugins-apply', { sessionId: 's1' }))
  check(ap && ap.ok === true && ap.state === 'done', '更新端点转出执行结果', JSON.stringify(ap))
  const applyCmd = host.shell.commands.filter(c => c.includes('plugins_sync.py')).pop() || ''
  check(/plugins_sync\.py --apply --json --mark-restart --host-start-ms \d+/.test(applyCmd),
    '更新端点走 --apply --json --mark-restart 并带宿主启动时间', applyCmd)
  const failHost = await bootHost(defaultPlan({ 'plugins_sync --status': () => failStdout(1, 'boom') }))
  const bad = valueOf(await failHost.call('ascend-plugins-status', { sessionId: 's1' }))
  check(bad && bad.ok === false && bad.code === 'E_SCRIPT', '插件状态脚本报错按统一失败信封返回', JSON.stringify(bad))
}

section('[知识库 · host] 正常读取')
{
  const host = await bootHost(defaultPlan())
  const shown = await host.call('ascend-kb-sync-show', { sessionId: 's1' })
  const value = valueOf(shown)
  check(shown.parsed && shown.parsed.result.ok === true, 'show：RPC 信封 ok')
  check(!!value && value.ok === true && value.sync.ok === true && value.sync.state === 'ok',
    'show：同步段读到且状态为 ok', JSON.stringify(value && value.sync).slice(0, 200))
  check(!!value && value.sync.data.local_rev === '1a2b3c' && value.sync.data.remote_rev === '9f8e7d'
    && value.sync.data.behind === 12 && value.sync.data.last_checked === showDoc.last_ok_at,
    'show：四个读数的原值都带出来', JSON.stringify(value && value.sync.data).slice(0, 260))
  check(!!value && value.sync.data.surface && Number(value.sync.data.surface.panel) === 2,
    'show：改动面带出 panel 计数（面板据此预告要重启 DSH）',
    JSON.stringify(value && value.sync.data.surface))
  check(!!value && value.sync.data.enabled === true && value.sync.data.offline === false
    && value.sync.data.reason === '' && value.sync.data.same_repo === true,
    'show：enabled / offline / reason / same_repo 按脚本字段带出',
    JSON.stringify(value && value.sync.data).slice(0, 260))
  check(!!value && value.sync.data.identity_remote === 'origin'
    && value.sync.data.identity_url === 'git@github.com:org/repo.git'
    && value.sync.data.identity_explicit === false && value.sync.data.identity_resolved === true,
    'show：归属仓四项原样带出（不改名）', JSON.stringify(value && value.sync.data).slice(0, 320))
  check(!!value && value.sync.data.identity_remote
    && value.sync.data.identity_explicit === false, 'show：默认 origin 标为未显式配置（面板显示「默认」）')
  check(!!value && value.sync.data.config && value.sync.data.config.auto_check === true
    && value.sync.data.config.auto_merge === true && value.sync.data.config.source === 'personal',
    'show：自动检查更新与自动合并取自设置文件的 sync 段', JSON.stringify(value && value.sync.data.config))
  check(!!value && value.sync.data.config && value.sync.data.config.check_enabled === false
    && value.sync.data.config.check_minutes === 15 && value.sync.data.config.check_full_access === false,
    'show：提醒检查、间隔与后台检查权限取自设置文件的 sync 段',
    JSON.stringify(value && value.sync.data.config))
  check(!!value && value.settings_sha256 === SETTINGS_SHA, 'show：带出设置指纹（保存时做 CAS）')
  check(!!value && value.targets.ok === true && value.targets.data.remotes.length === 1
    && value.targets.data.remotes[0].host === 'github.com',
    'show：远端清单带名字与 host', JSON.stringify(value && value.targets).slice(0, 200))

  const merged = await host.call('ascend-kb-sync-merge', { sessionId: 's1' })
  const mergedValue = valueOf(merged)
  check(!!mergedValue && mergedValue.ok === true && mergedValue.merged === true
    && mergedValue.merged_rev === '9f8e7d' && mergedValue.previous_rev === '1a2b3c' && mergedValue.behind === 12,
    'merge：成功结果带目标版本、原版本与差数', JSON.stringify(mergedValue))
  const mergeCmd = host.shell.commands.filter(c => /kb_sync\.py --merge/.test(c)).pop() || ''
  check(mergeCmd.indexOf('--force') >= 0, 'merge：手动同步带 --force（失败缓存只挡自动同步）', mergeCmd)

  // 上一次 fetch 失败过：重新打开本页也要带出原因与 git 原始输出（不能只靠点击那一下的 flash）。
  const prevFailedShow = Object.assign({}, showDoc, {
    last_reason: 'network',
    last_error: "fatal: unable to access 'https://github.com/org/repo.git/': Connection refused",
  })
  const prevFailedHost = await bootHost(defaultPlan({ 'kb_sync --show': () => okStdout(JSON.stringify(prevFailedShow)) }))
  const prevFailedValue = valueOf(await prevFailedHost.call('ascend-kb-sync-show', { sessionId: 's1' }))
  check(!!prevFailedValue && prevFailedValue.sync.ok === true
    && prevFailedValue.sync.data.last_failure
    && prevFailedValue.sync.data.last_failure.code === 'E_NETWORK',
    'show：上次失败带上原因码', JSON.stringify(prevFailedValue && prevFailedValue.sync.data).slice(0, 240))
  check(!!prevFailedValue && String(prevFailedValue.sync.data.last_error || '').indexOf('Connection refused') >= 0,
    'show：上次失败带上 git 原始输出', JSON.stringify(prevFailedValue && prevFailedValue.sync.data).slice(0, 240))

  // 凭据类失败 + 来源是后台检查：面板把 reason 映射成 E_CREDENTIAL、带出来源，
  // 这样客户端才说得清「后台检查失败」而不是「同步失败」。
  const credentialShow = Object.assign({}, showDoc, {
    last_reason: 'credential',
    last_source: 'check',
    last_error: 'Host key verification failed.',
  })
  const credentialHost = await bootHost(defaultPlan({ 'kb_sync --show': () => okStdout(JSON.stringify(credentialShow)) }))
  const credentialValue = valueOf(await credentialHost.call('ascend-kb-sync-show', { sessionId: 's1' }))
  check(!!credentialValue && credentialValue.sync.ok === true
    && credentialValue.sync.data.last_failure
    && credentialValue.sync.data.last_failure.code === 'E_CREDENTIAL',
    'show：credential 原因映射成 E_CREDENTIAL', JSON.stringify(credentialValue && credentialValue.sync.data).slice(0, 260))
  check(!!credentialValue && credentialValue.sync.data.last_source === 'check',
    'show：带出上次尝试的来源（check）', JSON.stringify(credentialValue && credentialValue.sync.data).slice(0, 260))

  const saved = await host.call('ascend-kb-sync-save', {
    sessionId: 's1', remote: 'origin', branch: 'main', autoCheck: false, autoMerge: true,
    expectSha256: SETTINGS_SHA,
  })
  const savedValue = valueOf(saved)
  check(!!savedValue && savedValue.ok === true && savedValue.config_path === '.local/settings.json',
    'save：返回配置落点', JSON.stringify(savedValue))
  const saveCmd = host.shell.commands.filter(c => /--set-sync/.test(c))[0] || ''
  check(saveCmd.indexOf('--remote origin') >= 0 && saveCmd.indexOf('--branch main') >= 0,
    'save：把远端与分支原样传给脚本', saveCmd)
  check(saveCmd.indexOf('--disable') >= 0 && saveCmd.indexOf('--auto-merge on') >= 0,
    'save：自动检查更新关 → --disable，自动合并开 → --auto-merge on', saveCmd)
  check(saveCmd.indexOf('--check-full-access') < 0,
    'save：没传该开关时不带参数（保留文件现值）', saveCmd)
  const savedLimited = valueOf(await host.call('ascend-kb-sync-save', {
    sessionId: 's1', remote: 'origin', branch: 'main', autoCheck: true, autoMerge: true,
    checkEnabled: true, checkFullAccess: false, checkMinutes: 30, expectSha256: SETTINGS_SHA,
  }))
  check(!!savedLimited && savedLimited.ok === true && savedLimited.saved
    && savedLimited.saved.check_full_access === false,
    'save：关闭后台检查用完全权限时按 off 传并回带', JSON.stringify(savedLimited))
  const limitedCmds = host.shell.commands.filter(c => /--set-sync/.test(c))
  check(limitedCmds[limitedCmds.length - 1].indexOf('--check-full-access off') >= 0,
    'save：checkFullAccess=false → --check-full-access off',
    limitedCmds[limitedCmds.length - 1])
  check(saveCmd.indexOf('--expect-sha256 ' + SETTINGS_SHA) >= 0, 'save：带上 CAS 指纹', saveCmd)
  // 没传提醒检查参数时按缺省（开 / 30 分钟）写进 argv 与 saved。
  check(!!savedValue && savedValue.saved && savedValue.saved.check_reminders === true
    && savedValue.saved.check_minutes === 30,
    'save：返回 saved 带提醒检查缺省值（开 / 30 分钟）', JSON.stringify(savedValue && savedValue.saved))
  check(saveCmd.indexOf('--check-reminders on') >= 0 && saveCmd.indexOf('--check-minutes 30') >= 0,
    'save：argv 带 --check-reminders on 与 --check-minutes 30', saveCmd)
}

section('[知识库 · host] 保存提醒检查设置')
{
  const host = await bootHost(defaultPlan())
  const out = valueOf(await host.call('ascend-kb-sync-save', {
    sessionId: 's1', remote: 'origin', branch: 'main', autoCheck: true, autoMerge: true,
    checkEnabled: false, checkMinutes: 15, expectSha256: SETTINGS_SHA,
  }))
  const cmd = host.shell.commands.filter(c => /--set-sync/.test(c)).pop() || ''
  check(!!out && out.ok === true && out.saved && out.saved.check_reminders === false
    && out.saved.check_minutes === 15, 'save：返回 saved 带关闭与 15 分钟', JSON.stringify(out && out.saved))
  check(cmd.indexOf('--check-reminders off') >= 0 && cmd.indexOf('--check-minutes 15') >= 0,
    'save：argv 带 --check-reminders off 与 --check-minutes 15', cmd)

  // 间隔越界夹到 5..720；非整数按 30。
  const lowHost = await bootHost(defaultPlan())
  const low = valueOf(await lowHost.call('ascend-kb-sync-save', {
    sessionId: 's1', remote: 'origin', checkMinutes: 1,
  }))
  const lowCmd = lowHost.shell.commands.filter(c => /--set-sync/.test(c)).pop() || ''
  check(!!low && low.saved && low.saved.check_minutes === 5 && lowCmd.indexOf('--check-minutes 5') >= 0,
    'save：间隔低于 5 分钟夹到 5', lowCmd)

  const highHost = await bootHost(defaultPlan())
  const high = valueOf(await highHost.call('ascend-kb-sync-save', {
    sessionId: 's1', remote: 'origin', checkMinutes: 9999,
  }))
  const highCmd = highHost.shell.commands.filter(c => /--set-sync/.test(c)).pop() || ''
  check(!!high && high.saved && high.saved.check_minutes === 720 && highCmd.indexOf('--check-minutes 720') >= 0,
    'save：间隔高于 720 分钟夹到 720', highCmd)

  const badHost = await bootHost(defaultPlan())
  const bad = valueOf(await badHost.call('ascend-kb-sync-save', {
    sessionId: 's1', remote: 'origin', checkMinutes: 'abc',
  }))
  check(!!bad && bad.saved && bad.saved.check_minutes === 30, 'save：非整数间隔按 30',
    JSON.stringify(bad && bad.saved))
}

section('[知识库 · host] 设归属仓端点')
{
  const host = await bootHost(defaultPlan())
  const out = valueOf(await host.call('ascend-kb-sync-identity', {
    sessionId: 's1', remote: 'gitcode', expectSha256: SETTINGS_SHA,
  }))
  check(!!out && out.ok === true && out.identity && out.identity.remote === 'gitcode'
    && out.identity.resolved === true && out.sha256 === 'c'.repeat(64),
    '设归属仓：返回 identity 与指纹', JSON.stringify(out).slice(0, 240))
  const cmd = host.shell.commands.filter(c => /--set-identity/.test(c))[0] || ''
  check(cmd.indexOf('--remote gitcode') >= 0 && cmd.indexOf('--expect-sha256 ' + SETTINGS_SHA) >= 0,
    '设归属仓：把远端与 CAS 指纹原样传给脚本', cmd)
  check(cmd.indexOf('--json') >= 0, '设归属仓：照样要 JSON 输出', cmd)

  const noRemote = valueOf(await host.call('ascend-kb-sync-identity', { sessionId: 's1' }))
  check(!!noRemote && noRemote.ok === false && noRemote.code === 'E_ARGS',
    '设归属仓：没给远端 → E_ARGS，不起子进程', JSON.stringify(noRemote))
  const unsafe = valueOf(await host.call('ascend-kb-sync-identity', { sessionId: 's1', remote: 'git code' }))
  check(!!unsafe && unsafe.ok === false && unsafe.code === 'E_ARGS',
    '设归属仓：远端名含空白 → E_ARGS', JSON.stringify(unsafe))
  const badSha = valueOf(await host.call('ascend-kb-sync-identity', {
    sessionId: 's1', remote: 'origin', expectSha256: 'not-a-sha',
  }))
  check(!!badSha && badSha.ok === false && badSha.code === 'E_ARGS',
    '设归属仓：指纹不是 64 位十六进制 → E_ARGS', JSON.stringify(badSha))
  check(host.shell.commands.filter(c => /--set-identity/.test(c)).length === 1,
    '参数不合法的三次调用都没有真的起子进程')

  const legacy = await bootHost(defaultPlan({
    'pr_status --set-identity': () => failStdout(2, 'error: unrecognized arguments: --set-identity'),
  }))
  const legacyValue = valueOf(await legacy.call('ascend-kb-sync-identity', { sessionId: 's1', remote: 'origin' }))
  check(!!legacyValue && legacyValue.ok === false && legacyValue.code === 'E_UNSUPPORTED',
    '旧脚本不认 --set-identity：归到 E_UNSUPPORTED', JSON.stringify(legacyValue))

  // 远端不存在：脚本用非 0 退出 + JSON 信封报 E_ARGS（_arg_fail），信封里的码要认。
  const missing = await bootHost(defaultPlan({
    'pr_status --set-identity': () => ({
      exitCode: 2, stderr: { text: '' }, timedOut: false,
      stdout: { text: JSON.stringify({ ok: false, error: { code: 'E_ARGS', message: '远端不存在：team' } }) },
    }),
  }))
  const missingValue = valueOf(await missing.call('ascend-kb-sync-identity', { sessionId: 's1', remote: 'team' }))
  check(!!missingValue && missingValue.ok === false && missingValue.code === 'E_ARGS'
    && String(missingValue.message || '').indexOf('远端不存在') >= 0,
    '设归属仓：远端不存在 → E_ARGS（读脚本的 JSON 信封，不猜成脚本报错）', JSON.stringify(missingValue))
}

section('[知识库 · host] 降级：缺配置 / 缺脚本 / 非 git 检出')
{
  const noConfig = Object.assign({}, showDoc, { config: 'default' })
  const noConfigSettings = Object.assign({}, settingsDoc, {
    settings: Object.assign({}, settingsDoc.settings, { config: 'default', problem: '没有 .local/settings.json' }),
  })
  const host = await bootHost(defaultPlan({
    'kb_sync --show': () => okStdout(JSON.stringify(noConfig)),
    'pr_status --json': () => okStdout(JSON.stringify(noConfigSettings)),
  }))
  const shown = await host.call('ascend-kb-sync-show', {})
  const value = valueOf(shown)
  check(!!value && value.ok === true && value.sync.ok === true && value.sync.data.config
    && value.sync.data.config.source === 'default',
    '缺配置：同步段仍读得到，开关来源标 default', JSON.stringify(value && value.sync).slice(0, 240))

  const missing = await bootHost(defaultPlan({
    'kb_sync --show': () => failStdout(2, "python3: can't open file '/repo/scripts/kb_sync.py': [Errno 2] No such file or directory"),
  }))
  const missingValue = valueOf(await missing.call('ascend-kb-sync-show', {}))
  check(!!missingValue && missingValue.sync.ok === false && missingValue.sync.code === 'E_NO_SCRIPT',
    '缺脚本：同步段给 E_NO_SCRIPT（不是整页失败）', JSON.stringify(missingValue && missingValue.sync))
  check(!!missingValue && missingValue.targets.ok === true, '缺脚本：远端清单仍然读得到')
  check(!!missingValue && missingValue.sync.data === undefined, '缺脚本：不编造读数')
  check(!!missingValue && String(missingValue.sync.message || '').indexOf('不存在') >= 0,
    '缺脚本：说明是脚本不存在', JSON.stringify(missingValue && missingValue.sync))

  const notGit = Object.assign({}, showDoc, {
    ok: false, reason: 'not-a-repo', local_rev: 'unknown', remote_rev: null, behind: 'unknown',
  })
  const notGitHost = await bootHost(defaultPlan({ 'kb_sync --show': () => okStdout(JSON.stringify(notGit)) }))
  const gitValue = valueOf(await notGitHost.call('ascend-kb-sync-show', {}))
  check(!!gitValue && gitValue.sync.ok === false && gitValue.sync.code === 'E_NOT_GIT',
    '非检出：归到 E_NOT_GIT', JSON.stringify(gitValue && gitValue.sync))
}

section('[知识库 · host] 状态与失败分类')
{
  // `--show` 在关闭 / 离线 / 未拉取 / 没有配置远端时回 ok=false，但本机读数仍在。
  // 关闭与离线读 enabled / offline 两个真实字段，不靠 reason 猜。
  const disabled = Object.assign({}, showDoc, { ok: false, enabled: false, reason: 'disabled' })
  {
    const host = await bootHost(defaultPlan({ 'kb_sync --show': () => okStdout(JSON.stringify(disabled)) }))
    const value = valueOf(await host.call('ascend-kb-sync-show', {}))
    check(!!value && value.sync.ok === true && value.sync.state === 'disabled'
      && value.sync.data.enabled === false && value.sync.data.local_rev === '1a2b3c',
      '关闭：enabled=false → state=disabled 且保留本机读数', JSON.stringify(value && value.sync).slice(0, 200))
  }
  const offline = Object.assign({}, showDoc, { ok: false, enabled: true, offline: true, reason: 'offline' })
  {
    const host = await bootHost(defaultPlan({ 'kb_sync --show': () => okStdout(JSON.stringify(offline)) }))
    const value = valueOf(await host.call('ascend-kb-sync-show', {}))
    check(!!value && value.sync.ok === true && value.sync.state === 'offline'
      && value.sync.data.offline === true && value.sync.data.enabled === true,
      '离线：offline=true → state=offline 且保留本机读数', JSON.stringify(value && value.sync).slice(0, 200))
  }
  const unfetched = Object.assign({}, showDoc, {
    ok: false, reason: '', remote_rev: null, behind: 'unknown',
  })
  {
    const host = await bootHost(defaultPlan({ 'kb_sync --show': () => okStdout(JSON.stringify(unfetched)) }))
    const value = valueOf(await host.call('ascend-kb-sync-show', {}))
    check(!!value && value.sync.ok === true && value.sync.state === 'unfetched',
      '未拉取：state=unfetched（不是失败）', JSON.stringify(value && value.sync).slice(0, 200))
  }
  const noRemote = Object.assign({}, showDoc, { ok: false, enabled: true, reason: '', remote: '', remote_rev: null })
  {
    const host = await bootHost(defaultPlan({ 'kb_sync --show': () => okStdout(JSON.stringify(noRemote)) }))
    const value = valueOf(await host.call('ascend-kb-sync-show', {}))
    check(!!value && value.sync.ok === true && value.sync.state === 'no-remote',
      '没有配置远端：state=no-remote', JSON.stringify(value && value.sync).slice(0, 200))
  }
  const otherRepo = Object.assign({}, showDoc, { same_repo: false })
  {
    const host = await bootHost(defaultPlan({ 'kb_sync --show': () => okStdout(JSON.stringify(otherRepo)) }))
    const value = valueOf(await host.call('ascend-kb-sync-show', {}))
    check(!!value && value.sync.ok === true && value.sync.data.same_repo === false,
      '同源校验不一致：same_repo=false 原样带出', JSON.stringify(value && value.sync).slice(0, 200))
  }

  const collisionDoc = Object.assign({}, showDoc, {
    collisions: ['proposals/signals/a.yaml'],
    collisions_archive: ['proposals/signals/a.yaml'],
    collisions_block: [],
    collisions_truncated: false,
  })
  {
    const host = await bootHost(defaultPlan({ 'kb_sync --show': () => okStdout(JSON.stringify(collisionDoc)) }))
    const value = valueOf(await host.call('ascend-kb-sync-show', {}))
    check(!!value && Array.isArray(value.sync.data.collisions_archive)
      && value.sync.data.collisions_archive[0] === 'proposals/signals/a.yaml'
      && Array.isArray(value.sync.data.collisions_block)
      && value.sync.data.collisions_block.length === 0,
      'show：同名文件名清单与自动归档分档原样带出', JSON.stringify(value && value.sync.data).slice(0, 320))
  }

  const untrackedMerge = Object.assign({}, showDoc, {
    ok: true, merge: 'none', reason: 'untracked-collision',
    collisions: ['knowledge/a.yaml', 'proposals/signals/a.yaml'],
    collisions_archive: ['proposals/signals/a.yaml'],
    collisions_block: ['knowledge/a.yaml'],
  })
  {
    const host = await bootHost(defaultPlan({ 'kb_sync --merge': () => okStdout(JSON.stringify(untrackedMerge)) }))
    const value = valueOf(await host.call('ascend-kb-sync-merge', {}))
    check(!!value && value.ok === true && value.merged === false && value.reason_code === 'E_UNTRACKED'
      && Array.isArray(value.blocking_paths) && value.blocking_paths[0] === 'knowledge/a.yaml',
      '未跟踪文件会挡住合并：归到 E_UNTRACKED 并带清单', JSON.stringify(value))
  }

  const rescuedMerge = Object.assign({}, showDoc, {
    ok: true, merge: 'ff-only', local_rev: '9f8e7d', local_rev_before: '1a2b3c',
    behind: 0, behind_before: 12, reason: '',
    rescued: ['proposals/signals/a.yaml'],
    archive_dir: '.local/kb-sync-archive/20261204-112712',
  })
  {
    const host = await bootHost(defaultPlan({ 'kb_sync --merge': () => okStdout(JSON.stringify(rescuedMerge)) }))
    const value = valueOf(await host.call('ascend-kb-sync-merge', {}))
    check(!!value && value.merged === true && Array.isArray(value.rescued)
      && value.rescued.length === 1 && value.archive_dir.indexOf('kb-sync-archive') >= 0,
      '合并前归档：rescued 与 archive_dir 带出', JSON.stringify(value))
  }

  const dirtyMerge = Object.assign({}, showDoc, { ok: false, reason: 'dirty' })
  const host = await bootHost(defaultPlan({
    'kb_sync --merge': () => okStdout(JSON.stringify(dirtyMerge)),
  }))
  const dirtyValue = valueOf(await host.call('ascend-kb-sync-merge', {}))
  check(!!dirtyValue && dirtyValue.ok === false && dirtyValue.code === 'E_DIRTY',
    '工作区不干净：归到 E_DIRTY', JSON.stringify(dirtyValue))

  const sameRepoMerge = Object.assign({}, showDoc, { ok: true, merge: 'none', reason: 'same-repo' })
  {
    const host = await bootHost(defaultPlan({
      'kb_sync --merge': () => okStdout(JSON.stringify(sameRepoMerge)),
    }))
    const value = valueOf(await host.call('ascend-kb-sync-merge', {}))
    check(!!value && value.ok === true && value.merged === false && value.reason_code === 'E_SAME_REPO',
      '同源校验不一致：合并被拦下，归到 E_SAME_REPO', JSON.stringify(value))
  }

  const identityMerge = Object.assign({}, showDoc, { ok: false, reason: 'identity-unresolved' })
  {
    const host = await bootHost(defaultPlan({
      'kb_sync --merge': () => okStdout(JSON.stringify(identityMerge)),
    }))
    const value = valueOf(await host.call('ascend-kb-sync-merge', {}))
    check(!!value && value.ok === false && value.code === 'E_IDENTITY',
      '归属仓解析不到：归到 E_IDENTITY', JSON.stringify(value))
  }

  const unsupported = await bootHost(defaultPlan({
    'pr_status --set-sync': () => failStdout(2, 'error: unrecognized arguments: --set-sync'),
  }))
  const unsupportedValue = valueOf(await unsupported.call('ascend-kb-sync-save', {
    sessionId: 's1', remote: 'origin', branch: 'main', autoCheck: true, autoMerge: true,
  }))
  check(!!unsupportedValue && unsupportedValue.ok === false && unsupportedValue.code === 'E_UNSUPPORTED',
    '脚本没有 --set-sync：归到 E_UNSUPPORTED', JSON.stringify(unsupportedValue))

  const badOutput = await bootHost(defaultPlan({ 'kb_sync --show': () => okStdout('this is not json') }))
  const badValue = valueOf(await badOutput.call('ascend-kb-sync-show', {}))
  check(!!badValue && badValue.sync.ok === false && badValue.sync.code === 'E_BAD_OUTPUT',
    '输出非 JSON：归到 E_BAD_OUTPUT', JSON.stringify(badValue && badValue.sync))

  // 所有失败分支的文案里都不允许出现「未知错误」。
  const messages = [dirtyValue, unsupportedValue, badValue && badValue.sync]
    .map(v => String((v && (v.message || v.code)) || ''))
  check(messages.every(m => m.indexOf('未知错误') < 0), '失败文案里没有「未知错误」', JSON.stringify(messages))
}

section('[知识库 · host] 合并失败：网络原因 / 缓存跳过 / 旧脚本兼容')
{
  const netFail = {
    ok: false, reason: 'network', skipped: false,
    fetch_error: "fatal: unable to access 'https://github.com/org/repo.git/': "
      + 'Failed to connect to 127.0.0.1 port 7897: Connection refused',
  }
  const failedHost = await bootHost(defaultPlan({ 'kb_sync --merge': () => okStdout(JSON.stringify(netFail)) }))
  const failedValue = valueOf(await failedHost.call('ascend-kb-sync-merge', { sessionId: 's1' }))
  check(!!failedValue && failedValue.ok === false && failedValue.code === 'E_NETWORK',
    '网络失败归到 E_NETWORK', JSON.stringify(failedValue))
  check(!!failedValue && String(failedValue.detail || '').indexOf('Failed to connect') >= 0,
    '网络失败把 git 原始输出带到面板', JSON.stringify(failedValue))

  const cached = { ok: false, skipped: true, reason: 'network', fetch_error: 'fatal: 旧失败' }
  const cachedHost = await bootHost(defaultPlan({ 'kb_sync --merge': () => okStdout(JSON.stringify(cached)) }))
  const cachedValue = valueOf(await cachedHost.call('ascend-kb-sync-merge', { sessionId: 's1' }))
  check(!!cachedValue && cachedValue.ok === false && cachedValue.code === 'E_SKIPPED',
    '被缓存挡下时说「本次没有重试」，不报同步失败', JSON.stringify(cachedValue))

  // 旧检出的脚本不认 --force：退回不带它再跑一次，不把版本错位当同步失败。
  let mergeCalls = 0
  const legacyPlan = defaultPlan()
  const legacyHost = await bootHost((command) => {
    if (/kb_sync\.py --merge/.test(command)) {
      mergeCalls += 1
      if (mergeCalls === 1) return failStdout(2, 'error: unrecognized arguments: --force')
      return okStdout(JSON.stringify({
        ok: true, merge: 'ff-only', local_rev: '9f8e7d', local_rev_before: '1a2b3c',
        behind_before: 12, behind: 0, reason: '',
      }))
    }
    return legacyPlan(command)
  })
  const legacyValue = valueOf(await legacyHost.call('ascend-kb-sync-merge', { sessionId: 's1' }))
  check(!!legacyValue && legacyValue.ok === true && legacyValue.merged === true,
    '旧脚本不认 --force：退回不带它再跑，结果仍算成功', JSON.stringify(legacyValue))
  const legacyCmds = legacyHost.shell.commands.filter(c => /kb_sync\.py --merge/.test(c))
  check(legacyCmds.length === 2 && legacyCmds[1].indexOf('--force') < 0,
    '兼容退回只补一次不带 --force 的重试', JSON.stringify(legacyCmds))

  // 退回后仍然失败 / 仍被缓存挡下：结局照样要正确，不当成功。
  // 旧脚本（b92b199）失败时只有 reason `exit-<n>`、没有 fetch_error，这里照它的真实形状构造。
  const legacyFailHost = await bootHost((command) => {
    if (/kb_sync\.py --merge/.test(command)) {
      if (command.indexOf('--force') >= 0) return failStdout(2, 'error: unrecognized arguments: --force')
      return okStdout(JSON.stringify({ ok: false, reason: 'exit-128', skipped: false }))
    }
    return defaultPlan()(command)
  })
  const legacyFailValue = valueOf(await legacyFailHost.call('ascend-kb-sync-merge', { sessionId: 's1' }))
  check(!!legacyFailValue && legacyFailValue.ok === false && legacyFailValue.code === 'E_FETCH'
    && !legacyFailValue.detail,
    '旧脚本退回后仍失败：按 E_FETCH 报，不编造原文', JSON.stringify(legacyFailValue))

  const legacySkipHost = await bootHost((command) => {
    if (/kb_sync\.py --merge/.test(command)) {
      if (command.indexOf('--force') >= 0) return failStdout(2, 'error: unrecognized arguments: --force')
      return okStdout(JSON.stringify({ ok: false, skipped: true, reason: 'exit-128' }))
    }
    return defaultPlan()(command)
  })
  const legacySkipValue = valueOf(await legacySkipHost.call('ascend-kb-sync-merge', { sessionId: 's1' }))
  check(!!legacySkipValue && legacySkipValue.ok === false && legacySkipValue.code === 'E_SKIPPED'
    && !legacySkipValue.detail,
    '旧脚本退回后仍被缓存挡下：归到 E_SKIPPED，但不编造原文', JSON.stringify(legacySkipValue))
}

// ── 收尾 ────────────────────────────────────────────────────────────────────
// 断言里用到的产物必须真的存在（防止只测了源码、没测装进 profile 的那份）。
readFileSync(join(ROOT, 'lib', 'index.js'), 'utf8')
readFileSync(join(ROOT, 'lib', 'client.js'), 'utf8')

section('[知识库 · host] 读数缓存：三段并行、cached 端点只跑一次快查')
{
  // 三段子进程互不依赖：kb_sync 这段故意拖 30ms。并行的判据用命令顺序：串行实现里
  // kb_sync 的脚本命令出现在第 2、3 次 Python 探活之前（等它 30ms 跑完才会探下一段）；
  // 并行实现里三次探活先于所有脚本命令发出。
  const slowPlan = (command) => {
    if (/kb_sync\.py --show/.test(command)) {
      return new Promise((resolve) => setTimeout(() => resolve(okStdout(JSON.stringify(showDoc))), 30))
    }
    return defaultPlan()(command)
  }
  const host = await bootHost(slowPlan)
  const value = valueOf(await host.call('ascend-kb-sync-show', { sessionId: 's1' }))
  check(!!value && value.ok === true && value.sync.ok === true, '并行下 show 结果形状不变', JSON.stringify(value && value.sync).slice(0, 120))
  const cmds = host.shell.commands
  const lastProbe = cmds.lastIndexOf('python3 --version')
  const kbShowAt = cmds.findIndex(c => c.indexOf('kb_sync.py --show') >= 0)
  check(kbShowAt > lastProbe, 'kb_sync 未返回时三段都已发出（并行）',
    JSON.stringify(cmds))

  const cachedHost = await bootHost(defaultPlan({
    'kb_sync --cached': () => okStdout(JSON.stringify({ ok: true, cached: true, cached_at: '2026-12-12T20:00:00+08:00' })),
  }))
  const cachedValue = valueOf(await cachedHost.call('ascend-kb-sync-cached', { sessionId: 's1' }))
  check(!!cachedValue && cachedValue.cached === true && cachedValue.at === '2026-12-12T20:00:00+08:00',
    'cached 端点回上次读数时间', JSON.stringify(cachedValue))
  const cachedCmds = cachedHost.shell.commands.filter(c => c.indexOf('--version') < 0)
  check(cachedCmds.length === 1 && cachedCmds[0].indexOf('--cached') >= 0,
    'cached 端点只跑一次快查，不跑全量读数', JSON.stringify(cachedCmds))
}

section('[知识库 · host] 读数缓存降级：快查失败或没缓存时回「没有缓存」，不报错')
{
  const noCacheHost = await bootHost(defaultPlan({
    'kb_sync --cached': () => okStdout(JSON.stringify({ ok: true, cached: false, cached_at: '' })),
  }))
  const noCache = valueOf(await noCacheHost.call('ascend-kb-sync-cached', { sessionId: 's1' }))
  check(!!noCache && noCache.cached === false && noCache.at === '',
    '没缓存如实回 cached:false', JSON.stringify(noCache))

  const failHost = await bootHost(defaultPlan({
    'kb_sync --cached': () => failStdout(2, 'kb_sync: 参数不合法', false),
  }))
  const failed = valueOf(await failHost.call('ascend-kb-sync-cached', { sessionId: 's1' }))
  check(!!failed && failed.ok === true && failed.cached === false,
    '快查失败也回「没有缓存」，不把面板首屏拖进失败态', JSON.stringify(failed))
}

section('[知识库 · host] 条目视图端点：解析 .list、域/细分筛选、分页、搜索、徽标读当前页 case 文件')
{
  // 最小 fs 服务：只认 knowledge/ 下的文件（读侧视图 + case 本体）。软件侧覆盖三个目录
  // 形态（框架层 / common 的性质层 / 推理框架），硬件侧一条 power——category 字段承载域名。
  const FILES = {
    'knowledge/_index/a.list': [
      '# generated',
      'id: A-1 | category: interrupt | title: 标题甲 | symptoms: 容器枚举失败 | sig: SIGA | tok: E1 | compat: ? * | tags: a | score: 0.6 | file: knowledge/common/interrupt/A-1.yaml',
      'id: A-2 | category: precision | title: 标题乙 | symptoms: loss NaN | sig: SIGB | tok: E2 | compat: ? (cann:>=9.3.0) | tags: b | score: 0.5 | file: knowledge/training/mindspeed-llm/precision/A-2.yaml',
      'id: A-3 | category: interrupt | title: 标题丙 | symptoms: vllm 卡死 | sig: SIGC | tok: E3 | compat: ? * | tags: c | score: 0.4 | file: knowledge/inference/vllm-ascend/interrupt/A-3.yaml',
      'id: H-1 | category: power | title: 硬件标题 | symptoms: 掉卡 | sig: SIGH | tok: E4 | compat: ? * | tags: h | score: 0.7 | file: knowledge/hardware/power/H-1.yaml',
    ].join('\n'),
    'knowledge/common/interrupt/A-1.yaml': [
      'cases:',
      '  - id: A-1',
      '    title: 标题甲',
      '    source_session: sess-9',
      '    verification:',
      '      source: maintainer',
      '    compat:',
      '      - cann: ["9.2.0"]',
    ].join('\n'),
    'knowledge/training/mindspeed-llm/precision/A-2.yaml': [
      'cases:',
      '  - id: A-2',
      '    title: 标题乙',
      '    source_session: null',
      '    compat: []',
    ].join('\n'),
  }
  const strip = (p) => { const m = /knowledge\/[A-Za-z0-9._/-]*/.exec(String(p)); return m ? m[0] : String(p) }
  const fakeFs = {
    resolve: (p, o) => (o && o.cwd ? String(o.cwd).replace(/\/+$/, '') + '/' : '') + String(p),
    processPath: (p) => p,
    listDir: async (p) => String(p).indexOf('knowledge/_index') >= 0
      ? [{ name: 'a.list', type: 'file', mtimeMs: 42 }]
      : [],
    readText: async (p) => {
      const key = strip(p)
      if (!(key in FILES)) throw new Error('no file: ' + key)
      return FILES[key]
    },
  }
  const host = await bootHost(defaultPlan(), fakeFs)
  const value = valueOf(await host.call('ascend-kb-entries-list', { sessionId: 's1', page: 1 }))
  check(!!value && value.ok === true && value.count === 4,
    'entries-list 解析 .list（跨分片去重按 id）', JSON.stringify({ count: value && value.count, ok: value && value.ok, msg: value && value.message }))
  check(!!value && Array.isArray(value.rows) && value.rows[0].id === 'H-1'
    && value.rows[0].ns === 'power' && value.rows[0].domain === 'hardware',
    '默认评分倒序：最高分在前', JSON.stringify(value && value.rows && value.rows[0]))
  const a1 = value.rows.filter(r => r.id === 'A-1')[0]
  check(!!a1 && a1.ns === 'common' && a1.domain === 'software',
    'common 条目细分固定为 common、域为 software', JSON.stringify(a1))
  const byScoreAsc = valueOf(await host.call('ascend-kb-entries-list', { sessionId: 's1', page: 1, order: 'asc' }))
  check(!!byScoreAsc && byScoreAsc.ok === true && byScoreAsc.rows[0].id === 'A-3',
    'score + asc 顺序反转（低分在前）', JSON.stringify(byScoreAsc && byScoreAsc.rows.map(r => r.id)))
  const a3 = value.rows.filter(r => r.id === 'A-3')[0]
  check(!!a3 && a3.ns === 'vllm-ascend' && a3.domain === 'software',
    '推理框架条目细分到框架名（vllm-ascend）', JSON.stringify(a3))
  const h1 = value.rows.filter(r => r.id === 'H-1')[0]
  check(!!h1 && h1.ns === 'power' && h1.domain === 'hardware' && h1.category === 'power',
    '硬件条目细分与 category 都是域名', JSON.stringify(h1))
  check(!!value && Array.isArray(value.subs)
    && value.subs.filter(s => s.name === 'vllm-ascend')[0].count === 1
    && value.subs.filter(s => s.name === 'power')[0].count === 1,
    '细分 chips 带全库计数，软件框架与硬件域混排', JSON.stringify(value && value.subs))
  check(!!value && Array.isArray(value.categories)
    && value.categories.join(',') === 'interrupt,precision',
    '性质 chips 只从软件侧条目取值（hardware 的域名不混进来）', JSON.stringify(value && value.categories))

  const hw = valueOf(await host.call('ascend-kb-entries-list', { sessionId: 's1', page: 1, domain: 'hardware' }))
  check(!!hw && hw.ok === true && hw.total === 1 && hw.rows[0].id === 'H-1',
    '域=硬件侧只出硬件条目', JSON.stringify(hw && hw.total))
  check(!!hw && hw.subs.length === 1 && hw.subs[0].name === 'power' && hw.categories.length === 0,
    '硬件侧细分行只有域，性质 chips 空集（前端整行隐藏）', JSON.stringify(hw && hw.subs))
  const swCat = valueOf(await host.call('ascend-kb-entries-list', { sessionId: 's1', page: 1, domain: 'software', category: 'interrupt' }))
  check(!!swCat && swCat.ok === true && swCat.total === 2
    && swCat.rows.every(r => r.domain === 'software'),
    '性质筛选只作用于软件侧，不把 hardware 的域名当性质', JSON.stringify(swCat && swCat.total))
  const subbed = valueOf(await host.call('ascend-kb-entries-list', { sessionId: 's1', page: 1, sub: 'mindspeed-llm' }))
  check(!!subbed && subbed.ok === true && subbed.total === 1 && subbed.rows[0].id === 'A-2',
    '细分筛选直达框架', JSON.stringify(subbed && subbed.total))
  const searched = valueOf(await host.call('ascend-kb-entries-list', { sessionId: 's1', page: 1, search: 'NaN' }))
  check(!!searched && searched.ok === true && searched.total === 1 && searched.rows[0].id === 'A-2',
    '搜索命中症状词（host 端过滤）', JSON.stringify(searched && searched.total))
  const paged = valueOf(await host.call('ascend-kb-entries-list', { sessionId: 's1', page: 2, page_size: 1 }))
  check(!!paged && paged.ok === true && paged.rows.length === 0 && paged.total === 4,
    '翻过头给空页但不报错', JSON.stringify(paged && paged.rows.length))

  const detail = valueOf(await host.call('ascend-kb-entry-detail', { sessionId: 's1',
    file: 'knowledge/common/interrupt/A-1.yaml', id: 'A-1' }))
  check(!!detail && detail.ok === true && detail.entry.id === 'A-1'
    && detail.entry.compat === 'cann 9.2.0' && detail.entry.verification === 'maintainer',
    'detail 解析 case 本体并归一 compat', JSON.stringify(detail && detail.entry && detail.entry.compat))
  check(!!detail && detail.entry.domain === 'software' && detail.entry.ns === 'common',
    'detail 带域与细分（同列表口径）', JSON.stringify(detail && detail.entry.domain))
  check(!!detail && !!detail.entry.quickly_check && detail.entry.quickly_check.primary === null,
    '没写 quickly_check 的 case 给 null，不编命令', JSON.stringify(detail && detail.entry.quickly_check))
  const outside = valueOf(await host.call('ascend-kb-entry-detail', { sessionId: 's1',
    file: '.local/settings.json', id: 'x' }))
  check(!!outside && outside.ok === false && outside.code === 'E_ARGS',
    '白名单外路径拒绝（任意文件读进不来）', JSON.stringify(outside))
  // time 排序：git 一次遍历取每文件最后改动时间；git 读不到时退化为 id 序且行不带 date。
  const GITLOG = [
    '1700000000', '', 'knowledge/common/interrupt/A-1.yaml', '',
    '1699000000', '', 'knowledge/training/mindspeed-llm/precision/A-2.yaml', '',
  ].join('\n')
  const gitHost = await bootHost((command) => {
    if (command.indexOf('git log --format=%ct --name-only -- knowledge/') >= 0) return okStdout(GITLOG)
    return defaultPlan()(command)
  }, fakeFs)
  const byTime = valueOf(await gitHost.call('ascend-kb-entries-list', { sessionId: 's1', page: 1, sort: 'time' }))
  check(!!byTime && byTime.ok === true && byTime.rows[0].id === 'A-1' && byTime.rows[1].id === 'A-2',
    'time 排序按 git 最后改动时间倒序', JSON.stringify(byTime && byTime.rows.map(r => r.id)))
  const byTimeAsc = valueOf(await gitHost.call('ascend-kb-entries-list', { sessionId: 's1', page: 1, sort: 'time', order: 'asc' }))
  check(!!byTimeAsc && byTimeAsc.ok === true && byTimeAsc.rows[0].id === 'A-2',
    'time + asc 顺序反转（旧在前）', JSON.stringify(byTimeAsc && byTimeAsc.rows.map(r => r.id)))
  check(!!byTime && /^\d{4}-\d{2}-\d{2}$/.test(byTime.rows[0].date || ''),
    'time 排序的行带 date（YYYY-MM-DD）', JSON.stringify(byTime && byTime.rows[0] && byTime.rows[0].date))
  const byScore = valueOf(await gitHost.call('ascend-kb-entries-list', { sessionId: 's1', page: 1 }))
  check(!!byScore && (byScore.rows[0].date || '') === '',
    '评分排序的行不带 date', JSON.stringify(byScore && byScore.rows[0]))
  const noGit = valueOf(await host.call('ascend-kb-entries-list', { sessionId: 's1', page: 1, sort: 'time' }))
  check(!!noGit && noGit.ok === true && noGit.rows.every(r => (r.date || '') === ''),
    'git 读不到时 time 排序退化：不编日期', JSON.stringify(noGit && noGit.rows.map(r => r.date)))

  const recent = valueOf(await host.call('ascend-kb-recent-cases', { sessionId: 's1' }))
  check(!!recent && recent.ok === true && Array.isArray(recent.recent) && recent.recent.length === 0,
    'close-log 读不到回空数组（前端整段隐藏）', JSON.stringify(recent))
}

section('[知识库 · host] 最近入库：只回最近 7 天的收尾，更旧的不再挂出来')
{
  const now = Date.now()
  const iso = (msAgo) => new Date(now - msAgo).toISOString()
  const log = [
    JSON.stringify({ at: iso(8 * 86400 * 1000), case_id: 'OLD-1', category: 'precision', target_path: 'knowledge/x/OLD-1.yaml' }),
    'not-json{',
    JSON.stringify({ at: iso(2 * 3600 * 1000), case_id: 'NEW-2', category: 'performance', target_path: 'knowledge/x/NEW-2.yaml' }),
    JSON.stringify({ at: iso(3600 * 1000), case_id: 'NEW-1', category: 'interrupt', target_path: 'knowledge/x/NEW-1.yaml' }),
  ].join('\n')
  const fakeFs = {
    resolve: (p, o) => (o && o.cwd ? String(o.cwd).replace(/\/+$/, '') + '/' : '') + String(p),
    processPath: (p) => p,
    listDir: async () => [],
    readText: async (p) => {
      if (String(p).indexOf('close-log.jsonl') >= 0) return log
      throw new Error('no file: ' + String(p))
    },
  }
  const host = await bootHost(defaultPlan(), fakeFs)
  const value = valueOf(await host.call('ascend-kb-recent-cases', { sessionId: 's1' }))
  check(!!value && value.ok === true && Array.isArray(value.recent) && value.recent.length === 2
    && value.recent[0].id === 'NEW-1' && value.recent[1].id === 'NEW-2',
    '窗口外的收尾（8 天前）与坏行都不出现，其余按新→旧', JSON.stringify(value && value.recent))
}

section('[知识库 · host] 先验知识端点：解析 summary 索引、type/platform 筛选、计数、detail 白名单')
{
  // summary 索引行是 yaml.safe_dump 的 flow style（值带逗号与冒号时会被引号包裹）——
  // 解析必须吃得住这个形态，这是本节最重要的断言。
  const SUMMARY = [
    '# GENERATED FILE',
    '# 词条数：2',
    'entries:',
    "- {id: a5-ccu, type: platform-fact, title: A5 CCU 集合通信计算加速单元, summary: CCU 硬件卸载集合通信任务，计算通信深度并行, applies_to: {platforms: [A5-950], categories: [interrupt, performance]}}",
    "- {id: aoe-model-tuning, type: tool, title: 'AOE 模型调优（aoe 命令：先子图调优再算子调优）', summary: '先子图调优再算子调优的流程，以及知识库 / om / 效果文件的产物形态。', applies_to: {platforms: [cross], categories: [performance]}}",
    "- {id: dirty-platform-fact, type: platform-fact, title: 脏平台名词条, summary: 平台名带文档残留。, applies_to: {platforms: ['Atlas A2 训练系列产品 父主题： 功能相关', 'Atlas 训练系列产品。', 'Atlas 训练系列产品 /']}}",
  ].join('\n')
  const ENTRY = [
    'id: aoe-model-tuning',
    'type: tool',
    'title: AOE 模型调优',
    'summary: 先子图调优再算子调优的流程。',
    'sources:',
    '- type: official-doc',
    '  url: https://gitcode.com/cann/docs/x.md',
    '  fetched_at: 2026-09-15',
    '  verification: cross-checked-source',
    'applies_to:',
    '  platforms:',
    '  - cross',
    '  frameworks:',
    '  - aoe',
    '  categories:',
    '  - performance',
    'related_references:',
    '- atc-precision-mode-and-switches',
    'status: active',
    'last_verified: 2026-09-15',
  ].join('\n')
  const fakeFs = {
    resolve: (p, o) => (o && o.cwd ? String(o.cwd).replace(/\/+$/, '') + '/' : '') + String(p),
    processPath: (p) => p,
    listDir: async (p) => {
      const s = String(p)
      if (s.indexOf('references') < 0) return []
      if (s.replace(/\/+$/, '').endsWith('/references')) {
        return [
          { name: '_summary-index.yaml', type: 'file', mtimeMs: 7 },
          { name: 'platform-facts', type: 'directory' },
          { name: 'tools', type: 'directory' },
          { name: 'methodologies', type: 'directory' },
        ]
      }
      if (s.indexOf('methodologies') >= 0) {
        return [{ name: 'ascend-determinism-triage.yaml', type: 'file', mtimeMs: 9 }]
      }
      if (s.replace(/\/+$/, '').endsWith('/errors')) {
        return [{ name: 'cann-runtime.yaml', type: 'file', mtimeMs: 11 }]
      }
      if (s.replace(/\/+$/, '').endsWith('/platform-facts')) {
        return [{ name: 'a5-ccu.yaml', type: 'file', mtimeMs: 5 }]
      }
      if (s.replace(/\/+$/, '').endsWith('/tools')) {
        return [{ name: 'aoe-model-tuning.yaml', type: 'file', mtimeMs: 6 }]
      }
      return []
    },
    readText: async (p) => {
      const s = String(p)
      if (s.indexOf('_summary-index.yaml') >= 0) return SUMMARY
      if (s.indexOf('aoe-model-tuning.yaml') >= 0) return ENTRY
      if (s.indexOf('ascend-determinism-triage.yaml') >= 0) return METHO
      if (s.indexOf('cann-runtime.yaml') >= 0) return ERRORS
      throw new Error('no file: ' + s)
    },
  }
  const ERRORS = [
    'id: cann-runtime-error-codes',
    'type: error-code',
    'title: CANN Runtime 错误码',
    'content:',
    '  errors:',
    '    - code: "507018"',
    '      meaning: AICPU 异常',
    '      module: runtime',
    '      solution: 收集 plog 与 coredump，联系华为工程师',
    '    - code: "507035"',
    '      meaning: UB 越界',
    '      solution: 核对内存水位',
  ].join('\n')
  const METHO = [
    'id: ascend-determinism-triage',
    'type: methodology',
    'title: 确定性失效排查路径',
    'summary: 结果不可复现时的分流路径。',
    'applies_to:',
    '  platforms:',
    '  - cross',
    'content:',
    '  flow:',
    '    - step: 1',
    '      name: 确认开关',
    '      action: 全局搜 seed_all 调用点',
    '      check: "grep -rn ' + "''" + 'seed_all(' + "''" + ' <code>"',
    '      when_to_use: 已开确定性但仍不可复现',
  ].join('\n')
  const host = await bootHost(defaultPlan(), fakeFs)
  const value = valueOf(await host.call('ascend-ref-list', { sessionId: 's1', page: 1 }))
  check(!!value && value.ok === true && value.count === 6,
    'ref-list 条目 = 索引 flow 行 + methodology + 脏平台词条 + 展开的错误码行', JSON.stringify(value && value.count))
  const a5 = value.rows.filter(r => r.id === 'a5-ccu')[0]
  check(!!a5 && a5.platforms.join(',') === 'A5-950',
    'applies_to.platforms 从嵌套 flow 取出', JSON.stringify(a5))
  const aoe = value.rows.filter(r => r.id === 'aoe-model-tuning')[0]
  check(!!aoe && aoe.title.indexOf('先子图调优再算子调优') >= 0,
    '引号包裹的 title 完整解析（含冒号逗号）', JSON.stringify(aoe && aoe.title))
  check(!!value && value.types.length === 4
    && value.types.filter(x => x.name === 'methodology')[0].count === 1
    && value.types.filter(x => x.name === 'error-code')[0].count === 2
    && value.platforms.length === 3,
    'type chips 含 methodology 与 error-code（行数计数）', JSON.stringify(value && value.types))
  const a2Plat = valueOf(await host.call('ascend-ref-list', { sessionId: 's1', page: 1, platform: 'A2-910B' }))
  check(!!a2Plat && a2Plat.ok === true && a2Plat.rows.some(r => r.id === 'dirty-platform-fact'),
    '父主题残留经别名表归一到 A2-910B', JSON.stringify(a2Plat && a2Plat.total))
  const crossPlat = valueOf(await host.call('ascend-ref-list', { sessionId: 's1', page: 1, platform: 'cross' }))
  check(!!crossPlat && crossPlat.ok === true && crossPlat.rows.some(r => r.id === 'dirty-platform-fact'),
    '句号与尾斜杠变体经别名表归一到 cross', JSON.stringify(crossPlat && crossPlat.total))
  check(!!value && !value.platforms.some(p => p.name.indexOf('Atlas') >= 0),
    '平台 chips 只剩案例侧规范词表（Atlas 系列名全部折叠）', JSON.stringify(value && value.platforms))
  check(!!value && !value.platforms.some(p => p.name.indexOf('父主题') >= 0 || /[。、/]$/.test(p.name)),
    '平台 chips 不出现文档残留碎片', JSON.stringify(value && value.platforms))
  const typed = valueOf(await host.call('ascend-ref-list', { sessionId: 's1', page: 1, type: 'tool' }))
  check(!!typed && typed.total === 1 && typed.rows[0].id === 'aoe-model-tuning',
    'type 筛选直达', JSON.stringify(typed && typed.total))
  const searched = valueOf(await host.call('ascend-ref-list', { sessionId: 's1', page: 1, search: 'CCU' }))
  check(!!searched && searched.ok === true && searched.total === 1 && searched.rows[0].id === 'a5-ccu',
    '搜索命中 summary 全文', JSON.stringify(searched && searched.total))
  const metho = valueOf(await host.call('ascend-ref-list', { sessionId: 's1', page: 1, type: 'methodology' }))
  check(!!metho && metho.ok === true && metho.total === 1 && metho.rows[0].id === 'ascend-determinism-triage'
    && metho.rows[0].type === 'methodology',
    'methodology 从 references/methodologies/ 扫出并并入条目集（不在 summary 索引）', JSON.stringify(metho && metho.total))
  const methoSearched = valueOf(await host.call('ascend-ref-list', { sessionId: 's1', page: 1, search: '分流路径' }))
  check(!!methoSearched && methoSearched.ok === true && methoSearched.total === 1
    && methoSearched.rows[0].id === 'ascend-determinism-triage',
    'methodology 的 summary 参与搜索', JSON.stringify(methoSearched && methoSearched.total))

  const byVerified = valueOf(await host.call('ascend-ref-list', { sessionId: 's1', page: 1, sort: 'verified' }))
  check(!!byVerified && byVerified.ok === true && byVerified.rows[0].id === 'aoe-model-tuning'
    && byVerified.rows[0].verified === '2026-09-15' && byVerified.rows[byVerified.rows.length - 1].verified === '',
    'verified 排序按 last_verified 倒序、行带 verified（缺的排最后）', JSON.stringify(byVerified && byVerified.rows.map(r => [r.id, r.verified])))
  const byCode = valueOf(await host.call('ascend-ref-list', { sessionId: 's1', page: 1, search: '507018' }))
  check(!!byCode && byCode.ok === true && byCode.total >= 1
    && byCode.rows.filter(r => r.id.indexOf('507018') >= 0).length >= 1,
    '错误码行展开为可搜索条目（搜 code 命中行）', JSON.stringify(byCode && byCode.total))
  const codeRow = byCode.rows.filter(r => r.id.indexOf('507018') >= 0)[0]
  check(!!codeRow && codeRow.type === 'error-code' && codeRow.title === '507018'
    && codeRow.summary.indexOf('AICPU 异常') >= 0 && codeRow.summary.indexOf('收集 plog') >= 0,
    '行条目的 title=code、summary=含义与修法', JSON.stringify(codeRow))
  check(!!codeRow && codeRow.file === 'references/errors/cann-runtime.yaml',
    '行条目带族文件路径（detail 落族）', JSON.stringify(codeRow && codeRow.file))
  const det = valueOf(await host.call('ascend-ref-detail', { sessionId: 's1',
    file: 'references/errors/cann-runtime.yaml', id: 'cann-runtime-error-codes' }))
  check(!!det && det.ok === true && det.entry.content
    && Array.isArray(det.entry.content.errors) && det.entry.content.errors.length === 2,
    '族 detail 的 content.errors 原样带出（前端渲染整表）', JSON.stringify(det && det.entry && det.entry.content))

  const detail = valueOf(await host.call('ascend-ref-detail', { sessionId: 's1',
    file: 'references/tools/aoe-model-tuning.yaml', id: 'aoe-model-tuning' }))
  check(!!detail && detail.ok === true && detail.entry.status === 'active'
    && detail.entry.last_verified === '2026-09-15',
    'detail 解析词条本体元数据', JSON.stringify(detail && detail.entry && detail.entry.status))
  check(!!detail && detail.entry.sources.length === 1
    && detail.entry.sources[0].verification === 'cross-checked-source',
    'sources 数组带验证状态', JSON.stringify(detail && detail.entry.sources))
  check(!!detail && detail.entry.related_references.join(',') === 'atc-precision-mode-and-switches',
    '相关词条列表带出', JSON.stringify(detail && detail.entry.related_references))
  const outside = valueOf(await host.call('ascend-ref-detail', { sessionId: 's1',
    file: '.local/settings.json', id: 'x' }))
  check(!!outside && outside.ok === false && outside.code === 'E_ARGS',
    '白名单外路径拒绝', JSON.stringify(outside))
}

process.stdout.write('\n通过 ' + passed + ' 条，失败 ' + failures.length + ' 条\n')
if (failures.length) {
  for (const f of failures) process.stderr.write('FAIL ' + f + '\n')
  process.exit(1)
}
process.stdout.write('知识库 tab 冒烟通过\n')

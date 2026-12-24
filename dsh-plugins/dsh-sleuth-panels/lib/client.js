/* eslint-disable */
// 生成物 —— 勿手改。由 `node scripts/build_panel_bundle.js` 从下列源文件拼出：
//   dsh-plugins/ascend-panel/panel-client.js  (sha256:bfad02ea00d5)
//   dsh-plugins/ev-panel/panel-client.js  (sha256:1605da12d89b)
//   dsh-plugins/sleuth-console/console-client.js  (sha256:9c7f47c807fe)
//   dsh-plugins/sleuth-console/settings-client.js  (sha256:086ca2c4a631)
// 校验：`node scripts/build_panel_bundle.js --check`。
//
// 面板源码是动态插件方言（靠沙箱提供的 host 通信）；这里原文嵌入页面产物，并补一层适配：
// host.call(name, args) → ctx.get('connection').rpc.call(CHANNEL, name, args)。
// React 由页面的模块表提供（与宿主同一份，不重复安装）。
//
// SLEUTH_VIEWS 是源文件之间的登记表：两个面板把视图写进去，sleuth-console 的整页
// 按 id 取来渲染。动态热加载路径没有这个对象，面板因此退回 conversation.view 的 tab。
window.__ModuleLoader__.load({
  id: 'dsh-sleuth-panels',
  factory: (require) => {
    const module = { exports: {} }
    const exports = module.exports
    Object.defineProperty(exports, Symbol.toStringTag, { value: 'Module' })

    const React = require('react')

    const CHANNEL = '/ascend-sleuth-panels'

    // 适配层：动态插件方言的 host.call 接到 connection RPC 上
    function makeHost(ctx) {
      const connection = ctx.get('connection')
      return {
        call(endpoint, payload, signal) {
          if (connection === undefined || connection.rpc === undefined) {
            return Promise.reject(new Error('connection 服务不可用'))
          }
          return connection.rpc
            .call(CHANNEL, String(endpoint), payload === undefined ? {} : payload, signal)
            .then((outer) => {
              if (outer === undefined || outer.ok !== true) {
                const failure = outer && outer.error
                throw new Error(failure && failure.message ? failure.message : 'RPC 失败')
              }
              return outer.value
            })
        },
      }
    }

    // 动态客户端沙箱还给每个包注入 `styles.insert(css) -> disposer`（自建 <style> 标签，
    // 随包卸载一起清）。常驻包没有这层，这里照它的语义补一个，否则面板 apply 一上来
    // `styles.insert(PANEL_CSS)` 就 ReferenceError（冒烟测试抓到过）。
    function makeStyles() {
      const tags = new Set()
      return {
        insert(css) {
          if (typeof css !== 'string') throw new Error('styles.insert(css) needs a CSS string')
          const tag = document.createElement('style')
          tag.dataset.dshSleuthPanels = 'true'
          tag.textContent = css
          document.head.append(tag)
          tags.add(tag)
          return () => { tags.delete(tag); tag.remove() }
        },
        dispose() { for (const tag of tags) tag.remove(); tags.clear() },
      }
    }

    // 面板视图登记表（见文件头）：面板 apply 时写入，sleuth-console 的整页读取。
    const SLEUTH_VIEWS = {}

    const PANELS = [
    {
      id: 'ascend-panel',
      build(host, styles) {
        return (function () {
// ---- dsh-plugins/ascend-panel/panel-client.js (sha256:bfad02ea00d5) 原文开始 ----
return {
  apply(ctx) {
    const slots = ctx.get('slots')
    if (slots === undefined) return
    // 动态客户端包内**没有全局定时器**（`setTimeout` 一调就抛「browser timer globals are unavailable
    // in dynamic packages」）。要延时只能走注入的 timer 服务（Client Service `timer`：
    // `timeout(cb, ms) -> disposer`）。这里用 ctx.get 而不是 `inject: ['timer']`：后者会让整个面板
    // 在该服务缺席时进入 waiting（一个"2 秒后清掉提示"的功能不该拖垮面板）；
    // 服务缺席时降级为"提示不复位"，绝不退回全局定时器。
    const timer = ctx.get('timer')
    // 搜索防抖的待执行句柄：新按键先撤掉上一次，避免"清空后旧的定时器又把词写回来"。
    let queryTimerDispose = null

    // —— 切到一个 DSH 会话（卡片上的「打开会话」与侧栏「诊断记录」共用）——
    // 服务怎么取：cordis 的服务要声明进 inject 才建键（第一版没声明，拿到的是空）。
    // 声明后拿到了**对象**，但它不是文档里那个 `{ open }` 面——所以这里不再对方法名做假设：
    // 接受任何对象，按候选方法名依次试，谁成功用谁；都不成才把对象上的方法名列出来。
    // 这份"实测优先"的写法是被两轮无效排查逼出来的：先声明、再猜方法名，比继续读文档快。
    let sessionsRef
    function noteSessions(v) {
      if (v && typeof v === 'object' && sessionsRef === undefined) sessionsRef = v
      return sessionsRef
    }
    try { noteSessions(ctx.sessions) } catch (e) { /* 未声明时可能抛，忽略 */ }
    try { noteSessions(ctx.get('sessions')) } catch (e) { /* 同上 */ }
    let injectCbFired = '未触发'
    try {
      if (typeof ctx.inject === 'function') {
        ctx.inject(['sessions'], (scope) => {
          injectCbFired = '已触发'
          try { noteSessions(scope.get('sessions')) } catch (e) { /* 子 fiber 也没有就继续走探针 */ }
          try { noteSessions(scope.sessions) } catch (e) { /* 同上 */ }
        })
      }
    } catch (e) { injectCbFired = '注册抛：' + String((e && e.message) || e) }

    // 一个对象上可调用的方法名（含原型链，最多 4 层）——报错时用来替代"再读一遍文档"。
    function methodNamesOf(o) {
      const out = []
      let cur = o
      let depth = 0
      while (cur && cur !== Object.prototype && depth < 4) {
        for (const k of Object.getOwnPropertyNames(cur)) {
          if (out.indexOf(k) >= 0) continue
          try { if (typeof o[k] === 'function') out.push(k) } catch (e) { /* getter 抛就算了 */ }
        }
        cur = Object.getPrototypeOf(cur)
        depth += 1
      }
      return out
    }

    // 切会话的方法名候选：文档里叫 `open`，实测的那一版不是；其余是同义常见写法。
    const OPEN_METHODS = ['open', 'openSession', 'select', 'selectSession', 'show', 'activate', 'focus', 'switchTo']
    // 状态词表（来自 host 的投影）。面板不自己维护标签：有它就用它，没有才退回旧常量
    // （旧常量是迁移期的兜底，面板接线完成后删除）。
    let VOCAB_CACHE = null
    let CAPS_CACHE = null
    let STATE_ERROR = null
    // 最近一次状态改动：成功提示、撤销、以及"被筛掉但先留在原位"都读它。
    // 卡片重挂载后它仍在，所以撤销按钮不会随刷新消失。
    let LAST_CHANGE = null

    function sessionsProbe() {
      const names = ['sessions', 'connection', 'slots', 'workspaces', 'uiWorkspace', 'conversation', 'remote']
      const seen = []
      for (const n of names) {
        try {
          const v = ctx.get(n)
          seen.push(n + (v === undefined ? '=空' : '=' + typeof v))
        } catch (e) {
          seen.push(n + '=抛')
        }
      }
      const describe = (label, obj) => {
        if (!obj) return label + '=（空）'
        const fns = methodNamesOf(obj)
        if (fns.length) return label + ' 方法：' + fns.slice(0, 16).join('、')
        let keys = []
        try { keys = Object.keys(obj).slice(0, 12) } catch (e) { keys = [] }
        return label + ' 无方法；字段：' + (keys.length ? keys.join('、') : '（连字段都没有）')
      }
      let uiWs
      try { uiWs = ctx.get('uiWorkspace') } catch (e) { uiWs = undefined }
      // 读 `sessions.open` 本身会不会抛：cordis 对"没声明/未激活"的服务是**抛**而不是返回空，
      // 这一条能把"方法不存在"和"服务对我们不可见"分开。
      let openRead = '（没有对象）'
      if (sessionsRef) {
        try {
          openRead = typeof sessionsRef.open === 'function' ? '函数' : '空'
        } catch (e) {
          openRead = '抛：' + String((e && e.message) || e)
        }
      }
      return '实测：' + seen.join('、')
        + '；sessions.open 读取=' + openRead
        + '；ctx.inject 回调=' + injectCbFired
        + '；' + describe('sessions', sessionsRef) + '；' + describe('uiWorkspace', uiWs)
    }

    function sessionsService() {
      if (sessionsRef !== undefined) return sessionsRef
      try { noteSessions(ctx.get('sessions')) } catch (e) { /* 未声明 */ }
      try { noteSessions(ctx.sessions) } catch (e) { /* 同上 */ }
      return sessionsRef
    }

    // `sessions.open(id)` 对**不在客户端列表里**的 id 会抛（`sessions.select: unknown session …`）。
    // traces/ 里有从别的机器接手的单（`import_trace.py` 落位的那批），那些会话在本机不存在，
    // 所以这里把结果收成对象：调用方按结果给一句人话，不让异常从 React 事件里甩出去变成
    // "点了没反应"。第二枪先拉一次 Host 权威列表再开——列表是快照，久未活动的会话可能还没进来
    // （`refresh()` 是客户端服务已有的公开方法，见 sessions 服务面）。
    async function openSession(id) {
      const sessions = sessionsService()
      if (sessions === undefined) {
        return { ok: false, reason: '插件没拿到会话服务。' + sessionsProbe() }
      }
      const target = String(id)
      // 候选：在两个可能承载"切会话"的服务上，按候选方法名依次试（谁成功用谁）。
      const hosts = [['sessions', sessions]]
      try {
        const uiWs = ctx.get('uiWorkspace')
        if (uiWs) hosts.push(['uiWorkspace', uiWs])
      } catch (e) { /* 没有这个服务就只试 sessions */ }
      const tried = []
      for (const [hostName, host] of hosts) {
        for (const name of OPEN_METHODS) {
          let fn
          try { fn = host[name] } catch (e) { continue }
          if (typeof fn !== 'function') continue
          tried.push(hostName + '.' + name)
          try {
            fn.call(host, target)
            return { ok: true }
          } catch (first) {
            const why = String((first && first.message) || first)
            // "不在列表里"这一类值得刷新后在同一方法上再试一次；其它异常继续试下一个名字。
            if (!/unknown session|not listed|不存在/i.test(why)) continue
            try { if (typeof sessions.refresh === 'function') await sessions.refresh() } catch (e) { /* 刷新失败就按原样报 */ }
            try {
              fn.call(host, target)
              return { ok: true }
            } catch (second) {
              return { ok: false, reason: '拉过最新列表仍然没有这一条（外来单或已归档）：' + String((second && second.message) || second) }
            }
          }
        }
      }
      return { ok: false, reason: '试过 ' + (tried.length ? tried.join(' / ') : '（没有可用的打开方法）') + ' 都没打开。' + sessionsProbe() }
    }

    // —— 诊断记录浮层：侧栏页脚的入口与全帧浮层是两个独立注册，靠这个小 store 同步开关 ——
    // 两处落在不同的 React 树里（页脚在侧栏列内，浮层在帧级图层），不能用 props 传开关；
    // 也不能用全局定时器或全局事件（动态包沙箱没有它们）。订阅者各持一份本地 state。
    const ledger = { open: false, listeners: new Set() }
    function setLedgerOpen(next) {
      const v = !!next
      if (ledger.open === v) return
      ledger.open = v
      ledger.listeners.forEach(fn => { try { fn(v) } catch (e) { /* 单个订阅者出错不拖累其余 */ } })
    }
    function useLedgerOpen() {
      const [open, setOpen] = React.useState(ledger.open)
      React.useEffect(() => {
        const fn = v => setOpen(v)
        ledger.listeners.add(fn)
        // 订阅建立之前开关可能已经变过（先点入口、后挂浮层），所以补读一次当前值。
        setOpen(ledger.open)
        return () => { ledger.listeners.delete(fn) }
      }, [])
      return open
    }

    const T = {
      bg: 'var(--dsw-alias-bg-layer-1)', bg2: 'var(--dsw-alias-bg-layer-2)',
      border: 'var(--dsw-alias-border-l1)', text: 'var(--dsw-alias-label-primary)',
      text2: 'var(--dsw-alias-label-secondary)', brand: 'var(--dsw-alias-brand-primary)',
      success: 'var(--dsw-alias-state-success-primary)', warn: 'var(--dsw-alias-state-warn-primary)',
      error: 'var(--dsw-alias-state-error-primary)',
    }

    // 面板统一色语（与 ev-panel 同一套角色，见 scripts/check_panel_tokens.py）：
    //   --c-*   文字色（深一档同色相，过 WCAG AA——本面板原先直接用亮色当文字，
    //           绿 2.28:1 / 琥珀 2.15:1 都不达标）
    //   --acc-* 装饰色（点/条/边框/渐变——大块面，两面板共用同一亮色）
    //   --btn-* 渐变按钮（白字，压深一档才过 AA）
    const PANEL_CSS = `
:root{
  /* ── 字体（2026-09 五轮）──────────────────────────────────────────────
     栈：system-ui 打头（各平台原生 UI 字体）→ Windows 现代 UI → 无衬线兜底。
     为什么这么排：面板要跟宿主界面同气，而 system-ui 在不同平台自动落到
     SF Pro / Segoe UI Variable / Noto Sans；中文字形交给系统的 PingFang / 微软雅黑 UI。
     不做 web font：网络字体在离线/内网环境会闪烁或失败，且中文子集动辄几 MB。 */
  --font-sans:-apple-system,BlinkMacSystemFont,"Segoe UI Variable Text","Segoe UI Variable","Segoe UI",system-ui,"PingFang SC","HarmonyOS Sans SC","Noto Sans SC","Microsoft YaHei UI","Microsoft YaHei",sans-serif;
  --font-mono:ui-monospace,SFMono-Regular,"SF Mono",Cascadia Mono,"Cascadia Code",Consolas,"Liberation Mono",monospace;

  /* ── 字号尺度（8 档，替代原先 9 档却只差 3.5px 的"无尺度"）───────────
     基准 14.5：面板信息密度高，而中文在 11–12px 下笔画会糊。
     用法：内联值只允许取这 8 档（回归闸门会拦新档位——实测加了两处新 UI 就漂到 9 档）。 */
  --t-md2:10.5px;     /* 徽章、角标 */
  --t-tiny:11.5px;    /* chip、时间戳、覆盖计数 */
  --t-sm:12.5px;      /* 密集行、注释、未展开的摘要 */
  --t-base:14.5px;    /* 正文、判据行、会话卡正文 */
  --t-md:13.5px;      /* 卡片正文/行主体（介于 sm 与 base 之间的密集正文） */
  --t-lg:15px;        /* 区块标题、卡片主标题 */
  --t-xl:16.5px;      /* 主数值（case/容量大数） */
  --t-2xl:18px;       /* 视图标题 */

  /* ── 行高：中文需要更松（1.5 会挤；西文 1.5 够，中文不够）────────── */
  --lh-tight:1.35;
  --lh-base:1.6;
  --lh-prose:1.75;

  --c-blue:#1d4ed8;--c-green:#15803d;--c-purple:#7c3aed;--c-amber:#92400e;--c-red:#b91c1c;--c-gray:#64748b;
  --acc-blue:#3b82f6;--acc-green:#22c55e;--acc-purple:#8b5cf6;--acc-amber:#f59e0b;--acc-red:#ef4444;--acc-gray:#9ca3af;
  --d-blue:#1d4ed8;--d-green:#15803d;--d-amber:#92400e;--d-red:#b91c1c;--d-purple:#6d28d9;
  --btn-blue-a:#2563eb;--btn-blue-b:#1d4ed8;--btn-green-a:#15803d;--btn-green-b:#166534;
  --btn-purple-a:#7c3aed;--btn-purple-b:#6d28d9;--btn-red-a:#dc2626;--btn-red-b:#b91c1c;
  --tint-blue:color-mix(in srgb, var(--d-blue) 9%, transparent);
  --tint-red:color-mix(in srgb, var(--d-red) 8%, transparent);
  --tint-amber:color-mix(in srgb, var(--d-amber) 9%, transparent);
  --tint-purple:color-mix(in srgb, var(--c-purple) 9%, transparent);
  --tint-green:color-mix(in srgb, var(--d-green) 9%, transparent);
  --surf:linear-gradient(rgba(15,23,42,.022),rgba(15,23,42,.022));
  --hair:color-mix(in srgb, var(--dsw-alias-label-primary) 9%, transparent);
  /* 现代观感的三件套：双层柔和阴影（近处紧、远处散）+ 圆角尺度 */
  --elev-1:0 1px 2px rgba(15,23,42,.04),0 1px 1px rgba(15,23,42,.03);
  --elev-2:0 1px 2px rgba(15,23,42,.05),0 4px 12px -6px rgba(15,23,42,.10);
  --r-xs:5px;--r-sm:7px;--r-md:9px;--r-lg:12px;--r-pill:999px;
  /* 动效：三档时长 + 一条 ease-out；新增动效只用这三个时长 */
  --m-fast:120ms;--m-base:160ms;--m-slow:220ms;--e-out:cubic-bezier(.22,1,.36,1);
  --hair-strong:color-mix(in srgb, var(--dsw-alias-label-primary) 16%, transparent)}
body[data-ds-dark-theme] .sleu{--c-blue:#7db3fc;--c-green:#5cd68f;--c-purple:#b39bfb;--c-amber:#fbbf24;--c-red:#fb8a8a;--c-gray:#a8b0bd;
  --acc-blue:#60a5fa;--acc-green:#4ade80;--acc-purple:#a78bfa;--acc-amber:#fbbf24;--acc-red:#f87171;--acc-gray:#9ca3af;
  --d-blue:#7db3fc;--d-green:#5cd68f;--d-amber:#fbbf24;--d-red:#fb8a8a;--d-purple:#b39bfb;
  --tint-blue:color-mix(in srgb, var(--d-blue) 16%, transparent);
  --tint-red:color-mix(in srgb, var(--d-red) 15%, transparent);
  --tint-amber:color-mix(in srgb, var(--d-amber) 16%, transparent);
  --tint-purple:color-mix(in srgb, var(--d-purple) 16%, transparent);
  --tint-green:color-mix(in srgb, var(--d-green) 15%, transparent);
  --elev-1:0 1px 2px rgba(0,0,0,.30),0 1px 1px rgba(0,0,0,.20);
  --elev-2:0 1px 2px rgba(0,0,0,.35),0 6px 16px -8px rgba(0,0,0,.45);
  --surf:none}
/* 面板根：字体与排版的唯一落点（组件里不再各写各的 fontFamily） */
.sleu{--row-cols:92px minmax(0,1fr) 112px 54px 68px 78px 16px;font-family:var(--font-sans);font-size:var(--t-base);line-height:var(--lh-base);color:var(--dsw-alias-label-primary);
  font-feature-settings:"tnum" 1,"cv05" 1;font-optical-sizing:auto;letter-spacing:.006em}
.sleu button,.sleu input{font-family:inherit}
/* 数字一律等宽对齐（指标/容量/期号同列可比） */
.sleu-num{font-family:var(--font-mono);font-variant-numeric:tabular-nums;font-feature-settings:"tnum" 1;letter-spacing:-.01em}
.sleu-mono{font-family:var(--font-mono);font-variant-numeric:tabular-nums}
/* 中英混排微调：中文行更高的 readability，标题收紧字距（现代排版惯例） */
.sleu-title{font-size:var(--t-lg);font-weight:700;letter-spacing:-.012em;line-height:var(--lh-tight)}
.sleu-prose{line-height:var(--lh-prose)}
@keyframes sleuRise{from{opacity:0;transform:translateY(5px)}to{opacity:1;transform:none}}
/* 交互反馈：hover/active 有分寸（现代观感来自"响应"而非"装饰"） */
.sleu-row{background:transparent;transition:background-color var(--m-fast) var(--e-out)}
.sleu-row:hover{background:var(--tint-blue)}
.sleu-row:active{background:color-mix(in srgb,var(--d-blue) 14%,transparent)}
.sleu-card{box-shadow:var(--elev-1);transition:box-shadow var(--m-slow) var(--e-out),border-color var(--m-base) var(--e-out)}
.sleu-card:hover{box-shadow:var(--elev-2)}
.sleu-chip{background:transparent;border:1px solid var(--hair);color:var(--dsw-alias-label-secondary);border-radius:var(--r-pill);padding:4px 12px;font-size:var(--t-sm);line-height:var(--lh-base);cursor:pointer;transition:background-color var(--m-fast) var(--e-out),border-color var(--m-fast) var(--e-out),color var(--m-fast) var(--e-out)}
.sleu-chip:hover{border-color:var(--d-blue);color:var(--d-blue);background:var(--tint-blue)}
.sleu-chip:active{background:color-mix(in srgb,var(--d-blue) 16%,transparent)}
.sleu-chip[aria-pressed="true"]{background:color-mix(in srgb,var(--d-blue) 12%,transparent);border-color:var(--d-blue);color:var(--d-blue);font-weight:600}
.sleu-chip:active{transform:scale(.97)}
.sleu-menu-panel{animation:sleuMenu var(--m-fast) var(--e-out)}
@keyframes sleuMenu{from{opacity:0;transform:translateY(-2px)}to{opacity:1;transform:none}}
.sleu-fold[open]>.sleu-fold-body{animation:sleuFade var(--m-base) var(--e-out)}
.sleu-list{container-type:inline-size}
.sleu-expanded{display:grid;grid-template-columns:minmax(0,1fr) 240px;align-items:start}
.sleu-band{grid-column:1 / -1;min-width:0;padding:0 16px}
.sleu-main{grid-column:1;padding:12px 16px;border-top:1px solid var(--hair);background:var(--dsw-alias-bg-layer-2);min-width:0;content-visibility:auto;contain-intrinsic-size:auto 640px}
.sleu-rail{grid-column:2;padding:12px 16px 14px 0;border-top:1px solid var(--hair);position:sticky;top:8px;align-self:start;min-width:0}
@container (max-width: 760px){
  .sleu-expanded{grid-template-columns:minmax(0,1fr)}
  .sleu-rail{grid-column:1;position:static;padding:12px 16px}
}
@container (max-width: 700px){
  .sleu-list{--row-cols:92px minmax(0,1fr) 112px 16px}
  .sleu-c-events,.sleu-c-ms,.sleu-c-tok{display:none}
}
@container (max-width: 560px){
  .sleu-list{--row-cols:84px minmax(0,1fr) 16px}
  .sleu-c-fw{display:none}
}
.sleu :focus-visible{outline:2px solid var(--d-blue);outline-offset:2px}
.sleu input:focus-visible{outline-offset:1px}
.sleu-skel{background:linear-gradient(90deg,var(--hair) 0%,color-mix(in srgb,var(--dsw-alias-label-primary) 5%,transparent) 50%,var(--hair) 100%);background-size:200% 100%;animation:sleuShimmer 1.4s linear infinite;border-radius:var(--r-xs)}
@keyframes sleuShimmer{from{background-position:200% 0}to{background-position:-200% 0}}
.sleu-open{animation:sleuFade var(--m-base) var(--e-out)}
@keyframes sleuFade{from{opacity:0}to{opacity:1}}
/* 迷你趋势条（与 ev-panel 的 .ev-bars 同一套 CSS 条形原语，不用 SVG——两面板视觉语言一致） */
.sleu-bars{display:flex;align-items:flex-end;gap:2px;height:18px;flex-shrink:0}
.sleu-bar{width:5px;border-radius:2px 2px 1px 1px;background:var(--acc-blue);opacity:.9;transition:opacity var(--m-base) var(--e-out),height var(--m-slow) var(--e-out)}
.sleu-bar.dim{background:var(--acc-gray);opacity:.45}
.sleu-bar.miss{background:transparent;border-bottom:1px dashed var(--dsw-alias-border-l1)}
.sleu-bars:hover .sleu-bar{opacity:1}
/* 轨迹时间轴：左侧刻度点 + 竖轨（"第几步"要能一眼数出来），滑过时刻度点亮 */
.sleu-tl-row{display:flex;gap:10px;align-items:stretch}
.sleu-tl-mk{width:14px;flex-shrink:0;display:flex;flex-direction:column;align-items:center;padding-top:5px}
.sleu-tl-dot{width:7px;height:7px;border-radius:999px;background:var(--bd,var(--dsw-alias-border-l1));flex-shrink:0;transition:transform var(--m-base) var(--e-out),background var(--m-base) var(--e-out)}
.sleu-tl-rail{flex:1;width:1.5px;background:var(--dsw-alias-border-l1);margin-top:3px;border-radius:1px}
.sleu-tl-row:hover .sleu-tl-dot{transform:scale(1.35)}
.sleu-tl-row:hover .sleu-tl-rail{background:color-mix(in srgb,var(--d-blue) 35%,transparent)}
.sleu-fab{position:fixed;right:18px;bottom:18px;z-index:3;width:34px;height:34px;border-radius:999px;border:1px solid var(--hair);background:var(--dsw-alias-bg-layer-1);color:var(--dsw-alias-label-secondary);cursor:pointer;display:flex;align-items:center;justify-content:center;font-size:15px;line-height:1;box-shadow:var(--elev-2);transition:transform var(--m-base) var(--e-out),color var(--m-base) var(--e-out)}
.sleu-fab:hover{transform:translateY(-2px);color:var(--d-blue)}
.sleu details>summary{list-style:none;cursor:pointer}.sleu details>summary::-webkit-details-marker{display:none}
.sleu-fold{border:1px solid var(--hair);border-radius:var(--r-md);background:var(--dsw-alias-bg-layer-1);margin-bottom:10px;overflow:hidden}
.sleu-fold>summary{display:flex;align-items:center;gap:8px;padding:8px 10px;font-size:var(--t-sm);font-weight:600;color:var(--dsw-alias-label-primary);transition:background-color var(--m-fast) var(--e-out)}
.sleu-fold>summary::before{content:'▸';color:var(--dsw-alias-label-secondary);transition:transform var(--m-base) var(--e-out);display:inline-block}
.sleu-fold[open]>summary::before{transform:rotate(90deg)}
.sleu-fold>summary:hover{background:var(--tint-blue)}
.sleu-fold[open]>summary{border-bottom:1px solid var(--hair);background:var(--dsw-alias-bg-layer-2)}
.sleu-fold-body{padding:8px 10px}
.sleu-fold-compact{border:none;background:transparent;margin:6px 0}
.sleu-fold-compact>summary{display:inline-flex;padding:2px 9px;font-size:var(--t-tiny);font-weight:600;color:var(--d-blue);border:1px solid var(--hair);border-radius:var(--r-pill)}
.sleu-fold-compact[open]>summary{border-color:var(--d-blue);background:var(--tint-blue)}
.sleu-fold-compact .sleu-fold-body{padding:6px 0 0}
.sleu-fold-body>div:first-child>.sleu-block:first-child,.sleu-fold-body>.sleu{margin-top:0}
/* 诊断记录浮层：侧栏页脚的入口 + 帧级浮层本体。浮层落在 shell.overlay 那一层（点击穿透），
   所以根节点自己把 pointer-events 打开；卡片用 fixed 定位，不挤动下方任何列。 */
.sleu-ledger-backdrop{position:fixed;inset:0;z-index:60;display:flex;align-items:flex-start;justify-content:center;padding:8vh 16px 24px;background:color-mix(in srgb, var(--dsw-alias-label-primary) 22%, transparent);pointer-events:auto}
.sleu-ledger-card{display:flex;flex-direction:column;width:min(780px,100%);max-height:76vh;background:var(--dsw-alias-bg-layer-1);border:1px solid var(--hair);border-radius:var(--r-lg);box-shadow:0 18px 48px color-mix(in srgb, var(--dsw-alias-label-primary) 24%, transparent);overflow:hidden}
.sleu-ledger-head{display:flex;align-items:center;gap:10px;padding:10px 14px;border-bottom:1px solid var(--hair);flex-wrap:wrap}
.sleu-ledger-body{overflow:auto;padding:4px 0}
.sleu-ledger-row{display:grid;grid-template-columns:72px minmax(0,1.4fr) minmax(0,1.6fr) auto auto;gap:10px;align-items:center;width:100%;padding:9px 14px;border:none;background:transparent;color:var(--dsw-alias-label-primary);text-align:left;cursor:pointer;font:inherit;transition:background-color var(--m-fast) var(--e-out)}
.sleu-ledger-row:hover{background:var(--tint-blue)}
.sleu-ledger-row:focus-visible{outline:2px solid var(--d-blue);outline-offset:-2px}
.sleu-ledger-sid{font-family:var(--font-mono);font-size:var(--t-tiny);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sleu-ledger-sum{font-size:var(--t-sm);color:var(--dsw-alias-label-secondary);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sleu-ledger-empty{padding:26px 16px;text-align:center;color:var(--dsw-alias-label-secondary);font-size:var(--t-md);line-height:var(--lh-prose)}
.sleu-ledger-foot{display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:8px 14px;border-top:1px solid var(--hair);font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
.sleu-ledger-chips{display:flex;gap:6px;align-items:center;flex-wrap:wrap;padding:8px 14px;border-bottom:1px solid var(--hair)}
.sleu-ledger-chip{padding:2px 10px;border-radius:var(--r-pill);border:1px solid var(--hair);background:transparent;color:var(--dsw-alias-label-secondary);font:inherit;font-size:var(--t-tiny);cursor:pointer;transition:background-color var(--m-fast) var(--e-out),border-color var(--m-fast) var(--e-out)}
.sleu-ledger-chip:hover{background:var(--tint-blue)}
.sleu-ledger-chip[aria-pressed='true']{border-color:var(--d-blue);color:var(--d-blue);background:var(--tint-blue);font-weight:600}
.sleu-ledger-hint{margin-left:auto;color:var(--dsw-alias-label-secondary);font-size:var(--t-tiny);white-space:nowrap}
.sleu-ledger-row.is-active{background:var(--tint-blue);box-shadow:inset 2px 0 0 var(--d-blue)}
@media (prefers-reduced-motion: reduce){.sleu,.sleu *{animation-duration:.001ms !important;animation-delay:0ms !important;transition-duration:.001ms !important}}
/* 会话行的「待回报」标记（L2 行首空心点 + L1 悬停卡一行）。
   为什么是空心点：侧栏自己的状态点是实心（运行中/完成/未读），空心与它区分开——这是
   "欠账"，不是"会话在跑"。颜色用 amber（需处理，不是错误）。 */
/* 行首记号：一格里只画一个形状。形状=记号种类（缺环 vs 菱形），颜色=同一件事的强弱，
   不靠颜色单独区分（色弱读者要能只凭形状认出来）。8px 是能在侧栏 280px 宽度里不糊的下限。 */
.sleu-row-dot{display:inline-block;width:8px;height:8px;border-radius:999px;border:1.5px solid var(--acc-amber);border-right-color:transparent;transform:rotate(-45deg);box-sizing:border-box;vertical-align:middle}
.sleu-row-gem{display:inline-block;width:7px;height:7px;background:var(--acc-purple);border-radius:1px;transform:rotate(45deg);vertical-align:middle}
/* 悬停卡很窄：标题一行（欠多久）、细节一行（自哪天 + 等什么），超长换行不截字 */
.sleu-hover-mark{display:flex;flex-direction:column;gap:1px;margin-top:3px;font-size:var(--t-sm);line-height:var(--lh-base)}
.sleu-hover-title{color:var(--c-amber);font-weight:600}
.sleu-hover-detail{color:var(--dsw-alias-label-secondary);overflow-wrap:anywhere}
.sleu-hover-axis{color:var(--dsw-alias-label-secondary);overflow-wrap:anywhere}
`
    const tokenSheet = styles.insert(PANEL_CSS)

    const statusMeta = {
      // `resolved` 的含义是"已收尾（根因定位明确）"，不是"fix 生效"——后者由 feedback.outcome
      // 单独记（词表见 trace-status.yaml）。徽标写「已定位」，与 trace-status.yaml 的 label 一致：
      // 写「已解决」会让读者把"诊断结束"读成"这个客户已经好了"。
      resolved: { label: '已定位', color: 'var(--c-green)', acc: 'var(--acc-green)' },
      in_progress: { label: '进行中', color: 'var(--c-blue)', acc: 'var(--acc-blue)' },
      escalated: { label: '已转交他人', color: 'var(--c-gray)', acc: 'var(--acc-gray)' },
      // 「不跟了」写的就是 archived（词表在仓库根 trace-status.yaml）。缺这一项，面板会把它显示成
      // 灰色的「未知」——用户自己标的结局看不出来，等于没记。
      archived: { label: '不再跟进', color: 'var(--c-gray)', acc: 'var(--acc-gray)' },
      unknown: { label: '未知', color: 'var(--c-gray)', acc: 'var(--acc-gray)' },
    }
    // 诊断轨迹的人读语言：内部 action 名（triage / quickly_check / load_full / miss …）是回放与归因
    // 的词表，不是阅读语言——人读视图给中文标签，原词留在 title 里供维护者回查。
    const STEP_LABELS = {
      triage: '路由分类', triage_semantic: '语义兜底路由', load_index: '读候选索引', quickly_check: '候选核验',
      load_full: '读候选正文', run_check: '逐条验证', hit: '命中', miss: '候选全未命中', tier3: '历史案例检索',
      reference_lookup: '取先验知识', procedure_follow: '按流程排查', source_analysis: '源码分析',
      attribution: '误诊归因', resume: '续接', report: '产出/修订报告', feedback: '回报结果',
      external_lookup: '外部查证',
    }
    // 外部查证的**能力面**（trace 的 `external_lookup.capability`）：说清这一次查的是什么证据。
    // 与 reference 的 purpose 是两回事，不要合成一张表。
    const CAPABILITY_LABELS = {
      'versioned-code': '按版本查源码', 'upstream-fix': '查修复链',
      'manual-doc': '读手册原文', 'image-to-text': '截图转文字',
    }
    // **记录维护类**动作（产出报告 / 续接 / 回报 / 归因）回答的是"记录被改了什么"，不是"问题查到哪了"。
    // 实测反馈：展开后"带了很多和问题无关的记录"——人读视图默认收起它们，完整轨迹里仍可见。
    const PROC_ACTIONS = { report: true, resume: true, feedback: true, attribution: true }
    // 先验引用的**消费点**（trace 的 `reference_lookup.purpose`，词表见 diagnosis-trace.md）：
    // 它回答"为什么要查这条"，是判断检索是否对路的一半信息，所以给人读名而不是原词。
    const PURPOSE_LABELS = {
      collect: '采集面', signature: '签名触发', fix: '修复依据', background: '背景', procedure: '流程',
      cross_domain: '跨面读取',
    }
    // 先验引用的**三态**（trace 的 `reference_lookup.outcome`）：命中 / 查了没命中 / 没查（并写了理由）。
    // 三态是这块界面的主角——"查了没命中"与"根本没查"在纯列表里同形，而它们指向完全不同的改进动作
    // （前者是知识库覆盖缺口，后者是流程执行问题）。
    const REF_OUTCOME = {
      hit: { label: '命中', color: 'var(--d-green)' },
      miss: { label: '未命中', color: 'var(--d-amber)' },
      skipped: { label: '未查', color: 'var(--c-gray)' },
    }
    // 外部资料链接的短标签：域名 + 最后一段路径（全 URL 在 title 里，点击打开）。
    // 为什么不一整条铺开：github 的 issue 链接有 60+ 字符，三四个就把一行撑爆，而读者要认的
    // 恰恰是"哪个站、哪一条"这两件事。
    // 构建时注入的面板包版本（`scripts/build_panel_bundle.js` 把占位符换成 package.json 的 version）。
    // 为什么要有：面板是「装进 profile 的常驻插件 + 浏览器按 rev 缓存」两层，改完看不到新版时
    // 无法区分"装的还是旧包"与"浏览器缓存了旧 bundle"。有这个串，一眼就能判。
    const PANEL_VERSION = '0.11.33'

    function shortUrl(u) {
      const s = String(u).replace(/^https?:\/\//i, '')
      const seg = s.split('/').filter(Boolean)
      if (seg.length <= 1) return s.slice(0, 34)
      return (seg[0] + '/…/' + seg[seg.length - 1]).slice(0, 36)
    }
    const sedMeta = {
      none: { label: '未沉淀', color: T.text2 },
      submitted: { label: '已提交待审', color: 'var(--c-blue)' },
      knowledge: { label: '已沉淀 · 知识库', color: 'var(--c-green)' },
      archived: { label: '已沉淀 · Tier3', color: 'var(--c-amber)' },
    }
    const kindMeta = {
      // 界面用中文；原值（live/replay/example）留在 note 与 tooltip 里——读者不需要先认英文
      live: { label: '活诊断', color: 'var(--c-green)', acc: 'var(--acc-green)', note: '活诊断 · 参与趋势（kind: live）' },
      replay: { label: '离线回放', color: 'var(--c-blue)', acc: 'var(--acc-blue)', note: '离线评估 · 不参与趋势（kind: replay）' },
      example: { label: '示例', color: T.text2, acc: 'var(--acc-gray)', note: '示例（kind: example）' },
    }
    const METRIC_LABELS = {
      sessions_total: '诊断次数', tier2_hit: '知识库命中',
      misdiagnosis_rate: '误诊率', by_category_hit: '按类命中',
      routed_accuracy: '路由准确率', feedback_capture: '反馈捕获',
      trace_completeness: 'trace 完整性', vocab_compliance: '词表合规',
      stop_reasons: '停止原因分布', stop_reason_unrecorded: '停止原因未记录',
      parallel_group_events: '同批并发标记', considered_candidates_events: '候选全集事件',
      trace_record_violations: '记录字段违规', trace_record_violations_total: '记录字段违规数',
      reference: 'reference 引用', confidence_distribution: '置信度分布',
      attribution_ratio: '误诊归因比', tier3: '未命中兜底', reference_detail: 'reference 明细',
      semantic_validation_rate: '语义校验通过', pre_triage: '预分诊',
      candidate_recall: '候选覆盖', rank_distribution: '命中排名',
      cross_replay_rank1: '交叉回放 rank1', golden_suite: '黄金套件',
      capacity_by_ns: '容量（按命名空间）', case_total: 'case 总数', reference_total: 'reference 总数',
      cross_domain_sessions: '跨面读取', cross_domain_unlinked: '根因跨面未读条目',
    }
    const CATEGORY_LABELS = { interrupt: 'interrupt', precision: 'precision', performance: 'performance' }
    // 域与层级：枚举名不上屏，按中文标签展示；未知取值原样透出，别把它藏成「—」。
    const DOMAIN_LABELS = { hardware: '硬件', software: '软件' }
    const LAYER_LABELS = { chip: '芯片', board: '单板', server: '整机', link: '链路', power: '供电', cluster: '集群' }
    function deviceLabel(s) {
      const domain = s.domain ? (DOMAIN_LABELS[s.domain] || s.domain) : ''
      const layer = s.layer ? (LAYER_LABELS[s.layer] || s.layer) : ''
      return [domain, layer].filter(Boolean).join(' ')
    }
    function scopeLabel(s) {
      return [s.framework, s.platform, deviceLabel(s), s.category].filter(Boolean).join(' · ')
    }

    function copyText(text) {
      if (typeof navigator !== 'undefined' && navigator.clipboard && navigator.clipboard.writeText) {
        return navigator.clipboard.writeText(text).then(() => true).catch(() => fallbackCopy(text))
      }
      return Promise.resolve(fallbackCopy(text))
    }
    function fallbackCopy(text) {
      try {
        const ta = document.createElement('textarea')
        ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0'
        document.body.appendChild(ta); ta.select()
        const ok = document.execCommand('copy')
        document.body.removeChild(ta)
        return ok
      } catch (e) { return false }
    }
    // 提示态延时复位（"已复制"/"已打开"这类 2 秒提示）：走注入的 timer 服务，不用全局 setTimeout
    // （动态客户端包里没有它）。timer 缺席 → 只置位不复位，功能可用、不抛错。
    function flashState(setter, value, ms) {
      setter(value)
      if (timer && typeof timer.timeout === 'function') timer.timeout(() => setter(null), ms)
    }
    // host 那台机器的平台（`ascend-traces-list` 带回来）。Web GUI 可能开在另一台机器上，
    // 兜底命令却要在 host 那台机器上跑，所以以 host 为准；它没报才退回浏览器自己的。
    let HOST_CACHE = null
    function hostPlatform() {
      if (HOST_CACHE && HOST_CACHE.platform) return String(HOST_CACHE.platform)
      if (typeof navigator === 'undefined') return ''
      return String(navigator.platform || navigator.userAgent || '')
    }
    // 兜底命令里的解释器名：Windows 上 `python3` 基本不存在，Linux/macOS 上 `python` 常常不存在。
    // 只能按**精确平台名**判，不能用 /win/ 这种子串匹配——`darwin` 里就含 "win"（实测踩过：
    // macOS 上被判成 Windows，命令反而写成 `python`）。选错只是「找不到命令」，不会写坏记录；
    // 界面上给了换 `py -3` 的说明。
    function pythonFor(platform) {
      const p = String(platform || '').toLowerCase()
      return (p === 'win32' || p.indexOf('windows') >= 0) ? 'python' : 'python3'
    }
    function pythonOf() {
      return pythonFor(hostPlatform())
    }
    // 命令里带 JSON 的跨 shell 编码：base64 是纯 ASCII 单行，四种 shell 都不会拆它，也不用管
    // 谁家的 here-doc、引号与 $ 展开。旧版按 shell 分两套写法，选错那套就是 ParserError。
    function b64json(value) {
      const text = JSON.stringify(value)
      try {
        if (typeof TextEncoder !== 'undefined' && typeof btoa === 'function') {
          const bytes = new TextEncoder().encode(text)
          let bin = ''
          for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i])
          return btoa(bin)
        }
        return btoa(unescape(encodeURIComponent(text)))
      } catch (e) {
        return ''
      }
    }
    // 人读时间：列表右上一行显示 M-DD HH:mm（本地时区），完整时间放 title。
    // 月份不补零（1 月是 "1-05"），日与时分补零。
    function fmtTime(iso) {
      if (!iso) return null
      const d = new Date(iso)
      if (isNaN(d.getTime())) return null
      const p = n => String(n).padStart(2, '0')
      return (d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes())
    }
    // 诊断窗口的起止是 epoch 毫秒（轨迹的 created_at 归一成毫秒后的值），这里单独给一个入口，
    // 不把毫秒转成 ISO 字符串再解析一遍。
    function fmtEpoch(ms) {
      if (typeof ms !== 'number' || !isFinite(ms)) return null
      const d = new Date(ms)
      if (isNaN(d.getTime())) return null
      const p = n => String(n).padStart(2, '0')
      return (d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes())
    }
    function fmtTimeFull(iso) {
      if (!iso) return null
      const d = new Date(iso)
      if (isNaN(d.getTime())) return null
      const p = n => String(n).padStart(2, '0')
      return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes())
    }
    function relTime(iso) {
      if (!iso) return null
      const t = new Date(iso).getTime()
      if (isNaN(t)) return null
      const diff = Math.max(0, Date.now() - t)
      const m = Math.floor(diff / 60000)
      if (m < 1) return '刚刚'
      if (m < 60) return m + ' 分钟前'
      const h = Math.floor(m / 60)
      if (h < 24) return h + ' 小时前'
      const d = Math.floor(h / 24)
      // 超过 7 天转绝对日期：'93 天前' 读不出是哪一期（GitHub / Geist 的同一约定）。
      if (d > 7) { const dt = new Date(t); return dt.getFullYear() + '-' + String(dt.getMonth() + 1).padStart(2, '0') + '-' + String(dt.getDate()).padStart(2, '0') }
      return d + ' 天前'
    }
    function fmtVal(v) {
      if (v === null || v === undefined) return '—'
      if (typeof v === 'number' || typeof v === 'string') return String(v)
      if (typeof v !== 'object') return String(v)
      const keys = Object.keys(v)
      if (keys.length === 2 && keys.includes('ok') && keys.includes('total')) return v.ok + '/' + v.total
      if (keys.length === 2 && keys.includes('hit') && keys.includes('total')) return v.hit + '/' + v.total
      if (keys.length === 2 && keys.includes('low') && keys.includes('total')) return '低置信 ' + v.low + '/' + v.total
      if (keys.length === 2 && keys.includes('hits') && keys.includes('refs')) return '总命中 ' + v.hits + ' · ref ' + v.refs
      return keys.map(k => k + ' ' + fmtVal(v[k])).join(' · ')
    }
    // 面板不是 Markdown 渲染器：期次 notes 与来源是**数据**（metrics/timeline.d/*.yaml），
    // 里面允许写强调标记，但铺到屏幕上就是字面星号（实测 2026-W37-live 的 notes 里有
    // `本期两条指标不可解读` 被两个星号包着，面板上原样显示）。显示前去掉强调标记与反引号，
    // 数据文件里仍保留原文。这条同时是两个面板共用的"无字面星号"契约的落点。
    function plainNote(s) { return String(s || '').replace(/\*\*/g, '').replace(/`/g, '') }
    function ratioTotal(v) {
      if (!v || typeof v !== 'object') return null
      const keys = Object.keys(v)
      if (!((keys.includes('ok') && keys.includes('total')) || (keys.includes('hit') && keys.includes('total')))) return null
      const t = v.total
      return typeof t === 'number' ? t : null
    }
    function pct(a, b) { return b > 0 ? Math.round(a / b * 100) + '%' : '—' }

    // 指标值 → {text, num, rate}：变化对照用（rate = ok/total 或 hit/total 的比率）
    function metricValue(v) {
      if (v === null || v === undefined) return { text: '—', num: null, rate: null }
      if (typeof v === 'number') return { text: String(v), num: v, rate: null }
      if (typeof v !== 'object') return { text: String(v), num: null, rate: null }
      const keys = Object.keys(v)
      if (keys.includes('ok') && keys.includes('total') && typeof v.total === 'number') {
        return { text: v.ok + '/' + v.total, num: v.ok, rate: v.total > 0 ? v.ok / v.total : null }
      }
      if (keys.includes('hit') && keys.includes('total') && typeof v.total === 'number') {
        return { text: v.hit + '/' + v.total, num: v.hit, rate: v.total > 0 ? v.hit / v.total : null }
      }
      if (keys.includes('before') && keys.includes('after')) {
        return { text: v.before + ' → ' + v.after, num: v.after, rate: null }
      }
      return { text: fmtVal(v), num: null, rate: null }
    }

    // 「升了是好还是坏」：{ok,total} 形状的指标里，`ok` 是好事还是坏事不同。
    // misdiagnosis_rate 的 ok 就是误诊数（分子），升了是坏事；tier2_hit 升了是好事。
    // 没有这张表，面板只能按"数值涨了就绿"，误诊从 0 涨到 1 会被画成绿色的 +1。
    const METRIC_UP = {
      misdiagnosis_rate: 'bad', attribution_ratio: 'bad',
      tier2_hit: 'good', routed_accuracy: 'good', feedback_capture: 'good',
      sessions_total: 'neutral', sediment_total: 'good',
    }
    function metricDirection(key, delta) {
      if (!delta) return 'flat'
      const up = METRIC_UP[key] || 'neutral'
      if (up === 'neutral') return 'neutral'
      return (delta > 0) === (up === 'good') ? 'good' : 'bad'
    }

    // 两期对照：比**比率**而不是分子。3/3 → 3/5 是变了（准确率掉），
    // 只比分子会把它们判成"完全一致"（两个都是 3）——静默漏报。
    // 只保留"动了"的指标（新增 / 变化），这是"本期发生了什么"的答案
    function diffPeriods(prev, cur) {
      if (!cur) return { moved: [], same: 0, prevPeriod: null, curPeriod: null }
      const pm = (prev && prev.metrics) || {}
      const cm = cur.metrics || {}
      const moved = []
      let same = 0
      Object.keys(cm).forEach(k => {
        const a = k in pm ? metricValue(pm[k]) : null
        const b = metricValue(cm[k])
        const label = METRIC_LABELS[k] || k
        if (a === null) { moved.push({ key: k, label, kind: 'new', to: b.text }); return }
        // 有比率就比率；没有比率才退到数值；再退到显示文本
        const ar = a.rate, br = b.rate
        const an = a.num, bn = b.num
        let changed, delta = null
        if (ar !== null && ar !== undefined && br !== null && br !== undefined) {
          changed = Math.abs(br - ar) > 1e-9
          delta = br - ar
        } else if (an !== null && bn !== null) {
          changed = an !== bn
          delta = bn - an
        } else {
          changed = a.text !== b.text
        }
        if (changed) moved.push({ key: k, label, kind: 'change', from: a.text, to: b.text, delta,
                                  direction: metricDirection(k, delta) })
        else same++
      })
      // 上期有、本期没有的指标 = 本期不再采集
      Object.keys(pm).forEach(k => {
        if (!(k in cm)) moved.push({ key: k, label: METRIC_LABELS[k] || k, kind: 'gone', from: metricValue(pm[k]).text })
      })
      return { moved, same, prevPeriod: prev ? prev.period : null, curPeriod: cur.period }
    }

    const btnBase = { border: 'none', borderRadius: 'var(--r-sm)', padding: '4px 12px', fontSize: 'var(--t-tiny)', fontWeight: 600, cursor: 'pointer', transition: 'background-color var(--m-fast) var(--e-out),border-color var(--m-fast) var(--e-out),color var(--m-fast) var(--e-out)' }
    const btnPrimary = { ...btnBase, background: 'linear-gradient(135deg,var(--btn-blue-a),var(--btn-blue-b))', color: '#fff', boxShadow: '0 1px 3px rgba(37,99,235,.3)' }
    const btnSuccess = { ...btnBase, background: 'linear-gradient(135deg,var(--btn-green-a),var(--btn-green-b))', color: '#fff', boxShadow: '0 1px 3px rgba(22,163,74,.3)' }
    const btnPurple = { ...btnBase, background: 'linear-gradient(135deg,var(--btn-purple-a),var(--btn-purple-b))', color: '#fff', boxShadow: '0 1px 3px rgba(124,58,237,.3)' }
    const btnGhost = { ...btnBase, background: 'transparent', border: '1px solid ' + T.border, color: T.text2 }
    // 与判据同语义的按钮（动作要与它所属的判据同色，否则读者还得再对一次）
    const btnRed = { ...btnBase, background: 'linear-gradient(135deg,#dc2626,#b91c1c)', color: '#fff', boxShadow: '0 1px 3px rgba(185,28,28,.28)' }
    const btnOutline = (c) => ({ ...btnBase, background: 'transparent', border: '1px solid ' + c, color: c })
    // 指标行上的小徽章（小样本 / 不可解读 / 超限）：同一形态，颜色按语义传
    // 用 --d-*（同色相深档）而不是直接拿 --acc-* 当文字色——后者在亮色下 2.15–2.28:1，
    // 既"尖锐"又不过 AA；深浅两套主题各自声明，面板不再各写各的色值。
    function tinyBadge(colorVar) {
      return { background: 'color-mix(in srgb, ' + colorVar + ' 8%, transparent)', color: colorVar, borderRadius: 'var(--r-xs)', padding: '1px 6px', fontSize: 'var(--t-tiny)', fontWeight: 600, whiteSpace: 'nowrap', lineHeight: 'var(--lh-base)' }
    }
    // 面板动效（与 ev-panel 同族）：120–260ms ease-out-quart；reduced-motion 下置 0 关闭
    const EASE = 'cubic-bezier(.22,1,.36,1)'
    const REDUCED = typeof window !== 'undefined' && window.matchMedia
      ? window.matchMedia('(prefers-reduced-motion: reduce)').matches : false
    const DUR = REDUCED ? 0 : 1
    // 首屏区块依次浮现：把读的顺序本身作为视觉信息（递减的延时让读者先看到第一条）；
    // reduced-motion 下不动。
    function rise(i) {
      return DUR ? { animation: 'sleuRise .26s ' + EASE + ' both', animationDelay: (i * 40) + 'ms' } : {}
    }
    // 实心胶囊（结论性标签）；大块面用装饰色，文字用深档（AA）
    function pill(text, color) {
      return React.createElement('span', { style: { color: color, border: '1px solid ' + color, borderRadius: 'var(--r-pill)', padding: '1px 9px', fontSize: 'var(--t-tiny)', fontWeight: 700, whiteSpace: 'nowrap' } }, text)
    }
    // 交接包的三个意图（与 `export_trace.py` / `import_trace.py` 的词表一致）与体积格式化。
    // 意图标签是**给人读的**：接收侧第一屏据此知道上家期待什么（继续定位 / 复核结论 / 转上游）。
    const HANDOFF_INTENTS = [
      { id: 'continue', label: '继续定位', why: '上家没定完，交给另一台机器接着查（更多材料在那台机器上）' },
      { id: 'verify', label: '复核结论', why: '上家已给结论，交给另一台机器对照更全的现场核对' },
      { id: 'escalate', label: '转交他人跟进', why: '本地无法定位，转给厂商 / 技术支持 / 同事跟进' },
    ]
    const HANDOFF_INTENT_LABEL = { continue: '继续定位', verify: '复核结论', escalate: '转交他人跟进' }
    // 体量数字取不到时**如实说"未知"，不报 0 B**：0 B 读起来是"空文件"，会让读者以为导出失败
    // （实测踩过：host 给的字段名与这里读的对不上，结果行列印 "zip 0 B + md 0 B"，而文件是好的）。
    function humanKB(n) {
      const v = Number(n)
      if (!Number.isFinite(v)) return '未知'
      if (v >= 1024 * 1024) return (v / 1024 / 1024).toFixed(1) + ' MB'
      if (v >= 1024) return (v / 1024).toFixed(0) + ' KB'
      return v + ' B'
    }
    // hollow：状态是「未知」时用空心点——「用户标了不跟了」与「这条记录没写状态」不能在列表里同形。
    function Dot({ color, size, hollow }) {
      return React.createElement('span', { style: { width: size || 8, height: size || 8, borderRadius: 'var(--r-pill)', background: hollow ? 'transparent' : color, border: hollow ? '1.5px solid ' + color : 'none', boxSizing: 'border-box', display: 'inline-block', flexShrink: 0 } })
    }
    function Chevron({ open, color }) {
      return React.createElement('span', { style: { width: 0, height: 0, borderLeft: '5px solid ' + (color || T.text2), borderTop: '5px solid transparent', borderBottom: '5px solid transparent', transform: open ? 'rotate(90deg)' : 'none', transition: 'transform var(--m-base) var(--e-out)', display: 'inline-block', flexShrink: 0 } })
    }
    function SectionLabel({ children, color }) {
      return React.createElement('div', { style: { fontSize: 'var(--t-tiny)', fontWeight: 700, color: color || T.text2, marginBottom: 4 } }, children)
    }
    // 指标行：value 可带"不可解读"标记——分母为 0 的指标不能安静地显示成 0
    // （gates.yaml 的 readability 判据，由 metrics_health.py 判定、host 透传到这里）。
    // 另有两类载荷：{ total, sub } 让大数当主角（容量），{ node } 承载徽章行。
    // 指标强度档徽标：回答「这个数怎么来的」。只标**弱或近似**的两档，以及没声明的：
    //   `自报` = agent 自己记的判断（弱观测，只作趋势与异常信号，不当验收证据）
    //   `代理` = 用可计算的量代替真量（例如跨运行的分位用各运行分位的加权均值）
    //   `确定性` / `人工` 不标——满屏标签会让读的人不再看它们，而这两档没有"别同权"的风险。
    function StrengthBadge(strength) {
      if (strength === '自报') return React.createElement('span', { title: '这个数由 agent 自报，属弱观测：可作趋势与异常信号，不当验收证据', style: tinyBadge('var(--d-gray)') }, '自报')
      if (strength === '代理') return React.createElement('span', { title: '这个数用可计算的量代替真量（近似），看量级不看小数位', style: tinyBadge('var(--d-gray)') }, '代理')
      // 没有强度档就**不挂徽标**。原先这里给每一行挂一个「未声明强度」，而知识库健康 / 流程闭环
      // 那些计数行（案例数、漏斗）本来就不参与强度体系——满屏的"未声明"只是噪声，
      // 读者会以为面板坏了。真正缺声明的情形在期卡顶部汇总一次（见 metrics tab 的缺口提示）。
      return null
    }
    function MetricRow({ label, value, small, warn, unreadable, unreadableWhy, total, sub, node, strength }) {
      const hasStruct = (total !== undefined && total !== null) || node !== undefined
      const body = hasStruct
        ? React.createElement('div', { style: { minWidth: 0 } },
            React.createElement('div', { style: { display: 'flex', alignItems: 'baseline', gap: 7, flexWrap: 'wrap' } },
              React.createElement('span', { style: { color: T.text2, fontSize: 'var(--t-sm)' } }, label),
              total !== undefined && total !== null ? React.createElement('span', { style: { fontSize: 'var(--t-xl)', fontWeight: 700, fontFamily: 'var(--font-mono)', color: warn ? T.warn : T.text, letterSpacing: '-.01em' } }, total) : null,
              small ? React.createElement('span', { title: '样本量 <5', style: tinyBadge('var(--d-gray)') }, '小样本') : null,
              unreadable ? React.createElement('span', { title: unreadableWhy || '分母为 0：这个数不可解读', style: tinyBadge('var(--d-gray)') }, '不可解读') : null,
              warn && !unreadable ? React.createElement('span', { style: tinyBadge('var(--d-red)') }, '超限') : null,
              StrengthBadge(strength),
            ),
            sub ? React.createElement('div', { style: { color: T.text2, fontSize: 'var(--t-tiny)', marginTop: 2, lineHeight: 'var(--lh-base)', wordBreak: 'break-word' } }, sub) : null,
            node || null,
          )
        : React.createElement(React.Fragment, null,
            React.createElement('span', { style: { color: T.text2, whiteSpace: 'nowrap', display: 'flex', alignItems: 'center', gap: 5 } },
              label,
              small ? React.createElement('span', { title: '样本量 <5', style: tinyBadge('var(--d-gray)') }, '小样本') : null,
              unreadable ? React.createElement('span', { title: unreadableWhy || '分母为 0：这个数不可解读', style: tinyBadge('var(--d-gray)') }, '不可解读') : null,
              StrengthBadge(strength),
            ),
            React.createElement('span', { style: { color: warn ? T.warn : (unreadable ? T.text2 : T.text), fontWeight: 600, textAlign: 'right', wordBreak: 'break-word' } }, value),
          )
      return React.createElement('div', { style: { display: 'flex', justifyContent: 'space-between', gap: 8, padding: '4px 8px', background: T.bg2, borderRadius: 'var(--r-sm)', fontSize: 'var(--t-md)', alignItems: hasStruct ? 'center' : 'center', opacity: unreadable ? 0.72 : 1 } },
        hasStruct ? React.createElement('div', { style: { display: 'flex', gap: 9, alignItems: 'center', width: '100%' } }, React.createElement(Dot, { color: warn ? T.warn : (unreadable ? 'var(--acc-purple)' : 'var(--acc-green)') }), body) : body,
      )
    }

    // ============ 诊断 tab ============
    // ---- 定位报告：在面板里读（只读渲染 + 复制）----
    // 为什么要这一块：报告是这单**要交付出去**的东西（发客户 / 回贴上游），而旧面板只有
    // 「打开报告」——落到外部编辑器，36KB 的报告要么自己翻 TL;DR、要么全选复制。
    // 解析只做块级粗分（标题 / 列表 / 表格 / 代码块 / 段落），表格按原文等宽呈现：
    // 渲染得比原文更整齐，会让读者以为内容也被规整过。
    function mdBlocks(text) {
      const lines = String(text || '').split(/\r?\n/)
      const blocks = []
      const isUl = (s) => /^\s*([-*+]|\d+\.)\s+/.test(s)
      let i = 0
      while (i < lines.length) {
        const line = lines[i]
        if (!line.trim()) { i++; continue }
        if (/^\s*```/.test(line)) {
          const buf = []
          i++
          while (i < lines.length && !/^\s*```/.test(lines[i])) { buf.push(lines[i]); i++ }
          i++
          blocks.push({ kind: 'code', text: buf.join('\n') })
          continue
        }
        const h = /^(#{1,6})\s+(.*)$/.exec(line)
        if (h) { blocks.push({ kind: 'h', level: h[1].length, text: h[2].trim() }); i++; continue }
        if (/^\s*\|/.test(line)) {
          const buf = []
          while (i < lines.length && /^\s*\|/.test(lines[i])) { buf.push(lines[i].replace(/\s+$/, '')); i++ }
          blocks.push({ kind: 'table', text: buf.join('\n') })
          continue
        }
        if (isUl(line)) {
          const items = []
          while (i < lines.length && isUl(lines[i])) { items.push(lines[i].trim()); i++ }
          blocks.push({ kind: 'ul', items: items })
          continue
        }
        const buf = []
        while (i < lines.length && lines[i].trim() && !/^#{1,6}\s/.test(lines[i])
          && !/^\s*\|/.test(lines[i]) && !/^\s*```/.test(lines[i]) && !isUl(lines[i])) { buf.push(lines[i]); i++ }
        blocks.push({ kind: 'p', text: buf.join('\n') })
      }
      return blocks
    }

    function mdBlockLen(b) {
      if (b.kind === 'ul') return b.items.join('\n').length
      return String(b.text || '').length
    }

    function mdNode(b, key) {
      const mono = { fontFamily: 'var(--font-mono)', fontSize: 'var(--t-sm)', background: T.bg, border: '1px solid ' + T.border, borderRadius: 'var(--r-sm)', padding: '8px 10px', color: T.text, lineHeight: 'var(--lh-base)', margin: '6px 0' }
      if (b.kind === 'h') {
        return React.createElement('div', { key: key, style: { fontWeight: 700, fontSize: b.level <= 2 ? 'var(--t-lg)' : 'var(--t-base)', color: T.text, margin: b.level <= 2 ? '12px 0 6px' : '8px 0 4px', paddingBottom: b.level === 2 ? 4 : 0, borderBottom: b.level === 2 ? '1px solid var(--hair)' : 'none' } }, b.text)
      }
      if (b.kind === 'code') return React.createElement('pre', { key: key, style: { ...mono, whiteSpace: 'pre-wrap', wordBreak: 'break-word', maxHeight: 320, overflowY: 'auto' } }, b.text)
      if (b.kind === 'table') {
        // 源文里的 | 表格没有 padding，中英双宽再错一层——按 cell 切开用 grid 排，才对得齐。
        const rows = String(b.text || '').split('\n').map(l => l.trim()).filter(Boolean)
          .map(l => l.replace(/^\|/, '').replace(/\|$/, '').split(/(?<!\\)\|/).map(c => c.trim().replace(/\\\|/g, '|')))
          .filter(cells => !cells.every(c => /^:?-{2,}:?$/.test(c) || c === ''))
        if (!rows.length) return null
        const cols = Math.max.apply(null, rows.map(r => r.length))
        return React.createElement('div', { key: key, style: { display: 'grid', gridTemplateColumns: 'repeat(' + cols + ',minmax(0,1fr))', border: '1px solid var(--hair)', borderRadius: 'var(--r-sm)', overflow: 'hidden', margin: '6px 0' } },
          rows.map((cells, ri) => React.createElement('div', { key: ri, style: { display: 'contents' } },
            cells.concat(Array(Math.max(0, cols - cells.length)).fill('')).map((c, ci) => React.createElement('div', {
              key: ci,
              style: { padding: '5px 8px', fontSize: 'var(--t-sm)', lineHeight: 'var(--lh-base)', borderTop: ri === 0 ? 'none' : '1px solid var(--hair)', background: ri === 0 ? T.bg2 : 'transparent', fontWeight: ri === 0 ? 700 : 400, color: ri === 0 ? T.text2 : T.text, wordBreak: 'break-word', minWidth: 0 },
            }, c)))))
      }
      if (b.kind === 'ul') {
        return React.createElement('div', { key: key, style: { margin: '4px 0 4px 2px' } },
          b.items.map((it, j) => React.createElement('div', { key: j, style: { display: 'flex', gap: 6, fontSize: 'var(--t-md)', lineHeight: 'var(--lh-base)', color: T.text } },
            React.createElement('span', { style: { color: T.text2, flexShrink: 0 } }, '·'),
            React.createElement('span', { style: { minWidth: 0, wordBreak: 'break-word' } }, it.replace(/^\s*([-*+]|\d+\.)\s+/, '')))))
      }
      return React.createElement('div', { key: key, style: { fontSize: 'var(--t-md)', lineHeight: 'var(--lh-base)', color: T.text, whiteSpace: 'pre-wrap', wordBreak: 'break-word', margin: '4px 0' } }, b.text)
    }

    // 单节渲染上限（字符）：报告最长的一节可达上万字，全铺开会把卡片撑到没法读。
    // 超限时**如实说"还有 N 块没渲染"并指向打开文件**，不静默截断。
    const REPORT_SECTION_MAX = 24000

    function ReportViewer({ state, path, onOpen, opening, section, setSection }) {
      const [copied, setCopied] = React.useState(null)
      if (!state) return null
      if (state.loading) return React.createElement('div', { style: { marginBottom: 10 } },
        [0, 1, 2].map(i => React.createElement('div', { key: i, className: 'sleu-skel', style: { height: 18, marginBottom: 6 } })))
      if (state.error) return React.createElement('div', { style: { marginBottom: 10, color: T.warn, fontSize: 'var(--t-md)' } }, '报告读不到：' + state.error)
      const blocks = mdBlocks(state.text)
      const heads = []
      blocks.forEach((b, i) => { if (b.kind === 'h' && b.level === 2) heads.push({ i: i, text: b.text }) })
      const headEnd = heads.length ? heads[0].i : blocks.length
      const tldr = heads.filter(h => /TL;DR|摘要|结论/i.test(h.text))[0]
      const defaultSec = tldr ? tldr.i : (heads.length ? heads[0].i : -1)
      const secStart = section === null || section === undefined ? defaultSec : section
      let body = blocks.slice(0, headEnd)
      if (secStart >= 0) {
        const idx = heads.findIndex(h => h.i === secStart)
        if (idx >= 0) {
          const to = (idx + 1 < heads.length) ? heads[idx + 1].i : blocks.length
          body = body.concat(blocks.slice(secStart, to))
        }
      }
      let used = 0
      let cut = body.length
      for (let i = 0; i < body.length; i++) {
        used += mdBlockLen(body[i])
        if (used > REPORT_SECTION_MAX) { cut = i; break }
      }
      const shownBlocks = body.slice(0, cut)
      const hidden = body.length - shownBlocks.length
      return React.createElement('div', { style: { marginBottom: 12, border: '1px solid ' + T.border, borderRadius: 'var(--r-md)', background: T.bg, overflow: 'hidden' } },
        React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, padding: '7px 10px', background: T.bg2, borderBottom: '1px solid ' + T.border, flexWrap: 'wrap' } },
          React.createElement('span', { style: { fontWeight: 700, fontSize: 'var(--t-md)', color: T.text } }, '定位报告'),
          React.createElement('span', { title: path, className: 'sleu-mono', style: { color: T.text2, fontSize: 'var(--t-tiny)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0, flex: 1 } }, path),
          React.createElement('span', { style: { color: T.text2, fontSize: 'var(--t-tiny)' } }, state.chars + ' 字' + (state.truncated ? '（已截断，看全文请打开文件）' : '')),
          React.createElement('button', { type: 'button', onClick: () => copyText(state.text).then(ok => setCopied(ok ? 'y' : 'n')), style: copied === 'y' ? btnSuccess : btnGhost, title: '复制报告全文（Markdown），可直接发给客户或回贴上游' }, copied === 'y' ? '已复制全文' : (copied === 'n' ? '复制失败' : '复制全文')),
          React.createElement('button', { type: 'button', onClick: onOpen, style: btnGhost }, opening ? '打开中…' : '打开文件'),
        ),
        heads.length ? React.createElement('div', { style: { display: 'flex', gap: 5, flexWrap: 'wrap', padding: '8px 10px 0' } },
          heads.map(h => React.createElement('button', {
            key: h.i, type: 'button', onClick: () => setSection(h.i),
            style: (h.i === secStart) ? { ...btnPrimary, padding: '2px 9px', borderRadius: 'var(--r-pill)', fontSize: 'var(--t-tiny)' } : { ...btnGhost, padding: '2px 9px', borderRadius: 'var(--r-pill)', fontSize: 'var(--t-tiny)' },
          }, h.text)),
        ) : null,
        React.createElement('div', { style: { padding: '4px 12px 12px', maxHeight: 620, overflowY: 'auto' } },
          shownBlocks.map((b, i) => mdNode(b, i)),
          hidden > 0 ? React.createElement('div', { style: { marginTop: 6, color: T.text2, fontSize: 'var(--t-sm)' } }, '本节还有 ' + hidden + ' 块未渲染（超单节显示上限）——看全文请用「打开文件」。') : null,
        ),
      )
    }

    // 反馈轴的分型（host 的 `feedbackKind`）：'case' = 给了可应用 fix、等回报；'no-case' =
    // 没命中 case，等的是现场补材料。"等现场补材料"不是债，它属于"在查"那一轴——把它算进
    // "等回报"会让一个还在多轮里的会话看起来像"有个 fix 等验证"。
    // 缺该字段的老 host 输出按旧口径退化（有 feedbackPending 就当等回报），避免静默丢一桶。
    function fbKindOf(s) {
      if (!s) return null
      if (s.feedbackKind !== undefined) return s.feedbackKind
      return s.feedbackPending ? 'case' : null
    }

    // `active_case` 的分型（host 的 `activeCaseKind`）：'case' = 真定位到某个 case（库里已有，
    // 或库里还没有但形态是新的）；'placeholder' = 没命中时被写进这个字段的占位/说明串，
    // 不是 case id。缺该字段的老 host 按旧口径退化（有值就当 case）。
    // 为什么要分：占位串当 case 显示，读者会以为"定位到了 pending-investigation 这个 case"，
    // 面板还会照它生成"该 case 的 fix 生效了吗"的指令——`feedback.case` 上踩过同一个坑。
    function caseKindOf(s) {
      if (!s) return null
      if (s.activeCaseKind !== undefined) return s.activeCaseKind
      return s.activeCase ? 'case' : null
    }

    // —— 三条状态轴（会话列表的筛选/徽标/批量入口共用一份判据）——
    // 三条轴各有名字，不互相借（词表见仓库根 `trace-status.yaml`）：
    //   诊断收尾 `status`（还管不管这单）｜诊断闭环（能不能升格）｜知识沉淀 `sedimented.state`。
    // 「待闭环」以前同时指后两条轴，筛选出来的到底是哪一类债，读者分不清。
    // 三条轴不是互不相干：无命中单的闭环就落在收尾轴上（它没有 case 可写反馈）。
    //
    // 诊断闭环的判据与 `scripts/verify_case_draft.py` 的升格闸门是同一口径——两处各自实现，
    // 改一处必须同步另一处，否则面板说"已闭环"、groom 却拦（或反过来）：
    //   - 命中单看 `feedback.outcome: resolved`；
    //   - 无命中单看 `status: resolved` **且没有显式 outcome**——outcome 有值就表示
    //     "明确未闭环"或"还没回报"，status 不能覆盖它（闸门就是这么判的）。
    function sedStateOf(s) {
      return (s && s.sedimented && s.sedimented.state) ? String(s.sedimented.state) : 'none'
    }
    // 诊断收尾轴：还在管这单（in_progress / 未知）。escalated 与 archived 都是终态，不算未收尾。
    function isOpenOf(s) {
      if (!s) return false
      const st = String(s.status || 'unknown')
      return st === 'in_progress' || st === 'unknown'
    }
    function isClosedOf(s) {
      if (!s) return false
      const outcome = String(s.feedback || '')
      // 与闸门同一顺序：先认 outcome: resolved（命中单的正常闭环；无命中单理论上不写，
      // 但交接包里可能出现，闸门对这类也放行）；再认无命中单的 status: resolved。
      if (outcome === 'resolved') return true
      if (caseKindOf(s) === 'case') return false
      return s.status === 'resolved' && !outcome
    }
    // 「根因已经形成可复用结论」只认一种证据：`sediment_candidates` 里至少有一条 `kind: case`。
    // 为什么不是"有报告"：每一步深度诊断都会产出报告，报告里完全可以是"未定位、转上游"；
    // 也不是"有候选"：`reference` / `triage` 候选记的是知识库覆盖缺口与路由词
    // （实测 `2026-09-14-telechat-cq-alloc-dev5` 有 2 条候选、全是 reference，根因并未定）。
    function hasCaseCandidateOf(s) {
      return !!(s && (s.caseCandidates || 0) > 0)
    }
    // 空记录：条目录到了，但没有任何内容——没有一轮对话、没有背景、没有报告、没有候选。
    // 这类不是"待办"，它要么补一次诊断、要么直接标 archived，占着待办只会让人反复点开它。
    function isSkeletonOf(s) {
      if (!s) return false
      if ((s.userSteps || 0) + (s.agentSteps || 0) > 0) return false
      return !(s.summarySnippet || s.reportFile || s.sedimentCandidates || s.caseCandidates)
    }
    // 待沉淀：有 case 候选、还没沉淀，且命中的 case 不在库里（库中已有的再沉淀会被判 covered_by）。
    function needSedOf(s) {
      if (sedStateOf(s) !== 'none' || !s || s.activeCaseInKb) return false
      return hasCaseCandidateOf(s)
    }
    // 待复核：手里有材料（报告，或只有 reference / triage 候选），但没有 case 候选。
    // 动作是读一眼：根因定了就补一条 case 候选，没定就继续查或标收尾/转上游。
    function needReviewOf(s) {
      if (sedStateOf(s) !== 'none' || !s || s.activeCaseInKb) return false
      if (hasCaseCandidateOf(s)) return false
      // 先验候选全部由 to-reference 产出后，这单不再是「待复核」：材料已经落成词条。
      // 只有先验候选、且都 produced 时才算完；还有 triage 候选（别的 kind）时仍要读一眼。
      const refs = Number(s.referenceCandidates || 0)
      const produced = Number(s.producedReferenceCandidates || 0)
      if (refs > 0 && produced >= refs) {
        const others = Math.max(0, Number(s.sedimentCandidates || 0) - refs)
        if (others === 0) return false
      }
      return !!(s.reportFile || s.sedimentCandidates)
    }
    // 未收尾：诊断还挂着，且既没有可沉淀结论、也没有待复核材料、也不是空壳、草稿也还没交。
    // 最后一条容易漏：草稿已交的单本身就"还挂着"，不排掉的话它会同时进「未收尾」与「已交草稿」，
    // 两屏的数字就不能相加了。
    function needWorkOf(s) {
      if (!isOpenOf(s) || isSkeletonOf(s)) return false
      return !needSedOf(s) && !needReviewOf(s) && !isSubmittedOf(s)
    }
    // 草稿已交到 inbox（等知识整理）。**这是全部 submitted**，含来源诊断已收尾的正常在途单——
    // 只认"来源未收尾"的话，已收尾但还没整理的那批在界面上完全没有出口。
    function isSubmittedOf(s) {
      return sedStateOf(s) === 'submitted'
    }
    // 其中会被升格前的检查拦下的：草稿已交、但来源诊断还没收尾 → 需要人先补闭环证据或改状态。
    function needPromoteOf(s) {
      return isSubmittedOf(s) && !isClosedOf(s)
    }

    // —— 等上游：已收尾、没给可执行修复、命中案例带上游锚点、且该案例依据上游结论 ——
    // 判据在 host 的投影里（`scripts/_trace_state.py` 的 derive），因为它要读 case 文件：
    // 面板不读 knowledge/、也不实现判据。四条同时成立才算：
    //   收尾轴 `status: resolved`（诊断已有结论）｜`fix_emitted: false`（没给可执行修复）
    //   ｜案例的 `upstream` 锚点（查得到上游）｜案例的 `verification.source` 属 upstream- 档
    //   （这条案例的结论依据本来就来自上游）。
    // 第四条为什么不能省：`fix_emitted: false` 还表示"只定位到根因"，而 `data-loss-risk`
    // 按 severity gate 本来就不给 fix（先停、保留现场、通知 owner）。只看前三条会把「先停」
    // 单同时挂上「等上游」，读者把"先停"读成"本机没有待办动作"。
    // 为什么要它：这类单已经收尾、`resolved` 又不可续接，原本没有与查上游相关的入口，
    // 读者看不出它其实卡在"等上游动"。
    function upstreamPendingOf(s) {
      const d = s && s.state && s.state.derived
      return !!(d && d.upstreamPending)
    }
    function upstreamOf(s) {
      const d = s && s.state && s.state.derived
      return (d && d.upstream) || null
    }
    // 查上游的指令：只带界面知道的事实，流程指向 skill。读法（四种结局）与"上游确认 ≠ 你的
    // 部署已有修复"这条界线写在 skills/resume-diagnosis/SKILL.md 的「只查上游」一节。
    // `--apply` 不在指令里：写回 knowledge/ 要走 PR，属于周批维护者的活。
    function upstreamCmdOf(caseId) {
      return '查 ' + caseId + ' 的上游状态（只查上游，不续接、不写 trace）。'
        + '按 skills/resume-diagnosis/SKILL.md 的「只查上游」一节：先跑 python3 scripts/doctor.py --json'
        + '，再跑 python3 scripts/verify_upstream_outcomes.py --case ' + caseId
        + ' --dry-run --json。把结论给我，我确认后再走写回 PR，别直接改 main。'
    }

    // —— 「价值优先」的唯一一份判据（诊断 tab 的排序与侧栏「诊断记录」共用）——
    // 只看 trace 已有的字段，不新增口径，每一档都指到本仓已有的一条轴：
    //   5 已沉淀（`sedimented.state` 有值）——知识库里留下了东西，最值得复用
    //   4 命中且库里已有（`activeCaseInKb`）——能直接拿来对照
    //   3 命中但库里还没有（新形态）——先看，可能值得沉淀
    //   2 有 fix 且回报已生效（`feedback: resolved`）——结论被现场验证过
    //   1 已定位（`status: resolved`）——有根因，但库里没有对应案例
    //   0 其余（在查 / 转上游 / 不再跟进 / 空记录）
    // 同档按最后更新时间倒序：同档之间没有更强的次序理由，别拿拍脑袋的第二判据凑。
    // 这一句同时出现在三个位置（诊断 tab 的下拉说明、诊断记录的下拉说明、诊断记录的页脚），
    // 只维护这一份。
    const VALUE_ORDER_TEXT = '已沉淀 ＞ 库中已有案例 ＞ 新形态 ＞ fix 已生效 ＞ 已定位 ＞ 其余，同档按最后更新时间倒序'
    function valueRankOf(s) {
      if (sedStateOf(s) !== 'none') return 5
      if (caseKindOf(s) === 'case') return s.activeCaseInKb ? 4 : 3
      if (String(s.feedback || '') === 'resolved') return 2
      if (s.status === 'resolved') return 1
      return 0
    }
    function updatedTsOf(s) {
      const raw = s.updatedAt || s.createdAt
      const t = raw ? new Date(raw).getTime() : NaN
      return isNaN(t) ? 0 : t
    }
    // 开始时间：诊断记录「按时间」排的是**最后更新时间**（行尾那一列就是它，列不降序会被读成
    // 排序坏了），同刻并列才退到开始时间——与 host 判"何时开始诊断"用的是同一条字段。
    function createdTsOf(s) {
      const raw = s.createdAt || s.updatedAt
      const t = raw ? new Date(raw).getTime() : NaN
      return isNaN(t) ? 0 : t
    }

    // 解析异常的一句话（host 的 `parseAnomaly`）。卡面只给"结论 + 行号"，成因与怎么办放 README——
    // 面板读者只看界面，卡上多一句解释就把列表读成文档（实测反馈：这类说明性文字被点过两次）。
    function anomalyText(a) {
      if (!a) return null
      const at = a.firstLine ? '（第 ' + a.firstLine + ' 行起）' : ''
      if (a.dropped) return '轨迹可能不完整：还有 ' + a.dropped + ' 行没被解析' + at
      return '轨迹可能不完整：有一处结构没闭合' + at
    }

    // ── 单次诊断的五块（设计文档 3.7 的表）─────────────────────────────────────
    // 结论 / 各步 / 检索 / 成本 / 本次没记。数据来自两处：轨迹（`traces/<会话>.yaml`，只读）
    // 与单次诊断的本机明细（`metrics/entry-activity.local/<会话>.yaml`，不进 git，只在产生它的
    // 那台机器上）。明细读不到时**不回退到轨迹自行求和**：该显示数据的地方显示缺件与重建命令。
    //
    // 两条硬规则逐块适用（设计文档第 4 节）：没有数据的格子写「本次没记」、缺分母的读数写
    // 「不可解读」，都不写 0。
    const NOT_RECORDED = '本次没记'
    const UNREADABLE = '不可解读'
    // 结论强度档（设计文档 3.1 的取值表）。原值照抄，中文含义给在旁边。
    // `self-report` 指来源会话自证：这条结论由来源会话自己回报，与确定性读数不同权，
    // 所以在界面上单独挂「自证」徽标，不混进其余五档一起读。
    const STRENGTH_LABELS = {
      'upstream-fix-merged': '上游修复已合入',
      'upstream-official-doc': '上游官方文档',
      'upstream-maintainer-confirmed': '上游维护者确认',
      'engineer-report': '工程师回报',
      'investigation': '源码分析或现场推理',
      'self-report': '来源会话自证',
    }
    // 四类 token 与读入账的四个分项（字段名与 scripts/index_read_cost.py 的分项同名）
    const TOKEN_LABELS = [
      ['uncached', '未缓存输入'],
      ['cache_read', '缓存读'],
      ['cache_write', '缓存写'],
      ['out', '输出'],
    ]
    const ACCT_LABELS = [
      ['class_view', '类视图'],
      ['fallback_view', '兜底视图'],
      ['reference_layer', '先验层'],
      ['candidates_full', '阶段二候选全文'],
    ]
    // 千分位：四位数以上的量加分隔（编号与版本号不加——那些走等宽原文，不过这个函数）
    function thousands(n) {
      if (typeof n !== 'number' || !isFinite(n)) return null
      return String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
    }
    function msText(ms) {
      if (typeof ms !== 'number' || !isFinite(ms)) return null
      if (ms >= 1000) return (ms / 1000).toFixed(1) + ' s'
      return ms + ' ms'
    }
    // 两列读数的取值域说明：窗口内 / 旧格式（只有本会话累计）/ 没有数据。三种情形分开写，
    // 因为「两单的本会话累计一样」正是读者会把它们读成一样贵的那种错。
    function costScopeTitle(cost, base) {
      if (!cost) return base + '：本机明细没有这一单的记录'
      if (cost.scope === 'window') return base
      if (cost.scope === 'session') {
        return base + '：本机明细是旧格式（只记本会话累计），看不出这一单；打开这一单会自动重建'
          + '（轨迹缺 created_at 时补不出来）'
      }
      return base + '：会话日志未关联'
    }
    // 数据格：值为 null 表示读端拿不到这一格 → 写「本次没记」，不写 0。
    // `missingText` 分两档：没有数据（默认「本次没记」）与**读数有值但读端算不出来**
    // （「不可解读」）。两者不能同形，也不能都写成 0。
    function Cell({ label, value, note, tone, mono, missingText }) {
      const missing = value === null || value === undefined || value === ''
      return React.createElement('div', { style: { minWidth: 0, padding: '3px 0' } },
        React.createElement('div', { style: { color: T.text2, fontSize: 'var(--t-tiny)' } }, label),
        React.createElement('div', {
          style: {
            fontSize: 'var(--t-md)', lineHeight: 'var(--lh-base)', wordBreak: 'break-word',
            color: missing ? (missingText === UNREADABLE ? 'var(--d-purple)' : T.text2) : (tone === 'warn' ? T.warn : T.text),
            fontFamily: mono && !missing ? 'var(--font-mono)' : 'inherit',
          },
        }, missing ? (missingText || NOT_RECORDED) : value),
        note ? React.createElement('div', { style: { color: T.text2, fontSize: 'var(--t-tiny)', lineHeight: 'var(--lh-base)' } }, note) : null,
      )
    }
    // 五块与累计面板共用的块壳：一行块标题 + 可换行的说明 + 内容
    function Block({ title, accent, right, children }) {
      return React.createElement('div', { style: { marginTop: 10, border: '1px solid ' + T.border, borderRadius: 'var(--r-md)', background: T.bg, overflow: 'hidden' } },
        React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, padding: '7px 10px', background: T.bg2, flexWrap: 'wrap' } },
          React.createElement('span', { style: { width: 3, height: 13, borderRadius: 2, background: accent || 'var(--acc-blue)', display: 'inline-block' } }),
          React.createElement('span', { style: { fontWeight: 700, fontSize: 'var(--t-md)' } }, title),
          right || null,
        ),
        React.createElement('div', { style: { padding: '6px 10px 9px' } }, children),
      )
    }
    // 统一的折叠块：标题条 + 箭头 + 可选提示。此前各处的"可展开"只是一枚 chip，
    // 读不出它是开关；套娃（details 里再 details）也来自各块各自加壳。
    function Fold({ title, hint, children, compact }) {
      return React.createElement('details', { className: compact ? 'sleu-fold sleu-fold-compact' : 'sleu-fold' },
        React.createElement('summary', null,
          React.createElement('span', null, title),
          hint ? React.createElement('span', { style: { color: T.text2, fontWeight: 400, fontSize: 'var(--t-tiny)' } }, hint) : null),
        React.createElement('div', { className: 'sleu-fold-body' }, children))
    }
    function LineRow({ label, children, title }) {
      return React.createElement('div', { style: { display: 'flex', alignItems: 'baseline', gap: 7, marginTop: 4, minWidth: 0 } },
        React.createElement('span', { style: { color: T.text2, fontSize: 'var(--t-tiny)', minWidth: 64, flexShrink: 0, whiteSpace: 'nowrap' } }, label),
        React.createElement('span', { title: title || '', style: { flex: 1, minWidth: 0, fontSize: 'var(--t-sm)', lineHeight: 'var(--lh-base)', wordBreak: 'break-word', color: T.text } }, children),
      )
    }
    // 缺件卡：读不到生成物/记录时**只报缺哪个文件与重建命令**，不拿别的数据顶上。
    function MissingProduct({ what, path, rebuild, detail, note }) {
      return React.createElement('div', { style: { padding: '8px 10px', background: 'var(--tint-amber)', border: '1px solid ' + T.warn, borderRadius: 'var(--r-sm)', fontSize: 'var(--t-sm)', lineHeight: 'var(--lh-base)', color: T.text } },
        React.createElement('div', { style: { fontWeight: 700, color: T.warn } }, what + '读不到，这一块不可解读'),
        path ? React.createElement('div', { style: { marginTop: 3, color: T.text2 } }, '缺的是：', React.createElement('code', { className: 'sleu-mono', style: { userSelect: 'all' } }, path)) : null,
        detail ? React.createElement('div', { style: { marginTop: 3, color: T.text2 } }, detail) : null,
        rebuild ? React.createElement('code', { style: { display: 'block', marginTop: 5, userSelect: 'all', background: T.bg, border: '1px solid var(--hair)', borderRadius: 'var(--r-xs)', padding: '4px 7px', fontSize: 'var(--t-sm)', fontFamily: 'var(--font-mono)', wordBreak: 'break-all' } }, rebuild) : null,
        React.createElement('div', { style: { marginTop: 3, color: T.text2, fontSize: 'var(--t-tiny)' } },
          note || '面板不解析源文件自行求和：这条读数只从生成物读。'),
      )
    }
    // 检索那一块的事实。展开 / 载入正文 / 排除是同一批候选的三个状态，各有出处，不合成一个数：
    //   · 展开     = `considered_candidates`（筛选时看过的候选，含没取全文的），老 trace 只有
    //                `candidates` 时也并进来（那时它同时代表"看过"）
    //   · 载入正文 = `load_full` 的 `candidates`（读了正文的那些）
    //   · 排除     = `excluded_cases` 与 `miss` 的 `excluded_cases`
    // 先验按 id 记三态（命中 / 未命中 / 未查）与消费点（purpose）。
    function retrievalOf(list) {
      const considered = []
      const loaded = []
      const excluded = []
      const refs = {}
      let hitCase = null
      const add = (arr, ids) => { for (const id of (ids || [])) if (id && arr.indexOf(id) < 0) arr.push(id) }
      for (const st of (list || [])) {
        if (!st) continue
        add(considered, st.considered)
        add(considered, st.candidates)
        if (st.action === 'load_full') add(loaded, st.candidates)
        add(excluded, st.excluded)
        if (st.action === 'hit' && st.caseId) hitCase = hitCase || st.caseId
        if (st.action === 'reference_lookup') {
          for (const rid of (st.refs || [])) {
            const r = refs[rid] || (refs[rid] = { id: rid, hit: 0, miss: 0, skipped: 0, purposes: {} })
            if (st.outcome === 'hit' || st.outcome === 'miss' || st.outcome === 'skipped') r[st.outcome]++
            if (st.purpose) r.purposes[st.purpose] = (r.purposes[st.purpose] || 0) + 1
          }
        }
      }
      return {
        considered: considered, loaded: loaded, excluded: excluded,
        refs: Object.keys(refs).sort().map(k => refs[k]), hitCase: hitCase,
      }
    }
    // 各步：步骤名、同批并行的分组、返工标记。
    // 返工的判据只有一条（写在界面上）：同一动作在本单出现多次。并行按事件里的 `parallel_group`：
    // 同一个值 = 同时展开的那几个动作。
    //
    // **每步的成本占比这一格不填。** 会话日志里的工具耗时按 harness 的 `step`（每轮助手消息一个）
    // 计数，轨迹的 `step` 是诊断流程自己的编号，两套编号不同源——按 step 关联出来的"每步耗时"
    // 会把耗时挂到别的动作上，比留空更坏。分步成本在指标清单里也还是蓝图项（缺产出方）。
    function stepsOf(list) {
      const byAction = {}
      const order = []
      for (const st of (list || [])) {
        if (!st || !st.action) continue
        const a = byAction[st.action] || (byAction[st.action] = { action: st.action, n: 0, groups: [] })
        if (order.indexOf(st.action) < 0) order.push(st.action)
        a.n++
        if (st.parallelGroup && a.groups.indexOf(st.parallelGroup) < 0) a.groups.push(st.parallelGroup)
      }
      return order.map(k => ({ action: byAction[k].action, count: byAction[k].n, groups: byAction[k].groups, rework: byAction[k].n > 1 }))
    }

    // 收起态一行的列宽：列头与每一行共用这一份，改一处就同时改两边（分开写必然错位）。
    // 列宽：状态 92 / 会话 1fr / 框架·平台 118 / 事件 58 / 耗时 58 / token 58 / 箭头 16。
    // 固定列合计 400（旧 502），窄面板下 1fr 不再被压成 0；火花线列已移出列表。
    const ROW_COLS = 'var(--row-cols)'

    // 指标带：展开区最上面那一条，横贯整行。
    // 为什么横着铺而不放侧栏：六步成本天生是横向比较（哪一步最高），竖排要上下扫；
    // 表格行展开刚好给了一整行的宽度，侧栏会把它压成缩略图。
    // 指标带 = 三张图，替代原来的四段文字：
    //   ① 六步耗时柱（缺数据的步画虚线空框，不当天花板）② 检索漏斗 ③ token 堆叠条
    // 为什么要图：四段文字里三段的数字本来就是同一批，读者要在脑子里做对比；图把对比直接画出来。
    // 本次诊断摘要：trace 的 summary 是一段长文本。直接铺开来是一堵墙，折行又不分段更难看。
    // 这里按句号切段逐段排版，默认只露前 3 行，点开看全文——折叠只影响可见高度，
    // **文字始终是全的**（不是截断）。
    function SummaryText(props) {
      const raw = String(props.text || '')
      const [open, setOpen] = React.useState(false)
      if (!raw) return null
      const parts = []
      let buf = ''
      for (const ch of raw) {
        buf += ch
        if ('。；！\n'.indexOf(ch) >= 0 && buf.trim().length >= 24) { parts.push(buf.trim()); buf = '' }
      }
      if (buf.trim()) parts.push(buf.trim())
      const long = parts.length > 2 || raw.length > 220
      return React.createElement('div', null,
        React.createElement('div', { style: { display: 'grid', gap: 6, maxHeight: (!open && long) ? 78 : 'none', overflow: 'hidden' } },
          parts.map((t, i) => React.createElement('p', {
            key: i, style: { margin: 0, fontSize: 'var(--t-md)', lineHeight: 'var(--lh-base)', color: T.text, wordBreak: 'break-word' },
          }, t))),
        long ? React.createElement('button', {
          type: 'button', onClick: () => setOpen(!open),
          style: { marginTop: 6, padding: 0, background: 'none', border: 'none', cursor: 'pointer', fontSize: 'var(--t-tiny)', color: T.brand, fontWeight: 600 },
        }, open ? '收起' : ('展开全文（共 ' + raw.length + ' 字）')) : null)
    }

    // 指标带 = 三张图，替代原来的四段文字：
    //   ① 六步耗时柱（只有步名与秒数，构成放 tooltip）② 检索路径（四个计数用箭头串起来 + 一句人话结论）
    //   ③ token 四类堆叠条。
    // 排版的取舍：柱下一行只留「步 n 名称」与秒数——一行塞三件事读者就得逐格扫；要更多靠 tooltip。
    function MetricsBand(props) {
      const rec = props.rec || null
      const retr = props.retr || {}
      const STEP_SHORT = { 1: '路由', 2: '键触发', 3: '候选验证', 4: '探询', 5: '深度排查', 6: '结论' }
      const cost = (rec && Array.isArray(rec.stepCost)) ? rec.stepCost : []
      const byStep = {}
      for (const r of cost) byStep[r.step] = r
      // 合计与标尺都只算"测得出来、且窗口没被截断"的步：
      //   · 收尾段截断（没有 ended_at）会把诊断之外的活算进来 → 剔除并标注；
      //   · 有调用没返回（msComplete=false）时这个数只是下限 → 合计前缀 ≥。
      const usable = cost.filter(r => !r.windowTruncated && typeof r.ms === 'number')
      const maxMs = Math.max(1, ...usable.map(r => r.ms))
      const incomplete = usable.some(r => r.msComplete === false)
      const truncated = cost.some(r => r.windowTruncated)
      const total = usable.reduce((a, r) => a + r.ms, 0)
      const worst = usable.slice().sort((a, b) => (b.ms || 0) - (a.ms || 0))[0]
      const totalNote = !rec ? '本机明细未生成'
        : (!cost.length ? '轨迹缺 ts，切不出分步窗口'
          : ('合计 ' + (incomplete ? '≥ ' : '') + msText(total) + (truncated ? '（不含收尾段）' : '')
            + (worst && worst.ms ? ' · 最长是 ' + worst.step + ' ' + STEP_SHORT[worst.step] : '')))
      const head = (label, note) => React.createElement('div', { style: { display: 'flex', alignItems: 'baseline', gap: 6, marginBottom: 8, minWidth: 0 } },
        React.createElement('span', { style: { fontSize: 'var(--t-md2)', color: T.text2, whiteSpace: 'nowrap' } }, label),
        note ? React.createElement('span', { title: note, style: { fontSize: 'var(--t-tiny)', color: T.text2, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0 } }, note) : null)

      const bars = React.createElement('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(6, 1fr)', gap: 8, alignItems: 'end', height: 78 } },
        [1, 2, 3, 4, 5, 6].map(n => {
          const r = byStep[n]
          // 三态分开：没这一步 / 有窗口但没记耗时 / 测到了（含 0 ms）。
          // `ms === 0` 是"窗口内确实没有工具调用"，不是"没测到"——两者不能同形。
          const hasStep = !!r
          const cut = !!(r && r.windowTruncated)
          const ms = (hasStep && !cut && typeof r.ms === 'number') ? r.ms : null
          const h = (ms !== null && ms > 0) ? Math.max(4, Math.round(ms / maxMs * 100)) : 0
          const t = (r && r.tokens) || {}
          const tok = (t.uncached || 0) + (t.cache_read || 0) + (t.cache_write || 0) + (t.out || 0)
          const tip = !hasStep
            ? STEP_SHORT[n] + '：轨迹里没有这一步的事件，本次没记'
            : cut
              ? STEP_SHORT[n] + '：轨迹没写 ended_at，收尾段混进了诊断之外的活，这一段不计入合计'
              : (ms === null
                ? STEP_SHORT[n] + '：有这一步，但本机明细里没有它的耗时'
                : STEP_SHORT[n] + '\n耗时 ' + msText(ms) + (ms === 0 ? '（窗口内没有工具调用）' : '')
                  + '（窗口内工具调用之和，不含模型思考）'
                  + '\n调用 ' + ((r && r.calls) || 0) + ' 次' + (tok ? '\ntoken ' + thousands(tok) + '（四类之和）' : '')
                  + (r.msComplete === false ? '\n注意：有调用没返回，这个数是下限' : '')
                  + ((r && r.tools && r.tools.length) ? '\n工具 ' + r.tools.slice(0, 6).join(' / ') : ''))
          const label = cut ? '未记' : (ms === null ? '—' : (r.msComplete === false ? '≥ ' : '') + msText(ms))
          return React.createElement('div', { key: n, title: tip, style: { display: 'flex', flexDirection: 'column', justifyContent: 'flex-end', height: '100%', gap: 4 } },
            React.createElement('div', { style: { height: '100%', display: 'flex', alignItems: 'flex-end', borderRadius: 'var(--r-xs)', overflow: 'hidden',
              background: cut ? 'transparent' : (ms === null ? 'transparent' : 'color-mix(in srgb, ' + T.warn + ' 10%, transparent)'),
              border: cut ? '1px dashed ' + T.warn : (ms === null ? '1px dashed ' + T.border : 'none') } },
              (ms !== null && ms > 0) ? React.createElement('i', { style: { display: 'block', width: '100%', height: h + '%', background: 'var(--acc-amber, ' + T.warn + ')', borderRadius: 'var(--r-xs)' } }) : null),
            React.createElement('div', { style: { display: 'flex', alignItems: 'baseline', gap: 3, minWidth: 0 } },
              React.createElement('span', { title: STEP_SHORT[n], style: { fontSize: 'var(--t-md2)', color: T.text2, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' } }, n + ' ' + STEP_SHORT[n]),
              React.createElement('span', { className: 'sleu-num', style: { marginLeft: 'auto', fontSize: 'var(--t-md2)', color: cut ? T.warn : T.text, whiteSpace: 'nowrap' } }, label)))
        }))

      // 检索路径：光画三根条读者不知道在比什么（2 → 2 → 0 尤其费解）。计数 + 箭头 + 一句人话结论，缺一不可。
      const cand = (retr.considered || []).length
      const loaded = (retr.loaded || []).length
      const excluded = (retr.excluded || []).length
      const hit = retr.hitCase ? 1 : 0
      const chip = (label, v, tone) => React.createElement('div', { key: label, style: { display: 'grid', gap: 2, minWidth: 0 } },
        React.createElement('span', { style: { fontSize: 'var(--t-md2)', color: T.text2, whiteSpace: 'nowrap' } }, label),
        React.createElement('span', { className: 'sleu-num', style: { fontSize: 'var(--t-lg)', color: tone || T.text, lineHeight: 1.1 } }, String(v)))
      const arrow = (k) => React.createElement('span', { key: k, style: { color: T.text2, fontSize: 'var(--t-sm)', alignSelf: 'end', paddingBottom: 2 } }, '›')
      const verdict = hit
        ? '命中 1 条案例，按它的修复建议走'
        : (cand ? (cand + ' 条候选全部排除 → 转流程深挖') : '轨迹里没有候选记录')
      const funnel = React.createElement('div', null,
        React.createElement('div', { style: { display: 'flex', gap: 6, alignItems: 'flex-end', flexWrap: 'wrap' } },
          chip('候选', cand), arrow('a1'), chip('取全文', loaded), arrow('a2'), chip('排除', excluded), arrow('a3'),
          chip('命中', hit, hit ? 'var(--acc-green, ' + T.success + ')' : T.text2)),
        React.createElement('div', { style: { marginTop: 8, fontSize: 'var(--t-tiny)', color: T.text2, lineHeight: 'var(--lh-base)' } }, verdict))

      // token 条与成本块的四个格同源：诊断窗口内为准；旧格式的明细退到本会话累计并在标题里写明。
      const tkWin = (rec && rec.costWindow && rec.costWindow.tokens) ? rec.costWindow.tokens : null
      const tk = tkWin || ((rec && rec.tokens) ? rec.tokens : null)
      const sum = tk ? (tk.uncached || 0) + (tk.cache_read || 0) + (tk.cache_write || 0) + (tk.out || 0) : 0
      const seg = (v, c) => React.createElement('i', { style: { display: 'block', height: '100%', width: (sum ? v / sum * 100 : 0) + '%', background: c } })
      const tokCell = (label, v, c) => React.createElement('div', { key: label, style: { display: 'flex', alignItems: 'center', gap: 5, minWidth: 0 } },
        React.createElement('i', { style: { width: 7, height: 7, borderRadius: 2, background: c, flex: '0 0 auto' } }),
        React.createElement('span', { style: { fontSize: 'var(--t-md2)', color: T.text2, whiteSpace: 'nowrap' } }, label),
        React.createElement('span', { className: 'sleu-num', style: { marginLeft: 'auto', fontSize: 'var(--t-md2)', color: T.text, whiteSpace: 'nowrap' } }, thousands(v)))

      return React.createElement('div', { style: { display: 'grid', gridTemplateColumns: '1.25fr 1fr .95fr', gap: 24, padding: '2px 0 14px', borderBottom: '1px solid ' + T.border } },
        React.createElement('div', { style: { minWidth: 0 } },
          head('每步耗时', totalNote),
          bars,
          React.createElement('div', { style: { marginTop: 8, fontSize: 'var(--t-md2)', color: T.text2, lineHeight: 'var(--lh-base)' } },
            '各步窗口内工具调用之和，不含模型思考；与卡片「工具耗时」（会话全量）不同源。悬停看次数、token 与工具'),
          // 按工具拆开：只给一个总数，读者判断不出"这几秒该裁哪个动作"。
          // 默认收起——它是"要继续查"时才展开的那一层，不占首屏。
          (function () {
            const rows = []
            for (const r of cost) {
              if (r.windowTruncated) { rows.push([r.step, '收尾段未记（轨迹没有结束标记）', null]); continue }
              for (const t of (r.byTool || [])) if (t.ms || t.pending) rows.push([r.step, t.tool, t, r])
            }
            if (!rows.length) return null
            return React.createElement(Fold, { compact: true, title: '按工具拆开', hint: '每一步的分工具耗时' },
              React.createElement('div', { style: { display: 'grid', gap: 2 } },
                rows.map(([step, label, t, r], i) => React.createElement('div', { key: i, style: { display: 'grid', gridTemplateColumns: '26px 1fr auto', gap: 8, alignItems: 'baseline', fontSize: 'var(--t-md2)' } },
                  React.createElement('span', { style: { color: T.text2 } }, '步 ' + step),
                  React.createElement('span', { title: label, style: { color: T.text2, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } }, label),
                  React.createElement('span', { className: 'sleu-num', style: { color: T.text, whiteSpace: 'nowrap' } },
                    t ? (((typeof t.ms === 'number' && t.ms > 0) ? (t.ms + ' ms')
                      : (t.pending ? '—' : '0 ms')) + ' · ' + t.calls + ' 次' + (t.pending ? ' · ' + t.pending + ' 未返回' : '')) : '')))))
          })()),
        React.createElement('div', { style: { minWidth: 0 } }, head('检索路径', ''), funnel),
        React.createElement('div', { style: { minWidth: 0 } },
          head(tkWin ? 'token（诊断窗口内）' : (tk ? 'token（整条会话）' : 'token'), sum ? thousands(sum) : ''),
          React.createElement('div', { style: { display: 'flex', height: 14, borderRadius: 2, overflow: 'hidden', background: 'var(--hair)' } },
            seg(tk ? tk.cache_read : 0, 'var(--acc-amber, ' + T.warn + ')'),
            seg(tk ? tk.uncached : 0, T.brand),
            seg(tk ? tk.cache_write : 0, 'var(--d-purple, #7c3aed)'),
            seg(tk ? tk.out : 0, 'var(--acc-red, ' + T.error + ')')),
          React.createElement('div', { style: { display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '3px 14px', marginTop: 8 } },
            tokCell('缓存读', tk ? tk.cache_read : 0, 'var(--acc-amber, ' + T.warn + ')'),
            tokCell('未缓存', tk ? tk.uncached : 0, T.brand),
            tokCell('缓存写', tk ? tk.cache_write : 0, 'var(--d-purple, #7c3aed)'),
            tokCell('输出', tk ? tk.out : 0, 'var(--acc-red, ' + T.error + ')'))))
    }

    const SessionCard = React.memo(function SessionCardInner(props) {
      const s = props.session
      const ownerSessionId = props.sessionId
      const onRebuilt = props.onRebuilt
      // 批量闭环多选：只在「待升格」筛选下出现（勾选只在那一屏有意义）。
      const selectable = !!props.selectable
      const selected = !!props.selected
      const onToggleFile = props.onToggleFile
      const [open, setOpen] = React.useState(false)
      const [steps, setSteps] = React.useState(null)
      const [detailAt, setDetailAt] = React.useState(0)   // 最近一次取到轨迹的时间（缓存新鲜度）
      const [showCmd, setShowCmd] = React.useState(false)
      // 动作组（收尾 / 交接包）同一时刻只开一个，且**在按钮行下方**展开：
      // 早先把它们做成行内 <details>，展开时同一行的兄弟按钮会被挤走（实测反馈）。
      const [menuOpen, setMenuOpen] = React.useState(null)
      const [copied, setCopied] = React.useState(null)
      const [copyFailKey, setCopyFailKey] = React.useState(null)
      const [evOpen, setEvOpen] = React.useState(null)
      const [tcOpen, setTcOpen] = React.useState(null)   // 关联面：展开哪一步的工具调用清单
      const [opening, setOpening] = React.useState(null)
      // 「打开会话」失败的那句话（成功会切走，不需要回显）
      const [navErr, setNavErr] = React.useState(null)
      // 打开反馈按**目标**记：谁被点，明细就显示在谁旁边（不再只落在卡头那一行）
      const [openErr, setOpenErr] = React.useState(null)    // {at, msg}
      const [openDone, setOpenDone] = React.useState(null)  // {at, via}
      // 沉淀区的**唯一展开位**：值是命令行的 key（'case' / 'cand:<候选下标>'），null = 展开位收起。
      // 与指令区同一条纪律：点谁显示谁，展开体只有一处（多候选时不铺一屏命令）。
      const [sedCmd, setSedCmd] = React.useState(null)
      const [fullTrace, setFullTrace] = React.useState(false)   // 人读视图（默认）⇄ 完整轨迹
      const [showAllSteps, setShowAllSteps] = React.useState(false)   // 轨迹区：前 8 步 ⇄ 全部步
      // 报告在面板里读（只读）：报告是交付物，读它不该先落进外部编辑器
      const [reportOpen, setReportOpen] = React.useState(false)
      const [report, setReport] = React.useState(null)
      const [reportSec, setReportSec] = React.useState(null)
      // 交接包（跨机）：把这一单交到另一台机器继续——外网定位到一半、大日志在内网时的通路。
      // 意图默认"继续定位"：得先选一下才导出，是为了让接收侧第一屏就知道上家期待什么。
      const [handoffIntent, setHandoffIntent] = React.useState('continue')
      const [handoff, setHandoff] = React.useState(null)   // {busy} | {ok, …} | {error}
      // 本机明细重建（成本窗口）：旧格式明细没有 cost.window，打开卡片时自动重建一次；
      // 按钮可手动重试。`rebuildTried` 记「这一单已经自动试过」，防止失败后无限重试。
      const [rebuild, setRebuild] = React.useState(null)       // {state:'running'|'done'|'error', msg}
      const [rebuildTried, setRebuildTried] = React.useState(null)
      const vocabStatus = (VOCAB_CACHE && Array.isArray(VOCAB_CACHE.statuses))
        ? VOCAB_CACHE.statuses.filter(x => x.value === s.status)[0] : null
      const meta = (s.state && s.state.displayTone)
        ? { label: vocabStatus ? vocabStatus.label : String(s.status || '状态未记录'),
            color: s.state.displayTone.color, acc: s.state.displayTone.accent }
        : (statusMeta[s.status] || statusMeta.unknown)
      const canResume = vocabStatus ? !!vocabStatus.resumable : (s.status === 'in_progress')
      const st = s.state || null
      const [stEdit, setStEdit] = React.useState({ action: '', kind: '', handed: '', dup: '', msg: '', riskAck: false, copied: '', copyErr: '' })
      const [rpEdit, setRpEdit] = React.useState({ source: 'field', result: 'from_report', note: '', msg: '', copied: '', copyErr: '' })
      // 定位结论：host 标 `isConclusion`（显式 `conclusion: true`，或"人读视图可见末条是 hit"这条约定）。
      // 这里算它在**可见列表**里的位置——host 给的是原始下标，人读视图先过滤过记录维护动作，
      // 直接拿原下标会错位（这是"两个索引混用"的经典坑，故用对象身份找而不是比下标）。
      const conclusionStep = (steps && steps.list) ? (steps.list.find(st => st && st.isConclusion) || null) : null
      const conclusionAt = (steps && steps.list && conclusionStep) ? steps.list.indexOf(conclusionStep) : -1
      const shownIdx = (steps && steps.list) ? (function () {
        const all = steps.list
        const shown = fullTrace ? all : all.filter(st => !PROC_ACTIONS[st.action])
        const hidden = all.length - shown.length
        const at = (conclusionStep && shown.indexOf(conclusionStep) >= 0) ? shown.indexOf(conclusionStep) : -1
        return { all: all, shown: shown, hidden: hidden, at: at }
      })() : { all: [], shown: [], hidden: 0, at: -1 }
      // 人读视图里结论**不重复出现在轨迹末尾**（它已在上面的结论块里），只留一个回指；
      // 完整轨迹保留原事件，回放时结论仍是轨迹的一部分。
      const timeline = (!fullTrace && shownIdx.at >= 0)
        ? shownIdx.shown.filter((st, i) => i !== shownIdx.at)
        : shownIdx.shown
      // host 报的解析异常（轨迹里有没有没被读出来的行）。缺字段的老 host 按"没有异常"退化。
      const anomaly = (steps && steps.parseAnomaly) ? steps.parseAnomaly : null
      // 没有结论时给一行说明，而不是让卡片默默以某个过程步骤收尾：读者要能分辨
      // "诊断还没收尾"与"这单本身没有结论"。resolved 的单不提示（已闭环，结论在 out 口述里）。
      // 有结论步时不再提示：原先只看 status，结论步存在也照喊"还没有定位结论"。
      const noConclusionHint = (steps && steps.list && steps.list.length && shownIdx.at < 0 && s.status !== 'resolved')
        ? React.createElement('div', { style: { marginTop: 12, padding: 8, border: '1px solid ' + T.border, borderRadius: 'var(--r-md)', fontSize: 'var(--t-sm)', color: T.text2 } },
            '本单还没有定位结论（轨迹末条是过程记录）。点「看完整轨迹」看全部事件，或等诊断收尾时补一条结论。')
        : null

      // 取轨迹详情。quiet = true 时**不显示骨架**：收起再展开先用上次结果渲染，再后台刷新，
      // 避免每次展开都"骨架闪一下 → 长高一次"（一次点击两段跳，实测反馈）。
      function loadDetail(quiet) {
        if (!quiet) setSteps({ loading: true })
        host.call('ascend-traces-detail', { sessionId: ownerSessionId || null, traceFile: s.file })
          .then(r => {
            setDetailAt(Date.now())
            setSteps({ loading: false, list: r && r.ok ? r.steps : [], summary: r && r.summary, refCount: r && r.refCount, sedimented: r && r.sedimented, sedimentCandidates: r && r.sedimentCandidates, conclusionIndex: r && typeof r.conclusionIndex === 'number' ? r.conclusionIndex : -1, parseAnomaly: r && r.parseAnomaly, record: r && r.record, recordPath: r && r.recordPath, recordRebuild: r && r.recordRebuild, recordMissing: r && r.recordMissing, recordError: r && r.recordError, recordMissingProduct: r && r.recordMissingProduct, caseMeta: r && r.caseMeta, sedimentMeta: r && r.sedimentMeta, stopReason: r && r.stopReason, error: r && r.error })
            // 旧格式明细（有本会话累计、没有 cost.window）→ 自动重建一次，读者不必记命令。
            // 只重建「打开的这一单」：全量重建要跑几十秒（单会话实测 ≈4 s），不适合在加载时做。
            const rec = r && r.ok ? r.record : null
            if (rec && rec.tokens && !rec.costWindow && rebuildTried !== s.sessionId) {
              setRebuildTried(s.sessionId)
              doRebuild(true)
            }
          })
          .catch(e => setSteps({ loading: false, list: [], error: 'RPC 失败: ' + String(e && e.message || e) }))
      }
      // 重建本机明细：只写 gitignored 的 metrics/entry-activity.local/（host 侧走 --local-only），
      // 不写周增量行、不动共享游标。成功后重新取详情——窗口那一栏就齐了。
      function doRebuild(auto) {
        setRebuild({ state: 'running', msg: auto ? '正在自动重建本机明细…' : '正在重建本机明细…' })
        host.call('ascend-rebuild-local', { sessionId: s.sessionId })
          .then(r => {
            if (r && r.ok) {
              setRebuild({ state: 'done', msg: '本机明细已重建' })
              loadDetail(true)
              // 列表的耗时 / token 两列也读这份明细：重建后重取，别让它们停在上一次的值
              if (typeof onRebuilt === 'function') onRebuilt()
            } else {
              setRebuild({ state: 'error', msg: (r && r.error) ? String(r.error) : '重建失败（无返回）', manual: r && r.manual })
            }
          })
          .catch(e => setRebuild({ state: 'error', msg: 'RPC 失败: ' + String(e && e.message || e) }))
      }
      function toggle() {
        // 收起时**保留** steps：下次展开直接用缓存渲染，再后台刷新（见 loadDetail 的 quiet）。
        if (open) { setOpen(false); setEvOpen(null); setTcOpen(null); return }
        setOpen(true)
        // 缓存 60 秒内不重取：每次展开都发 RPC，回来的 setSteps 正好落在动画中途，
        // 整棵展开子树重渲染一次——这是"点开一顿"的主要来源。
        const cached = !!(steps && steps.list)
        const fresh = cached && (Date.now() - detailAt < 60000)
        if (fresh) return
        if (!cached) { loadDetail(false); return }
        // 过期缓存：先让动画跑完（180ms）再后台刷新，避免中途重渲染。
        if (timer && typeof timer.timeout === 'function') timer.timeout(() => loadDetail(true), 200)
        else loadDetail(true)
      }
      // 复制反馈：按目标记失败（不再把任意一处失败渲染成全局 'fail'），2 秒后自己复位。
      function doCopy(txt, key) {
        copyText(txt).then(ok => {
          setCopied(ok ? key : null)
          setCopyFailKey(ok ? null : key)
          if (timer && typeof timer.timeout === 'function') timer.timeout(() => { setCopied(null); setCopyFailKey(null) }, 2000)
        })
      }
      function openFile(f) {
        setOpening(f)
        setOpenErr(null)
        host.call('ascend-open-evidence', { sessionId: ownerSessionId || null, path: f })
          .then(r => {
            setOpening(null)
            // 成功也要看得见（3 秒后自动复位）：打了浏览器但面板一声不吭，读者同样会判成"没反应"
            if (r && r.opened) flashState(setOpenDone, { at: f, via: r.via ? String(r.via) : '' }, 3000)
            // 静默失败等于"点了没反应"：把原因显出来（旧版这里直接 reset，用户只能猜）。
            // **原因带上是哪个目标**：不然它只能渲染在卡头那一行，而点击发生在轨迹里。
            else setOpenErr({ at: f, msg: (r && r.error) ? String(r.error) : '打开失败（无返回）' })
          })
          .catch(e => { setOpening(null); setOpenErr({ at: f, msg: 'RPC 失败: ' + String(e && e.message || e) }) })
      }
      // 打开状态的**就地**呈现：chip 文案按目标切，明细紧跟在它旁边（见 openNote）。
      // 为什么必须就地：旧版把结果只渲染在卡头的 docRow 上，而证据文件与资料链接都在展开后的
      // 轨迹里——点完那一行什么都不变，读者只会说"点了没反应"（与 2026-09 修报告入口时同一个坑）。
      function openLabel(f, fallback) {
        if (opening === f) return '打开中…'
        if (openErr && openErr.at === f) return '打不开'
        // **不说"已打开"**：host 只证明了"URL 交给了浏览器"（退出码 0），它无法验证浏览器
        // 是否到前台、是否真显示了那一页。实测：从 DSH 的 shell 打开时浏览器不到前台，
        // 读者看到的是"面板说打开了、屏幕上什么都没有"。措辞只讲证据支持的那一半，
        // 另一半用「复制链接」兜住（不依赖浏览器焦点）。
        if (openDone && openDone.at === f) return '已交给浏览器'
        return fallback
      }
      function openNote(f) {
        const copyBtn = React.createElement('button', {
          type: 'button', className: 'sleu-chip', title: f,
          onClick: () => doCopy(f, 'link:' + f),
          style: { background: 'transparent', border: '1px solid ' + T.border, borderRadius: 'var(--r-pill)', padding: '0 8px', fontSize: 'var(--t-tiny)', cursor: 'pointer', color: T.brand, fontFamily: 'var(--font-mono)' },
        }, copied === 'link:' + f ? '已复制' : '复制链接')
        if (openErr && openErr.at === f) {
          return React.createElement('span', { style: { display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', minWidth: 0 } },
            React.createElement('span', { style: { color: T.warn, fontSize: 'var(--t-tiny)' } }, openErr.msg), copyBtn)
        }
        if (openDone && openDone.at === f) {
          return React.createElement('span', { style: { display: 'flex', alignItems: 'center', gap: 6 } },
            React.createElement('span', { style: { color: T.success, fontSize: 'var(--t-tiny)' } },
              openDone.via ? '已交给浏览器（' + openDone.via + '）' : '已交给浏览器'), copyBtn)
        }
        return null
      }
      function baseName(f) { return String(f).split('/').pop() }
      // 报告入口：点「看报告」= 展开卡片 + 取报告正文（一次取，之后只切章节）
      function toggleReport() {
        if (reportOpen) { setReportOpen(false); return }
        setReportOpen(true)
        if (!open) toggle()
        if (!report) {
          setReport({ loading: true })
          host.call('ascend-read-report', { sessionId: ownerSessionId || null, traceFile: s.file })
            .then(rr => setReport(rr && rr.ok
              ? { text: rr.text, path: rr.path, chars: rr.chars, truncated: rr.truncated }
              : { error: (rr && rr.error) || '无返回' }))
            .catch(e => setReport({ error: 'RPC 失败: ' + String(e && e.message || e) }))
        }
      }
      function markSed(state) {
        host.call('ascend-update-sedimented', { sessionId: ownerSessionId || null, traceFile: s.file, state, caseId: s.sessionId })
          .then(r => { if (r && r.ok) { setSteps(prev => prev ? { ...prev, sedimented: { state } } : prev) } })
      }
      // 导出交接包：面板里唯一的"直接干活"入口（其余按钮只生成一条待复制的指令）。
      // 它只读 trace 与证据、落一个 traces/exports/ 下的运行时件，不改知识库也不改 trace。
      function doExportHandoff() {
        setHandoff({ busy: true })
        host.call('ascend-export-trace', {
          sessionId: ownerSessionId || null, traceFile: s.file, intent: handoffIntent,
        })
          .then(r => setHandoff(r && r.ok ? Object.assign({ ok: true }, r) : { error: (r && r.error) || '无返回' }))
          .catch(e => setHandoff({ error: 'RPC 失败: ' + String(e && e.message || e) }))
      }

      const rel = relTime(s.updatedAt || s.createdAt)
      const sed = steps && steps.sedimented
      const sedState = sed && sed.state ? sed.state : 'none'
      const sedInfo = sedMeta[sedState] || sedMeta.none
      // —— 沉淀候选：**case 与先验候选分家**（2026-09 重做）——
      // 为什么分（实测误读）：`sediment_candidates` 里 `kind: reference` 是先验知识候选，走
      // to-reference，与 case 的沉淀状态**互不影响**——case 沉淀（to-postmortem → groom）不产出
      // reference 词条。旧版把「引用计数 + case 沉淀状态 + 两类候选」挤在一个块里，读者读成
      // "reference 也跟着沉淀了"。
      // 分家后两段各带自己的入口；**面板只产指令、不产内容**——候选摘要只是引子，口径（范围/归类）
      // 在对话里由 to-reference 的 grill 对齐，那是它唯一的入口，所以这里没有编辑器。
      const cands = (steps && steps.sedimentCandidates) ? steps.sedimentCandidates : []
      const refCands = cands.filter(c => c.kind === 'reference')
      const caseCands = cands.filter(c => c.kind && c.kind !== 'reference')
      const sedLabel = (text, tip) => React.createElement('span',
        { title: tip || '', style: { color: T.text2, fontSize: 'var(--t-sm)', minWidth: 52, flexShrink: 0 } }, text)
      // 候选行：kind 徽标 + 一句话（超长省略，全文在 title）；只有先验候选带独立入口。
      // key 用候选在 cands 里的**原下标**，避免过滤后错位。
      const candRow = (c, ci, withAction) => {
        const key = 'cand:' + ci
        const done = String(c.status || '') === 'produced'
        return React.createElement('div', { key: key, style: { display: 'flex', alignItems: 'center', gap: 6, marginLeft: 60, marginTop: 5, minWidth: 0 } },
          React.createElement('span', { style: tinyBadge(c.kind === 'reference' ? 'var(--d-purple)' : 'var(--d-green)') }, c.kind || '?'),
          React.createElement('span', { title: c.summary || '', style: { flex: 1, minWidth: 0, color: T.text, fontSize: 'var(--t-sm)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } }, c.summary || '(无摘要)'),
          done ? React.createElement('span', {
            title: '已由 to-reference 产出，词条 id 在 trace 的 ref_id 里',
            style: tinyBadge('var(--d-purple)'),
          }, '已产出' + (c.refId ? ' · ' + c.refId : '')) : null,
          (!done && withAction) ? React.createElement('button', {
            type: 'button',
            onClick: () => { setSedCmd(sedCmd === key ? null : key); setCopied(null) },
            style: btnGhost,
            title: '生成 to-reference 指令：复制后粘到对话。范围不对就在对话里改——先验词条的口径在那一步对齐',
          }, sedCmd === key ? '隐藏指令' : '沉淀此条') : null,
        )
      }
      // 命令文本：case 走 to-postmortem，先验候选走 to-reference（把候选摘要当引子、trace 当出处）。
      // **先验候选不给 trace 路径当输入**——to-reference 没有"读 trace"这种输入模式，它的入口是
      // 内联内容 + 出处说明，所以这条指令必须把摘要原样带上。
      const sedCmdText = (function () {
        if (sedCmd === 'case') {
          return '用 /to-postmortem 沉淀 ' + s.sessionId
            + '（症状/根因/fix 在 traces/' + s.file + '，证据在 traces/evidence/）'
        }
        const m = /^cand:(\d+)$/.exec(String(sedCmd || ''))
        const c = m ? cands[Number(m[1])] : null
        if (!c || String(c.status || '') === 'produced') return null
        return '用 /to-reference 沉淀一条 reference：' + (c.summary || '(候选摘要见 trace)')
          + '（来源：traces/' + s.file + '，本单定位过程见该 trace）'
      })()
      const reportPath = s.reportFile ? 'traces/' + s.reportFile : null
      // 报告块：卡片展开时置顶（它是"这单的结论"，轨迹是过程记录）
      const reportBlock = reportOpen
        ? React.createElement(ReportViewer, {
            state: report, path: reportPath, opening: opening === reportPath,
            onOpen: () => openFile(reportPath), section: reportSec, setSection: setReportSec,
          })
        : null
      // ── 单次诊断的五块（设计文档 3.7）────────────────────────────────────────
      // 五块都在展开态：结论（会话号 / 最终状态 / 结论强度档 / 根因 / 命中案例与分数 /
      // 沉淀到哪个案例 / 回报状态）、各步、检索、成本、本次没记。
      // 轨迹给的是过程事实，本机明细（metrics/entry-activity.local/<会话>.yaml）给的是成本、
      // 强度档与每步耗时；明细读不到时缺件的那几格写「本次没记」并给重建命令。
      const d5Rec = (steps && steps.record) ? steps.record : null
      const d5Retr = retrievalOf(steps && steps.list)
      const d5StepRows = stepsOf(steps && steps.list)
      // 两个 id 分开存：`hit` 事件命中的案例（阶段一）与 `active_case`（最终定位）不是同一件事，
      // 同格显示会让读者在"上面写没命中、下面却有 id"之间对不上。
      const d5HitCaseId = (d5Rec && d5Rec.hitCase) || d5Retr.hitCase || null
      const d5FinalCaseId = (caseKindOf(s) === 'case' ? s.activeCase : null) || null
      const d5SedId = (d5Rec && d5Rec.sedimented && d5Rec.sedimented.caseId) || (sed && (sed.caseId || sed.case_id)) || null
      const d5SedState = (d5Rec && d5Rec.sedimented && d5Rec.sedimented.state) || sedState || null
      const d5FbOutcome = (d5Rec && d5Rec.feedback && d5Rec.feedback.outcome) || s.feedback || null
      // 占位串 `pending-investigation` 不是 case id：挂成"回报状态 pending（pending-investigation）"
      // 会让读者以为有个 fix 等着验证（卡片收起态与 resume 都按同一口径处理过）
      const d5FbCase = s.feedbackCase
        || ((d5Rec && d5Rec.feedback && d5Rec.feedback.case && d5Rec.feedback.case !== 'pending-investigation')
          ? d5Rec.feedback.case : null)
      const d5RootCause = (function () {
        // 根因一句话：取定位结论那条事件的正文首句（它就是要交付的结论本身）。
        // 没有结论事件时不拿别的字段顶替，写「本次没记」。
        const txt = conclusionStep ? String(conclusionStep.output || conclusionStep.content || '') : ''
        const line = txt.split(/\r?\n/).map(x => x.trim()).filter(Boolean)[0] || ''
        if (!line) return null
        return line.length > 120 ? line.slice(0, 120) + '…' : line
      })()
      const d5StrengthLabel = d5Rec && d5Rec.strength ? (STRENGTH_LABELS[d5Rec.strength] || d5Rec.strength) : null
      const d5MetaOf = (m) => (m && m.score !== null && m.score !== undefined) ? '分数 ' + m.score : null
      const d5Conclusion = React.createElement(Block, {
        title: '本次结论', accent: 'var(--acc-green)',
        right: React.createElement('span', { style: { fontSize: 'var(--t-tiny)', color: T.text2 } }, '数据来自轨迹与本机明细'),
      },
        React.createElement('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: '2px 14px' } },
          React.createElement(Cell, { label: '会话号', value: s.sessionId, mono: true }),
          React.createElement(Cell, { label: '最终状态', value: (statusMeta[s.status] || statusMeta.unknown).label + '（' + s.status + '）' }),
          React.createElement(Cell, {
            label: '结论强度档',
            value: d5Rec && d5Rec.strength ? d5StrengthLabel + '（' + d5Rec.strength + '）' : null,
            note: d5Rec && d5Rec.strength === 'self-report' ? '自证：这条结论由来源会话自己回报，与确定性读数不同权' : null,
          }),
          React.createElement(Cell, { label: '回报状态', value: d5FbOutcome ? (d5FbOutcome + (d5FbCase ? '（' + d5FbCase + '）' : '')) : null }),
        ),
        // 自证单独一个徽标：它不能和确定性读数混着读（同一句话在结论块的注里也写了一次）
        d5Rec && d5Rec.strength === 'self-report' ? React.createElement('div', { style: { marginTop: 5 } },
          React.createElement('span', { style: tinyBadge('var(--d-purple)'), title: '结论强度档的 self-report：来源会话自证，与确定性读数不同权' }, '自证')) : null,
        React.createElement(LineRow, { label: '根因' }, d5RootCause || (conclusionStep ? NOT_RECORDED : '还没有结论事件（这单没收尾）')),
        // 阶段一命中与最终定位是两件事（命中 A 最终沉淀成 B 是真实情形），所以分两行写，
        // 不要挤成一格——读者会拿"命中"判知识覆盖，混着写会判错。
        React.createElement(LineRow, { label: '命中案例（hit）', title: steps && steps.caseMeta && steps.caseMeta.title },
          d5HitCaseId
            ? React.createElement(React.Fragment, null,
                React.createElement('code', { className: 'sleu-mono', style: { color: T.success } }, d5HitCaseId),
                d5HitCaseId === d5FinalCaseId && steps && steps.caseMeta && steps.caseMeta.title ? ' ' + steps.caseMeta.title : '',
                d5HitCaseId === d5FinalCaseId && d5MetaOf(steps && steps.caseMeta) ? '（' + d5MetaOf(steps.caseMeta) + '）' : '')
            : React.createElement('span', { style: { color: T.text2 } }, '本单没有命中案例')),
        React.createElement(LineRow, { label: '最终定位', title: 'trace 的 active_case：这一单最后定位到的案例，可能与阶段一命中的不是同一条' },
          d5FinalCaseId
            ? React.createElement('code', { className: 'sleu-mono', style: { color: T.text2 } }, d5FinalCaseId)
            : React.createElement('span', { style: { color: T.text2 } }, '没有对应案例')),
        React.createElement(LineRow, { label: '沉淀到', title: steps && steps.sedimentMeta && steps.sedimentMeta.title },
          d5SedId
            ? React.createElement(React.Fragment, null,
                React.createElement('code', { className: 'sleu-mono', style: { color: T.text2 } }, d5SedId),
                '（' + ((sedMeta[d5SedState || sedState] || sedMeta.none).label) + '）',
                steps && steps.sedimentMeta && steps.sedimentMeta.title ? ' ' + steps.sedimentMeta.title : '',
                d5MetaOf(steps && steps.sedimentMeta) ? '（' + d5MetaOf(steps.sedimentMeta) + '）' : '')
            : React.createElement('span', { style: { color: T.text2 } }, (sedMeta[d5SedState || sedState] || sedMeta.none).label)),
        React.createElement('div', { style: { marginTop: 4, color: T.text2, fontSize: 'var(--t-tiny)' } },
          '分数由 scripts/score_entries.py 现算并写进索引生成物（记录计数与冷启动先验合成），案例文件里没有这一项。'),
      )
      const d5Steps = React.createElement(Block, {
        title: '各步', accent: 'var(--acc-blue)',
        right: React.createElement('span', { style: { fontSize: 'var(--t-tiny)', color: T.text2 } }, '按轨迹里的动作聚合'),
      },
        d5StepRows.length
          ? React.createElement('div', null, d5StepRows.map(r => React.createElement('div', {
              key: r.action,
              style: { display: 'flex', alignItems: 'baseline', gap: 8, marginTop: 4, flexWrap: 'wrap' },
            },
              React.createElement('span', { title: r.action, style: { fontSize: 'var(--t-sm)', fontWeight: 600, minWidth: 96 } }, STEP_LABELS[r.action] || r.action),
              React.createElement('span', { className: 'sleu-num', style: { fontSize: 'var(--t-sm)', color: T.text2, minWidth: 44 } }, r.count + ' 次'),
              React.createElement('span', { style: { fontSize: 'var(--t-sm)', color: T.text2, minWidth: 96 } }, '耗时占比：' + NOT_RECORDED),
              r.groups.length ? React.createElement('span', { style: tinyBadge('var(--d-blue)'), title: '同批并行标记（trace 的 parallel_group）：同一个值表示这几个动作是一起展开的' }, '同批 ' + r.groups.join('/')) : null,
              r.rework ? React.createElement('span', { style: tinyBadge('var(--d-amber)'), title: '返工标记：同一个动作在本单出现多次（判据只有这一条）' }, '重复 ' + r.count + ' 次') : null,
            )))
          : React.createElement('div', { style: { color: T.text2, fontSize: 'var(--t-sm)' } }, '轨迹里没有带动作名的事件'),
        React.createElement('div', { style: { marginTop: 5, color: T.text2, fontSize: 'var(--t-tiny)', lineHeight: 'var(--lh-base)' } },
          '同批并行按事件的 parallel_group 分组；返工标记按"同一动作在本单出现多次"判。'
          + '每步的耗时占比这一格没有产出方：会话日志里的工具耗时按 harness 的 step 计数，与轨迹的 step 不是同一套编号，'
          + '两者直接关联会把耗时挂到别的步骤上。'),
      )
      const d5RefTotal = d5Retr.refs.reduce((a, r) => a + r.hit + r.miss + r.skipped, 0)
      // 候选事件是否出现过：一次都没有时，"展开 0 条"与"这份轨迹不记候选"长得一样，
      // 所以整块改说"轨迹里没有候选事件"，不逐格写 0。
      // 只算**真的写了候选清单**的事件：`load_index` / `miss` 事件常常只记命名空间或理由、
      // 不列候选，把它们算作"有候选事件"会让"展开 0 条"看起来像一次读了零个候选。
      const d5HasCandEvents = (steps && steps.list ? steps.list : []).some(st => st && (
        (st.candidates && st.candidates.length) || (st.considered && st.considered.length)
        || (st.excluded && st.excluded.length)))
      const d5Retrieval = React.createElement(React.Fragment, null,
        d5HasCandEvents
          ? React.createElement('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: '2px 14px' } },
              React.createElement(Cell, { label: '展开候选', value: d5Retr.considered.length ? d5Retr.considered.length + ' 条' : '0 条' }),
              React.createElement(Cell, { label: '载入正文', value: d5Retr.loaded.length ? d5Retr.loaded.length + ' 条' : '0 条' }),
              React.createElement(Cell, { label: '排除', value: d5Retr.excluded.length ? d5Retr.excluded.length + ' 条' : '0 条' }),
              React.createElement(Cell, { label: '命中（hit 事件）', value: d5HitCaseId, mono: true, missingText: '没有命中' }),
              React.createElement(Cell, { label: '最终定位', value: d5FinalCaseId, mono: true, missingText: '没有对应案例' }),
            )
          : React.createElement(LineRow, { label: '候选' }, React.createElement('span', { style: { color: T.text2 } }, '轨迹里没有候选清单（没有 candidates / considered_candidates / excluded_cases 记录）')),
        d5Retr.excluded.length ? React.createElement(LineRow, { label: '被排除的' },
          d5Retr.excluded.map(id => React.createElement('code', { key: id, className: 'sleu-mono', style: { marginRight: 8, color: T.text2 } }, id))) : null,
        d5RefTotal
          ? React.createElement(LineRow, { label: '先验三态' },
              d5Retr.refs.map(r => React.createElement('span', { key: r.id, style: { marginRight: 10 } },
                React.createElement('code', { className: 'sleu-mono', style: { color: 'var(--d-purple)' } }, r.id),
                ' 命中 ' + r.hit + ' / 未命中 ' + r.miss + ' / 未查 ' + r.skipped)))
          : React.createElement(LineRow, { label: '先验三态' }, React.createElement('span', { style: { color: T.text2 } }, NOT_RECORDED + '：本单没有 reference_lookup 事件')),
        d5RefTotal ? React.createElement(LineRow, { label: '消费点' },
          (function () {
            const p = {}
            for (const r of d5Retr.refs) for (const k of Object.keys(r.purposes)) p[k] = (p[k] || 0) + r.purposes[k]
            const keys = Object.keys(p)
            return keys.length ? keys.map(k => (PURPOSE_LABELS[k] || k) + ' ' + p[k]).join(' · ') : NOT_RECORDED
          })()) : null,
        React.createElement('div', { style: { marginTop: 5, color: T.text2, fontSize: 'var(--t-tiny)', lineHeight: 'var(--lh-base)' } },
          '展开 = 筛选时看过的候选（considered_candidates）；载入正文 = load_full 取过全文的候选；'
          + '排除 = excluded_cases。三者是同一批候选的三个状态。'),
      )
      // 成本：只报诊断窗口内的数。旧格式的明细只有本会话累计——同一段对话里做过两单时
      // 两份累计一模一样，把那种数当单次成本显示，读者会得出「两次诊断一样贵」的错结论。
      const d5Win = d5Rec && d5Rec.costWindow ? d5Rec.costWindow : null
      const d5TokSession = d5Rec && d5Rec.tokens ? d5Rec.tokens : null
      const d5Tok = d5Win && d5Win.tokens ? d5Win.tokens : null
      // 旧格式的明细没有窗口：四个 token 格退到本会话累计，并在下面一行写明
      const d5TokShown = d5Tok || d5TokSession
      const d5Acct = d5Rec && d5Rec.indexRead ? d5Rec.indexRead : null
      const d5Slowest = d5Win ? d5Win.slowest : (d5Rec && d5Rec.toolSlowest ? d5Rec.toolSlowest : null)
      const d5WinSpan = (d5Win && typeof d5Win.from === 'number' && typeof d5Win.to === 'number')
        ? (fmtEpoch(d5Win.from) + ' → ' + fmtEpoch(d5Win.to)) : null
      const d5Ms = (v) => (typeof v === 'number' ? msText(v) : NOT_RECORDED)
      const d5TokTotal = (d5TokSession || d5Tok)
        ? ((d5TokSession || d5Tok).uncached || 0) + ((d5TokSession || d5Tok).cache_read || 0)
          + ((d5TokSession || d5Tok).cache_write || 0) + ((d5TokSession || d5Tok).out || 0)
        : null
      const d5Cost = React.createElement(React.Fragment, null,
        React.createElement('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: '2px 14px' } },
          TOKEN_LABELS.map(pair => React.createElement(Cell, {
            key: pair[0], label: pair[1],
            value: d5TokShown && d5TokShown[pair[0]] !== null && d5TokShown[pair[0]] !== undefined ? thousands(d5TokShown[pair[0]]) : null,
            mono: true,
          })),
        ),
        React.createElement('div', { style: { marginTop: 4, color: T.text2, fontSize: 'var(--t-tiny)', lineHeight: 'var(--lh-base)' } },
          d5Win
            ? ('上面四个 token 数是诊断窗口' + (d5WinSpan ? ' ' + d5WinSpan + ' ' : ' ') + '内的用量。'
                + '左边界取轨迹的 created_at，这一单若在它之前已经开始动作，那部分不计入；'
                + '右边界' + (d5Win.truncated ? '取 updated_at（这单没写 ended_at），之后可能还有诊断之外的活' : '取 ended_at')
                + '。所以这是下限，不是完整成本。')
            : (d5TokSession
                ? '上面四个 token 数是本会话累计：本机明细是旧格式，没有按诊断窗口切，看不出这一单花了多少。'
                  + '打开这一单会自动重建一次；仍失败时见下面「本机明细」一行给出的原因。'
                : '')),
        React.createElement(LineRow, { label: '工具耗时' },
          d5Win
            ? ('总计 ' + (d5Win.msComplete === false ? '≥ ' : '') + d5Ms(d5Win.ms)
                + '（' + (d5Win.calls === null ? '?' : d5Win.calls) + ' 次调用'
                + (d5Win.failures ? '，失败 ' + d5Win.failures + ' 次' : '')
                + (d5Win.pending ? '，' + d5Win.pending + ' 次没返回' : '') + '）')
            : (d5Rec
                ? (d5Rec.toolTotalMs !== null
                    ? ('本会话累计 ' + msText(d5Rec.toolTotalMs) + '（' + d5Rec.toolCallCount + ' 次调用）——不是这一单')
                    : NOT_RECORDED + '：会话日志未关联，逐次耗时不在轨迹里')
                : NOT_RECORDED)),
        (d5Win && d5Win.outsideCalls)
          ? React.createElement(LineRow, { label: '窗口外' },
              d5Win.outsideCalls + ' 次调用 / ' + d5Ms(d5Win.outsideMs || 0) + '，不在本单窗口内，不计入本单')
          : null,
        (d5Win && d5Win.longCalls)
          ? React.createElement(LineRow, { label: '长调用' },
              d5Win.longCalls + ' 次墙钟超过 ' + Math.round((d5Win.longThresholdMs || 600000) / 60000) + ' 分钟，合计 ' + d5Ms(d5Win.longMs || 0)
              + '——多半是机器休眠或应用关着，不是工具真跑了这么久')
          : null,
        d5Slowest ? React.createElement(LineRow, { label: '最慢一次' },
          msText(d5Slowest.ms) + ' · ' + (d5Slowest.tool || '工具名未记') + (d5Slowest.args ? ' · ' + d5Slowest.args : '')) : null,
        (d5Win && d5TokSession)
          ? React.createElement(LineRow, { label: '本会话累计（对照）' },
              '工具耗时 ' + d5Ms(d5Rec.toolTotalMs) + '（' + d5Rec.toolCallCount + ' 次调用）· 四类 token ' + thousands(d5TokTotal || 0)
              + '，含同一会话里的其它工作')
          : null,
        // 旧格式明细：打开卡片时已自动重建一次；这里给按钮重试，并把失败原因就地显示。
        ((d5Rec && d5TokSession && !d5Win) || rebuild)
          ? React.createElement(LineRow, { label: '本机明细' },
              React.createElement('span', { style: { display: 'inline-flex', gap: 8, alignItems: 'baseline', flexWrap: 'wrap' } },
                React.createElement('span', { style: { color: rebuild && rebuild.state === 'error' ? T.error : T.text2 } },
                  rebuild ? rebuild.msg : '旧格式（没有诊断窗口），打开时会自动重建一次'),
                (rebuild && rebuild.state === 'running') ? null
                  : React.createElement('button', {
                      onClick: () => doRebuild(false),
                      style: btnGhost,
                      title: '只重建本机明细（运行时数据，不入 git；不写周增量行、不动游标）',
                    }, rebuild && rebuild.state === 'error' ? '重试'
                      : (rebuild && rebuild.state === 'done' ? '再重建一次' : '重建这一单的本机明细')),
                (rebuild && rebuild.state === 'error' && rebuild.manual
                  && String(rebuild.msg || '').indexOf(rebuild.manual) < 0)
                  ? React.createElement('code', { className: 'sleu-mono', style: { fontSize: 'var(--t-tiny)', color: T.text2 } }, rebuild.manual)
                  : null))
          : null,
        React.createElement('div', { style: { marginTop: 6, color: T.text2, fontSize: 'var(--t-tiny)' } }, '一次诊断的读入账（按视图现算，四个分项）'),
        React.createElement('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: '2px 14px' } },
          ACCT_LABELS.map(pair => React.createElement(Cell, {
            key: pair[0], label: pair[1],
            value: d5Acct && d5Acct[pair[0]] !== null && d5Acct[pair[0]] !== undefined ? thousands(d5Acct[pair[0]]) + ' 字' : null,
            mono: true,
          })),
        ),
      )
      const d5Missing = (steps && steps.recordMissing) ? steps.recordMissing.slice() : []
      const d5NotRecorded = React.createElement(Block, {
        title: '本次没记', accent: 'var(--acc-gray)',
        right: React.createElement('span', { style: { fontSize: 'var(--t-tiny)', color: T.text2 } },
          d5Missing.length ? d5Missing.length + ' 项没有数据'
            : ((steps && steps.recordMissingProduct) ? '明细整份未生成' : '没有缺项')),
      },
        steps && steps.recordMissingProduct
          ? React.createElement(MissingProduct, {
              what: '单次诊断记录（' + ((steps && steps.recordPath) || 'metrics/entry-activity.local/<会话>.yaml') + '）',
              path: steps.recordPath, rebuild: steps.recordRebuild, detail: steps.recordError,
              note: '面板不从轨迹替这份明细推成本与结论强度档：那两项只能由汇总脚本写进明细。',
            })
          : null,
        (steps && steps.recordMissingProduct)
          ? React.createElement('div', null, [
              '结论强度档（strength）',
              '四类 token 与逐次工具调用耗时（cost.tokens / tool_calls）',
              '一次诊断的读入账（cost.index_read_tok）',
            ].map((m, i) => React.createElement('div', {
              key: i, style: { fontSize: 'var(--t-sm)', color: T.text2, lineHeight: 'var(--lh-base)', marginTop: 3 },
            }, '· ' + m + '：只在单次诊断记录里，明细未生成时读不到')))
          : (d5Missing.length
              ? React.createElement('div', null, d5Missing.map((m, i) => React.createElement('div', {
                  key: i, style: { fontSize: 'var(--t-sm)', color: T.text2, lineHeight: 'var(--lh-base)', marginTop: 3 },
                }, '· ' + m)))
              : React.createElement('div', { style: { fontSize: 'var(--t-sm)', color: T.text2 } }, '这一单该记的字段都有数据。')),
        React.createElement('div', { style: { marginTop: 5, color: T.text2, fontSize: 'var(--t-tiny)', lineHeight: 'var(--lh-base)' } },
          '读数有值但读端算不出来的归「不可解读」，不列在这里。'),
      )

      // 检索明细：图上只有三个数，具体候选 id / 被排除的 / 先验三态与消费点在这里，默认收起。

      // 指标带 = 三张图（六步柱 / 检索漏斗 / token 条）。它替代了原来「各步」「检索」两块文字：
      // 那两块的信息被图吸收，重复才是密度高的根源。
      const band = (open && steps && steps.list && steps.list.length)
        ? React.createElement(MetricsBand, { rec: steps.record || null, retr: d5Retr })
        : null
      let body = null
      if (open) {
        if (steps && steps.loading) body = React.createElement('div', { style: { padding: 10 } }, reportBlock,
          React.createElement('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(4,1fr)', gap: 8, marginBottom: 12 } },
            [0, 1, 2, 3].map(i => React.createElement('div', { key: i, className: 'sleu-skel', style: { height: 34 } }))),
          [0, 1, 2].map(i => React.createElement('div', { key: 's' + i, className: 'sleu-skel', style: { height: 28, marginBottom: 8 } })))
        else if (steps && steps.list && steps.list.length) {
          body = React.createElement('div', null,
            steps.summary ? React.createElement('div', { style: { marginBottom: 10, padding: 10, background: 'color-mix(in srgb, ' + T.brand + ' 6%, transparent)', border: '1px solid ' + T.border, borderRadius: 'var(--r-md)' } },
              React.createElement(SectionLabel, { color: T.brand }, '本次诊断摘要'),
              React.createElement(SummaryText, { text: steps.summary }),
            ) : null,
            d5Conclusion,
            // 「各步」与指标带的六步柱是同一批数：柱图已经画了耗时与调用，再铺一遍只会互相矛盾
            // （旧版每行还写「耗时占比：本次没记」，紧接上方写着合计 10.0s）。
            // 「检索」保留，但折成明细——图给的是 展开→载入→命中 三个数，这里给的是具体 id 与先验三态。
            // 检索明细与成本沉成可展开块：这两块是回查用的，不该占首屏。
            React.createElement(Fold, { title: '检索明细', hint: '候选 id / 被排除的 / 先验三态与消费点' }, d5Retrieval),
            React.createElement(Fold, { title: '成本与 token', hint: d5Rec ? '四类 token、读入账、最慢一次' : '本机明细未生成' }, d5Cost),
            // —— 沉淀区：case 与先验候选**分家**（2026-09 重做，修两个实测误读）——
            // ① 引用计数不再贴在这里：`reference N 次` 是"用了几次"，与"沉淀了几条"无关，
            //    贴在沉淀块正上方正是误读的来源；它已移到轨迹标题行（那里才是它的出处）。
            // ② 两段各带自己的入口：case 段给 to-postmortem 指令，先验段每条给 to-reference 指令。
            React.createElement('div', { style: { marginBottom: 10, border: '1px solid ' + T.border, borderRadius: 'var(--r-md)', background: T.bg, overflow: 'hidden' } },
              React.createElement('div', { style: { padding: '8px 10px' } },
                React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' } },
                  sedLabel('本单沉淀'),
                  React.createElement('span', { style: { color: sedInfo.color, fontWeight: 600, fontSize: 'var(--t-sm)' } }, sedInfo.label),
                  sedState === 'none' ? React.createElement('button', {
                    type: 'button', onClick: () => { setSedCmd(sedCmd === 'case' ? null : 'case'); setCopied(null) },
                    style: btnPurple, title: '生成 to-postmortem 指令：复制后粘到对话',
                  }, sedCmd === 'case' ? '隐藏指令' : '沉淀此案例') : null,
                  sedState === 'submitted' ? React.createElement(React.Fragment, null,
                    React.createElement('button', { onClick: () => markSed('knowledge'), style: btnSuccess }, '已升 Tier 2'),
                    React.createElement('button', { onClick: () => markSed('archived'), style: btnOutline(T.warn) }, '仅 Tier 3'),
                  ) : null,
                  sedState === 'archived' ? React.createElement('button', { onClick: () => markSed('knowledge'), style: btnOutline(T.success) }, '改标 Tier 2') : null,
                ),
                caseCands.map(c => candRow(c, cands.indexOf(c), false)),
              ),
              refCands.length ? React.createElement('div', { style: { borderTop: '1px solid ' + T.border, padding: '8px 10px' } },
                React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8 } },
                  sedLabel('先验候选',
                    '这些候选沉淀的是先验知识（走 to-reference），与上面本单 case 的沉淀状态互不影响'),
                ),
                refCands.map(c => candRow(c, cands.indexOf(c), true)),
              ) : null,
              sedCmdText ? React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 6, padding: '0 10px 9px' } },
                React.createElement('code', { style: { flex: 1, userSelect: 'all', background: T.bg2, border: '1px solid ' + T.border, borderRadius: 'var(--r-xs)', padding: '5px 8px', fontSize: 'var(--t-sm)', fontFamily: 'var(--font-mono)', color: T.text, wordBreak: 'break-word', lineHeight: 'var(--lh-base)' } },
                  sedCmdText),
                React.createElement('button', { onClick: () => doCopy(sedCmdText, 'sed'), style: copyFailKey === 'sed' ? btnRed : btnPurple },
                  copied === 'sed' ? '已复制' : (copyFailKey === 'sed' ? '失败' : '复制')),
              ) : null,
            ),
            // 轨迹区：**人读视图（默认）** 只给"问题查到哪了"——记录维护类动作收起、推理不铺开、
            // action 用中文标签；「看完整轨迹」回到逐条原始事件（回放/归因用）。
            // 收尾：结论块排在轨迹**之后**——卡片从现象读到过程、以定位结论落底，
            // 读者的落点在结尾而不是开头；轨迹本身末条也是结论（人读视图里不重复渲染，见 timeline）。
            (function () {
              const all = shownIdx.all
              const shown = timeline
              // 收起条数取 **shownIdx.hidden（被 PROC_ACTIONS 过滤掉的条数）**，不是 all − timeline：
              // 人读视图还会把结论那条从列表里去掉（它在下方单独成块），用差值会把它算成
              // "已收起 1 条记录维护动作"——那句话是假的，而读者会拿它推断"藏了什么"。
              const hidden = shownIdx.hidden
              // 步数多时**默认只铺前 8 步**：读者要的是"查到哪了"，而 30 步的 trace 全铺开是一屏
              // 读不完的过程记录（实测反馈："带了很多和问题无关的记录"——同一病因，上一轮修的是
              // 记录维护类动作与 reason）。折叠只影响列表：结论块在轨迹之后单独一块，不受它影响。
              const STEP_PREVIEW = 3
              const visible = showAllSteps ? shown : shown.slice(0, STEP_PREVIEW)
              const moreSteps = shown.length - visible.length
              return React.createElement('div', null,
                React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8, flexWrap: 'wrap' } },
                  React.createElement('span', { style: { fontSize: 'var(--t-sm)', color: T.text2 } },
                    fullTrace
                      ? '完整轨迹（' + all.length + ' 条原始事件，含推理与记录维护动作）'
                      : ('诊断轨迹：' + shown.length + ' 步' + (anomaly ? '（可能不完整）' : '')
                        + (hidden ? '（已收起 ' + hidden + ' 条记录维护动作）' : ''))),
                  // 引用计数归这里：它是 trace 事件的统计（reference_lookup 的条数），
                  // 与卡上任何一块"沉淀"都不是一回事——放沉淀块旁边会被读成"reference 也沉淀了"。
                  steps.refCount > 0 ? React.createElement('span', {
                    title: 'trace 里取用先验知识的次数（reference_lookup 事件条数，不含跨面读取与未查）——这是"用了几次"，不是"沉淀了几条"',
                    style: { display: 'flex', alignItems: 'center', gap: 4, fontSize: 'var(--t-tiny)', color: T.text2 },
                  },
                    React.createElement(Dot, { color: 'var(--acc-purple)' }),
                    '先验引用 ' + steps.refCount + ' 次') : null,
                  React.createElement('button', { type: 'button', className: 'sleu-chip', onClick: () => setFullTrace(!fullTrace), style: btnGhost },
                    fullTrace ? '只看诊断' : '看完整轨迹'),
                ),
                // 轨迹解析没收下的行：**必须说出来**。少了事件而看不出来是最坏的一种——
                // 读者会按上面那行"诊断轨迹：N 步"当成事实（实测症状：文件里 9 条、面板上 1 条，
                // 文件本身完全正常）。这里给出成因与行号，让读者能自己去核对那几行。
                anomaly ? React.createElement('div', { style: { marginBottom: 8, padding: '7px 10px', background: 'color-mix(in srgb, ' + T.warn + ' 10%, transparent)', border: '1px solid color-mix(in srgb, ' + T.warn + ' 45%, transparent)', borderRadius: 'var(--r-md)', fontSize: 'var(--t-sm)', color: T.text, lineHeight: 'var(--lh-base)' } },
                  anomalyText(anomaly) + '。请核对这几行的缩进与引号。') : null,
                // 渲染上限：单步 output/reason 各可到 3000 字、证据原文另有上限，一条长轨迹全铺开
                // 会把卡片撑到没法读，所以列表自己滚（与报告区同一手法：maxHeight + overflowY）。
                // 短轨迹够不到上限，不会长出滚动条。
                React.createElement('div', { style: { maxHeight: 620, overflowY: 'auto' } },
                visible.map((st, i) => {
                  const isUser = st.role === 'user'
                  const isRef = st.action === 'reference_lookup'
                  const ev = st.evidence
                  const evOpenHere = evOpen === i
                  const hasInline = !!(ev && ev.inline)
                  const hasFiles = !!(ev && ev.files && ev.files.length)
                  const hasMissing = !!(ev && ev.missing)
                  const hasEv = hasInline || hasFiles || hasMissing
                  // 刻度点颜色 = 这一步在流程里扮演什么角色：用户输入 / 参考层 / 有证据的 agent 步 / 普通步
                  const dotColor = isUser ? 'var(--acc-blue)' : (isRef ? 'var(--acc-purple)' : (hasEv ? 'var(--acc-green)' : null))
                  // 竖轨连的是"下一步"：后面还有没铺开的步时，最后一条可见步也要留轨（否则看起来像到头了）
                  const last = i === visible.length - 1 && moreSteps === 0
                  // —— 关联面：这一步"用到/查到了什么外部东西" ——
                  // 与「证据」分开：证据是现场材料（日志/文件），关联是外部知识（KB case / 先验词条 /
                  // 外部资料）。四类各一行、标签定宽，扫读时标签列能对齐；颜色按类型分，
                  // 且**只有真能点的才画成可点**（带边框 + 品牌色）——不可点的画成可点是最坏的误导。
                  const refOutcome = (st.action === 'reference_lookup' && st.outcome) ? REF_OUTCOME[st.outcome] : null
                  const tcOpenHere = tcOpen === i
                  const assocRows = []
                  // 只读 chip 用**填充式**（与 tinyBadge 同一配方：12% 底 + 同色字），可点的用**描边式**
                  // （透明底 + 链接色 + pointer）。这不是装饰：两类 chip 挨着出现，形状一样而一个能点
                  // 一个不能点，是读者最容易踩的误导——"填的是标签、描的是能点的"是一眼可分的规则。
                  const assocChip = (text, colorVar, title) => React.createElement('span', {
                    key: text, title: title || '',
                    style: { background: 'color-mix(in srgb, ' + colorVar + ' 12%, transparent)', color: colorVar, borderRadius: 'var(--r-xs)', padding: '1px 7px', fontSize: 'var(--t-tiny)', fontFamily: 'var(--font-mono)', fontWeight: 600, whiteSpace: 'nowrap' },
                  }, text)
                  const assocRow = (key, label, children) => React.createElement('div', {
                    key: key, style: { display: 'flex', alignItems: 'baseline', gap: 6, flexWrap: 'wrap', marginTop: 5 },
                  },
                    React.createElement('span', { style: { color: T.text2, fontSize: 'var(--t-tiny)', minWidth: 28, flexShrink: 0 } }, label),
                    children)
                  const capped = (arr, n) => ({ head: arr.slice(0, n), rest: arr.length - n })
                  if (st.caseId) {
                    assocRows.push(assocRow('case', 'case',
                      assocChip(st.caseId, 'var(--d-green)', '这一步核验/读到的那条 case')))
                  }
                  if (st.candidates && st.candidates.length) {
                    const c = capped(st.candidates, 6)
                    assocRows.push(assocRow('cand', '候选',
                      c.head.map(x => assocChip(x, T.text2, '本轮载入的候选 case'))
                        .concat(c.rest > 0 ? [React.createElement('span', { key: 'more', style: { color: T.text2, fontSize: 'var(--t-tiny)' } }, '等 ' + c.rest + ' 条')] : [])))
                  }
                  if (st.action === 'external_lookup') {
                    const capLabel = CAPABILITY_LABELS[st.capability] || st.capability || '外部查证'
                    const outLabel = st.outcome ? ((REF_OUTCOME[st.outcome] || {}).label || st.outcome) : '未记结果'
                    assocRows.push(assocRow('ext', '外部', [
                      assocChip(capLabel, 'var(--d-purple)', '外部查证的能力面（trace 的 capability）'),
                      assocChip('结果：' + outLabel, 'var(--d-gray, var(--c-gray))', 'trace 的 external_lookup.outcome：命中 / 查了没命中 / 没查（并写了理由）'),
                    ]))
                  }
                  if (st.refs && st.refs.length) {
                    assocRows.push(assocRow('refs', '先验',
                      (PURPOSE_LABELS[st.purpose]
                        ? [React.createElement('span', { key: 'p', style: { color: T.text2, fontSize: 'var(--t-tiny)' } }, PURPOSE_LABELS[st.purpose])]
                        : []).concat(st.refs.map(r => assocChip(r, 'var(--d-purple)', '本轮取用的先验词条 id（可在 references/ 里按它回查）')))))
                  }
                  // 甄别理由：**这一行是全块最值钱的**——它区分"命中"与"有用"
                  // （实测例："命中但判为不同族：越界 vs 超时的 errorStr 不同"）。
                  if (st.note) {
                    assocRows.push(React.createElement('div', { key: 'note', style: { display: 'flex', alignItems: 'baseline', gap: 6, marginTop: 5 } },
                      React.createElement('span', { style: { color: T.text2, fontSize: 'var(--t-tiny)', minWidth: 28, flexShrink: 0 } }, '甄别'),
                      React.createElement('span', { style: { flex: 1, minWidth: 0, color: T.text2, fontSize: 'var(--t-sm)', lineHeight: 'var(--lh-base)', wordBreak: 'break-word' } }, st.note)))
                  }
                  if (st.sources && st.sources.length) {
                    assocRows.push(assocRow('src', '资料',
                      st.sources.map(u => React.createElement('button', {
                        key: u, type: 'button', onClick: () => openFile(u), title: u, className: 'sleu-chip',
                        style: { background: 'transparent', border: '1px solid ' + T.border, borderRadius: 'var(--r-pill)', padding: '1px 9px', fontSize: 'var(--t-tiny)', cursor: 'pointer', color: T.brand, fontFamily: 'var(--font-mono)' },
                      }, openLabel(u, shortUrl(u)))).concat([openNote(st.sources[0]) || null].filter(Boolean))))
                  }
                  if (st.toolCalls && st.toolCalls.length) {
                    assocRows.push(React.createElement('div', { key: 'tc', style: { marginTop: 5, display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' } },
                      React.createElement('span', { style: { color: T.text2, fontSize: 'var(--t-tiny)', minWidth: 28, flexShrink: 0 } }, '调用'),
                      React.createElement('button', { type: 'button', className: 'sleu-chip', onClick: () => setTcOpen(tcOpenHere ? null : i), style: btnGhost },
                        tcOpenHere ? '收起' : '看 ' + st.toolCalls.length + ' 条命令'),
                      tcOpenHere ? st.toolCalls.map((c, k) => React.createElement('div', { key: k, style: { flexBasis: '100%', color: T.text2, fontSize: 'var(--t-tiny)', fontFamily: 'var(--font-mono)', lineHeight: 'var(--lh-base)', wordBreak: 'break-word' } }, '· ' + c)) : null))
                  }
                  const assocBlock = assocRows.length
                    ? React.createElement('div', { style: { marginTop: 2, paddingLeft: 9, borderLeft: '2px solid var(--hair)' } }, assocRows)
                    : null
                  return React.createElement('div', { key: i, className: 'sleu-tl-row' },
                    // 左侧：刻度点 + 竖轨（"第几步"能一眼数出来；最后一步不画轨）
                    React.createElement('div', { className: 'sleu-tl-mk' },
                      React.createElement('span', { className: 'sleu-tl-dot', style: dotColor ? { background: dotColor } : undefined }),
                      last ? null : React.createElement('span', { className: 'sleu-tl-rail' }),
                    ),
                    React.createElement('div', { style: { flex: 1, minWidth: 0, paddingBottom: last ? 0 : 14 } },
                      React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 7, fontSize: 'var(--t-md)', color: T.text2, flexWrap: 'wrap' } },
                        React.createElement('span', { style: { fontWeight: 700, color: isUser ? T.brand : T.text } }, isUser ? '用户' : 'Agent'),
                        st.step ? React.createElement('span', { className: 'sleu-num', style: { fontSize: 'var(--t-sm)' } }, '第 ' + st.step + ' 步') : null,
                        st.action ? (fullTrace
                          ? React.createElement('span', { className: 'sleu-mono', style: { background: T.bg2, padding: '1px 7px', borderRadius: 'var(--r-xs)', fontSize: 'var(--t-tiny)', color: T.text2 } }, st.action)
                          : React.createElement('span', { title: st.action, style: { background: T.bg2, padding: '1px 7px', borderRadius: 'var(--r-xs)', fontSize: 'var(--t-tiny)', color: T.text2 } }, STEP_LABELS[st.action] || st.action)) : null,
                        isRef ? React.createElement('span', { className: 'sleu-chip', style: { background: 'var(--tint-purple)', color: 'var(--d-purple)', borderRadius: 'var(--r-pill)', padding: '1px 8px', fontSize: 'var(--t-tiny)', fontWeight: 600 } }, '参考层') : null,
                        // 先验引用的三态徽标：**只挂参考层步骤**——feedback 事件也带 `outcome`
                        // （resolved/pending），那是"回报结果"，挂成"命中/未命中"会读反。
                        // 位置紧跟「参考层」：读作"参考层 · 命中"。
                        refOutcome ? React.createElement('span', {
                          title: 'trace 的 reference_lookup.outcome：命中 = 查到并用于本次推理；'
                            + '未命中 = 查了但没有相关词条（记的是知识库覆盖缺口）；未查 = 没查，理由见本步',
                          style: tinyBadge(refOutcome.color),
                        }, refOutcome.label) : null,
                        // 关联面的**存在性**提到步骤行：扫轨迹时先看哪几步带了候选/外部资料，
                        // 不必逐个展开（长 output 会把下方的行推到折叠线下）。
                        // 徽标**用行的名字、不发明伞形词**：曾叫「关联 N」「外部 N」，两个都含糊——
                        // "关联"没说清关联什么；"外部"更错（先验词条就在库里，凭什么叫外部）。
                        // 参考层步骤已有「参考层 + 三态」，不重复给徽标；候选与资料才需要计数。
                        st.candidates && st.candidates.length ? React.createElement('span', {
                          title: '本步载入了 ' + st.candidates.length + ' 条候选 case（明细在本步下方）——"看过但没选"的那一面',
                          style: tinyBadge('var(--c-gray)'),
                        }, '候选 ' + st.candidates.length) : null,
                        st.sources && st.sources.length ? React.createElement('span', {
                          title: '本步查到 ' + st.sources.length + ' 条外部资料（知识库以外的链接，明细在本步下方可点开）',
                          style: tinyBadge('var(--d-blue)'),
                        }, '资料 ' + st.sources.length) : null,
                    // 证据存在性**提到步骤行**：扫轨迹时先看哪几步带证据，不必逐个展开
                    hasEv ? React.createElement('span', { style: { display: 'flex', gap: 4, alignItems: 'center' } },
                      // 字数读 **inlineChars（原文长度）**：inline 已被 host 切片，直接量它会说"3000 字"，
                      // 而原文可能长得多——徽标是读者判断"要不要点开看"的依据，不能说小。
                      React.createElement('span', { style: tinyBadge('var(--d-green)') }, '证据' +
                        (hasInline ? ' ' + (ev.inlineChars || ev.inline.length) + '字' : '') +
                        (hasFiles ? ' ' + ev.files.length + '文件' : '')),
                      hasMissing ? React.createElement('span', { style: tinyBadge('var(--d-amber)') }, '缺 ' + ev.missing) : null,
                    ) : null,
                  ),
                  // 判据结果徽标：quickly_check / run_check 的 pass|fail|conflict（或 verdict/check）
                  (function () {
                    const raw = st.result || st.verdict || st.check
                    if (!raw) return null
                    const v = String(raw).toLowerCase()
                    const color = v.indexOf('pass') === 0 || v === 'hit' || v === 'present' ? 'var(--d-green)'
                      : v.indexOf('conflict') === 0 || v === 'unknown' ? 'var(--d-amber)'
                        : v.indexOf('fail') === 0 || v === 'absent' ? 'var(--d-red, var(--d-amber))' : 'var(--c-gray)'
                    return React.createElement('span', { key: 'res', style: { display: 'inline-block', marginTop: 6, marginRight: 6, background: 'color-mix(in srgb, ' + color + ' 12%, transparent)', color: color, borderRadius: 'var(--r-xs)', padding: '1px 8px', fontSize: 'var(--t-tiny)', fontWeight: 600 } }, String(raw))
                  })(),
                  st.output ? React.createElement('div', { style: { marginTop: 4, color: T.text, fontSize: 'var(--t-base)', whiteSpace: 'pre-wrap', wordBreak: 'break-word', lineHeight: 'var(--lh-base)' } }, st.output) : null,
                  // 推理（决策依据）只在完整轨迹里铺开：它写给回放与误诊归因，不是给人读的叙述
                  // （实测：18 步的 trace 里 reason 占 2800 字，是展开后"很多无关记录"的主体）。
                  fullTrace && st.reason ? React.createElement('div', { style: { marginTop: 3, color: T.text2, fontSize: 'var(--t-md)', whiteSpace: 'pre-wrap', wordBreak: 'break-word', borderLeft: '2px solid var(--hair)', paddingLeft: 8, lineHeight: 'var(--lh-base)' } },
                    '推理: ' + st.reason) : null,
                  st.content ? React.createElement('div', { style: { marginTop: 4, color: T.text2, fontSize: 'var(--t-base)', whiteSpace: 'pre-wrap', wordBreak: 'break-word', lineHeight: 'var(--lh-base)' } }, st.content) : null,
                  // 关联面排在证据之前：读序是"这一步说了什么 → 用了什么外部东西 → 留下了什么现场材料"
                  assocBlock,
                  // 证据明细（可点开原文 / 打开文件）——存在性已在上面标了，这里给操作
                  ev ? React.createElement('div', { style: { marginTop: 6, display: 'flex', alignItems: 'center', gap: 8, fontSize: 'var(--t-sm)', flexWrap: 'wrap' } },
                    ev.inline ? React.createElement('button', { type: 'button', onClick: () => setEvOpen(evOpenHere ? null : i), className: 'sleu-chip', style: btnGhost }, evOpenHere ? '收起原文' : '看原文') : null,
                    hasFiles ? React.createElement(React.Fragment, null,
                      React.createElement('span', { style: { color: T.text2 } }, '文件'),
                      ev.files.map(f => React.createElement('button', { key: f, type: 'button', onClick: () => openFile(f), title: f, className: 'sleu-chip', style: { background: 'transparent', border: '1px solid ' + T.border, borderRadius: 'var(--r-pill)', padding: '1px 9px', fontSize: 'var(--t-tiny)', cursor: 'pointer', color: T.brand, fontFamily: 'var(--font-mono)' } },
                        openLabel(f, baseName(f)))),
                      openNote(ev.files[0]),
                    ) : null,
                    !hasInline && !hasFiles && hasMissing ? React.createElement('span', { style: { color: T.text2 } }, '这一步没有留证据') : null,
                  ) : null,
                  evOpenHere && ev.inline ? React.createElement('pre', { style: { marginTop: 6, background: T.bg2, border: '1px solid var(--hair)', borderRadius: 'var(--r-sm)', padding: 10, fontSize: 'var(--t-sm)', whiteSpace: 'pre-wrap', wordBreak: 'break-word', color: T.text, lineHeight: 'var(--lh-base)', maxHeight: 320, overflowY: 'auto' } }, ev.inline) : null,
                  // 原文超长时**如实说**：徽标上的"证据 N 字"读的是原文长度（host 给 inlineChars），
                  // 而这里显示的是截断后的前 N 字——不说出来就成了静默截断（与报告区同一条纪律）。
                  evOpenHere && ev.inline && ev.inlineChars > ev.inline.length
                    ? React.createElement('div', { style: { marginTop: 4, color: T.text2, fontSize: 'var(--t-tiny)' } },
                        '原文 ' + ev.inlineChars + ' 字，此处显示前 ' + ev.inline.length + ' 字' + (hasFiles ? '——完整原文见上方证据文件' : ''))
                    : null,
                  ),
                )
                })
                ),
                shown.length > STEP_PREVIEW ? React.createElement('div', { style: { marginTop: 8, display: 'flex', justifyContent: 'center' } },
                  React.createElement('button', { type: 'button', className: 'sleu-chip', onClick: () => setShowAllSteps(!showAllSteps), style: btnGhost },
                    showAllSteps ? '收起，只看前 ' + STEP_PREVIEW + ' 步' : '展开剩余 ' + moreSteps + ' 步')) : null,
              )
            })(),
            // —— 定位结论落底 —— //
            // 默认收起：根因在上方结论块已有一处。
            // 读者要的是"最后定在哪"；它排在轨迹之后，卡片以结论收尾。轨迹末条本身也是结论
            // （trace 里就能读到），人读视图里不重复渲染那条，只在完整轨迹保留原事件。
            conclusionStep ? React.createElement(Fold, { title: '定位结论（完整）', hint: '根因在上方结论块已有一处' },
              React.createElement('div', { style: { padding: 10, background: 'color-mix(in srgb, var(--acc-green) 7%, transparent)', border: '1px solid var(--acc-green)', borderRadius: 'var(--r-md)' } },
              React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, marginBottom: 5, flexWrap: 'wrap' } },
                React.createElement(SectionLabel, { color: 'var(--c-green)' }, '定位结论'),
                conclusionStep.step ? React.createElement('span', { className: 'sleu-num', style: { fontSize: 'var(--t-sm)' } }, '第 ' + conclusionStep.step + ' 步') : null,
                React.createElement('span', { style: { fontSize: 'var(--t-sm)', color: T.text2 } }, '轨迹末条'),
              ),
              React.createElement('div', { style: { fontSize: 'var(--t-base)', color: T.text, whiteSpace: 'pre-wrap', wordBreak: 'break-word', lineHeight: 'var(--lh-base)' } }, conclusionStep.output || conclusionStep.content || '(该步没有 output)'),
              React.createElement('div', { style: { marginTop: 6, fontSize: 'var(--t-sm)', color: T.text2 } },
                fullTrace
                  ? '上方完整轨迹里保留了这条事件的原位置。'
                  : '上方轨迹略去了这条（同一段不读两遍）；「看完整轨迹」里它在原位置。'),
              ),
            ) : (noConclusionHint),
          )
        } else {
          body = React.createElement('div', null, reportBlock,
            React.createElement('div', { style: { color: T.text2, padding: 10 } }, steps && steps.error ? '加载失败: ' + steps.error : '无轨迹步骤'))
        }
      }

      let kbTag = null
      if (caseKindOf(s) === 'case') {
        // 徽章走统一形态（tinyBadge → --d-* 深档），亮/暗两套主题自动跟
        kbTag = s.activeCaseInKb
          ? React.createElement('span', { title: '该 case 已在 knowledge/ 中', style: tinyBadge('var(--d-green)') }, '库中已有')
          : React.createElement('span', { title: '该 case 未入库（新形态待沉淀）', style: tinyBadge('var(--d-purple)') }, '新形态')
      }

      // 状态左条：**扫列表时先看这一列**（进行中/已转上游=要跟；已定位=可放过）
      // 闭环指令：**4 种结局分开给**（2026-09 阶段一）。
      // 为什么（用户提的"完成最后一公里"）：旧面板只有「继续诊断」与「沉淀」，闭不了环——
      // 于是"fix 生效 / 没生效 / 我不跟了 / 转上游"四种真实结局在数据上无法落笔，
      // 而 `confidence` 只认第一种（只有 resolved 才 hits+=1）。
      // **为什么必须分开**：把"没走诊断、问题自己没了"混进 resolved 会虚高解决率；
      // 混进 not_resolved 会冤枉命中的 case（把"没测"记成"误诊"）。词表见 `trace-status.yaml`。
      // 本阶段只生成指令（用户粘贴到对话执行），不改面板写入路径——写入是阶段二。
      const actions = []
      if (canResume) actions.push({
        key: 'rs', label: '继续诊断', style: btnPrimary, title: '生成续接指令',
        cmd: '用 /resume-diagnosis 续接 ' + s.sessionId,
      })
      // 「查上游进展」：只要本单命中的案例带上游锚点就给入口，不再要求「等上游」那四条同时成立。
      // 为什么放宽：入口挂在 `upstreamPending` 上的话，凡是没记 `fix_emitted` 的老单（存量 trace
      // 基本都没记）就看不到任何查上游的入口，读者以为面板不支持查上游。
      // 徽标与筛选的「等上游」语义不变（仍是那四条的组合），这里只放宽"生成查上游指令"这一个入口。
      // 它生成的是**指令**（粘到对话里执行），与「继续诊断 / 沉淀」同一类交互——面板不联网、
      // 也不回写 knowledge/（写回要 PR，属于周批维护者的活）。
      const upInfo = upstreamOf(s)
      const upAnchors = (upInfo && Array.isArray(upInfo.anchors)) ? upInfo.anchors : []
      if (upAnchors.length && s.activeCase) actions.push({
        key: 'up', label: '查上游进展', style: btnOutline(T.brand),
        title: '查这一单命中的上游 issue / PR 进展：生成一条指令，agent 跑 dry-run 读结局并说下一步（不回写案例）',
        anchors: upAnchors,
        lastVerified: upInfo.lastVerified || '',
        cmd: upstreamCmdOf(String(s.activeCase)),
      })
      const openedCmd = actions.filter(a => a.key === showCmd)[0] || null
      // 报告入口（diagnose 步骤 6 的产出）。**沉淀候选的明细不在这里**——它归展开态的沉淀区
      // （case 与先验候选分家、各带入口，见上方「沉淀区」）：候选与"本单沉淀状态"是同一件事的两面，
      // 拆到卡头下方与卡体深处两处，读者接不上各自的入口（旧版就是这么散的）。
      const docRow = (reportPath || s.sedimentCandidates)
        ? React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' } },
            // 两个入口的词必须不同：一个在面板里读（TL;DR / 证据链 / 一键复制全文），
            // 一个把那**份文件**交给默认应用打开。旧的「看报告 / 打开报告」四个字里只差两个、
            // 且都以"报告"结尾，实测被读成同一个动作；「读正文」「用系统应用打开」又被读成
            // 术语（"正文"指什么、"系统应用"是什么）。现在两个词分指两样东西：报告 / 报告文件。
            reportPath ? React.createElement('button', {
              type: 'button', onClick: toggleReport, title: '在面板里看这份报告：TL;DR / 证据链 / 修复方案，可一键复制全文',
              style: { background: reportOpen ? 'color-mix(in srgb, ' + T.brand + ' 10%, transparent)' : 'transparent', border: '1px solid ' + T.border, color: T.text, borderRadius: 'var(--r-pill)', padding: '2px 11px', fontSize: 'var(--t-tiny)', fontWeight: 600, cursor: 'pointer' },
            }, reportOpen ? '收起报告' : '看报告') : null,
            reportPath ? React.createElement('button', {
              type: 'button', onClick: () => openFile(reportPath), title: '用默认应用打开这份报告文件（.md）：' + reportPath,
              style: { background: 'transparent', border: '1px solid ' + T.brand, color: T.brand, borderRadius: 'var(--r-pill)', padding: '2px 11px', fontSize: 'var(--t-tiny)', fontWeight: 600, cursor: 'pointer' },
            }, opening === reportPath ? '打开中…' : '打开报告文件') : null,
            // 入口是**靠同名规则**找到的（trace 里没记 `report_file`）就说出来：报告明明落在
            // traces/ 里而卡片上什么都不给，读者只会以为"面板读不到报告"（实测反馈）。
            s.reportSource === 'name' ? React.createElement('span', { title: 'trace 里没有 report_file；这份报告是按 <trace 同名>.report.md 的规则找的', style: { color: T.text2, fontSize: 'var(--t-tiny)' } },
              '（trace 未记报告名，按同名规则找到）') : null,
            // 开没开成都要看得见：成功给「已打开（via X）」，失败给原因。
            // 旧版成功无反馈、失败静默 → 用户只看到"点了没反应"。
            reportPath ? openNote(reportPath) : null,
            // 收起态只报条数（明细在展开态的沉淀区）。措辞是「建议」不是「待沉淀」：
            // 它既不是债务、也不一定会被做——尤其先验候选，要不要沉淀由人判断（诊断抛出的只是建议）。
            s.sedimentCandidates ? React.createElement('span', { style: tinyBadge('var(--d-purple)'), title: 'trace.sediment_candidates（与报告第 8 节同源）：含本单 case 与先验知识两类候选，明细见展开后的沉淀区' }, '沉淀建议 ' + s.sedimentCandidates + ' 条') : null,

          )
        : null
      // ---- 动作区：主操作常驻，收尾与交接收进 <details> ----
      // 为什么要收：12 个可点区域平铺时，主操作（看报告 / 继续诊断）被淹没，卡片也被撑到
      // 200px 以上。收进可展开组之后，收起态只留一行；展开后仍是同一批按钮、同一段指令。
      const menuBtn = (key, label, title) => React.createElement('button', {
        type: 'button', title: title, 'aria-expanded': menuOpen === key ? 'true' : 'false',
        onClick: () => setMenuOpen(menuOpen === key ? null : key),
        style: { ...btnGhost, padding: '2px 10px' },
      }, label + (menuOpen === key ? ' ▴' : ' ▾'))
      // ---- 交接包：把这一单交到另一台机器（外网定位到一半、真正的大日志在内网）----
      // 与"生成指令"类按钮分工不同：它是**直接动作**（点了就导出），所以收进可展开组；
      // 结果（体量 / 未纳入 / 待补材料 / 含原始证据）仍逐项回报，外发前由人按数据通道规则处理。
      const handoffRow = React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' } },
        HANDOFF_INTENTS.map(it => React.createElement('button', {
          key: it.id, type: 'button', title: it.why, onClick: () => setHandoffIntent(it.id),
          style: handoffIntent === it.id
            ? { ...btnPrimary, padding: '2px 9px', borderRadius: 'var(--r-pill)', fontSize: 'var(--t-tiny)' }
            : { ...btnGhost, padding: '2px 9px', borderRadius: 'var(--r-pill)', fontSize: 'var(--t-tiny)' },
        }, it.label)),
        React.createElement('button', {
          type: 'button', onClick: doExportHandoff, disabled: !!(handoff && handoff.busy),
          title: '导出交接包（zip + 单文件 md）到 traces/exports/；该目录写不进去时改道到检出内的 '
            + '.handoff/，结果行会写明落在哪。拷到另一台机器后用 python3 scripts/import_trace.py <包> 接手',
          style: (handoff && handoff.busy)
            ? { ...btnOutline(T.brand), opacity: 0.6, cursor: 'default' }
            : btnOutline(T.brand),
        }, (handoff && handoff.busy) ? '导出中…' : '导出交接包'),
        // 只有落点在会话工作区内时才有仓库内相对路径；没有就不给这个按钮——
        // 退回 'traces/exports' 会在改道后指向一个没有包的目录
        handoff && handoff.ok && handoff.dirRel ? React.createElement('button', {
          type: 'button', onClick: () => openFile(handoff.dirRel), title: handoff.dir,
          style: { background: 'transparent', border: '1px solid ' + T.border, color: T.text2, borderRadius: 'var(--r-pill)', padding: '2px 9px', fontSize: 'var(--t-tiny)', cursor: 'pointer' },
        }, '打开目录') : null,
        handoff && handoff.ok ? React.createElement('span', { style: { color: 'var(--c-green)', fontSize: 'var(--t-tiny)' } },
          '已导出 zip ' + humanKB(handoff.zipBytes)
          + (handoff.md ? ' + md ' + humanKB(handoff.mdBytes) : '')
          + '｜' + handoff.files + ' 个文件'
          + ((handoff.omitted && handoff.omitted.length) ? '｜未纳入 ' + handoff.omitted.length + ' 个（体积上限）' : '')
          + ((handoff.needs && handoff.needs.length) ? '｜带 ' + handoff.needs.length + ' 条待补材料' : '')) : null,
        // 导出目录改道：写权限不覆盖 traces/exports 时脚本改道到检出内的 .handoff/。
        // 必须说清"本想去哪、实际落在哪"——不说的话读者会去 traces/exports 找，找不到就当成导出失败。
        handoff && handoff.ok && handoff.fallback ? React.createElement('span', {
          style: { color: 'var(--c-amber)', fontSize: 'var(--t-tiny)' },
          title: '脚本先试 ' + String(handoff.fallback.requested || 'traces/exports') + '，写不进去后改道到 '
            + String(handoff.fallback.dir || '.handoff') + '（同一检出内）。'
            + '接收侧只认包内容与交接单，不认目录名。',
        }, '导出目录改道：' + String(handoff.fallback.reason || '写权限被拒')
          + '；本次落在 ' + String(handoff.dirRel || handoff.fallback.dir || '.handoff')) : null,
        // 包内含原始现场证据：**标出来，不代替脱敏**——真正的闸门在数据通道上，不在面板上
        handoff && handoff.ok && handoff.redaction && handoff.redaction.state === 'raw-evidence'
          ? React.createElement('span', {
              style: tinyBadge('var(--d-amber)'),
              title: '交接单 redaction.state=raw-evidence：包内含原始现场证据（日志/配置原样）。'
                + '导出不做脱敏；外发前按你们的数据通道规则处理。',
            }, '含原始证据') : null,
        handoff && handoff.error ? React.createElement('span', { style: { color: 'var(--c-amber)', fontSize: 'var(--t-tiny)' } }, handoff.error) : null,
      )
      const cmdButton = (a) => React.createElement('button', {
        key: a.key, type: 'button', title: a.title,
        onClick: () => { setShowCmd(showCmd === a.key ? null : a.key); setCopied(null); setMenuOpen(null) },
        style: { ...a.style, padding: '2px 10px' },
      }, a.label)
      const resumeAction = actions.filter(a => a.key === 'rs')[0] || null
      const upstreamAction = actions.filter(a => a.key === 'up')[0] || null
      // 「打开会话」：从诊断记录里直接切到这一单的会话，不必回左侧列表里按会话号找。
      // **只能用 `harness_session`**：`session_id` 是诊断自己起的名字（形如
      // `<日期>-<issue 号>-<短名>`），DSH 的会话号是 `session-<uuid>`，两者不是一回事——
      // 拿名字去 open 每一次都会抛（实测：第一版用错号，20 单全点不动，就是这一条）。
      // 没记会话号的老单不给按钮：给一个点了必失败的按钮比不给更坏。
      // 它是**切走**的动作（点了就离开面板），所以成功不需要回显；失败要说话——
      // 外来单（import_trace.py 接手的那批）在本机没有这个会话，静默会被读成"面板坏了"。
      const harnessSession = s.harnessSession ? String(s.harnessSession) : ''
      const isCurrentSession = !!(harnessSession && props.currentSession && String(props.currentSession) === harnessSession)
      const navBtn = isCurrentSession
        ? React.createElement('span', {
            title: '这一单就是你当前打开的会话——不必再跳',
            style: { color: T.text2, fontSize: 'var(--t-tiny)', border: '1px dashed ' + T.border, borderRadius: 'var(--r-pill)', padding: '2px 10px' },
          }, '当前会话')
        : harnessSession
        ? React.createElement('button', {
            type: 'button', title: '切到这条诊断的会话（' + harnessSession + '）',
            onClick: () => {
              openSession(harnessSession).then(res => setNavErr(res.ok ? null : res.reason))
            },
            style: { background: 'transparent', border: '1px solid ' + T.brand, color: T.brand, borderRadius: 'var(--r-pill)', padding: '2px 11px', fontSize: 'var(--t-tiny)', fontWeight: 600, cursor: 'pointer' },
          }, '打开会话')
        : React.createElement('span', {
            title: '这单的轨迹顶层没有 harness_session，定位不到 DSH 会话（session_id 是诊断自己起的名字，'
              + '不是 DSH 的会话号）。可能是建会话时漏写，也可能是那次写入该字段之前的单——面板看不出是哪种，'
              + '只说事实。补法（已知本会话号时秒级）：'
              + 'python3 scripts/link_harness_sessions.py --trace ' + String(s.file || '') + ' --session-id "$DSH_SESSION_ID" --apply',
            style: { color: T.text2, fontSize: 'var(--t-tiny)', border: '1px dashed ' + T.border, borderRadius: 'var(--r-pill)', padding: '2px 10px' },
          }, '未记会话号')
      // 展开的命令块只出现一次（谁被点开就显示谁）；选中关系靠"命令块在最下方"表达，
      // 不再用 opacity 压未选中的按钮——那会把白字压到 2.07:1（AA 要求 4.5）。
      const undoLastChange = () => {
        const lc = LAST_CHANGE
        if (!lc || !lc.sha) return
        host.call('ascend-trace-transition', {
          sessionId: lc.sessionId, action: 'reopen', payload: {}, expectSha256: lc.sha,
        }).then(r => {
          if (r && r.ok) { LAST_CHANGE = null; if (typeof onRebuilt === 'function') onRebuilt() }
          else setStEdit(v => ({ ...v, msg: '撤销失败：' + String((r && (r.message || r.code)) || '未知错误') }))
        }).catch(e => setStEdit(v => ({ ...v, msg: '撤销失败：' + String(e && e.message || e) })))
      }
      const stActions = (st && Array.isArray(st.actions)) ? st.actions : []
      const stAct = stEdit.action ? stActions.filter(a => a.id === stEdit.action)[0] : null
      const stTarget = (stAct && stEdit.to && Array.isArray(stAct.targets))
        ? stAct.targets.filter(t => t.to === stEdit.to)[0] : null
      const stChoices = stTarget ? (stTarget.endingChoices || []) : ((stAct && stAct.endingChoices) || [])
      const stKinds = stChoices.map(c => c.value)
      // 「改收尾方式」的必填在**目标动作**上（correct-ending 自己没有 requires/fillable），
      // 所以字段与「先去回报」都按 base = 目标 ?? 当前动作取。
      const stBase = stTarget || stAct
      const stFieldPaths = stBase ? ((stBase.requires || []).concat(stBase.fillable || [])) : []
      const stMustAll = stBase ? (stBase.mustExist || []) : []
      // `mustExist` 是「必须已存在」而不是「必须现在填」。命中真实 case 的单一律带上
      // `feedback.outcome`，但 diagnose 给 fix 时已经写过 pending——按字段存在性判，才不会
      // 把「已回报过的命中单」也拦成「先去回报」。
      const stMust = stMustAll.filter(f => {
        if (f === 'feedback.outcome') return !(st && st.feedback && st.feedback.outcome)
        return true
      })
      const editableFields = stFieldPaths.filter(f => /^(summary|severity|fix_emitted)$/.test(f))
      const caps = (typeof CAPS_CACHE === 'object') ? CAPS_CACHE : null
      // 没有能力位（投影失败/旧 host）时按不可写处理：宁可给复制命令，也不要在提交后才撞 E_PERM。
      const canWrite = !!caps && caps.canWrite !== false
      const fieldVal = (f) => {
        const v = (stEdit.fields || {})[f]
        if (v !== undefined) return v
        if (f === 'summary') return (st && st.summary) || ''
        if (f === 'severity') return (st && st.severity) || ''
        if (f === 'fix_emitted') return (st && st.fixEmitted === true) ? 'true' : (st && st.fixEmitted === false) ? 'false' : ''
        return ''
      }
      const setField = (f, v) => setStEdit(x => ({ ...x, fields: { ...(x.fields || {}), [f]: v } }))
      const buildPayload = () => {
        const p = {}
        if (stEdit.to) p.to = stEdit.to
        if (stEdit.kind) p['ending.kind'] = stEdit.kind
        if (stEdit.kind === 'handed_off' && stEdit.handed) p['ending.handed_to'] = stEdit.handed
        if (stEdit.kind === 'duplicate' && stEdit.dup) p['ending.duplicate_of'] = stEdit.dup
        if (stEdit.kind === 'workaround' && stEdit.note) p['ending.note'] = stEdit.note
        for (const f of editableFields) {
          const v = fieldVal(f)
          if (v !== '') p[f] = (f === 'fix_emitted') ? (v === 'true') : v
        }
        return p
      }
      const sq = (v) => "'" + String(v).replace(/'/g, "'\\''") + "'"
      const validateState = () => {
        if (!stAct) return { msg: '先选一个结局' }
        if (stKinds.length > 1 && !stEdit.kind) return { msg: '先选收尾方式', field: 'kind' }
        if (stEdit.kind === 'handed_off' && !String(stEdit.handed || '').trim()) return { msg: '需要填「转交给」', field: 'handed' }
        if (stEdit.kind === 'duplicate' && !String(stEdit.dup || '').trim()) return { msg: '需要填「已有单」', field: 'dup' }
        if (stEdit.kind === 'workaround' && !String(stEdit.note || '').trim()) return { msg: '需要填「收尾说明」：规避措施与还缺的证据', field: 'note' }
        if (stMust.length) return { msg: '这单命中了案例：先在「回报结果」里记一条现场结果，再收尾' }
        if (stRisky && !stEdit.riskAck) return { msg: '先勾选「我已了解后果」，再写入', field: 'riskAck' }
        const missing = editableFields.filter(f => !String(fieldVal(f)).trim())
        if (missing.length) return { msg: '还需要填：' + missing.map(f => ({ summary: '问题背景', severity: '严重级', fix_emitted: '是否给出了可执行的修复' }[f] || f)).join('、'), field: missing[0] }
        return null
      }
      // 兜底命令：**一行、与 shell 无关**。payload 用 base64 单行传（`--payload-base64=`）：
      // 不拼引号、不用 here-doc、不落临时文件，bash / zsh / PowerShell 5.1 / cmd.exe 都能原样粘。
      // 旧版按 shell 分两套写法，选错那套就是 ParserError；Windows 上默认那套还是错的
      // （`cd <仓库根目录>` 里的 `<` 在 PowerShell 是保留符，`<<'JSON'` 是 bash 专有）。
      // 唯一与平台有关的是解释器名（见 pythonOf）。位置（仓库根目录）用一句话说明，不写进命令。
      // `--expect-sha256` 只在拿到内容哈希时才拼进命令。以前回退成字面量 `<sha256>`，而 `<` 在
      // PowerShell 里是保留符——「兜底命令本身又跑不起来」正是这次要修的那类错。
      const casHead = (state, extra) => (extra ? extra + ' ' : '') + '--json'
        + ((state && state.contentSha256) ? ' --expect-sha256 ' + String(state.contentSha256) : '')
      const payloadCmd = (argsHead, body) => pythonOf() + ' scripts/trace_transition.py ' + s.sessionId
        + ' ' + argsHead + ' --payload-base64=' + b64json(body)
      // 复制结果就地反馈：按钮文字变「已复制 ✓」2 秒；失败给一行红字。走注入的 timer
      // （动态客户端包里没有全局 setTimeout），报告面板那一组按钮共用同一套。
      const flashCopied = (which, ok) => {
        setStEdit(v => ({ ...v, copied: ok ? which : '', copyErr: ok ? '' : which }))
        if (timer && typeof timer.timeout === 'function') {
          timer.timeout(() => setStEdit(v => (v.copied === which || v.copyErr === which) ? { ...v, copied: '', copyErr: '' } : v), 2000)
        }
      }
      const flashRpCopied = (which, ok) => {
        setRpEdit(v => ({ ...v, copied: ok ? which : '', copyErr: ok ? '' : which }))
        if (timer && typeof timer.timeout === 'function') {
          timer.timeout(() => setRpEdit(v => (v.copied === which || v.copyErr === which) ? { ...v, copied: '', copyErr: '' } : v), 2000)
        }
      }
      const manualCmd = () => {
        const p = buildPayload()
        const body = {}
        if (stAct && stAct.id === 'reopen') body.reopen = true
        else if (stAct && (stAct.id === 'correct-ending' || stAct.id === 'backfill-ending')) {
          if (stAct.id === 'correct-ending' && p.to) body.to = p.to
          if (p['ending.kind']) body.kind = p['ending.kind']
        } else if (stAct) {
          body.to = stAct.id.replace('close-', '')
          if (p['ending.kind']) body.kind = p['ending.kind']
          body.stop_reason = 'closed_by_user'
        }
        if (p['ending.handed_to']) body.handed_to = p['ending.handed_to']
        if (p['ending.duplicate_of']) body.duplicate_of = p['ending.duplicate_of']
        if (p['ending.note']) body.note = p['ending.note']
        for (const k of ['summary', 'severity', 'fix_emitted']) if (p[k] !== undefined) body[k] = p[k]
        return payloadCmd(casHead(st), body)
      }
      // 任何失败（无写权限、无主检出、脚本报错、RPC 不通）都给这一段，用户复制到仓库根目录运行即可。
      // 「交给 agent」的兜底：同一段命令包成一句可直接粘进对话的话。agent 执行的也是
      // 同一个脚本，校验/留痕/权限判断一样，不是绕过校验的旁路。
      const agentPrompt = (cmd) => '请执行下面这条命令，并把输出贴回给我（在仓库根目录运行；执行完点一下面板的刷新）：\n' + cmd

      const submitState = () => {
        if (!stAct || stEdit.busy || stEdit.done) return
        const invalid = validateState()
        if (invalid) {
          setStEdit(v => ({ ...v, msg: invalid.msg, errField: invalid.field || '' }))
          if (invalid.field) {
            const id = invalid.field === 'handed' ? 'sleu-f-handed' : invalid.field === 'dup' ? 'sleu-f-dup'
              : invalid.field === 'riskAck' ? 'sleu-risk-ack' : 'sleu-f-' + invalid.field
            const el = document.getElementById(id); if (el && el.focus) el.focus()
          }
          return
        }
        if (!canWrite) {
          if (caps && caps.reasonCode === 'E_NO_ROOT') {
            setStEdit(v => ({ ...v, msg: '解析不到主检出：请在主检出的面板里打开这一单再写' }))
            return
          }
          copyText(manualCmd()).then(ok => flashCopied('cmd', ok))
          return
        }
        setStEdit(v => ({ ...v, busy: true, msg: '写入中…' }))
        host.call('ascend-trace-transition', {
          sessionId: s.sessionId, action: stAct.id, payload: buildPayload(),
          expectSha256: (st && st.contentSha256) || '',
        }).then(r => {
          if (r && r.ok) {
            const lbl = (x) => {
              const one = (VOCAB_CACHE && Array.isArray(VOCAB_CACHE.statuses)) ? VOCAB_CACHE.statuses.filter(y => y.value === x)[0] : null
              return one ? one.label : String(x || '')
            }
            // 刷新是异步的：先写「正在刷新」，不把没发生的事写成已发生。
            LAST_CHANGE = {
              sessionId: s.sessionId, from: r.from, to: r.to,
              fromLabel: lbl(r.from), toLabel: lbl(r.to),
              sha: (r.current && r.current.sha256) || '',
            }
            setStEdit(v => ({ ...v, busy: false, done: true, msg: '已记录：' + lbl(r.from) + ' → ' + lbl(r.to) + '，正在刷新列表…' }))
            if (typeof onRebuilt === 'function') onRebuilt()
          } else {
            const code = r && r.code
            if (code === 'E_PERM' && caps && caps.reasonCode !== 'E_NO_ROOT') {
              // 写不进去就把同一行命令复制走，结果就地反馈（不再往步骤 3 塞一句人可能看不见的话）
              copyText(manualCmd()).then(ok => { setStEdit(v => ({ ...v, busy: false })); flashCopied('cmd', ok) })
              return
            }
            setStEdit(v => ({ ...v, busy: false, msg: '失败：' + String((r && (r.message || code)) || '未知错误')
              + (code === 'E_STATE_CHANGED' ? '；这一单刚被改过，点刷新查看当前状态' : '') }))
          }
        }).catch(e => setStEdit(v => ({ ...v, busy: false, msg: '失败：' + String(e && e.message || e) })))
      }
      const submitReport = () => {
        if (!st || rpEdit.busy) return
        setRpEdit(v => ({ ...v, busy: true, msg: '写入中…' }))
        host.call('ascend-trace-transition', {
          sessionId: s.sessionId, action: 'report',
          payload: { report_source: rpEdit.source, report_result: rpEdit.result, report_note: rpEdit.note },
          expectSha256: (st && st.contentSha256) || '',
        }).then(r => {
          if (r && r.ok) {
            setRpEdit(v => ({ ...v, busy: false, msg: '已记录回报' }))
            if (typeof onRebuilt === 'function') onRebuilt()
          } else setRpEdit(v => ({ ...v, busy: false, msg: '失败：' + String((r && (r.message || r.code)) || '未知错误') }))
        }).catch(e => setRpEdit(v => ({ ...v, busy: false, msg: '失败：' + String(e && e.message || e) })))
      }
      const reportCmd = () => {
        const body = { report_source: rpEdit.source, report_result: rpEdit.result }
        if (rpEdit.note) body.report_note = rpEdit.note
        return payloadCmd(casHead(st, '--field report'), body)
      }
      const reviewInstruction = () => {
        const latest = (st && Array.isArray(st.reports) && st.reports.length) ? st.reports[st.reports.length - 1] : null
        const base = 'python3 scripts/trace_transition.py ' + s.sessionId + ' --field review --by agent '
        return '这一单的现场回报说「换别的方法解决了」，与报告里的根因/修复对不上。'
          + '读证据后判 report_revision（只修订报告描述）、case_error（判知识条目错）或 execution_error（判执行错），'
          + '再跑 ' + base + '--verdict <verdict> --review-note "<一句依据>"。report_revision 据此修订报告；只落 verdict，不改 status、知识库或 skill。\n'
          + '依据：trace ' + s.sessionId + '，报告 ' + ((st && st.reportFile) || '未记录')
          + '，现场原话：' + ((latest && latest.note) || '（未填写）')
      }
      // 样式对象必须先声明：`reportPanel` 下面的 React.createElement 是渲染期立即求值的，
      // 一旦这一单是「已定位 / 已转交」就走了这个分支，声明若在其后就是暂时性死区
      // （ReferenceError），整张卡片渲染抛错、诊断 tab 一片空白。
      const inputStyle = { font: 'inherit', fontSize: 'var(--t-sm)', padding: '4px 6px', borderRadius: 'var(--r-sm)', border: '1px solid var(--hair)', background: T.bg }
      const reportPanel = (st && (s.status === 'resolved' || s.status === 'escalated')) ? React.createElement('div', { id: 'sleu-report-editor', className: 'sleu-menu-panel', style: { display: menuOpen === 'report' ? 'flex' : 'none', flexDirection: 'column', alignItems: 'stretch', gap: 6, marginTop: 8, padding: '8px 10px', border: '1px solid var(--hair)', borderRadius: 'var(--r-md)', background: T.bg2 } },
        React.createElement('div', { style: { fontSize: 'var(--t-tiny)', color: T.text2 } },
          '现场验证来源会写入反馈结果；厂商答复只记录、不算现场解决率。'),
        React.createElement('div', { style: { display: 'flex', gap: 8, flexWrap: 'wrap' } },
          React.createElement('label', { style: { fontSize: 'var(--t-tiny)', color: T.text2, display: 'flex', flexDirection: 'column', gap: 4 } }, '来源',
            React.createElement('select', { 'aria-label': '回报来源', value: rpEdit.source, onChange: e => setRpEdit(v => ({ ...v, source: e.target.value })), style: inputStyle },
              ((VOCAB_CACHE && VOCAB_CACHE.reportSources) || [{ value: 'field', label: '现场验证' }, { value: 'vendor', label: '厂商答复' }]).map(o => React.createElement('option', { key: o.value, value: o.value }, o.label || o.value)))),
          React.createElement('label', { style: { fontSize: 'var(--t-tiny)', color: T.text2, display: 'flex', flexDirection: 'column', gap: 4 } }, '结果',
            React.createElement('select', { 'aria-label': '回报结果', value: rpEdit.result, onChange: e => setRpEdit(v => ({ ...v, result: e.target.value })), style: inputStyle },
              ((VOCAB_CACHE && VOCAB_CACHE.reportResults) || []).map(o => React.createElement('option', { key: o.value, value: o.value }, o.label || o.value)))),
          React.createElement('label', { style: { fontSize: 'var(--t-tiny)', color: T.text2, display: 'flex', flexDirection: 'column', gap: 4, flex: 1, minWidth: 220 } }, '一句现象（可选）',
            React.createElement('textarea', { 'aria-label': '一句现象', rows: 2, value: rpEdit.note, onChange: e => setRpEdit(v => ({ ...v, note: e.target.value })), style: { ...inputStyle, resize: 'vertical' } }))),
        React.createElement('div', { style: { display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' } },
          React.createElement('button', { type: 'button', onClick: submitReport, disabled: rpEdit.busy, style: rpEdit.busy ? btnGhost : btnPrimary }, rpEdit.busy ? '写入中…' : '记录回报'),
          rpEdit.msg ? React.createElement('span', { role: rpEdit.msg.indexOf('失败') === 0 ? 'alert' : 'status', 'aria-live': 'polite', style: { fontSize: 'var(--t-tiny)', color: rpEdit.msg.indexOf('失败') === 0 ? T.error : T.text2 } }, rpEdit.msg) : null),
        // 与状态编辑器同一分层：主路径（记录回报）常驻，命令兜底收进折叠块，
        // 展开后主复制动作是「复制给 agent」，「复制命令」与命令块一起留在次级位置。
        React.createElement('details', { className: 'sleu-fold sleu-fold-compact' },
          React.createElement('summary', null,
            React.createElement('span', null, '命令兜底'),
            React.createElement('span', { style: { color: T.text2, fontWeight: 400, fontSize: 'var(--t-tiny)' } }, '没有写权限时，复制命令到终端执行')),
          React.createElement('div', { className: 'sleu-fold-body', style: { display: 'flex', flexDirection: 'column', gap: 6 } },
            React.createElement('div', { style: { display: 'flex', gap: 8, flexWrap: 'wrap' } },
              React.createElement('button', { type: 'button', 'aria-live': 'polite', onClick: () => copyText(agentPrompt(reportCmd())).then(ok => flashRpCopied('agent', ok)), style: rpEdit.copied === 'agent' ? { ...btnPrimary, padding: '1px 9px', background: T.success } : { ...btnPrimary, padding: '1px 9px' } }, rpEdit.copied === 'agent' ? '已复制 ✓' : '复制给 agent'),
              React.createElement('button', { type: 'button', 'aria-live': 'polite', onClick: () => copyText(reportCmd()).then(ok => flashRpCopied('cmd', ok)), style: rpEdit.copied === 'cmd' ? { ...btnPrimary, padding: '1px 9px', background: T.success } : { ...btnGhost, padding: '1px 9px' } }, rpEdit.copied === 'cmd' ? '已复制 ✓' : '复制命令')),
            (rpEdit.copied || rpEdit.copyErr) ? React.createElement('span', { role: rpEdit.copyErr ? 'alert' : 'status', 'aria-live': 'polite', style: { fontSize: 'var(--t-tiny)', color: rpEdit.copyErr ? T.error : T.text2 } },
              rpEdit.copyErr ? '复制失败：在仓库根目录手动选中下面的命令'
                : rpEdit.copied === 'agent' ? '已复制给 agent 的指令：粘到对话里，由它执行'
                : '已复制：在仓库根目录粘贴执行') : null,
            React.createElement('code', { style: { display: 'block', userSelect: 'all', background: T.bg, border: '1px solid var(--hair)', borderRadius: 'var(--r-sm)', padding: '4px 8px', fontSize: 'var(--t-tiny)', fontFamily: 'var(--font-mono)', whiteSpace: 'pre-wrap', color: T.text, maxHeight: 120, overflowY: 'auto' } }, reportCmd()))),
        (st.derived && st.derived.needReportReview) ? React.createElement('div', { style: { display: 'flex', flexDirection: 'column', gap: 4, borderTop: '1px solid var(--hair)', paddingTop: 6 } },
          React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, fontSize: 'var(--t-tiny)', color: T.text2 } },
            React.createElement('span', null, '报告待复核：把下面这段发给诊断对话，让它读完证据后落一条复核结论'),
            React.createElement('button', { type: 'button', onClick: () => copyText(reviewInstruction()).then(ok => setRpEdit(v => ({ ...v, msg: ok ? '已复制复核指令' : '复制失败：请手动选择下面文字' }))), style: { ...btnGhost, padding: '1px 8px' } }, '复制复核指令')),
          React.createElement('code', { style: { display: 'block', userSelect: 'all', background: T.bg, border: '1px solid var(--hair)', borderRadius: 'var(--r-sm)', padding: '4px 8px', fontSize: 'var(--t-tiny)', fontFamily: 'var(--font-mono)', whiteSpace: 'pre-wrap', color: T.text } }, reviewInstruction())) : null,
      ) : null
      // ── 状态编辑器（2026-11 重做：当前 → 选结局 → 补信息 → 确认写入）──────────────
      // 旧版把动作按钮、表单、主按钮、命令兜底平铺成一块：动作是一排外观相同的小按钮，
      // 选完以后主按钮仍叫「确认收尾」；命令兜底常驻，还带两个切换与一整段 JSON，
      // 把注意力从主路径抢走（实测编辑器高 513px，命令块占一半以上）。
      // 现在按一条线排：每个结局一张卡（名字 + 一句什么时候选它），选中后才出现它需要的字段；
      // 写入前给「当前 → 目标」预览；命令兜底收进折叠块，只有当前会话没有写权限时才默认展开。
      // 判据仍全部来自 host 投影（st.actions / requires / fillable / endingChoices），面板只排版。
      const stStatusOne = (v) => ((VOCAB_CACHE && Array.isArray(VOCAB_CACHE.statuses))
        ? VOCAB_CACHE.statuses.filter(x => x.value === v)[0] : null)
      const stStatusLabel = (v) => {
        const one = stStatusOne(v)
        const meta = statusMeta[v]
        return (one && one.label) || (meta && meta.label) || String(v || '未记录')
      }
      const stStatusChip = (v, prefix) => {
        const one = stStatusOne(v)
        const meta = statusMeta[v]
        const color = (one && one.color) || (meta && meta.color) || T.text2
        return React.createElement('span', {
          style: { display: 'inline-flex', alignItems: 'center', gap: 5, border: '1px solid ' + color, borderRadius: 'var(--r-pill)', padding: '1px 9px', fontSize: 'var(--t-tiny)', fontWeight: 600, color, whiteSpace: 'nowrap' },
        },
          React.createElement(Dot, { color, size: 7, hollow: !!(meta && meta.hollow) || v === 'unknown' }),
          (prefix || '') + stStatusLabel(v))
      }
      // 每个结局一句话：什么时候选它、写下去会发生什么。动作清单来自投影，这里只挂一句说明。
      const stActionNote = (a) => ({
        'close-resolved': '根因清楚、能给出 fix 或明确的下一步，收尾方式记「根因明确」；只有规避已验证、根因仍未定位时才选「规避已验证」，并写清规避措施与还缺的证据。',
        'close-escalated': '本地不再跟进，交给厂商、技术支持或同事；要填「转交给」。',
        'close-archived': '没有人接手这单：问题消失、环境变了不复现、与已有单重复，或没走诊断就结束；要选收尾方式。',
        'correct-ending': '把收尾方式换成另一种（例如「根因明确」改成「问题未复现」），不重开。',
        'backfill-ending': '这单当时没记收尾方式，补一条；状态不变。',
        'reopen': '退回「进行中」继续查；原来的收尾记录保留，之后可以再收尾。',
      }[a.id] || ('写入后这一单变成「' + stStatusLabel((a.to && a.to[0]) || '') + '」。'))
      const stCurStatus = String((s && s.status) || 'unknown')
      const stHasEnding = stActions.some(a => /^close-/.test(a.id))
      // 目标状态：改收尾方式取所选目标，补记只改收尾内容（状态不变），其余取动作的目标状态。
      const stAfterStatus = (() => {
        if (!stAct) return ''
        if (stAct.id === 'correct-ending') return String(stEdit.to || '')
        if (stAct.id === 'backfill-ending') return stCurStatus
        return String((stAct.to && stAct.to[0]) || '')
      })()
      // 高危动作：状态会变成「不再跟进」或退回「进行中」的，才需要多看一眼。它们改的是这单在
      // 列表与统计里的归属，不是一条记录的内容，所以视觉上与常规收尾分开，并要勾一下后果才写。
      // 判据用目标状态与当前状态比（两者都来自投影），不自带动作 id 名单：词表以后新增同类
      // 转移时这里不用跟着改；「补记收尾方式」与「改收尾方式到同一状态」都只改收尾内容，
      // 状态不变，不算高危（它们的 `to` 是三个状态的全集，不能只看集合里有 archived）。
      const stRisky = !!stAct && stAfterStatus !== stCurStatus
        && (stAfterStatus === 'archived' || stAfterStatus === 'in_progress')
      const stRiskText = !stRisky ? '' : (stAfterStatus === 'in_progress'
        ? '这单会退回「进行中」，待跟进数 +1；已记录的收尾方式与最近记录都保留。'
        : '这单会标成「' + stStatusLabel('archived') + '」并写一条收尾记录，不再出现在待跟进列表里；需要时仍可重新打开。')
      const stStepNum = { width: 17, height: 17, borderRadius: 'var(--r-pill)', background: 'var(--tint-blue)', color: 'var(--d-blue)', fontSize: 'var(--t-md2)', fontWeight: 700, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0, fontFamily: 'var(--font-mono)' }
      const stNoteStyle = { color: T.text2, fontWeight: 400, fontSize: 'var(--t-tiny)', lineHeight: 'var(--lh-base)' }
      const stFieldLabel = { display: 'flex', flexDirection: 'column', gap: 4, fontSize: 'var(--t-tiny)', color: T.text2 }
      const stSecTitle = (n, title, hint) => React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 7, fontSize: 'var(--t-sm)', fontWeight: 700 } },
        React.createElement('span', { 'aria-hidden': 'true', style: stStepNum }, n),
        React.createElement('span', null, title),
        hint ? React.createElement('span', { style: stNoteStyle }, hint) : null)
      // 结局选项：名字是按钮（可点文字正好是动作名），说明与「谨慎」标记放在按钮外——
      // 可点区域与说明分离，点名字才选；键盘与读屏也只在按钮上。
      const stOption = (a) => {
        const selected = stEdit.action === a.id
        // 「谨慎」与写入前的后果确认同源：只看这个动作会把状态带到哪，不看动作 id。
        // 改收尾方式的目标由第 2 步选，选中后若目标状态危险，后果框会出现，这里不提前标。
        const optTarget = String((a.to && a.to[0]) || '')
        const risky = a.id !== 'correct-ending' && a.id !== 'backfill-ending'
          && optTarget !== stCurStatus && (optTarget === 'archived' || optTarget === 'in_progress')
        return React.createElement('div', {
          key: a.id,
          style: { border: '1px solid ' + (selected ? T.brand : 'var(--hair)'), borderRadius: 'var(--r-sm)', background: selected ? 'var(--tint-blue)' : T.bg, padding: '6px 10px', transition: 'border-color var(--m-fast) var(--e-out), background-color var(--m-fast) var(--e-out)' },
        },
          React.createElement('div', { style: { display: 'flex', alignItems: 'baseline', gap: 8, flexWrap: 'wrap' } },
            React.createElement('span', {
              'aria-hidden': 'true',
              style: { width: 12, height: 12, borderRadius: 'var(--r-pill)', border: selected ? '4px solid ' + T.brand : '1.5px solid color-mix(in srgb, ' + T.text2 + ' 60%, transparent)', boxSizing: 'border-box', flexShrink: 0, alignSelf: 'center', transition: 'border-color var(--m-fast) var(--e-out)' },
            }),
            React.createElement('button', {
              type: 'button', 'aria-pressed': selected ? 'true' : 'false',
              onClick: () => setStEdit({ action: a.id, kind: (a.endingChoices && a.endingChoices.length === 1) ? a.endingChoices[0].value : '', to: (a.targets && a.targets[0] && a.targets[0].to) || '', handed: '', dup: '', note: '', fields: {}, msg: '', done: false, busy: false, riskAck: false }),
              style: { background: 'none', border: 'none', padding: 0, font: 'inherit', fontSize: 'var(--t-md)', fontWeight: 600, color: T.text, cursor: 'pointer', textAlign: 'left', lineHeight: 'var(--lh-tight)' },
            }, a.label),
            risky ? React.createElement('span', { style: tinyBadge('var(--d-amber)') }, '谨慎') : null,
            React.createElement('span', { style: { flex: 1, minWidth: 0, fontSize: 'var(--t-sm)', color: T.text2, lineHeight: 'var(--lh-base)' } }, stActionNote(a))))
      }
      const fieldRow = (f) => {
        const label = { summary: '问题背景', severity: '严重级', fix_emitted: '本次给出了可执行的修复' }[f] || f
        const wrap = (child) => React.createElement('label', { key: f, style: stFieldLabel }, label, child)
        if (f === 'summary') return wrap(React.createElement('textarea', { id: 'sleu-f-' + f, 'aria-label': label, 'aria-invalid': stEdit.errField === f ? 'true' : 'false', 'aria-describedby': 'sleu-state-msg', value: fieldVal(f), rows: 2, onChange: e => setField(f, e.target.value), style: { ...inputStyle, minWidth: 320, resize: 'vertical' } }))
        if (f === 'severity') return wrap(React.createElement('select', { id: 'sleu-f-' + f, 'aria-label': label, 'aria-invalid': stEdit.errField === f ? 'true' : 'false', 'aria-describedby': 'sleu-state-msg', value: fieldVal(f), onChange: e => setField(f, e.target.value), style: inputStyle },
          React.createElement('option', { value: '' }, '请选择'),
          ((VOCAB_CACHE && VOCAB_CACHE.severities) || []).map(o => React.createElement('option', { key: o.value, value: o.value }, o.label || o.value))))
        return wrap(React.createElement('select', { id: 'sleu-f-' + f, 'aria-label': label, 'aria-invalid': stEdit.errField === f ? 'true' : 'false', 'aria-describedby': 'sleu-state-msg', value: fieldVal(f), onChange: e => setField(f, e.target.value), style: inputStyle },
          React.createElement('option', { value: '' }, '请选择'),
          React.createElement('option', { value: 'true' }, '是'),
          React.createElement('option', { value: 'false' }, '否')))
      }
      // 补信息：只渲染所选结局真正要填的字段（候选全部来自投影的 targets / endingChoices /
      // requires / fillable）。旧版同屏铺出摘要、严重级、是否给出修复与收尾方式，读者不知道
      // 哪些是这一步必须填的。
      const stFormRows = (() => {
        if (!stAct) return []
        const rows = []
        if (stAct.targets && stAct.targets.length) rows.push(React.createElement('label', { key: 'to', style: stFieldLabel }, '换成哪种收尾',
          React.createElement('select', {
            'aria-label': '换成哪种收尾', value: stEdit.to, style: inputStyle,
            onChange: e => {
              const t = stAct.targets.filter(x => x.to === e.target.value)[0]
              setStEdit(v => ({ ...v, to: e.target.value, fields: {}, msg: '', riskAck: false, kind: (t && t.endingChoices && t.endingChoices.length === 1) ? t.endingChoices[0].value : '' }))
            },
          }, stAct.targets.map(t => React.createElement('option', { key: t.to, value: t.to }, t.label)))))
        if (stKinds.length > 1) rows.push(React.createElement('label', { key: 'kind', style: stFieldLabel }, '收尾方式',
          React.createElement('select', { id: 'sleu-f-kind', 'aria-label': '收尾方式', 'aria-invalid': stEdit.errField === 'kind' ? 'true' : 'false', 'aria-describedby': 'sleu-state-msg', value: stEdit.kind, style: inputStyle, onChange: e => setStEdit(v => ({ ...v, kind: e.target.value })) },
            React.createElement('option', { value: '' }, '请选择'),
            stChoices.map(c => React.createElement('option', { key: c.value, value: c.value }, c.label)))))
        if (stEdit.kind === 'handed_off') rows.push(React.createElement('label', { key: 'handed', style: stFieldLabel }, '转交给',
          React.createElement('input', { id: 'sleu-f-handed', 'aria-label': '转交给', 'aria-invalid': stEdit.errField === 'handed' ? 'true' : 'false', 'aria-describedby': 'sleu-state-msg', placeholder: '名字 · 团队 / issue 号', value: stEdit.handed, onChange: e => setStEdit(v => ({ ...v, handed: e.target.value })), style: { ...inputStyle, minWidth: 200 } })))
        if (stEdit.kind === 'workaround') rows.push(React.createElement('label', { key: 'note', style: stFieldLabel }, '收尾说明',
          React.createElement('textarea', { id: 'sleu-f-note', 'aria-label': '收尾说明', 'aria-invalid': stEdit.errField === 'note' ? 'true' : 'false', 'aria-describedby': 'sleu-state-msg', placeholder: '规避措施（关了哪个功能 / 回退到哪个版本）与还缺的证据', value: stEdit.note || '', rows: 2, onChange: e => setStEdit(v => ({ ...v, note: e.target.value })), style: { ...inputStyle, minWidth: 320, resize: 'vertical' } })))
        if (stEdit.kind === 'duplicate') rows.push(React.createElement('label', { key: 'dup', style: stFieldLabel }, '已有单',
          React.createElement('input', { id: 'sleu-f-dup', 'aria-label': '已有单', 'aria-invalid': stEdit.errField === 'dup' ? 'true' : 'false', 'aria-describedby': 'sleu-state-msg', placeholder: 'VLLM-ASC-11312 或 session:<id>', value: stEdit.dup, onChange: e => setStEdit(v => ({ ...v, dup: e.target.value })), style: { ...inputStyle, minWidth: 220 } })))
        // 短选项在前、长文本框在后：读表单是从左往右、从上往下，长段落放末位不会把上面挤成窄条。
        const stFieldOrder = { severity: 1, fix_emitted: 2, summary: 3 }
        return rows.concat(editableFields.slice()
          .sort((a, b) => (stFieldOrder[a] || 9) - (stFieldOrder[b] || 9))
          .map(fieldRow))
      })()
      const stPanelBody = !st ? null : [
        // 头部：标题 + 当前状态 + 收起。当前状态在这里出现一次，预览那一次说明"会变成什么"。
        React.createElement('div', { key: 'head', style: { display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' } },
          React.createElement('span', { style: { fontSize: 'var(--t-md)', fontWeight: 700 } }, '改这一单的状态'),
          stStatusChip(stCurStatus, '当前 · '),
          React.createElement('button', { type: 'button', onClick: () => setMenuOpen(null), title: '收起状态编辑器（Esc 同样可以）', style: { ...btnGhost, padding: '2px 10px', marginLeft: 'auto' } }, '收起')),
        // ① 选结局
        React.createElement('div', { key: 'step1', style: { display: 'flex', flexDirection: 'column', gap: 6 } },
          stSecTitle('1', '选结局', stHasEnding ? '选一个，只出现该结局要填的字段' : '这一单已经收尾：下面是维护记录的动作'),
          stActions.length
            ? React.createElement('div', { role: 'group', 'aria-label': '可选的结局', style: { display: 'flex', flexDirection: 'column', gap: 6 } }, stActions.map(stOption))
            : React.createElement('div', { style: stNoteStyle }, STATE_ERROR ? ('状态读不到：' + STATE_ERROR + '（可刷新重试，或点「刷新」重读 traces/）') : '这一单当前没有可执行的动作。')),
        // 高危动作的后果与二次确认
        stRisky ? React.createElement('div', { key: 'risk', style: { display: 'flex', flexDirection: 'column', gap: 6, padding: '8px 10px', border: '1px solid color-mix(in srgb, var(--d-amber) 45%, transparent)', background: 'var(--tint-amber)', borderRadius: 'var(--r-sm)' } },
          React.createElement('div', { style: { fontSize: 'var(--t-tiny)', lineHeight: 'var(--lh-base)', color: T.text } },
            React.createElement('b', { style: { color: 'var(--d-amber)' } }, '后果'), '　', stRiskText),
          React.createElement('label', { style: { display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--t-tiny)', color: T.text, cursor: 'pointer' } },
            React.createElement('input', { id: 'sleu-risk-ack', type: 'checkbox', checked: !!stEdit.riskAck, 'aria-describedby': 'sleu-state-msg', onChange: e => setStEdit(v => ({ ...v, riskAck: e.target.checked })) }),
            '我已了解后果')) : null,
        // ② 补信息
        React.createElement('div', { key: 'step2', style: { display: 'flex', flexDirection: 'column', gap: 6 } },
          stSecTitle('2', '补信息', stFormRows.length ? '只出现这个结局要填的字段' : '这一步没有要填的内容'),
          stFormRows.length
            ? React.createElement('div', { style: { display: 'flex', flexWrap: 'wrap', gap: 10 } }, stFormRows)
            : React.createElement('div', { style: stNoteStyle }, '确认后只改状态，不写其它字段。'),
          stMust.length ? React.createElement('div', { style: { fontSize: 'var(--t-tiny)', color: T.text2, lineHeight: 'var(--lh-base)' } },
            '这单命中了案例：收尾前先在「回报结果」里记一条现场结果。') : null),
        // ③ 确认写入（含「当前 → 目标」预览）
        React.createElement('div', { key: 'step3', style: { display: 'flex', flexDirection: 'column', gap: 6 } },
          stSecTitle('3', '确认写入'),
          !stAct ? React.createElement('div', { style: stNoteStyle }, '先在上面选一个结局，这里会给出「当前 → 目标」预览与确认按钮。') : null,
          stAct ? React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', padding: '6px 10px', border: '1px solid ' + T.border, borderRadius: 'var(--r-sm)', background: T.bg, fontSize: 'var(--t-sm)', fontWeight: 600 } },
            stStatusChip(stCurStatus, '当前 · '),
            React.createElement('span', { style: { color: T.text2, fontWeight: 400 } }, '→'),
            stAfterStatus
              ? stStatusChip(stAfterStatus, '目标 · ')
              : React.createElement('span', { style: { color: T.text2, fontWeight: 400 } }, '目标 · 还没选结局'),
            stAfterStatus && stAfterStatus === stCurStatus ? React.createElement('span', { style: stNoteStyle }, '（只改收尾内容，状态不变）') : null) : null,
          stAct ? React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' } },
            React.createElement('button', {
              type: 'button', onClick: submitState,
              disabled: stEdit.busy || stEdit.done,
              style: (stEdit.busy || stEdit.done) ? btnGhost : btnPrimary,
            }, stEdit.done ? '已记录' : stEdit.busy ? '写入中…' : canWrite ? (stAct.id === 'reopen' ? '确认重新打开' : stAct.id === 'correct-ending' ? '确认改收尾' : stAct.id === 'backfill-ending' ? '确认补记' : '确认收尾') : (stEdit.copied === 'cmd' ? '已复制 ✓' : '复制命令')),
            React.createElement('span', { style: stNoteStyle }, canWrite ? '经脚本校验，追加一条转移记录' : '当前会话没有写权限：点它复制命令，在终端或对话里执行'),
            stEdit.msg ? React.createElement('span', { id: 'sleu-state-msg', role: (stEdit.msg.indexOf('失败') === 0 || stEdit.msg.indexOf('复制失败') === 0) ? 'alert' : 'status', 'aria-live': 'polite', style: { fontSize: 'var(--t-tiny)', color: (stEdit.msg.indexOf('失败') === 0 || stEdit.msg.indexOf('复制失败') === 0) ? T.error : T.text2 } }, stEdit.msg) : null) : null),
        // ④ 命令兜底：与主路径分层。默认收起，只有当前会话没有写权限时默认展开（那是最短的路）。
        //    展开后只有两个复制动作，命令块只出现这一处；不再有 shell 写法开关（命令与 shell 无关）。
        !stAct ? null : React.createElement('details', { key: 'cmd', className: 'sleu-fold', open: !canWrite || undefined, style: { marginBottom: 0 } },
          React.createElement('summary', null,
            React.createElement('span', null, '命令兜底'),
            React.createElement('span', { style: { color: T.text2, fontWeight: 400, fontSize: 'var(--t-tiny)' } },
              canWrite ? '想自己在终端跑，或交给对话里的 agent 时用（同一个脚本）' : '当前会话没有写权限，确认时会复制下面这条命令')),
          React.createElement('div', { className: 'sleu-fold-body', style: { display: 'flex', flexDirection: 'column', gap: 8 } },
            React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' } },
              React.createElement('button', { type: 'button', onClick: () => copyText(agentPrompt(manualCmd())).then(ok => flashCopied('agent', ok)), style: stEdit.copied === 'agent' ? { ...btnPrimary, background: T.success } : btnPrimary }, stEdit.copied === 'agent' ? '已复制 ✓' : '复制给 agent'),
              React.createElement('button', { type: 'button', onClick: () => copyText(manualCmd()).then(ok => flashCopied('cmd', ok)), style: stEdit.copied === 'cmd' ? { ...btnPrimary, background: T.success } : btnGhost }, stEdit.copied === 'cmd' ? '已复制 ✓' : '复制命令'),
              // 不再给「写法」开关：命令是一行、与 shell 无关，PowerShell / cmd / bash 直接粘。
              // 以前要人手选，选错那套就是 ParserError（Windows 上默认那套还是错的）。
              React.createElement('span', { style: { fontSize: 'var(--t-tiny)', color: T.text2, marginLeft: 'auto' } },
                '一行命令，PowerShell / cmd / bash 都能粘（解释器：' + pythonOf() + '，没有就换成 py -3）')),
            (stEdit.copied || stEdit.copyErr) ? React.createElement('span', { role: stEdit.copyErr ? 'alert' : 'status', 'aria-live': 'polite', style: { fontSize: 'var(--t-tiny)', color: stEdit.copyErr ? T.error : T.text2 } },
              stEdit.copyErr ? '复制失败：在仓库根目录手动选中下面的命令'
                : stEdit.copied === 'agent' ? '已复制给 agent 的指令：粘到对话里，由它执行'
                : '已复制：在仓库根目录粘贴执行') : null,
            React.createElement('code', { style: { display: 'block', userSelect: 'all', background: T.bg2, border: '1px solid var(--hair)', borderRadius: 'var(--r-sm)', padding: '5px 8px', fontSize: 'var(--t-tiny)', fontFamily: 'var(--font-mono)', whiteSpace: 'pre-wrap', color: T.text, maxHeight: 140, overflowY: 'auto', lineHeight: 'var(--lh-base)' } }, manualCmd()))),
        (st.provenance && st.provenance.at) ? React.createElement('div', { key: 'prov', style: { fontSize: 'var(--t-tiny)', color: T.text2 } },
          '最近记录：' + String(st.provenance.at).slice(5, 16).replace('T', ' ')
          + (function (by) { return by ? ' · ' + by : '' }(st.provenance.source === 'import' ? (st.provenance.sourceLabel || '上一台机器') : (st.provenance.byLabel || '')))) : null,
      ]
      const stPanel = st ? React.createElement('div', { id: 'sleu-state-editor', tabIndex: -1, autoFocus: true, className: 'sleu-menu-panel',
        onKeyDown: e => { if (e.key === 'Escape') { setMenuOpen(null) } }, style: { display: menuOpen === 'state' ? 'flex' : 'none', flexDirection: 'column', alignItems: 'stretch', gap: 10, marginTop: 8, padding: '8px 12px', border: '1px solid var(--hair)', borderRadius: 'var(--r-md)', background: T.bg2 } },
        stPanelBody,
      ) : React.createElement('div', { style: { fontSize: 'var(--t-tiny)', color: T.text2 } },
        STATE_ERROR ? ('状态读不到：' + STATE_ERROR) : '状态投影还没加载（点刷新重试）。')
      // 动作区：上行是这一单的主操作（打开 / 资料 / 继续查 / 查上游），下行是记录维护
      // （改状态 / 回报 / 交接）。此前六七个按钮平铺在一行，「改状态」与「继续诊断」同权重，
      // 读者分不清哪个是下一步；旧版「改状态」还曾是卡片右上角的绝对定位按钮，压住 token
      // 列与展开箭头（被压住的两处点不到）。
      const actionArea = React.createElement('div', { style: { margin: '0 16px', padding: '10px 0 14px', borderTop: '1px solid var(--hair)' } },
        React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' } },
          navBtn,
          navErr ? React.createElement('span', { style: { color: 'var(--c-amber)', fontSize: 'var(--t-tiny)' } }, navErr) : null,
          docRow,
          resumeAction ? cmdButton(resumeAction) : null,
          upstreamAction ? cmdButton(upstreamAction) : null,
          // 锚点跟在入口旁边：点之前就知道要查的是哪一条上游单（title 里给上次外部验证的周）。
          upstreamAction && upstreamAction.anchors
            ? React.createElement('span', {
                title: '这一单命中的案例挂在这些上游单上'
                  + (upstreamAction.lastVerified ? '；上次外部验证 ' + upstreamAction.lastVerified : '；还没有外部验证记录'),
                style: { fontSize: 'var(--t-tiny)', color: T.text2, fontFamily: 'var(--font-mono)' },
              }, upstreamAction.anchors.join('、')) : null),
        // 记录维护：与主操作分开一行，入口本身也小一号。
        React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginTop: 8 } },
          React.createElement('span', { style: { fontSize: 'var(--t-tiny)', color: T.text2, fontWeight: 600 } }, '记录'),
          stActions.length ? React.createElement('button', {
            type: 'button', 'aria-label': '直接修改这一单的状态', 'aria-controls': 'sleu-state-editor',
            'aria-expanded': menuOpen === 'state' ? 'true' : 'false',
            title: '直接修改这一单的状态：经脚本校验并追加一条转移记录',
            onClick: () => setMenuOpen(menuOpen === 'state' ? null : 'state'),
            style: { ...btnGhost, padding: '2px 10px' },
          }, '改状态' + (menuOpen === 'state' ? ' ▴' : ' ▾')) : null,
          (st && (s.status === 'resolved' || s.status === 'escalated')) ? React.createElement('button', {
            type: 'button', 'aria-expanded': menuOpen === 'report' ? 'true' : 'false', 'aria-controls': 'sleu-report-editor',
            title: '记录现场或厂商回报的结果（不改变状态）',
            onClick: () => setMenuOpen(menuOpen === 'report' ? null : 'report'),
            style: { ...btnGhost, padding: '2px 10px' },
          }, '回报结果' + (menuOpen === 'report' ? ' ▴' : ' ▾')) : null,
          menuBtn('handoff', '交接包', '导出交接包到 traces/exports/，或接手另一台机器上的单')),
        // 生成的指令紧贴按钮下方：点「继续诊断 / 查上游进展」的下一眼就是可复制的 prompt。
        openedCmd ? React.createElement('div', { style: { marginTop: 8 } },
          React.createElement('div', { style: { fontSize: 'var(--t-tiny)', color: T.text2, marginBottom: 6 } },
            openedCmd.key === 'up' ? '查上游的指令（复制后粘到对话里执行；dry-run，不回写案例）' : '续接的指令（复制后粘到对话里执行）'),
          React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 6 } },
            React.createElement('code', { style: { flex: 1, minWidth: 0, userSelect: 'all', background: T.bg2, border: '1px solid var(--hair)', borderRadius: 'var(--r-sm)', padding: '5px 8px', fontSize: 'var(--t-sm)', fontFamily: 'var(--font-mono)', whiteSpace: 'pre-wrap', wordBreak: 'break-word', lineHeight: 'var(--lh-base)', color: T.text } }, openedCmd.cmd),
            React.createElement('button', { type: 'button', onClick: () => doCopy(openedCmd.cmd, openedCmd.key), style: copyFailKey === openedCmd.key ? btnRed : btnPrimary, title: '复制指令' },
              copied === openedCmd.key ? '已复制' : (copyFailKey === openedCmd.key ? '失败' : '复制')))) : null,
        // 动作组的展开区：固定在按钮行**下方**，同一时刻只有一块；按钮行本身不动。
        // 两个组都常驻 DOM、用 display 切换：不参与布局（没有位置偏移），也不占 Tab 序
        // （display:none 的元素不可聚焦）。
        React.createElement('div', { className: 'sleu-menu-panel', style: { display: menuOpen === 'handoff' ? 'flex' : 'none', alignItems: 'center', flexWrap: 'wrap', gap: 6, marginTop: 8, padding: '8px 10px', border: '1px solid var(--hair)', borderRadius: 'var(--r-md)', background: T.bg2 } },
          handoffRow),
        stPanel,
        reportPanel,
      )
      return React.createElement('div', { className: 'sleu-card', style: { background: T.bg, backgroundImage: 'var(--surf)', border: '1px solid var(--hair)', borderLeft: '3px solid ' + (meta.acc || 'var(--acc-gray)'), borderRadius: 'var(--r-lg)', marginBottom: 10 } },
        // 勾选框在整行按钮**外面**：整行是一个 button，把 checkbox 嵌进去是嵌套交互元素，
        // 键盘与事件都会打架。它只在「待升格」筛选下渲染。
        selectable ? React.createElement('label', { style: { display: 'flex', alignItems: 'center', gap: 6, padding: '8px 16px 0', fontSize: 'var(--t-sm)', color: T.text2, cursor: 'pointer' } },
          React.createElement('input', { type: 'checkbox', checked: selected, onChange: () => onToggleFile(s.file) }),
          '选中') : null,
        React.createElement('button', {
          type: 'button', 'aria-expanded': !!open, onClick: toggle, className: 'sleu-row',
          style: { width: '100%', padding: '12px 16px 0', cursor: 'pointer', border: 'none', textAlign: 'left', color: T.text, font: 'inherit' },
        },
          // 一行读完：状态 / 会话 / 框架·平台 / 事件数 / 耗时 / token / 箭头。
          // 列宽与上方的列头共用 ROW_COLS，否则表格读起来是错位的。
          React.createElement('div', { style: { display: 'grid', gridTemplateColumns: ROW_COLS, alignItems: 'center', gap: 10, width: '100%' } },
            React.createElement('span', { title: meta.label, style: { display: 'flex', alignItems: 'center', gap: 6, color: meta.color, fontSize: 'var(--t-sm)', fontWeight: 700, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' } },
              React.createElement(Dot, { color: meta.color, hollow: (s.state && s.state.displayTone) ? !!s.state.displayTone.hollow : s.status === 'unknown' }),
              meta.label),
            React.createElement('span', { className: 'sleu-mono', title: s.sessionId, style: { fontWeight: 500, fontSize: 'var(--t-tiny)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } }, s.sessionId),
            React.createElement('span', { className: 'sleu-c-fw', title: scopeLabel(s), style: { color: T.text2, fontSize: 'var(--t-tiny)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' } },
              [s.framework, s.platform].filter(Boolean).join(' · ') || deviceLabel(s) || '—'),
            React.createElement('span', { title: '用户事件 / Agent 事件', className: 'sleu-num sleu-c-events', style: { color: T.text2, fontSize: 'var(--t-tiny)', textAlign: 'right', whiteSpace: 'nowrap', minWidth: 0 } },
              s.userSteps + ' / ' + s.agentSteps),
            // 两列只读诊断窗口内的数。旧格式的明细只有本会话累计（同会话做过两单时两单一样），
            // 那种明细不显示数字——写「—」并在 title 里给重跑命令，读数才不会把两单说成一样贵。
            React.createElement('span', {
              title: costScopeTitle(s.cost, '工具调用累计耗时（诊断窗口内）'),
              className: 'sleu-num sleu-c-ms', style: { color: T.text2, fontSize: 'var(--t-tiny)', textAlign: 'right', whiteSpace: 'nowrap', minWidth: 0 } },
              (s.cost && s.cost.scope === 'window' && typeof s.cost.ms === 'number') ? msText(s.cost.ms) : '—'),
            React.createElement('span', {
              title: costScopeTitle(s.cost, '工具调用累计 token（诊断窗口内）'),
              className: 'sleu-num sleu-c-tok', style: { color: T.text2, fontSize: 'var(--t-tiny)', textAlign: 'right', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0 } },
              (s.cost && s.cost.scope === 'window' && typeof s.cost.tok === 'number') ? thousands(s.cost.tok) : '—'),
            React.createElement('span', { style: { display: 'flex', justifyContent: 'flex-end' } }, React.createElement(Chevron, { open: open })),
          ),
          // 第二行：一句"这单在查什么" + 外来标记 + 更新时间。收起态只留这些，其余细节在展开态。
          React.createElement('div', { style: { display: 'flex', alignItems: 'baseline', gap: 8, marginTop: 4, flexWrap: 'wrap', minWidth: 0 } },
            kbTag,
            // 定位并入这一行：命中时给「定位 <id>」，没命中时给一句灰字（占位串原样带上）。
            // 此前它单独占一行，而多数单都是"没有对应案例"，等于用一整行说"没有"。
            caseKindOf(s) === 'case'
              ? React.createElement('span', { className: 'sleu-mono', title: '定位到的知识库 case', style: Object.assign(tinyBadge('var(--d-green)'), { fontSize: 'var(--t-tiny)' }) }, '定位 ' + s.activeCase)
              : React.createElement('span', { style: { display: 'inline-flex', alignItems: 'baseline', gap: 5, minWidth: 0, color: T.text2, fontSize: 'var(--t-tiny)' } },
                  '没有对应案例',
                  // 占位串原样摆出（不摆，读者会以为面板漏读了字段）；解释只在 title 与 README。
                  caseKindOf(s) === 'placeholder' ? React.createElement('span', { title: 'trace 里记的定位值（不是知识库里的 case）', className: 'sleu-mono', style: { maxWidth: 140, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', opacity: 0.8 } }, s.activeCase) : null),
            // 「待沉淀」「待升格」两条待办的徽标（判据与升格闸门同源）。
            // 它们此前只有展开卡片才看得见——会话一多就成了看不见的积压。
            (LAST_CHANGE && LAST_CHANGE.sessionId === s.sessionId) ? React.createElement('span', {
              title: '这一单刚被改过：如果它的新状态不再匹配当前筛选，先留在原位，方便你确认或撤销',
              style: { display: 'inline-flex', alignItems: 'center', gap: 6, ...tinyBadge('var(--d-amber)') },
            }, '已移出当前筛选',
              React.createElement('button', { type: 'button', onClick: e => { e.stopPropagation(); undoLastChange() }, style: { ...btnGhost, padding: '0 6px', fontSize: 'var(--t-tiny)' } }, '撤销')) : null,
            (st && st.derived && st.derived.needReportReview) ? React.createElement('span', {
              title: '现场说问题解决了，但用的不是报告里的修复——报告描述可能需要修正（不是误诊）',
              style: tinyBadge('var(--d-amber)'),
            }, '报告待复核') : null,
            (st && st.derived && st.derived.lastReview && !st.derived.needReportReview) ? React.createElement('span', {
              title: '这一单的现场回报已经复核过',
              style: tinyBadge('var(--d-purple)'),
            }, '已复核') : null,
            (st && st.ending && st.ending.kind && st.ending.kind !== 'root_cause') ? React.createElement('span', {
              title: '本单的收尾方式（写入 trace 的 ending.kind）'
                + (st.ending.note ? '：' + String(st.ending.note) : ''), style: tinyBadge('var(--d-amber)'),
            }, ((VOCAB_CACHE && VOCAB_CACHE.endings) || []).reduce((acc, e2) => e2.value === st.ending.kind ? e2.label : acc, st.ending.kind)) : null,
            (st && st.provenance && st.provenance.at) ? React.createElement('span', { style: { color: T.text2, fontSize: 'var(--t-tiny)' } },
              '记录于 ' + String(st.provenance.at).slice(5, 16).replace('T', ' ') + ' · '
              + (st.provenance.source === 'import' ? (st.provenance.sourceLabel || '上一台机器') : (st.provenance.byLabel || ''))) : null,
            needSedOf(s) ? React.createElement('span', {
              title: '有 case 类沉淀候选（= 根因已形成可复用结论）、还没沉淀'
                + (isClosedOf(s) ? '' : '；诊断尚未标收尾')
                + '——在「待沉淀」筛选里可一次生成批量沉淀命令',
              style: tinyBadge('var(--d-purple)'),
            }, (isClosedOf(s) ? '已收尾 · ' : '有结论 · ') + '待沉淀') : null,
            needReviewOf(s) ? React.createElement('span', {
              title: '有报告或只有 reference / triage 候选，没有 case 类候选：根因可能还没定。'
                + '在「待复核」筛选里，读一眼报告——定了就补一条 case 候选，没定就继续查或标收尾/转上游',
              style: tinyBadge('var(--d-amber)'),
            }, '待复核') : null,
            (Number(s.producedReferenceCandidates) || 0) > 0 ? React.createElement('span', {
              title: '本单已有 ' + Number(s.producedReferenceCandidates) + ' 条先验候选由 to-reference 产出'
                + '（trace.sediment_candidates 的 status: produced）；全部产出后不再算「待复核」，明细见展开后的沉淀区',
              style: tinyBadge('var(--d-purple)'),
            }, '已产出先验词条 ' + Number(s.producedReferenceCandidates) + ' 条') : null,
            // 严重级：只有非 benign 才出徽标——benign 是常态，人人挂一个等于没有信号。
            // data-loss-risk 的语义是"先停"，不是"打补丁"，所以文案直接写动作。
            (s.severity === 'data-loss-risk')
              ? React.createElement('span', { title: '根因属数据丢失风险：先停训练/推理、保留现场、通知 owner，不在这里打补丁',
                  style: tinyBadge('var(--d-red)') }, '数据风险 · 先停') : null,
            (s.severity === 'service-affecting')
              ? React.createElement('span', { title: '修这条会中断服务或有副作用（例如需要重启）：给 fix 时要一并说明',
                  style: tinyBadge('var(--d-amber)') }, '影响服务') : null,
            // 有没有给出 fix：没给的单（等上游、只定位）与"给了规避方案"读起来是两件事。
            (s.fixEmitted === true)
              ? React.createElement('span', { title: '本次诊断给出了可执行的修复或规避方案', style: tinyBadge('var(--d-green)') }, '已给 fix') : null,
            (s.fixEmitted === false)
              ? React.createElement('span', { title: '本次诊断没有给出可执行的修复（常见于等上游修复、或只定位到根因）',
                  style: tinyBadge('var(--d-gray)') }, '未给 fix') : null,
            // 等上游：判据见 `scripts/_trace_state.py` 的 derive（这里不复述条数——判据加过一腿，
            // 复述必然漂）。收起态就能看出"这单在等上游"，而不只是「没给 fix」（后者也可是
            // "只定位到根因"）。title 给锚点与上一次外部验证，查证动作在动作行的「查上游」。
            // 颜色按角色取灰（`dsh-plugins/README.md` 的「颜色按角色分」）：它标的是"本机没有待办
            // 动作"，与「未给 fix」同档；蓝是「外来」（来源）专用，不借来标状态。
            upstreamPendingOf(s)
              ? React.createElement('span', {
                  title: '已收尾、没给出可执行修复，命中的案例带上游锚点且结论依据来自上游（'
                    + ((upstreamOf(s) || {}).anchors || []).join('、')
                    + ((upstreamOf(s) || {}).lastVerified ? '；上次外部验证 ' + upstreamOf(s).lastVerified : '；还没有外部验证记录')
                    + '）。点动作行的「查上游」生成查证指令，判上游有没有结论（不改本机状态）',
                  style: tinyBadge('var(--d-gray)'),
                }, '等上游') : null,
            // fix 验证结果（现场回报）：pending 由「等回报」那条承载，这里只标已有结论的三种。
            (String(s.feedback || '') === 'resolved')
              ? React.createElement('span', { title: '工程师回报：这个 fix 在自己的环境里生效了', style: tinyBadge('var(--d-green)') }, 'fix 已验证') : null,
            (String(s.feedback || '') === 'not_resolved')
              ? React.createElement('span', { title: '工程师回报：fix 应用后没解决问题——按误诊归因处理', style: tinyBadge('var(--d-red)') }, 'fix 未生效') : null,
            (String(s.feedback || '') === 'partial')
              ? React.createElement('span', { title: '工程师回报：症状缓解但没根治', style: tinyBadge('var(--d-amber)') }, '部分生效') : null,
            isSkeletonOf(s) ? React.createElement('span', {
              title: '这条记录里没有任何内容：没有一轮对话、没有背景、没有报告，也没有沉淀候选。'
                + '要么补一次诊断，要么直接标「不跟了」',
              style: tinyBadge('var(--d-gray)'),
            }, '空记录') : null,
            needPromoteOf(s) ? React.createElement('span', { title: '草稿已交到 inbox，但来源诊断还没收尾——升格前的检查会拦；在「已交草稿」筛选里可勾选后批量标收尾', style: tinyBadge('var(--d-amber)') }, '未收尾 · 待升格') : null,
            (isSubmittedOf(s) && !needPromoteOf(s)) ? React.createElement('span', { title: '草稿已交到 inbox，等知识整理排期升格；没有卡住的地方', style: tinyBadge('var(--d-purple)') }, '已交草稿 · 等整理') : null,
            // 外来单（从另一台机器接手来的）：标在收起来的卡片上，因为"这单不是本机开的"
            // 会影响怎么读它的状态——比如知识库版本不一致时，候选集可能与 trace 记的对不上。
            // 依据是 traces/handoff/<sid>.yaml（import_trace.py 落位时留档）；host 读不到就不给这个标记。
            s.handoff ? React.createElement('span', {
              style: tinyBadge('var(--d-blue)'),
              title: '这一单是从另一台机器接手来的（traces/handoff/' + s.sessionId + '.yaml）：'
                + '来源主机 ' + (s.handoff.host || '未记')
                + ' · 交接意图 ' + (HANDOFF_INTENT_LABEL[s.handoff.intent] || '未记')
                + (s.handoff.importedAt ? ' · 接手于 ' + String(s.handoff.importedAt).slice(0, 19).replace('T', ' ') : '')
                + (s.handoff.renamedFrom ? ' · 本机已有同名单，落位时改名为 ' + s.sessionId : '')
                + (s.handoff.kbRevMatch === false ? ' · 接手时本机知识库版本与上家不一致' : '')
                + (s.handoff.needs ? ' · 上家留了 ' + s.handoff.needs + ' 条待补材料' : ''),
            }, '外来 · ' + (s.handoff.host ? String(s.handoff.host).split('.')[0] : '别机')) : null,
            (s.createdAt || rel) ? React.createElement('span', { style: { marginLeft: 'auto', display: 'flex', gap: 8, color: T.text2, fontSize: 'var(--t-tiny)', whiteSpace: 'nowrap' } },
              s.createdAt ? React.createElement('span', { title: '诊断开始：' + (fmtTimeFull(s.createdAt) || s.createdAt) }, '开始 ' + fmtTime(s.createdAt)) : null,
              rel ? React.createElement('span', { title: s.updatedAt ? '最后更新：' + (fmtTimeFull(s.updatedAt) || s.updatedAt) : null }, '更新 ' + rel) : null,
            ) : null,
          ),
          // 副行：**收起态显示"这单在查什么"**——取 trace 的本次诊断摘要段（host 带的 summarySnippet）。
          // 旧版显示"最后一步 · Agent" + 最后一个事件的 output，读者看不懂：最后一个事件常常是
          // 产出报告 / 续接 / 回报这类**记录维护**动作（实测反馈："最后一步……让人看不懂也觉得很奇怪"），
          // 它回答的是"记录被改了什么"，不是"这单在查什么"。没有背景段才退回最后一个事件的输出。
          React.createElement('div', { style: { color: T.text2, fontSize: 'var(--t-sm)', marginTop: 4, lineHeight: 'var(--lh-base)', display: 'flex', gap: 6, alignItems: 'baseline', minWidth: 0 } },
            !open && (s.summarySnippet || s.lastOutput)
              ? React.createElement(React.Fragment, null,
                  React.createElement('span', { style: { color: T.text2, flexShrink: 0 } }, s.summarySnippet ? '背景' : '末条记录'),
                  React.createElement('span', { title: s.summarySnippet || s.lastOutput, style: { color: T.text, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0 } }, s.summarySnippet || s.lastOutput),
                )
              : React.createElement('span', null, scopeLabel(s) || '—'),
          ),
          (s.excludedCount || s.sedimentCandidates)
            ? React.createElement('div', { style: { color: T.text2, fontSize: 'var(--t-tiny)', marginTop: 3, display: 'flex', gap: 12, flexWrap: 'wrap' } },
                s.excludedCount ? React.createElement('span', null, '排除 ' + s.excludedCount + ' 条') : null,
                s.sedimentCandidates ? React.createElement('span', null, '沉淀建议 ' + s.sedimentCandidates + ' 条') : null)
            : null,
          // 步数由同一份解析结果算出：解析少了就得说，否则"1 用户输入"看起来像这单只有一步。
          s.parseAnomaly ? React.createElement('div', { style: { color: T.warn, fontSize: 'var(--t-md)', marginTop: 4, display: 'flex', alignItems: 'center', gap: 6 } },
            React.createElement(Dot, { color: T.warn }),
            anomalyText(s.parseAnomaly)) : null,
          // 两条轴的**话术分开**：有可应用 fix 才叫"结果待回报"；没命中 case 的单等的是材料，
          // 而"等什么"trace 里已经写着（最近一条 `evidence.missing`，退到 `last_action`）——
          // 直接把它显示出来，读者不用展开轨迹去猜。这一类用中性色：它不是债。
          fbKindOf(s) === 'case' ? React.createElement('div', { style: { color: T.warn, fontSize: 'var(--t-md)', marginTop: 4, display: 'flex', alignItems: 'center', gap: 6 } },
            React.createElement(Dot, { color: T.warn }),
            '结果待回报：' + (s.feedbackCase || (caseKindOf(s) === 'case' ? s.activeCase : '') || '命中 case') + '（下方可生成回报指令）') : null,
          (fbKindOf(s) === 'no-case' && (!s.state || !s.state.derived || s.state.derived.open !== false)) ? React.createElement('div', { style: { color: T.text2, fontSize: 'var(--t-md)', marginTop: 4, display: 'flex', alignItems: 'baseline', gap: 6 } },
            React.createElement('span', { style: { flexShrink: 0 } }, '等现场补材料：'),
            React.createElement('span', { title: s.waitingFor || '', style: { color: T.text, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0 } },
              s.waitingFor ? (s.waitingFor.length > 60 ? s.waitingFor.slice(0, 60) + '…' : s.waitingFor) : '本次诊断缺的材料（见轨迹里的「缺」标记）'),
          ) : null,
        ),
        // 收起态：指令区（报告入口 + 续接/闭环 + 交接包）就地留在表头下面——
        // 报告入口藏进展开态，读者会以为面板读不到报告（这条是实测反馈定的，不能省）。
        // 展开态：指标带横贯一行，下面是「正文 | 操作栏」两栏，指令区挪进右侧操作栏，正文更宽。
        open ? null : actionArea,
        open
          ? React.createElement('div', { className: 'sleu-open sleu-expanded' },
              React.createElement('div', { className: 'sleu-band' }, band),
              body ? React.createElement('div', { className: 'sleu-main' }, body) : null,
              React.createElement('div', { className: 'sleu-rail' },
                reportBlock,
                actionArea,
                // 会话块：这单对应哪个 harness 会话、用的是哪个知识库版本、花了多少——维护者接手时要看。
                (function () {
                  const rec = (steps && steps.record) || null
                  if (!rec) return null
                  // 键值行：短值同行右对齐；长值（会话号、版本号）改成「标签一行、原值一行」，
                  // 并在原值上断词。早先一行 `space-between` + nowrap 会在 232px 栏里把标签挤成两行，
                  // 值又被省略号截掉——两样都读不到。
                  const kv = (k, v) => {
                    const text = v === null || v === undefined || v === '' ? NOT_RECORDED : String(v)
                    const stacked = text.length > 18
                    return React.createElement('div', { style: { padding: '2px 0', fontSize: 'var(--t-tiny)', display: stacked ? 'block' : 'flex', justifyContent: 'space-between', gap: 8, alignItems: 'baseline' } },
                      React.createElement('span', { style: { color: T.text2, flexShrink: 0, whiteSpace: 'nowrap' } }, k),
                      React.createElement('span', { className: 'sleu-mono', title: text, style: { color: T.text, minWidth: 0, display: stacked ? 'block' : 'inline-block', marginTop: stacked ? 1 : 0, textAlign: stacked ? 'left' : 'right', overflowWrap: 'anywhere', wordBreak: 'break-word' } }, text))
                  }
                  return React.createElement('div', { style: { marginTop: 8, padding: '8px 10px', border: '1px solid ' + T.border, borderRadius: 'var(--r-sm)' } },
                    React.createElement('div', { style: { fontSize: 'var(--t-md2)', color: T.text2, marginBottom: 4 } }, '会话'),
                    kv('开始时间', fmtTimeFull(s.createdAt) || NOT_RECORDED),
                    kv('harness 会话', rec.harnessSession || NOT_RECORDED),
                    kv('知识库版本', rec.kbRev || NOT_RECORDED),
                    // 这两行是**整条会话**的账（成本块报的是诊断窗口内的那一份）：同会话做过两单时
                    // 两单在这里一样，是对照用的量，不是这一单的成本。
                    kv('本会话工具耗时', rec.toolTotalMs ? msText(rec.toolTotalMs) : NOT_RECORDED),
                    kv('本会话调用次数', rec.toolCallCount ? String(rec.toolCallCount) : NOT_RECORDED),
                    kv('停止原因', rec.outcome && rec.outcome.stopReason ? String(rec.outcome.stopReason) : NOT_RECORDED))
                })(),
                // 数据缺口：给维护者判断"这份记录能不能进聚合"。读者不该被它挡一屏——
                // 收成计数徽标，点开才列明细；没有缺口就整块不出现。
                (function () {
                  if (!steps) return null
                  const miss = steps.recordMissing || []
                  if (!miss.length) return null
                  return React.createElement(Fold, { title: '数据缺口 ' + miss.length + ' 项', hint: '影响这份记录能不能进聚合' }, d5NotRecorded)
                })(),
              ),
            )
          : null,
      )
        })

    function TraceView(props) {
      const sessionId = props && props.sessionId
      const [state, setState] = React.useState({ loading: true, data: null })
      const [query, setQuery] = React.useState('')
      const [queryInput, setQueryInput] = React.useState('')
      const [kbFilter, setKbFilter] = React.useState('all')
      // 待升格筛选下的多选（file → true）；批量闭环只对勾中的单生成一条命令。
      const [sel, setSel] = React.useState({})
      // 批量指令的唯一展开位（'sed' / 'close'），与卡片内指令区同一条纪律：点谁显示谁。
      const [batchCmd, setBatchCmd] = React.useState(null)
      const [batchCopied, setBatchCopied] = React.useState(null)
      const [reloadAt, setReloadAt] = React.useState(0)
      // 勾选回调做成稳定引用：配合 SessionCard 的 memo，勾一张只重渲染一张。
      const toggleSel = React.useCallback((file) => {
        setSel(prev => {
          const n = Object.assign({}, prev)
          if (n[file]) delete n[file]
          else n[file] = true
          return n
        })
      }, [])
      const [timeRange, setTimeRange] = React.useState('all')
      // 列表排序：'time' 用 host 给的顺序（按诊断开始时间倒序，见 panel-host.js 的 listTraces），
      // 'value' 见下方 valueRankOf
      const [sortBy, setSortBy] = React.useState('time')
      // 切筛选就清空勾选与展开的批量指令：勾选只在「待升格」这一屏里有意义，
      // 带着上一屏的选择去点批量闭环，最容易把没看过的单一起标掉。
      React.useEffect(() => { setSel({}); setBatchCmd(null); setBatchCopied(null) }, [kbFilter])
      React.useEffect(() => {
        let alive = true
        host.call('ascend-traces-list', { sessionId: sessionId || null })
          .then(r => { if (alive) setState({ loading: false, data: r }) })
          .catch(() => { if (alive) setState({ loading: false, data: { ok: false, error: 'Host RPC 失败' } }) })
        return () => { alive = false }
      }, [sessionId, reloadAt])

      const base = { fontFamily: 'var(--font-sans)', fontSize: 'var(--t-base)', color: T.text }
      if (state.loading) return React.createElement('div', { className: 'sleu', style: { ...base, padding: 20 } },
        React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, marginBottom: 14 } },
          React.createElement('span', { style: { width: 8, height: 16, borderRadius: 'var(--r-xs)', background: 'var(--acc-blue)', display: 'inline-block' } }),
          React.createElement('span', { className: 'sleu-title', style: { fontSize: 'var(--t-2xl)', fontWeight: 700 } }, '诊断状态')),
        React.createElement('div', { style: { display: 'flex', gap: 6, marginBottom: 12 } },
          [64, 84, 74, 84, 78, 78].map((w, i) => React.createElement('span', { key: i, className: 'sleu-skel', style: { width: w, height: 26 } }))),
        [0, 1, 2, 3].map(i => React.createElement('div', { key: 'r' + i, className: 'sleu-skel', style: { height: 46, marginBottom: 8 } })))
      const r = state.data
      if (r) { if (r.vocab) VOCAB_CACHE = r.vocab; CAPS_CACHE = r.capabilities || CAPS_CACHE; if (r.host) HOST_CACHE = r.host; STATE_ERROR = r.stateError || null }
      if (!r || !r.ok) {
        // 与诊断记录面板同一个句式：缺什么 + 下一步。旧版只有一行裸红字（`无法读取 traces/: …`），
        // 读者既不知道"这一层只读 traces/"也不知道该跑什么命令。
        return React.createElement('div', { className: 'sleu-ledger-empty', style: { ...base, color: T.error } },
          '读不到诊断记录：' + String((r && r.error) || '未知错误')
          + '。这一层只读 traces/；目录不在时先在仓库里跑一次诊断（/diagnose）后刷新。')
      }

      let sessions = r.sessions || []
      // 待跟进**三类互斥**（此前重复计数：`status: in_progress` 的定义含"结论已给但用户在跟进"，
      // 于是"已给 fix 等回报"的单同时落进旧的 nActive 与 nPending，1 单显示成 2 项待跟进）：
      //   在查     = in_progress、**没有** pending 回报、且回报不是已生效 —— 诊断还没结论（含等用户补材料）→ 续接
      //   等回报   = 有 pending 回报（不论 status）—— 已给结论/方案等着验证 → 追问结果
      //   待标收尾 = 回报已 resolved 但 status 还停在 in_progress —— 验证过了、状态没更新 → 改 status
      // 三者之和 = 面板徽章的"待跟进"数（不再有重复计入的项；三条条件互斥，见下面各自的谓词）。
      const isClosedButOpen = s => s.status === 'in_progress' && s.feedback === 'resolved'
      const isLookingOf = s => s.status === 'in_progress' && fbKindOf(s) !== 'case' && !isClosedButOpen(s)
      const isAwaitingOf = s => fbKindOf(s) === 'case'
      const nLooking = sessions.filter(isLookingOf).length
      const nAwaiting = sessions.filter(isAwaitingOf).length
      const nClose = sessions.filter(isClosedButOpen).length
      // 计数按 caseKindOf 算：占位串那一类归「无对应案例」，不该被算成"新形态待沉淀"
      const nInKb = sessions.filter(s => caseKindOf(s) === 'case' && s.activeCaseInKb).length
      const nNew = sessions.filter(s => caseKindOf(s) === 'case' && !s.activeCaseInKb).length
      // 三条状态轴各自的待办（判据见 isOpenOf / isClosedOf / needSedOf / needPromoteOf）：
      //   未收尾 = 诊断还挂着，且既没有可沉淀结论、也没有待复核材料、也不是空壳——动作是继续查；
      //   待沉淀 = 有 kind=case 的沉淀候选（根因已形成可复用结论）、还没沉淀、命中的 case 不在库里
      //            （库中已有的再沉淀只会被 groom 判 covered_by）；动作是生成沉淀命令；
      //   待复核 = 有报告或只有 reference / triage 候选、没有 case 候选——动作是读一眼报告，
      //            根因定了补一条 case 候选，没定就继续查或标收尾；
      //   空记录 = 连一轮对话都没有——它不占筛选，只在列表上挂一个「空记录」徽标；
      //   待升格 = 草稿已提交、但来源诊断还没闭环——升格闸门会拦，与"诊断收尾"是两件事。
      const nOpen = sessions.filter(needWorkOf).length
      const nReportReview = sessions.filter(x => x.state && x.state.derived && x.state.derived.needReportReview).length
      const nNeedSed = sessions.filter(needSedOf).length
      const nNeedReview = sessions.filter(needReviewOf).length
      const nSubmitted = sessions.filter(isSubmittedOf).length
      const nNeedPromote = sessions.filter(needPromoteOf).length
      // 等上游：已收尾、没给 fix、命中的案例有上游锚点。它**不进「待跟进」三数**——
      // 那三数（在查 / 等回报 / 待标收尾）都是"欠一个动作"，等上游的单不欠本机任何动作，
      // 它欠的是上游。混进去会让"3 项待跟进"里出现一单无人在追的。
      const nUpstream = sessions.filter(upstreamPendingOf).length
      const q = query.trim().toLowerCase()
      if (q) {
        sessions = sessions.filter(s =>
          (s.sessionId || '').toLowerCase().includes(q) ||
          (s.status || '').toLowerCase().includes(q) ||
          (s.framework || '').toLowerCase().includes(q) ||
          (s.platform || '').toLowerCase().includes(q) ||
          (s.category || '').toLowerCase().includes(q) ||
          (deviceLabel(s) || '').toLowerCase().includes(q) ||
          (s.activeCase || '').toLowerCase().includes(q) ||
          // 工程师的第一动作是搜症状（报错词、算子名、平台）。问题背景就是那句话，
          // 它在副行显示却搜不到时，人会读成"没有同类案例"。
          (s.summarySnippet || '').toLowerCase().includes(q) ||
          (s.waitingFor || '').toLowerCase().includes(q) ||
          (s.lastOutput || '').toLowerCase().includes(q) ||
          // 收尾与沉淀状态也要能搜：它们是列表上的一等状态，不是只写在展开卡里的一句话。
          ((isOpenOf(s) ? '未闭环 ' : '') +
           (needSedOf(s) ? '待沉淀 有结论 ' + (isClosedOf(s) ? '已闭环 已收尾' : '未收尾') + ' ' : '') +
           (needReviewOf(s) ? '待复核 ' : '') +
           (isSkeletonOf(s) ? '空记录 ' : '') +
           (isSubmittedOf(s) ? '已交草稿 已沉淀 ' + (needPromoteOf(s) ? '待升格 未收尾 ' : '等整理 ') : '') +
           (upstreamPendingOf(s) ? '等上游 上游锚点 ' + ((upstreamOf(s) || {}).anchors || []).join(' ') + ' ' : '') +
           (sedStateOf(s) === 'submitted' ? '已沉淀' : '')).includes(q)
        )
      }
      if (kbFilter === 'kb') sessions = sessions.filter(s => caseKindOf(s) === 'case' && s.activeCaseInKb)
      if (kbFilter === 'new') sessions = sessions.filter(s => caseKindOf(s) === 'case' && !s.activeCaseInKb)
      if (kbFilter === 'miss') sessions = sessions.filter(s => caseKindOf(s) !== 'case')
      if (kbFilter === 'open') sessions = sessions.filter(needWorkOf)
      if (kbFilter === 'need-review') sessions = sessions.filter(needReviewOf)
      if (kbFilter === 'running') sessions = sessions.filter(isLookingOf)
      if (kbFilter === 'awaiting') sessions = sessions.filter(isAwaitingOf)
      if (kbFilter === 'close-pending') sessions = sessions.filter(isClosedButOpen)
      if (kbFilter === 'need-sed') sessions = sessions.filter(needSedOf)
      if (kbFilter === 'need-promote') sessions = sessions.filter(isSubmittedOf)
      if (kbFilter === 'upstream') sessions = sessions.filter(upstreamPendingOf)
      if (kbFilter === 'report-review') sessions = sessions.filter(x => x.state && x.state.derived && x.state.derived.needReportReview)
      // 按诊断开始时间过滤（`created_at`）：只留窗口内的单；没记开始时间的单不猜，直接排除。
      if (timeRange !== 'all') {
        const cut = Date.now() - Number(timeRange) * 86400000
        sessions = sessions.filter(s => {
          const t = s.createdAt ? new Date(s.createdAt).getTime() : NaN
          return !isNaN(t) && t >= cut
        })
      }
      // 刚改过的那一单即使不再匹配当前筛选也先留在列表里：用户刚做完动作，行当场消失
      // 会让人以为改丢了；这一行带「已移出当前筛选 · 撤销」，下一次操作/刷新后消失。
      if (LAST_CHANGE && LAST_CHANGE.sessionId && !sessions.some(x => x.sessionId === LAST_CHANGE.sessionId)) {
        const kept = (r.sessions || []).filter(x => x.sessionId === LAST_CHANGE.sessionId)[0]
        if (kept) sessions = sessions.concat([kept])
      }
      // 「价值优先」：会话攒多以后，按时间排会把"值得先看的那几单"埋在最底下。
      // 判据（`valueRankOf` / `updatedTsOf`）放在 apply 作用域里与侧栏「诊断记录」共用一份——
      // 两处各写一份就会漂移，读者会得到两套"价值"。
      if (sortBy === 'value') {
        sessions = sessions.slice().sort((a, b) => valueRankOf(b) - valueRankOf(a) || updatedTsOf(b) - updatedTsOf(a))
      }
      // 待跟进三类见上方计数处注释（互斥）；徽章与横幅都用这三个数
      const badge = [
        (r.sessions || []).length + ' 会话',
        nInKb ? nInKb + ' 库中已有' : null,
        nNew ? nNew + ' 新形态' : null,
        nLooking ? nLooking + ' 在查' : null,
        nAwaiting ? nAwaiting + ' 等回报' : null,
        nClose ? nClose + ' 待标收尾' : null,
        nNeedSed ? nNeedSed + ' 待沉淀' : null,
        nNeedReview ? nNeedReview + ' 待复核' : null,
        nUpstream ? nUpstream + ' 等上游' : null,
        nSubmitted ? nSubmitted + ' 已交草稿' : null,
      ].filter(Boolean).join(' · ')
      // 说明放 title：这几个词只有在点开时才需要，常驻在筛选条上会把一行 chip 读成文档。
      const kbChips = [
        { id: 'all', label: '全部' },
        { id: 'kb', label: '库中已有', title: '命中的 case 已在 knowledge/ 里' },
        { id: 'new', label: '新形态', title: '命中了某个 case，但库里还没有它' },
        { id: 'miss', label: '无对应案例', title: '知识库里没有这单对应的案例（未命中）' },
        { id: 'open', label: '未收尾' + (nOpen ? ' ' + nOpen : ''), title: '诊断还挂着，且没有可沉淀结论、没有待复核材料、也不是空壳——动作是继续查' },
        { id: 'need-sed', label: '待沉淀' + (nNeedSed ? ' ' + nNeedSed : ''), title: '有 case 类沉淀候选（= 根因已形成可复用结论）、还没沉淀，且命中的 case 不在库里——按这一屏一次生成批量沉淀命令' },
        { id: 'need-review', label: '待复核' + (nNeedReview ? ' ' + nNeedReview : ''), title: '有报告或只有 reference / triage 候选，没有 case 类候选：根因可能还没定。读一眼报告，定了补一条 case 候选，没定就继续查或标收尾' },
        { id: 'need-promote', label: '已交草稿' + (nSubmitted ? ' ' + nSubmitted : ''), title: '草稿已经交到 inbox、等知识整理（含来源诊断还没收尾的那批——它们在升格前会被检查拦下）' },
        { id: 'upstream', label: '等上游' + (nUpstream ? ' ' + nUpstream : ''), title: '已收尾、没给出可执行修复，且命中案例本身依据上游结论（上游修复已合入 / 维护者确认 / 官方文档）：本机没有待办动作，缺的是上游的结论。按这一屏一次生成批量查证指令（dry-run，不回写案例）' },
        { id: 'report-review', label: '报告待复核' + (nReportReview ? ' ' + nReportReview : ''), title: '现场说「换别的方法解决了」：需要 agent 读证据后修订报告描述、或判条目错 / 执行错（不判误诊时只改报告）' },
      ]

      // 空态：先说"这一屏为什么空"，再说下一步。筛选为空与"还没有任何诊断"是两件事——
      // 前者通常是这一类已经处理完，统一写"去跑一次 diagnose"会被读成数据没生成。
      const totalSessions = (r.sessions || []).length
      const FILTER_LABEL = { all: '全部', kb: '库中已有', new: '新形态', miss: '无对应案例', open: '未收尾', running: '在查', awaiting: '等回报', 'close-pending': '待标收尾', 'need-sed': '待沉淀', 'need-review': '待复核', 'need-promote': '已交草稿', upstream: '等上游' }
      const EMPTY_HINT = {
        kb: '没有命中过知识库 case 的诊断。',
        new: '没有"命中 case、但库里还没有"的诊断。',
        miss: '没有"知识库里找不到对应案例"的诊断。',
        open: '没有需要继续查的单：还挂着的诊断都已产出结论、待复核材料，或草稿已交。',
        running: '没有还在查的单。',
        awaiting: '没有等回报的单。',
        'close-pending': '没有回报已生效、状态还没更新的单。',
        'need-sed': '没有可沉淀的单：有 case 类沉淀候选的诊断都已经沉淀过了。',
        'need-review': '没有待复核的单：有报告或 reference 候选、但还没产出 case 候选的诊断都复核过了。',
        'need-promote': '没有已交到 inbox 的草稿。做完沉淀（草稿进 inbox）后会出现在这里，等知识整理排期升格。',
        upstream: '没有在等上游的单：已收尾、没给 fix、命中案例带上游锚点且依据在上游的单都没有。判据要求这一单记过"有没有给出修复"——没记的老单不进这一屏。',
      }
      const emptyTitle = q ? '没有匹配的会话'
        : (!totalSessions ? '还没有诊断记录'
          : (timeRange !== 'all' ? '该时间范围内没有会话'
            : ('「' + (FILTER_LABEL[kbFilter] || '当前筛选') + '」下没有会话')))
      // 按投影分类的两屏（等上游 / 报告待复核）在投影读不到时必须换一句话：空列表不是
      // "这一类没有单"，是"分类本身没算出来"。旧版在这两种情形下照样说"没有…"。
      const derivedScreen = kbFilter === 'upstream' || kbFilter === 'report-review'
      const emptyHint = q ? '换个关键词，或点「全部」清掉筛选'
        : (!totalSessions ? '在对话里跑一次 /diagnose，这里就会出现会话与完整轨迹'
          : (STATE_ERROR && derivedScreen
            ? '状态投影读不到（' + STATE_ERROR + '）：这一屏按投影分类，列表为空不代表没有这类单——点「刷新」重读。'
            : (timeRange !== 'all' ? '放宽时间范围，或点「全部」清掉筛选。'
              : (EMPTY_HINT[kbFilter] || '点「全部」查看所有诊断。'))))

      // 首屏要先回答"有什么在等我"——所以计数里把**待跟进**的两项单独提出来（进行中、待回报），
      // 而不是混在一串 "N 会话 · N 库中已有 …" 里让读者自己找
      const nFollow = nLooking + nAwaiting + nClose
      // 批量入口：面板只生成指令（与单卡一致），不直接写 trace。
      //  - 待沉淀：按筛选结果一次生成 to-postmortem 批量命令（每单各成一条草稿）；
      //  - 待升格：勾选后生成一条批量闭环命令，且只允许"已解决 · fix 生效"这一种结局
      //    （多结局混批会虚高解决率：置信度只认 resolved）。
      const batchBar = (function () {
        if (kbFilter === 'need-sed') {
          const ids = sessions.map(s => s.sessionId).filter(Boolean)
          if (!ids.length) return null
          const text = '用 /to-postmortem 批量沉淀这些 session：' + ids.join('、') + '\n'
            + '先跑 python3 scripts/sediment_batch.py --json 核对分组与证据：名单外或没素材的先报原因，不一起沉淀；'
            + '每个 session 各成一条草稿（不按组合并）；来源 trace 回写 sedimented.state: submitted，'
            + '只写 sedimented 与 updated_at，不改 status、不改 feedback.outcome。'
          return React.createElement('div', { style: { marginBottom: 8, padding: '8px 10px', border: '1px solid var(--hair)', borderRadius: 'var(--r-md)', background: T.bg2 } },
            React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' } },
              React.createElement('span', { style: { fontSize: 'var(--t-sm)', color: T.text2 }, title: '范围 = 当前筛选（含搜索词）' }, '已闭环未沉淀 ' + ids.length + ' 单'),
              React.createElement('button', { type: 'button', style: batchCmd === 'sed' ? btnPurple : btnGhost, onClick: () => { setBatchCmd(batchCmd === 'sed' ? null : 'sed'); setBatchCopied(null) } },
                batchCmd === 'sed' ? '隐藏指令' : '批量沉淀这 ' + ids.length + ' 单'),
            ),
            batchCmd === 'sed' ? React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 6, marginTop: 8 } },
              React.createElement('code', { style: { flex: 1, userSelect: 'all', background: T.bg, border: '1px solid var(--hair)', borderRadius: 'var(--r-xs)', padding: '5px 8px', fontSize: 'var(--t-sm)', fontFamily: 'var(--font-mono)', color: T.text, wordBreak: 'break-word', lineHeight: 'var(--lh-base)' } }, text),
              React.createElement('button', { type: 'button', style: batchCopied === 'fail' ? btnRed : btnPurple, onClick: () => copyText(text).then(ok => setBatchCopied(ok ? 'sed' : 'fail')) },
                batchCopied === 'sed' ? '已复制' : (batchCopied === 'fail' ? '失败' : '复制')),
            ) : null,
          )
        }
        if (kbFilter === 'upstream') {
          // 等上游：按筛选结果一次生成**一条**查证指令（名单里的 case id），不是每单一条。
          // 一次全量 dry-run 也够，但那会把 100+ 条锚点全查一遍（一次 gh api 一条）；这一屏
          // 只需要查"正在等的这几单"。`--case` 可重复正是为这一条加的。
          // 指令里不带 `--apply`：写回 knowledge/ 是 tracked 改动、要走 PR，属于周批维护者的活。
          // 去重：多个 session 可能命中同一条 case（同一问题被两个人各开一单），
          // 命令里每条案例只该出现一次。
          const ids = Array.from(new Set(sessions
            .map(s => (caseKindOf(s) === 'case' && s.activeCase ? String(s.activeCase) : ''))
            .filter(Boolean)))
          if (!ids.length) return null
          const text = '查这批 case 的上游状态（只查上游，不续接、不写 trace）。'
            + '按 skills/resume-diagnosis/SKILL.md 的「只查上游」一节：先跑 python3 scripts/doctor.py --json'
            + '，再跑 python3 scripts/verify_upstream_outcomes.py '
            + ids.map(id => '--case ' + id).join(' ') + ' --dry-run --json。把结论给我，我确认后再走写回 PR，别直接改 main。'
          return React.createElement('div', { style: { marginBottom: 8, padding: '8px 10px', border: '1px solid var(--hair)', borderRadius: 'var(--r-md)', background: T.bg2 } },
            React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' } },
              React.createElement('span', { style: { fontSize: 'var(--t-sm)', color: T.text2 }, title: '范围 = 当前筛选（含搜索词）；单数与案例数不一定相等（多个 session 可能命中同一条案例）' }, '在等上游 ' + sessions.length + ' 单 · ' + ids.length + ' 条案例'),
              React.createElement('button', { type: 'button', style: batchCmd === 'up' ? btnPrimary : btnGhost, onClick: () => { setBatchCmd(batchCmd === 'up' ? null : 'up'); setBatchCopied(null) } },
                batchCmd === 'up' ? '隐藏指令' : '批量查这 ' + ids.length + ' 条案例的上游'),
            ),
            batchCmd === 'up' ? React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 6, marginTop: 8 } },
              React.createElement('code', { style: { flex: 1, userSelect: 'all', background: T.bg, border: '1px solid var(--hair)', borderRadius: 'var(--r-xs)', padding: '5px 8px', fontSize: 'var(--t-sm)', fontFamily: 'var(--font-mono)', color: T.text, wordBreak: 'break-word', lineHeight: 'var(--lh-base)' } }, text),
              React.createElement('button', { type: 'button', style: batchCopied === 'fail' ? btnRed : btnPrimary, onClick: () => copyText(text).then(ok => setBatchCopied(ok ? 'up' : 'fail')) },
                batchCopied === 'up' ? '已复制' : (batchCopied === 'fail' ? '失败' : '复制')),
            ) : null,
          )
        }
        if (kbFilter === 'need-promote') {
          // 这一屏只报现状：批量收尾会连带写反馈轴（那条轴排在下一批），本版不提供批量入口，
          // 也不再生成第二套收尾命令——否则同一张卡上会出现两套说法。逐单用卡片里的「改状态」。
          const submitted = sessions
          const list = submitted.filter(needPromoteOf)
          const drafts = (r && r.inboxDrafts) || []
          if (!submitted.length && !drafts.length) return null
          return React.createElement('div', { style: { marginBottom: 8, padding: '8px 10px', border: '1px solid var(--hair)', borderRadius: 'var(--r-md)', background: T.bg2 } },
            React.createElement('div', { style: { fontSize: 'var(--t-sm)', color: T.text2 } },
              '已交草稿 ' + submitted.length + ' 单'
              + (list.length ? '，其中 ' + list.length + ' 单来源诊断还没收尾（升格前的检查会拦）。逐单用卡片动作行里的「改状态」收尾。' : '，都不卡：等知识整理排期升格。')),
            drafts.length ? React.createElement('div', { style: { fontSize: 'var(--t-tiny)', color: T.text2, marginTop: 4 } },
              'inbox 里另有 ' + drafts.length + ' 份草稿没有对应的诊断记录（不是从某次诊断沉淀来的，或 source_session 回写漏了）：'
              + drafts.slice(0, 4).join('、') + (drafts.length > 4 ? ' 等' : '')) : null)
        }
        return null
      })()

      // 横幅上的三个数各自可点：看到「2 个等回报」的第一反应是哪些单，不该再回头找筛选。
      const followChip = (n, label, id) => React.createElement('button', {
        type: 'button', 'aria-pressed': kbFilter === id ? 'true' : 'false', onClick: () => setKbFilter(kbFilter === id ? 'all' : id),
        title: '只看这一类', style: { ...btnGhost, padding: '1px 9px', borderRadius: 'var(--r-pill)' },
      }, n + ' 个' + label)
      return React.createElement('div', { className: 'sleu', style: { ...base, padding: 20 } },
        React.createElement('div', { style: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 12, gap: 10, flexWrap: 'wrap' } },
          React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8 } },
            React.createElement('span', { style: { width: 8, height: 16, borderRadius: 'var(--r-xs)', background: 'var(--acc-blue)', display: 'inline-block' } }),
            React.createElement('span', { className: 'sleu-title', style: { fontSize: 'var(--t-2xl)', fontWeight: 700 } }, '诊断状态'),
          ),
          React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8 } },
            (r.build && r.build.drift) ? React.createElement('span', {
              title: '当前加载 v' + String(r.build.loaded_version || PANEL_VERSION)
                + '，仓库里那份已是 v' + String(r.build.repo_version)
                + '。重启 DSH 后加载新代码；重启后这一行仍在，说明加载的仍是旧版本：从插件页装的话要用同一路径重装，否则检查仓库产物是否重建（node scripts/build_panel_bundle.js）。',
              style: { fontSize: 'var(--t-sm)', color: T.text, background: 'var(--tint-amber)', border: '1px solid var(--hair)', borderRadius: 'var(--r-pill)', padding: '3px 11px' },
            }, '面板有新版 v' + String(r.build.repo_version) + '（重启后生效）') : null,
            React.createElement('button', { type: 'button', title: '重新读取 traces/——复制闭环指令去对话执行后，回来点这里', onClick: () => setReloadAt(n => n + 1), style: { ...btnGhost, padding: '3px 10px' } }, '刷新'),
            React.createElement('span', { title: badge + (typeof r.elapsedMs === 'number' ? ' · 列表耗时 ' + r.elapsedMs + ' ms（解析 ' + (r.parsed || 0) + ' 条 / 命中缓存 ' + (r.cached || 0) + ' 条' + (r.skipped ? ' / 跳过 ' + r.skipped + ' 条' : '') + '）' : ''), style: { fontSize: 'var(--t-sm)', color: T.text2, background: T.bg2, border: '1px solid var(--hair)', borderRadius: 'var(--r-pill)', padding: '3px 11px' } },
              nFollow ? (nFollow + ' 项待跟进') : ((r.sessions || []).length + ' 个会话')),
          ),
        ),
        (LAST_CHANGE && LAST_CHANGE.sessionId) ? React.createElement('div', {
          style: { display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', padding: '8px 12px', marginBottom: 10, background: 'var(--tint-amber)', border: '1px solid var(--hair)', borderRadius: 'var(--r-md)', fontSize: 'var(--t-md)', color: T.text },
        },
          React.createElement(Dot, { color: T.warn, size: 7 }),
          React.createElement('span', null, '刚记下一笔：' + (LAST_CHANGE.fromLabel || LAST_CHANGE.from) + ' → ' + (LAST_CHANGE.toLabel || LAST_CHANGE.to) + '（如果这单已不匹配当前筛选，先留在列表里）'),
          React.createElement('button', { type: 'button', onClick: () => {
            host.call('ascend-trace-transition', { sessionId: LAST_CHANGE.sessionId, action: 'reopen', payload: {}, expectSha256: LAST_CHANGE.sha })
              .then(r2 => { if (r2 && r2.ok) { LAST_CHANGE = null; setReloadAt(n => n + 1) } })
              .catch(() => {})
          }, style: { ...btnGhost, padding: '2px 10px' } }, '撤销'),
          React.createElement('button', { type: 'button', onClick: () => { LAST_CHANGE = null; setReloadAt(n => n + 1) }, style: { ...btnGhost, padding: '2px 10px' } }, '知道了'),
        ) : null,
        // 待跟进提示：只在真有的时候出现，且给"下一步做什么"。
        // 三类各自对应一个动作（续接 / 追问结果 / 改 status），所以分开说；末尾一句点明这是两条轴，
        // 免得读者把"在查"与"等回报"读成同一件事的两句话。
        nFollow ? React.createElement('div', { style: { ...rise(0), display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', padding: '8px 12px', marginBottom: 10, background: 'var(--tint-amber)', border: '1px solid var(--hair)', borderRadius: 'var(--r-md)', fontSize: 'var(--t-md)', color: T.text } },
          React.createElement(Dot, { color: T.warn, size: 7 }),
          nLooking ? followChip(nLooking, '在查', 'running') : null,
          nLooking && (nAwaiting || nClose) ? React.createElement('span', { style: { color: T.text2 } }, '·') : null,
          nAwaiting ? followChip(nAwaiting, '等回报', 'awaiting') : null,
          nAwaiting && nClose ? React.createElement('span', { style: { color: T.text2 } }, '·') : null,
          nClose ? followChip(nClose, '待标收尾', 'close-pending') : null,
          React.createElement('span', { style: { color: T.text2, marginLeft: 'auto', fontSize: 'var(--t-sm)' } },
            '在查=诊断没结论（含等现场补材料）；等回报=结论已给、fix 没验证；待标收尾=回报已生效、状态还停在进行中｜卡片里点按钮生成指令 → 复制 → 粘到对话执行'),
          React.createElement('span', { className: 'sleu-mono', title: '面板包版本：与构建它的 package.json 一致。看到的不是这个版本 = 装的还是旧包，或浏览器缓存了旧 bundle；仓库已更新时，顶部会给「面板有新版」提示', style: { color: T.text2, fontSize: 'var(--t-md2)', opacity: 0.75 } }, PANEL_VERSION),
        ) : null,
        // 工具栏（筛选 + 搜索 + 列头）**吸顶**：会话一多就得往下滚，工具与列头都不该滚走。
        // 列头进吸顶容器后，滚到任意位置都知道每列是什么（此前列头随列表一起滚掉）。
        React.createElement('div', { style: { position: 'sticky', top: 0, zIndex: 2, padding: '2px 0 8px', marginBottom: 4, background: T.bg, borderBottom: '1px solid var(--hair-strong)' } },
          React.createElement('div', { style: { display: 'flex', gap: 6, marginBottom: 8, flexWrap: 'wrap' } },
            // 从横幅切进来的三类（在查/等回报/待标收尾）不在 chip 列表里，补一个可退出的当前项，
            // 否则切进去后整行没有任何一个 aria-pressed，读者不知道现在在看哪一类。
            ['running', 'awaiting', 'close-pending'].indexOf(kbFilter) >= 0
              ? React.createElement('button', {
                  type: 'button', className: 'sleu-chip', 'aria-pressed': 'true', title: '点一下回到全部',
                  onClick: () => setKbFilter('all'),
                }, (FILTER_LABEL[kbFilter] || '当前') + ' ×')
              : null,
            kbChips.map(c => React.createElement('button', {
              key: c.id, type: 'button', title: c.title || null, 'aria-pressed': c.id === kbFilter ? 'true' : 'false',
              onClick: () => setKbFilter(c.id), className: 'sleu-chip',
            }, c.label)),
          ),
          React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' } },
            React.createElement('div', { style: { position: 'relative', flex: 1, minWidth: 0 } },
              React.createElement('span', { 'aria-hidden': 'true', style: { position: 'absolute', left: 11, top: '50%', transform: 'translateY(-50%)', width: 10, height: 10, borderRadius: 'var(--r-pill)', border: '1.5px solid ' + T.text2, display: 'block' } }),
              React.createElement('input', {
                placeholder: '搜索会话号 / 状态 / 框架 / 背景', 'aria-label': '筛选会话', value: queryInput,
                // 输入框立刻回显，过滤延后 120ms：会话多时每个按键都重排列表会掉帧。
                onChange: e => {
                  const v = e.target.value
                  setQueryInput(v)
                  if (timer && typeof timer.timeout === 'function') {
                    if (typeof queryTimerDispose === 'function') queryTimerDispose()
                    queryTimerDispose = timer.timeout(() => setQuery(v), 120)
                  } else setQuery(v)
                },
                onKeyDown: e => { if (e.key === 'Escape') { if (typeof queryTimerDispose === 'function') queryTimerDispose(); setQueryInput(''); setQuery('') } },
                title: '可搜：会话号、状态、框架、平台、类别、定位到的 case、本次诊断摘要、待沉淀 / 待复核 / 已交草稿',
                style: { width: '100%', boxSizing: 'border-box', padding: '8px 30px 8px 30px', fontSize: 'var(--t-sm)', borderRadius: 'var(--r-md)', border: '1px solid var(--hair)', background: T.bg, color: T.text, transition: 'border-color var(--m-fast) var(--e-out)' },
              }),
              query ? React.createElement('button', {
                type: 'button', 'aria-label': '清空搜索', onClick: () => { if (typeof queryTimerDispose === 'function') queryTimerDispose(); setQueryInput(''); setQuery('') },
                style: { position: 'absolute', right: 6, top: '50%', transform: 'translateY(-50%)', border: 'none', background: 'transparent', color: T.text2, cursor: 'pointer', fontSize: 'var(--t-md)', lineHeight: 1, padding: '4px 6px' },
              }, '×') : null,
            ),
            React.createElement('span', { style: { color: T.text2, fontSize: 'var(--t-tiny)', whiteSpace: 'nowrap' } },
              q ? (sessions.length + ' / ' + totalSessions + ' 单') : (totalSessions + ' 单')),
            React.createElement('select', {
              value: timeRange, 'aria-label': '按诊断开始时间筛选',
              title: '按诊断开始时间（created_at）筛选',
              onChange: e => setTimeRange(e.target.value),
              style: { padding: '7px 8px', fontSize: 'var(--t-tiny)', borderRadius: 'var(--r-md)', border: '1px solid var(--hair)', background: T.bg, color: T.text, cursor: 'pointer' },
            }, [['all', '全部时间'], ['7', '近 7 天'], ['30', '近 30 天'], ['90', '近 90 天']].map(p => React.createElement('option', { key: p[0], value: p[0] }, p[1]))),
            // 排序与时间筛选并排：两个都是"这一屏看什么"的开关，分开摆会被当成两套设置。
            React.createElement('select', {
              value: sortBy, 'aria-label': '会话排序',
              title: '按时间 = 按诊断开始时间（created_at）倒序（默认）；按价值 = ' + VALUE_ORDER_TEXT,
              onChange: e => setSortBy(e.target.value),
              style: { padding: '7px 8px', fontSize: 'var(--t-tiny)', borderRadius: 'var(--r-md)', border: '1px solid var(--hair)', background: T.bg, color: T.text, cursor: 'pointer' },
            }, [['time', '排序：按时间'], ['value', '排序：按价值']].map(p => React.createElement('option', { key: p[0], value: p[0] }, p[1]))),
          ),
          batchBar,
          sessions.length ? React.createElement('div', { style: { display: 'grid', gridTemplateColumns: ROW_COLS, gap: 10, padding: '8px 16px 4px', marginTop: 4 } },
            ['状态', '会话', '框架 · 平台', '事件', '耗时', 'token', ''].map((h, i) =>
              React.createElement('span', {
                key: i,
                className: ['', '', 'sleu-c-fw', 'sleu-c-events', 'sleu-c-ms', 'sleu-c-tok', ''][i],
                title: i === 3 ? '斜杠左边是用户贴材料的条数，右边是 Agent 记录动作的条数' : (i === 5 ? '工具调用累计 token' : null),
                style: { fontSize: 'var(--t-tiny)', color: T.text2,
                         textAlign: (i >= 3 && i <= 5) ? 'right' : 'left', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' },
              }, h))) : null,
        ),
        sessions.length > 20 ? React.createElement('button', {
          type: 'button', className: 'sleu-fab', title: '回到顶部（会话较多）', 'aria-label': '回到顶部',
          onClick: () => {
            const behavior = REDUCED ? 'auto' : 'smooth'
            // 面板的滚动容器可能是祖先节点而不是 window —— 从触发元素往上找第一个可滚的祖先
            try {
              const el = (typeof document !== 'undefined' && document.activeElement) || null
              let node = el
              while (node && node !== document.body) {
                const ov = getComputedStyle(node).overflowY
                if ((ov === 'auto' || ov === 'scroll') && node.scrollHeight > node.clientHeight + 4) {
                  node.scrollTo({ top: 0, behavior: behavior }); return
                }
                node = node.parentElement
              }
              if (typeof window !== 'undefined' && window.scrollTo) window.scrollTo({ top: 0, behavior: behavior })
            } catch (e) { /* 滚动不可用时静默（按钮本身无副作用） */ }
          },
        }, '↑') : null,
        sessions.length === 0
          ? React.createElement('div', { style: { color: T.text2, padding: '32px 16px', textAlign: 'center', fontSize: 'var(--t-md)', lineHeight: 'var(--lh-prose)' } },
              React.createElement('div', { style: { fontSize: 'var(--t-lg)', fontWeight: 600, color: T.text, marginBottom: 6 } }, emptyTitle),
              emptyHint)
          : React.createElement('div', { className: 'sleu-list' },
              sessions.map(s => React.createElement(SessionCard, {
                key: s.file, session: s, sessionId: sessionId,
                // 当前会话号：卡片据此把「打开会话」换成「当前会话」，避免一个点了没反应的按钮。
                currentSession: (function () {
                  const sn = sessionListSnapshot()
                  return sn && sn.current ? String(sn.current) : ''
                })(),
                selectable: kbFilter === 'need-promote',
                selected: !!sel[s.file],
                onToggleFile: toggleSel,
                // 重建本机明细之后重取列表：否则列表两列还停在「—」，要等用户手动刷新才变
                onRebuilt: () => setReloadAt(n => n + 1),
              })),
            ),
      )
    }

    // ============ 指标 tab ============
    // 存量体检：回答"库里什么不健康"。**容量口径不在这里**——它按判据逐格算，
    // 归在 CapacityLedger（判据逐格计；加总到 namespace 会让人看不出是哪一格爆了）。
    function HealthPanel({ health }) {
      if (!health) return null
      const c = health.cases || {}
      const r = health.references || {}
      const caseRows = []
      // 索引头注里不再写日期与条数（数字一进 git 就会在并发合并时撞行/漂移，改成现算：
      // scripts/index_counts.py）。所以这里不再有"索引生成于 X"可显；改显**索引条目数 vs 磁盘**，
      // 两者不等才是真要处理的事（索引丢了条目 → 跑 build_index.py）。
      if (c.error) {
        // 用 total（不是 value）走"带结构"那条渲染分支：MetricRow 只在带 total/node 时才渲染 sub，
        // 用 value 的话原因会被静静丢掉——那正好又是"读不到和少一块长得一样"。
        caseRows.push(React.createElement(MetricRow, {
          key: 'cerr', label: '知识库统计', total: '读不到', warn: true,
          sub: '原因：' + String(c.error) + ' · 手工复现：python3 scripts/index_counts.py',
        }))
      } else if (c.total) {
        const drift = (typeof c.diskTotal === 'number' && typeof c.declaredTotal === 'number') ? c.diskTotal - c.declaredTotal : 0
        caseRows.push(React.createElement(MetricRow, {
          key: 'ct', label: 'case 总数', value: c.total,
          sub: '磁盘 ' + c.diskTotal + ' 条'
            + (drift ? '，索引落后 ' + drift + ' 条 → 跑 build_index.py' : '，索引与磁盘一致'),
        }))
      }
      // 阈值与告警线都从数据里读（`metrics/gates.yaml` 的 health 段，host 一并带下来）。
      // 读不到时 host 给兜底值并把 thresholdsFrom 标成 builtin——这里在标题上写明，
      // 不让读者把兜底值当成"库里声明的线"。
      const th = (health && health.thresholds) || null
      const thBuiltin = !!(health && health.thresholdsFrom === 'builtin')
      const thNote = thBuiltin ? '；阈值来自内置兜底（gates.yaml 的 health 段没读到）' : ''
      if (c.lowConfidence) caseRows.push(React.createElement(MetricRow, { key: 'lc',
        label: '低置信占比（评分 <' + (th ? th.case_low_confidence_score : '0.5') + '）',
        value: c.lowConfidence + ' / ' + c.total + ' (' + pct(c.lowConfidence, c.total) + ')',
        title: '低置信占比超过 ' + (th ? th.case_low_confidence_alert_ratio : '0.4') + ' 会告警' + thNote,
        warn: (c.lowConfidence / c.total) > (th ? th.case_low_confidence_alert_ratio : 0.4) }))
      if (c.byCategory && Object.keys(c.byCategory).length) {
        caseRows.push(React.createElement(MetricRow, { key: 'bc', label: 'category 分布', value: Object.keys(c.byCategory).map(k => (CATEGORY_LABELS[k] || k) + ' ' + c.byCategory[k]).join(' · ') }))
      }
      const refRows = []
      if (r.total) refRows.push(React.createElement(MetricRow, { key: 'rt', label: 'reference 总数', value: r.total }))
      if (r.draftCount !== undefined) refRows.push(React.createElement(MetricRow, { key: 'rd', label: '未审草稿（draft）', value: r.draftCount + ' / ' + r.total, warn: r.draftCount > 0 }))
      if (r.staleCount !== undefined) refRows.push(React.createElement(MetricRow, { key: 'rs',
        label: '过期未核（>' + (th ? th.reference_stale_days : '90') + ' 天）',
        title: '先验的 last_verified 超过 ' + (th ? th.reference_stale_days : '90') + ' 天算过期' + thNote,
        value: r.staleCount, warn: r.staleCount > 0 }))
      if (r.byType && Object.keys(r.byType).length) {
        const top = Object.keys(r.byType).slice(0, 4)
        refRows.push(React.createElement(MetricRow, { key: 'rtp', label: 'type 分布（前 4）', value: top.map(t => t + ' ' + r.byType[t]).join(' · ') }))
      }
      if (r.caseDerivedCount !== undefined) refRows.push(React.createElement(MetricRow, { key: 'rcd', label: 'case 提炼（有来源）', value: r.caseDerivedCount + ' / ' + r.total }))

      return React.createElement('div', { style: { background: T.bg, border: '1px solid ' + T.border, borderRadius: 'var(--r-lg)', marginBottom: 12, overflow: 'hidden', boxShadow: '0 1px 2px rgba(15,23,42,.04), 0 1px 1px rgba(15,23,42,.03)' } },
        React.createElement('div', { style: { padding: '12px 14px' } },
          React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, marginBottom: 9 } },
            React.createElement('span', { style: { width: 8, height: 16, borderRadius: 'var(--r-xs)', background: 'var(--acc-green)', display: 'inline-block' } }),
            React.createElement('span', { className: 'sleu-title', style: { fontSize: 'var(--t-lg)', fontWeight: 700 } }, '知识库健康'),
          ),
          React.createElement('div', { style: { display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '5px 12px' } },
            React.createElement('div', null,
              React.createElement(SectionLabel, { color: T.success }, 'case'),
              caseRows,
            ),
            React.createElement('div', null,
              React.createElement(SectionLabel, { color: 'var(--d-purple)' }, 'reference'),
              refRows,
            ),
          ),
        ),
      )
    }

    function ProcessPanel({ proc }) {
      if (!proc) return null
      const rows = []
      if (proc.total !== undefined) {
        const funnel = '诊断 ' + proc.total + ' → 沉淀 ' + proc.submitted + ' → 转正 ' + proc.promoted
        const funnelWarn = proc.submitted > 0 && proc.promoted === 0
        rows.push(React.createElement(MetricRow, { key: 'pf', label: '沉淀漏斗', value: funnel, warn: funnelWarn, small: proc.total < 5 }))
      }
      if (proc.inProgress !== undefined) {
        const resumeWarn = proc.inProgress > 0 && proc.resumed === 0
        rows.push(React.createElement(MetricRow, { key: 'pr', label: '中断续接', value: '进行中 ' + proc.inProgress + ' · 已续接 ' + proc.resumed, warn: resumeWarn }))
      }
      if (proc.refSessions !== undefined) {
        rows.push(React.createElement(MetricRow, { key: 'prl', label: 'reference 参与', value: proc.refSessions + ' / ' + proc.total + ' session', small: proc.total < 5 }))
      }
      if (!rows.length) return null
      return React.createElement('div', { style: { background: T.bg, border: '1px solid ' + T.border, borderRadius: 'var(--r-lg)', marginBottom: 12, overflow: 'hidden', boxShadow: '0 1px 2px rgba(15,23,42,.04), 0 1px 1px rgba(15,23,42,.03)' } },
        React.createElement('div', { style: { padding: '12px 14px' } },
          React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, marginBottom: 9 } },
            React.createElement('span', { style: { width: 8, height: 16, borderRadius: 'var(--r-xs)', background: 'var(--acc-purple)', display: 'inline-block' } }),
            React.createElement('span', { className: 'sleu-title', style: { fontSize: 'var(--t-lg)', fontWeight: 700 } }, '流程闭环'),
          ),
          rows,
        ),
      )
    }

    // ============ 本期 vs 上期变化对照（指标 tab 首屏） ============
    // 旧版把 7 期 × 10+ 指标全平铺成 label/value 网格，读者要自己找"哪一行和上期不一样"。
    // 这里把"变了的"提到最前：新增 / 变化 / 本期不再采集，不变的只报个数。
    function CompareStrip({ prev, cur, isUnreadable }) {
      const d = diffPeriods(prev, cur)
      if (!cur) return null
      const unread = isUnreadable || (() => false)
      const km = kindMeta[cur.kind] || kindMeta.example
      const META = {
        new: { label: '新增', color: 'var(--d-blue)' },
        change: { label: '变化', color: T.warn },
        gone: { label: '不再采集', color: T.text2 },
      }
      return React.createElement('div', { style: { background: T.bg, border: '1px solid ' + T.border, borderRadius: 'var(--r-lg)', padding: '11px 14px', marginBottom: 12, boxShadow: '0 1px 2px rgba(15,23,42,.04), 0 1px 1px rgba(15,23,42,.03)' } },
        React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8, flexWrap: 'wrap' } },
          React.createElement('span', { className: 'sleu-title', style: { fontSize: 'var(--t-lg)', fontWeight: 700 } }, '本期变化'),
          React.createElement('span', { className: 'sleu-chip', style: { color: km.color, border: '1px solid ' + km.color, borderRadius: 'var(--r-pill)', padding: '1px 9px', fontSize: 'var(--t-tiny)', fontWeight: 700 } }, km.label),
          React.createElement('span', { style: { fontFamily: 'var(--font-mono)', fontSize: 'var(--t-md)', fontWeight: 700 } }, cur.period),
          d.prevPeriod
            ? React.createElement('span', { style: { fontSize: 'var(--t-sm)', color: T.text2 } }, '对比 ' + d.prevPeriod)
            : React.createElement('span', { style: { fontSize: 'var(--t-sm)', color: T.text2 } }, '无上一期可比'),
          React.createElement('span', { style: { marginLeft: 'auto', fontSize: 'var(--t-sm)', color: T.text2 } },
            d.moved.length ? d.moved.length + ' 项变动 · ' + d.same + ' 项持平' : '与上期完全一致'),
        ),
        d.moved.length
          ? React.createElement('div', { style: { display: 'flex', flexDirection: 'column', gap: 4 } },
              d.moved.map(m => {
                const meta = META[m.kind] || META.change
                return React.createElement('div', { key: m.key, style: { display: 'flex', alignItems: 'center', gap: 8, padding: '4px 8px', background: T.bg2, borderRadius: 'var(--r-sm)', fontSize: 'var(--t-sm)', flexWrap: 'wrap' } },
                  React.createElement('span', { style: { color: meta.color, fontWeight: 700, fontSize: 'var(--t-tiny)', minWidth: 52 } }, meta.label),
                  React.createElement('span', { style: { color: T.text2, flex: '1 1 130px', minWidth: 0 } }, m.label),
                  unread(m.key) ? React.createElement('span', { title: unread(m.key) === true ? '分母为 0：这个数不可解读' : unread(m.key), style: tinyBadge('var(--d-purple)') }, '不可解读') : null,
                  React.createElement('span', { style: { fontFamily: 'var(--font-mono)', color: T.text } },
                    m.kind === 'change' ? (m.from + ' → ' + m.to) : (m.kind === 'new' ? m.to : m.from)),
                  m.delta !== null && m.delta !== undefined ? React.createElement('span', { style: { fontSize: 'var(--t-tiny)', fontWeight: 700,
                    color: m.direction === 'bad' ? T.error : (m.direction === 'good' ? T.success : T.text2) } },
                    (m.rate ? ((m.delta > 0 ? '+' : '') + (m.delta * 100).toFixed(0) + '%') : ((m.delta > 0 ? '+' : '') + m.delta))) : null,
                )
              }),
            )
          : React.createElement('div', { style: { fontSize: 'var(--t-sm)', color: T.text2 } }, '本期各指标与上一期逐项相同——没有新变化可读。'),
      )
    }

    // ============ 单期卡片（可折叠） ============
    // 卡头是 <button>（键盘可达 + aria-expanded），与 ev-panel 的 IdeaCard 同一约定
    function PeriodCard({ p, open, onToggle, isUnreadable, strengthOf }) {
      const unread = isUnreadable || (() => false)
      const km = kindMeta[p.kind] || kindMeta.example
      const metricKeys = Object.keys(p.metrics || {})
      // 收起态摘要取**最该先看的几个**，不是文件里前三个键（那是字段顺序，不是重要性）。
      // 误诊率与反馈捕获是"这周质量如何"的直接答案，原来恰好都不在里面。
      const PRIORITY = ['misdiagnosis_rate', 'feedback_capture', 'tier2_hit', 'sessions_total', 'routed_accuracy', 'sediment_total']
      const ordered = PRIORITY.filter(k => k in (p.metrics || {}))
        .concat(metricKeys.filter(k => PRIORITY.indexOf(k) < 0))
      const summary = ordered.slice(0, 4).map(k => (METRIC_LABELS[k] || k) + ' ' + metricValue(p.metrics[k]).text).join(' · ')
      const nUnread = metricKeys.filter(k => unread(k)).length
      return React.createElement('div', { style: { background: T.bg, border: '1px solid ' + T.border, borderRadius: 'var(--r-lg)', marginBottom: 10, overflow: 'hidden', boxShadow: '0 1px 2px rgba(15,23,42,.04), 0 1px 1px rgba(15,23,42,.03)' } },
        React.createElement('button', {
          type: 'button', 'aria-expanded': !!open, onClick: onToggle,
          style: { width: '100%', padding: open ? '12px 16px 8px' : '10px 16px', cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', background: 'transparent', border: 'none', textAlign: 'left', color: T.text, font: 'inherit' },
        },
          React.createElement(Chevron, { open: open, color: km.color }),
          React.createElement('span', { className: 'sleu-chip', style: { color: km.color, border: '1px solid ' + km.color, borderRadius: 'var(--r-pill)', padding: '1px 10px', fontSize: 'var(--t-tiny)', fontWeight: 700, letterSpacing: '.04em' } }, km.label),
          React.createElement('span', { style: { fontWeight: 700, fontSize: 'var(--t-md)', fontFamily: 'var(--font-mono)' } }, p.period),
          p.recorded_at ? React.createElement('span', { style: { color: T.text2, fontSize: 'var(--t-sm)' } }, '记录 ' + p.recorded_at) : null,
          nUnread ? React.createElement('span', { title: '该期有 ' + nUnread + ' 项指标分母为 0（不可解读）', style: tinyBadge('var(--d-purple)') }, nUnread + ' 项不可解读') : null,
          !open && summary ? React.createElement('span', { title: summary, style: { marginLeft: 'auto', color: T.text2, fontSize: 'var(--t-md)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: '55%' } }, summary) : null,
          open ? null : React.createElement('span', { style: { color: T.text2, fontSize: 'var(--t-sm)' } }, metricKeys.length + ' 项'),
        ),
        open ? React.createElement('div', { style: { padding: '0 16px 12px' } },
          km.note ? React.createElement('div', { style: { color: T.text2, fontSize: 'var(--t-sm)', marginBottom: 4, borderLeft: '2px solid var(--hair)', paddingLeft: 8 } }, km.note) : null,
          p.title ? React.createElement('div', { style: { color: T.text, fontSize: 'var(--t-md)', marginTop: 3, lineHeight: 'var(--lh-base)' } }, plainNote(p.title)) : null,
          p.source ? React.createElement('div', { style: { color: T.text2, fontSize: 'var(--t-md)', marginTop: 3, wordBreak: 'break-word', lineHeight: 'var(--lh-base)' } }, '来源: ' + plainNote(p.source)) : null,
          metricKeys.length ? React.createElement('div', { style: { marginTop: 9, display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '5px 12px' } },
            metricKeys.map(k => {
              const v = p.metrics[k]
              const total = ratioTotal(v)
              const small = total !== null && total > 0 && total < 5
              return React.createElement(MetricRow, { key: k, label: METRIC_LABELS[k] || k, value: fmtVal(v), small: small, unreadable: !!unread(k), unreadableWhy: unread(k) === true ? null : unread(k), strength: (strengthOf || {})[k] || null })
            }),
          ) : null,
          p.notes && p.notes.trim() ? React.createElement('div', { style: { marginTop: 9, padding: '7px 10px', background: 'color-mix(in srgb, ' + T.brand + ' 5%, transparent)', borderLeft: '3px solid ' + T.brand, borderRadius: 'var(--r-xs)', fontSize: 'var(--t-md)', color: T.text2, whiteSpace: 'pre-wrap', wordBreak: 'break-word', lineHeight: 'var(--lh-base)' } },
            plainNote(p.notes)) : null,
        ) : null,
      )
    }

    // ============ 首屏：状态条 / 判决 / 闭环检验 / 容量视图 ============
    // 取向（对齐 ev-panel 的 FocusStrip）：首屏只回答**一个**问题——"现在有什么要我处理"。
    // 明细照旧在下面，但不再由读者自己去 20 行数字里筛。

    const iconFor = (level) => (level === 'fail' ? '✗' : level === 'warn' ? '!' : '✓')
    const colorFor = (level) => (level === 'fail' ? T.error : level === 'warn' ? T.warn : T.success)
    const dimFor = (level) => (level === 'fail' ? 'var(--acc-red)' : level === 'warn' ? 'var(--acc-amber)' : 'var(--acc-green)')

    // 判据阈值 → 可复制的那一下。判据本身在 gates.yaml / metrics_health.py，面板不重算，
    // 只把"该做什么"变成"粘到对话就能做"（panels 是只读可视化 + 指令生成器）。
    function commandFor(face, text) {
      const f = String(face || '')
      const t = String(text || '')
      if (/cell_|容量|读入/.test(f + t)) return { label: '看读入成本', command: 'python3 scripts/index_read_cost.py —— 看是哪一格贵、贵在多少 token；要省先看行宽/字段（scripts/build_index.py 的读侧视图），再评估按平台轴切分。' }
      if (/feedback|反馈/.test(f + t)) return { label: '补反馈', command: '回报 fix 结果：逐个确认 traces/ 中已定位 case 的 session（含 feedback.outcome: pending 的）fix 应用后是否解决。按 resolved / not_resolved / partial 写 feedback 事件。' }
      if (/新鲜度|快照|超期/.test(f + t)) return { label: '追快照', command: 'python3 scripts/metrics_snapshot.py' }
      if (/索引|drift/.test(f + t)) return { label: '重建索引', command: 'python3 scripts/build_index.py' }
      return null
    }

    function verdictState(verdict, error) {
      if (error) return { level: 'warn', label: '体检不可用', color: T.warn, accent: 'var(--acc-amber)', note: error }
      if (!verdict) return { level: 'warn', label: '体检读取中', color: T.text2, accent: 'var(--acc-gray)', note: '体检结果尚未返回' }
      const cov = verdict.coverage || {}
      const v = verdict.check_verdict
      if (v === 'broken' || (cov.gates_total !== undefined && cov.gates_evaluated < cov.gates_total)) {
        return { level: 'broken', label: '体检器失效', color: T.error, accent: 'var(--acc-red)',
                 note: '有判据没被评估——"没有越界"这个结论不成立：' + ((verdict.broken || []).join('；') || '缺口未说明') }
      }
      if (verdict.fail_count > 0) {
        return { level: 'violations', label: verdict.fail_count + ' 项需处理', color: T.error, accent: 'var(--acc-red)',
                 note: '按 metrics/gates.yaml 判据检查，有 ' + verdict.fail_count + ' 项越界' }
      }
      return { level: 'clean', label: '闭环未见阻塞项', color: T.success, accent: 'var(--acc-green)',
               note: '判据全部评过且无越界' }
    }

    function StatusBar({ verdict, error, onRefresh, refreshing }) {
      const f = (verdict && verdict.freshness) || {}
      const cur = (verdict && verdict.current) || {}
      const drift = verdict && verdict.drift
      const cells = (verdict && verdict.capacity_cells) || []
      const hot = cells.filter(c => c.soft || c.hard)
      const st = verdictState(verdict, error)
      const cov = (verdict && verdict.coverage) || {}
      const parts = []
      parts.push(React.createElement('span', { key: 's', style: { display: 'flex', alignItems: 'center', gap: 6 } },
        React.createElement(Dot, { color: T.brand }),
        React.createElement('span', { style: { fontWeight: 700, color: T.text } }, '最后核验快照'),
        React.createElement('span', { style: { fontFamily: 'var(--font-mono)' } }, String(verdict && verdict.last_live || '—')),
        f.live_age_days !== undefined && f.live_age_days !== null
          ? React.createElement('span', { style: { color: (f.live_limit_days && f.live_age_days > f.live_limit_days) ? T.warn : T.text2 } },
              f.live_age_days + ' 天前（阈值 ' + f.live_limit_days + ' 天）')
          : null,
      ))
      parts.push(React.createElement('span', { key: 'p', style: { color: T.text2 } }, 'live ' + (f.live_periods || 0) + ' 期 · 结构 ' + (f.structural_periods || 0) + ' 期'))
      if (cur.case_total !== undefined && cur.case_total !== null) {
        parts.push(React.createElement('span', { key: 'c', style: { color: T.text2 } }, 'case ' + cur.case_total + ' · ref ' + (cur.reference_total === null || cur.reference_total === undefined ? '—' : cur.reference_total)))
      }
      // 判据覆盖面：**有几条判据真的被评过**——"没报越界"与"没被检查"是两件事。
      // broken 态下说法必须与上面的横幅一致：不能说"3/3 全部被评估"又说"判据不完整"
      // （读者会以为其中一句在骗人）——实测就是这么自相矛盾的。
      if (st.level === 'broken') {
        const lackN = ((verdict && verdict.broken) || []).length
        parts.push(React.createElement('span', {
          key: 'g', title: st.note,
          style: { display: 'flex', alignItems: 'center', gap: 4, color: T.warn, fontWeight: 700 },
        }, '本轮有判据没跑' + (lackN ? '（' + lackN + ' 项）' : '')))
      } else if (cov.gates_total) {
        const partial = cov.gates_evaluated < cov.gates_total
        parts.push(React.createElement('span', {
          key: 'g', title: partial ? '有判据没被评估——这不是"通过"' : 'metrics/gates.yaml 里声明的判据全部被评估过',
          style: { display: 'flex', alignItems: 'center', gap: 4, color: partial ? T.error : T.text2, fontWeight: partial ? 700 : 400 },
        },
          '判据 ' + cov.gates_evaluated + '/' + cov.gates_total,
          cov.readability_total ? ' · 数字可信度 ' + cov.readability_evaluated + '/' + cov.readability_total : null,
        ))
      }
      // drift：索引声称的条数 ≠ 磁盘实际——面板读的是索引，索引陈了就显示旧数。必须显式说出来。
      if (drift && typeof drift.disk === 'number' && typeof drift.declared === 'number' && drift.disk !== drift.declared) {
        parts.push(React.createElement('span', { key: 'd', title: '面板读 knowledge/_index.yaml；它是生成物，落后于磁盘真实 case 文件数', style: { display: 'flex', alignItems: 'center', gap: 5, color: T.warn, fontWeight: 600 } },
          React.createElement(Dot, { color: T.warn, size: 6 }),
          '索引 ' + drift.declared + ' ≠ 磁盘 ' + drift.disk + '（差 ' + (drift.disk - drift.declared) + '）',
        ))
      }
      return React.createElement('div', { style: { ...rise(0), display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', padding: '7px 11px', marginBottom: 9, background: T.bg2, border: '1px solid ' + T.border, borderRadius: 'var(--r-md)', fontSize: 'var(--t-md)', color: T.text2 } },
        ...parts,
        React.createElement('span', { title: st.note, style: { marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 6 } },
          pill(st.label, st.color),
          hot.length ? pill('容量越界 ' + hot.length + ' 格', T.error) : null,
          // 重跑入口：**体检结果在 30 秒窗口内复用**（切走再切回不重跑 Python），窗口过期自动重跑。
          // 这一行必须说清窗口的存在——否则读者会把复用结果读成实时（原则十）。
          React.createElement('button', {
            type: 'button', onClick: onRefresh, disabled: !!refreshing,
            title: '体检跑 scripts/metrics_health.py（约 1 秒）。结果在 30 秒内复用上次的，'
              + '切走再切回不重跑；点此绕过窗口立即重跑',
            style: refreshing ? { ...btnGhost, opacity: .6, cursor: 'default' } : btnGhost,
          }, refreshing ? '体检中…' : '重新体检'),
        ),
      )
    }

    // 判决行：一行一条判据结论，展开是"证据 + 下一步 + 可复制指令"
    //
    // 版式（2026-09 四轮重排）：**单行流式**——图标与判据面标签跟正文在同一行内联，
    // 正文自然换行。旧版是三栏（图标+66px 标签列+正文），一句话被拆成三段、读起来断续，
    // 这正是"看着吃力"的一半来源；另一半是颜色用在四处（左边框+底纹+图标+徽标），下面也一并收敛。
    // 判决行：**收起态说人话，展开态留工程细节**（2026-09 七轮）。
    //
    // 为什么（用户反馈）：旧版直接把 `cell_soft_cap` / `feedback_capture_floor` /
    // `misdiagnosis_rate` 这些**代码里的名字**和对着实现说的句子端给读者
    //（"(framework × category) 格子条数超 soft_cap"）。判据的身份住在体检脚本那一侧，
    // 所以"人话版"由它随 findings 一起下发（`plain`），面板只渲染、不做启发式翻译。
    // 技术文案不丢：展开后作为「判据」证据行，维护者仍拿得到判据名去回查 gates.yaml。
    function VerdictRow({ row, copiedKey, onCopy }) {
      const [open, setOpen] = React.useState(false)
      const cmd = commandFor(row.face, row.text)
      const color = colorFor(row.level)
      const key = 'v-' + row.face + '-' + String(row.text).slice(0, 24)
      const faceLabel = String(row.face).replace(/^越界\s*/, '')
      const plain = row.plain || row.text        // 缺人话版时退回技术文案（诚实退化，不空着）
      return React.createElement('div', { style: { borderTop: '1px solid ' + T.border } },
        React.createElement('button', {
          type: 'button',
          'aria-expanded': open,
          onClick: () => setOpen(!open),
          className: 'sleu-row',
          style: { width: '100%', display: 'flex', alignItems: 'baseline', gap: 7, padding: '9px 12px', border: 'none', cursor: 'pointer', textAlign: 'left', color: T.text, font: 'inherit' },
        },
          React.createElement('span', { style: { color: color, fontWeight: 700, fontSize: 'var(--t-md)', flexShrink: 0, lineHeight: '20px' } }, iconFor(row.level)),
          React.createElement('span', { className: 'sleu-chip', style: { fontSize: 'var(--t-tiny)', color: T.text2, flexShrink: 0, lineHeight: '20px', border: '1px solid ' + T.border, borderRadius: 'var(--r-pill)', padding: '0 7px' } }, faceLabel),
          React.createElement('span', { style: { flex: 1, minWidth: 0, fontSize: 'var(--t-base)', lineHeight: 'var(--lh-base)', wordBreak: 'break-word', color: T.text } }, plain),
          React.createElement(Chevron, { open: open, color: T.text2 }),
        ),
        open ? React.createElement('div', { style: { padding: '2px 12px 12px 30px', fontSize: 'var(--t-md)', lineHeight: 'var(--lh-base)' } },
          // 判据证据行：技术文案（判据名 / 格子数 / 指标名）——给要回查配置的人
          React.createElement(SectionLabel, null, '判据出处'),
          React.createElement('div', { className: 'sleu-mono', style: { fontSize: 'var(--t-sm)', color: T.text2, lineHeight: 'var(--lh-base)', wordBreak: 'break-word' } }, row.text),
          row.action ? React.createElement('div', { style: { color: T.text, marginTop: 10 } },
            React.createElement(SectionLabel, null, '下一步动作'),
            row.action) : null,
          cmd ? React.createElement('div', { style: { marginTop: row.action ? 9 : 0 } },
            React.createElement(SectionLabel, null, '可复制指令'),
            React.createElement('div', { style: { display: 'flex', alignItems: 'flex-start', gap: 6 } },
              React.createElement('code', { style: { flex: 1, userSelect: 'all', background: T.bg2, border: '1px solid ' + T.border, borderRadius: 'var(--r-xs)', padding: '6px 8px', fontSize: 'var(--t-sm)', fontFamily: 'var(--font-mono)', wordBreak: 'break-word', lineHeight: 'var(--lh-base)', color: T.text } }, cmd.command),
              React.createElement('button', { type: 'button', onClick: () => onCopy(cmd.command, key), style: copiedKey === 'fail' ? { ...btnPurple, background: T.error } : btnRed }, copiedKey === key ? '已复制' : (copiedKey === 'fail' ? '失败' : cmd.label)),
            ),
          ) : null,
        ) : null,
      )
    }

    function VerdictCard({ verdict, error, pending, copiedKey, onCopy }) {
      const findings = (verdict && verdict.findings) || []
      const fail = findings.filter(f => f.level === 'fail')
      const warn = findings.filter(f => f.level === 'warn')
      const okN = findings.filter(f => f.level === 'ok').length
      const shown = fail.concat(warn)
      const cmds = (verdict && verdict.candidate_commands) || []
      // 加载窗口内**不能说"没问题"**：判决 RPC 要 spawn Python，而 timeline 是文件读，
      // 两者之间有真实的一段窗口（实测首屏先出现下面那句话）。旧版在这段窗口里走
      // `shown.length === 0` 分支，于是打印绿勾「本期无阻塞项 · 按 0 条判据检查，全部通过」
      // ——"按 0 条判据检查"本身就是结论不可用的证据，却被渲染成通过。这与本面板
      // 反复修掉的假绿是同一类：**没被检查 ≠ 没越界**。
      const head = error
        ? React.createElement('span', { style: { color: T.warn, fontSize: 'var(--t-sm)' } }, error)
        : (pending
            ? React.createElement('span', { style: { fontSize: 'var(--t-md)', color: T.text2 } }, '体检结果读取中…（结论未到之前，这里不显示"无阻塞项"）')
            : (shown.length === 0
            ? React.createElement('span', { style: { display: 'flex', alignItems: 'center', gap: 7, fontSize: 'var(--t-md)', color: T.text2 } },
                React.createElement('span', { style: { color: T.success, fontWeight: 700 } }, '✓'),
                '本期无阻塞项 · ',
                // 配置文件名对读者没意义（那是维护者回查用的），收进 title；正文只说"检查了几条"
                React.createElement('span', { title: '判据与阈值定义在 metrics/gates.yaml（每一项都可展开回查）' },
                  '按 ' + findings.length + ' 条判据检查，全部通过'))
            : React.createElement('span', { style: { fontSize: 'var(--t-md)', color: T.text2 } },
                React.createElement('span', { title: '判据与阈值定义在 metrics/gates.yaml（每一项都可展开回查）' },
                  '按 ' + findings.length + ' 条判据检查：'),
                React.createElement('b', { style: { color: T.error } }, ' ' + fail.length + ' 项需要处理'),
                ' · ',
                React.createElement('b', { style: { color: T.warn } }, warn.length + ' 项提示'),
                ' · ' + okN + ' 项正常')))
      return React.createElement('div', { className: 'sleu-card', style: { ...rise(0), border: '1px solid var(--hair)', borderTop: '2px solid ' + ((error || pending) ? T.border : (fail.length ? 'var(--acc-red)' : 'var(--acc-green)')), borderRadius: 'var(--r-lg)', background: T.bg, backgroundImage: 'var(--surf)', marginBottom: 8, overflow: 'hidden' } },
        React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, padding: '9px 12px', flexWrap: 'wrap' } },
          React.createElement('span', { className: 'sleu-title', style: { fontSize: 'var(--t-lg)', fontWeight: 700 } }, '现在什么坏了'),
          head,
          (error || pending) ? null : React.createElement('span', { style: { marginLeft: 'auto', color: T.text2, fontSize: 'var(--t-sm)' } }, '点开看证据与下一步'),
        ),
        shown.map((row, i) => React.createElement(VerdictRow, { key: i, row: row, copiedKey: copiedKey, onCopy: onCopy })),
        !error && !pending && shown.length === 0 && cmds.length ? React.createElement('div', { style: { padding: '8px 12px', background: T.bg2, borderTop: '1px solid ' + T.border } },
          React.createElement(SectionLabel, null, '可选动作'),
          React.createElement('div', { style: { display: 'flex', gap: 6, flexWrap: 'wrap' } },
            cmds.map((c, i) => React.createElement('button', { key: i, type: 'button', title: c.why, onClick: () => onCopy(c.command, 'cand-' + i), style: copiedKey === 'cand-' + i ? btnSuccess : btnGhost }, copiedKey === 'cand-' + i ? '已复制' : c.label))),
        ) : null,
      )
    }

    // 闭环各腿：判据全貌（含正常项）收在折叠区——首屏只留"要处理的"，
    // 但"检了哪些腿、各腿什么状态"必须可查，否则读者不知道上面那张卡覆盖了什么。
    //
    // 版式（2026-09 四轮）：**用户先读到"哪几项没判"，技术细节收进折叠**。
    // 旧版把原始异常串（`PermissionError: [WinError 5] 拒绝访问。`）、覆盖率、以及
    // "含义：…**不等于**…"（星号还是字面量）一起平铺在首屏，读者先撞见一堆实现细节，
    // 才轮到"所以我要做什么"。诊断信息是给维护者的，不是给用户的。
    function BrokenDetector({ verdict, error }) {
      const [detailOpen, setDetailOpen] = React.useState(false)
      const st = verdictState(verdict, error)
      if (st.level !== 'broken') return null
      const cov = (verdict && verdict.coverage) || {}
      const items = (verdict && verdict.broken) || []
      // 从缺口文案里判"哪类判据没跑"，用用户能懂的话说；分类不出就退化为通用表述
      const lackCapacity = items.some(b => /容量|collect_structural|结构侧/.test(b))
      const lackRef = items.some(b => /reference|词条/.test(b))
      const what = []
      if (lackCapacity) what.push('容量越界（格子条数与上限）')
      if (lackRef) what.push('reference 词条数')
      const unimpl = items.filter(b => /没有评估实现|未被评估/.test(b)).length
      const headline = what.length
        ? what.join('、') + ' 这几项判据本轮没跑——所以下面没有它们的结论'
        : (unimpl ? '有 ' + unimpl + ' 条判据本轮没跑——所以下面没有它们的结论'
                  : '本轮有判据没跑——所以下面没有它们的结论')
      return React.createElement('div', { style: { ...rise(1), border: '1px solid var(--hair)', borderLeft: '2px solid ' + T.warn, borderRadius: 'var(--r-md)', background: T.bg, padding: '10px 12px', marginBottom: 10 } },
        React.createElement('div', { style: { display: 'flex', alignItems: 'baseline', gap: 8, flexWrap: 'wrap' } },
          React.createElement(Dot, { color: T.warn, size: 7 }),
          React.createElement('span', { style: { fontSize: 'var(--t-md)', fontWeight: 700, color: T.text } }, '本轮判据不完整'),
          React.createElement('span', { style: { fontSize: 'var(--t-md)', color: T.text, lineHeight: 'var(--lh-base)' } }, headline),
        ),
        React.createElement('div', { style: { marginTop: 6, fontSize: 'var(--t-md)', color: T.text2, lineHeight: 'var(--lh-base)' } },
          '所以在这次检查里，',
          React.createElement('b', { style: { color: T.text } }, '「没有报出越界」不等于「没有越界」'),
          '——只是那几项没被判。其它判据的结论仍然有效。'),
        React.createElement('button', {
          type: 'button', 'aria-expanded': detailOpen,
          onClick: () => setDetailOpen(!detailOpen),
          style: { marginTop: 7, background: 'transparent', border: 'none', padding: 0, fontSize: 'var(--t-md)', color: T.text2, cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 5, font: 'inherit' },
        },
          React.createElement(Chevron, { open: detailOpen, color: T.text2 }),
          '为什么没跑 / 怎么复现',
        ),
        detailOpen ? React.createElement('div', { style: { marginTop: 6, paddingTop: 7, borderTop: '1px dashed ' + T.border, fontSize: 'var(--t-md)', color: T.text2, lineHeight: 'var(--lh-base)' } },
          cov.gates_total ? React.createElement('div', null, '判据覆盖面：闸门 ' + cov.gates_evaluated + '/' + cov.gates_total
            + (cov.readability_total ? ' · 数字可信度 ' + cov.readability_evaluated + '/' + cov.readability_total : '')) : null,
          items.length ? React.createElement('div', { style: { marginTop: 4 } },
            items.map((b, i) => React.createElement('div', { key: i, style: { wordBreak: 'break-word' } }, '· ' + b))) : null,
          React.createElement('div', { style: { marginTop: 5 } },
            '复现：',
            React.createElement('code', { style: { userSelect: 'all', background: T.bg2, border: '1px solid ' + T.border, borderRadius: 'var(--r-xs)', padding: '1px 6px', fontFamily: 'var(--font-mono)' } }, 'python3 scripts/metrics_health.py'),
            '　退出码 0 判据全评过且无越界 · 1 有判据被违反 · 2 有判据未被评估',
          ),
        ) : null,
      )
    }

    function CheckLedger({ verdict, error }) {
      const [open, setOpen] = React.useState(false)
      if (error || !verdict) return null
      const findings = verdict.findings || []
      const faces = []
      findings.forEach(f => { if (faces.indexOf(f.face) < 0) faces.push(f.face) })
      const nFail = findings.filter(f => f.level === 'fail').length
      const nWarn = findings.filter(f => f.level === 'warn').length
      return React.createElement('div', { style: { ...rise(1), marginBottom: 10 } },
        React.createElement('button', {
          type: 'button', 'aria-expanded': open, onClick: () => setOpen(!open),
          style: { width: '100%', display: 'flex', alignItems: 'center', gap: 7, padding: '6px 10px', background: 'transparent', border: '1px solid ' + T.border, borderRadius: 'var(--r-md)', cursor: 'pointer', color: T.text2, fontSize: 'var(--t-md)', font: 'inherit', transition: DUR ? 'border-color .15s ' + EASE : 'none' },
        },
          React.createElement(Chevron, { open: open, color: T.text2 }),
          React.createElement('span', { style: { fontWeight: 700, color: T.text } }, '闭环检验'),
          React.createElement('span', null, faces.join(' · ')),
          React.createElement('span', { style: { marginLeft: 'auto' } }, nFail + ' ✗ · ' + nWarn + ' ! · ' + findings.length + ' 项'),
        ),
        open ? React.createElement('div', { style: { marginTop: 7, padding: '8px 11px', background: T.bg, border: '1px solid ' + T.border, borderRadius: 'var(--r-md)' } },
          findings.map((f, i) => React.createElement('div', { key: i, style: { display: 'flex', gap: 8, padding: '3px 0', fontSize: 'var(--t-md)', lineHeight: 'var(--lh-base)', borderBottom: i === findings.length - 1 ? 'none' : '1px dashed ' + T.border } },
            React.createElement('span', { style: { color: colorFor(f.level), fontWeight: 700, width: 12, flexShrink: 0 } }, iconFor(f.level)),
            React.createElement('span', { style: { color: T.text2, minWidth: 62, flexShrink: 0 } }, f.face),
            React.createElement('span', { style: { flex: 1, minWidth: 0, color: T.text, wordBreak: 'break-word' } }, f.text),
          )),
          React.createElement('div', { style: { marginTop: 6, fontSize: 'var(--t-md)', color: T.text2 } },
            '来源：scripts/metrics_health.py（判据 read metrics/gates.yaml）· 面板不重算阈值，只渲染这份结论。'),
        ) : null,
      )
    }

    // 历史趋势条：把"这一格从哪涨上来的"画出来。
    //
    // **为什么要做形状归一**（实测）：timeline 里的容量有三种写法——
    //   ① `{count, tok}` 字典（2026-09-29 起带读入成本；此前是 `{count, cap}`）
    //   ② `"36/30"` 字符串（W35/W36-capacity，`build_index.py` 头注快照）
    //   ③ 整个 `capacity_by_ns` 缺席（诊断侧 live 快照不含结构指标）
    // 只认 ① 的话趋势永远只有 1 个点、什么也画不出来——而"容量从哪涨上来的"正是本轮要回答的。
    // 归一后不变量：**当前值以判决（体检器对磁盘现实的判定）为准**，历史只用来画走势。
    function normalizeCapacity(v) {
      if (typeof v === 'number') return { count: v, cap: null, tok: null }
      if (typeof v === 'string') {
        const m = /^\s*(\d+)\s*\/\s*(\d+)\s*$/.exec(v)
        if (m) return { count: Number(m[1]), cap: Number(m[2]), tok: null }
        return null
      }
      if (v && typeof v === 'object' && typeof v.count === 'number') {
        return { count: v.count, cap: typeof v.cap === 'number' ? v.cap : null,
                 tok: typeof v.tok === 'number' ? v.tok : null }
      }
      return null
    }
    function capacityAt(period, ns, cat, fallbackLabel) {
      const cb = period && period.metrics && period.metrics.capacity_by_ns
      if (!cb) return null
      const exact = normalizeCapacity(cb[ns] && cb[ns][cat])
      if (exact) return exact
      // 早期快照的键是 `inference/vllm-ascend`，而格子身份可能是 `inference/vllm-ascend/interrupt`
      // （叶子目录名 = category）——用 fallbackLabel 兼容，取不到就如实返回 null
      if (fallbackLabel && cb[fallbackLabel] !== undefined) return normalizeCapacity(cb[fallbackLabel])
      return null
    }
    function CapacityTrend({ periods, cell, color }) {
      const rows = []
      ;(periods || []).forEach(p => {
        if (!p || !p.metrics || !p.metrics.capacity_by_ns) return
        const at = capacityAt(p, cell.namespace, cell.category, cell.leaf || cell.category)
        if (at) rows.push({ period: p.period, count: at.count, cap: at.cap, kind: p.kind })
      })
      if (rows.length < 2) {
        return React.createElement('span', {
          title: rows.length ? '只有 1 期快照含该格数据（' + rows[0].period + '），趋势待积累' : '已有快照里没有该格数据',
          style: { color: T.text2, fontSize: 'var(--t-md)', flexShrink: 0 },
        }, rows.length ? '趋势待积累' : '无历史')
      }
      const last = rows.slice(-6)
      const vals = last.map(r => r.count)
      const max = Math.max(...vals, 1)
      const delta = vals[vals.length - 1] - vals[0]
      const peakIdx = vals.indexOf(Math.max(...vals))
      // 这根微条画的是**条数**，而判据量是**token**——同一行两个单位会被读成"和主数字比"。
      // 条数线已退役（gates.yaml 的 cell_read_* 说明），所以这里**不按它上色**，
      // 只作"这条路在不在长"的观察，标题里写明它是条数。
      return React.createElement('span', { style: { display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 } },
        React.createElement('span', { className: 'sleu-bars', title: '条数趋势（仅观察，不参与判据；判据按 token，见左边的数）\n' + last.map(r => r.period + ': ' + r.count + ' 条').join('\n') },
          last.map((r, i) => React.createElement('i', {
            key: i,
            className: 'sleu-bar dim',
            style: { height: Math.max(2, Math.round((vals[i] / max) * 18)) + 'px' },
          })),
        ),
        React.createElement('span', {
          style: { fontFamily: 'var(--font-mono)', fontSize: 'var(--t-md)', color: delta > 0 ? T.warn : T.text2, flexShrink: 0 },
          title: '在已有 ' + rows.length + ' 期快照里的走势：'
            + rows.map(r => r.period + '=' + r.count).join(' → ')
            + '（起点 ' + last[0].period + '）',
        }, vals[0] + '→' + vals[vals.length - 1] + ' (' + (delta > 0 ? '+' : '') + delta + ')'),
      )
    }

    // 容量视图：逐格（framework × category）——判据逐格计，加总到 namespace 会让人看不出是哪一格爆了
    function CapacityLedger({ cells, gates, periods }) {
      if (!cells || !cells.length) return null
      const softTok = (gates || []).filter(g => g.id === 'cell_read_soft_tok').map(g => g.value)[0]
      const hardTok = (gates || []).filter(g => g.id === 'cell_read_hard_tok').map(g => g.value)[0]
      const hot = cells.filter(c => c.soft || c.hard)
      const coldest = cells.filter(c => !c.soft && !c.hard).slice(0, 3)
      const shown = hot.concat(coldest)
      return React.createElement('div', { className: 'sleu-card', style: { ...rise(1), border: '1px solid var(--hair)', borderRadius: 'var(--r-lg)', background: T.bg, backgroundImage: 'var(--surf)', marginBottom: 8, overflow: 'hidden' } },
        React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, padding: '9px 12px', flexWrap: 'wrap' } },
          React.createElement('span', { style: { width: 8, height: 16, borderRadius: 'var(--r-xs)', background: 'var(--acc-amber)', display: 'inline-block' } }),
          React.createElement('span', { className: 'sleu-title', style: { fontSize: 'var(--t-lg)', fontWeight: 700 } }, '容量视图'),
          React.createElement('span', { style: { fontSize: 'var(--t-md)', color: T.text2 } },
            '逐格：查一次问题要读进来多少 token（评估线 ' + (softTok === undefined ? '—' : softTok)
            + (hardTok === undefined ? '' : ' / 硬线 ' + hardTok) + '，数值读 metrics/gates.yaml）'),
          hot.length ? React.createElement('span', { style: { marginLeft: 'auto' } }, pill(hot.length + ' 格越界', T.error)) 
                     : React.createElement('span', { style: { marginLeft: 'auto' } }, pill('全部格子正常', T.success)),
        ),
        React.createElement('div', { style: { padding: '0 12px 10px', display: 'flex', flexDirection: 'column', gap: 4 } },
          shown.map((c, i) => React.createElement(CapacityCell, { key: i, cell: c, periods: periods })),
          cells.length > shown.length
            ? React.createElement('div', { style: { fontSize: 'var(--t-md)', color: T.text2, paddingTop: 2 } }, '其余 ' + (cells.length - shown.length) + ' 格正常（未展开）')
            : null,
        ),
      )
    }
    function CapacityCell({ cell, periods }) {
      // 判据量是**读入 token**（软线 8000 / 硬线 20000，来自 gates.yaml）；条数退成括号里的观察值。
      // 进度条的分母取**硬线**，所以 40% 的条可能已经挂了「超评估线」的徽标（软线在 40% 处）——
      // 读者会以为徽标错了。两条线都在条上画刻度，徽标才和条对得上。
      const cap = cell.hard_tok || cell.soft_tok || 0
      const ratio = cap > 0 && cell.tok != null ? cell.tok / cap : 0
      const softPct = cap > 0 && cell.soft_tok ? Math.min(100, Math.round(cell.soft_tok / cap * 100)) : null
      const over = cell.soft || cell.hard
      const color = cell.hard ? 'var(--acc-red)' : (cell.soft ? 'var(--acc-amber)' : 'var(--acc-green)')
      const dash = cap > 0 ? Math.min(100, Math.round(ratio * 100)) : 0
      return React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, fontSize: 'var(--t-sm)' } },
        React.createElement('span', { style: { width: 6, height: 6, borderRadius: 'var(--r-pill)', background: color, flexShrink: 0 } }),
        React.createElement('span', { title: cell.namespace + ' · ' + cell.category, style: { flex: '1 1 128px', minWidth: 0, color: over ? T.text : T.text2, fontWeight: over ? 700 : 400, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', fontFamily: 'var(--font-mono)', fontSize: 'var(--t-sm)' } },
          cell.namespace + ' · ' + cell.category),
        React.createElement('span', { title: '分母是硬线 ' + (cell.hard_tok || '—') + ' tok；竖线是软线 ' + (cell.soft_tok || '—') + ' tok', style: { position: 'relative', width: 74, height: 5, borderRadius: 'var(--r-pill)', background: T.bg2, overflow: 'hidden', flexShrink: 0 } },
          React.createElement('span', { style: { display: 'block', width: dash + '%', height: '100%', background: color, transition: DUR ? 'width .3s ' + EASE : 'none' } }),
          softPct ? React.createElement('span', { style: { position: 'absolute', left: softPct + '%', top: 0, bottom: 0, width: 1, background: 'var(--acc-amber)', opacity: 0.9 } }) : null),
        React.createElement('span', { style: { width: 72, textAlign: 'right', fontFamily: 'var(--font-mono)', fontWeight: 600, color: over ? color : T.text, flexShrink: 0 } },
          cell.tok != null ? cell.tok + ' tok' : '—',
          React.createElement('span', { style: { color: T.text2, fontWeight: 400 } }, '（' + cell.count + ' 条）')),
        React.createElement(CapacityTrend, { periods: periods, cell: cell, color: color }),
        cell.hard ? React.createElement('span', { style: tinyBadge('var(--d-red)') }, '超硬线') : (cell.soft ? React.createElement('span', { style: tinyBadge('var(--d-amber)') }, '超评估线') : null),
      )
    }

    // ============ 累计读数的面板（设计文档 3.7 的第二张表）============
    // 首屏先答四个问题：覆盖了哪些会话、哪个读数不可解读、哪些条目在变差、本期该做什么。
    // 数据只有两个入口：生成物 `metrics/entry-activity/<部署>.yaml`（条目使用的读入口）与体检判决
    // （`metrics_health.py --json`）。读不到生成物时**只报缺件与重建命令**，不去解析源文件
    // `metrics/entry-activity.d/*.yaml` 自行求和。
    // 现场读数（跨部署）：各部署上报的诊断侧比率。口径在
    // docs/mechanism/diagnosis-observability.md 3.3.1，生成物是 metrics/field.yaml。
    // 只渲染生成物；读不到时给缺件卡与重建命令，**不解析源文件自行求和**。
    function FieldBoard({ field }) {
      if (!field) return null
      const title = '现场读数'
      const fmtRatio = (r) => {
        if (!r || typeof r !== 'object') return '缺分母'
        const ok = Number(r.ok)
        const total = Number(r.total)
        if (!isFinite(ok) || !isFinite(total) || total <= 0) return '缺分母'
        return ok + ' / ' + total
      }
      const fmtDate = (v) => {
        const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(v || ''))
        return m ? (m[2] + '-' + m[3]) : null
      }
      const nText = (v) => (v === null || v === undefined) ? NOT_RECORDED : String(v)
      if (!field.ok) {
        return React.createElement(Block, { title, accent: 'var(--acc-blue)' },
          React.createElement(MissingProduct, {
            what: '现场读数的生成物（metrics/field.yaml）',
            path: 'metrics/field.yaml',
            rebuild: 'python3 scripts/build_field.py',
            detail: field.error,
          }))
      }
      if (field.integrity === 'unparsed') {
        return React.createElement(Block, { title, accent: 'var(--acc-amber)' },
          React.createElement('div', { style: { fontSize: 'var(--t-md)', lineHeight: 'var(--lh-base)', color: T.text } },
            'metrics/field.yaml 里有条目，解析器却一条都没读出来。这一块不可解读，不要把它读成「没有部署上报」。'),
          React.createElement('code', { style: { display: 'block', marginTop: 5, userSelect: 'all', background: T.bg, border: '1px solid var(--hair)', borderRadius: 'var(--r-xs)', padding: '4px 7px', fontSize: 'var(--t-sm)', fontFamily: 'var(--font-mono)', wordBreak: 'break-all' } },
            'python3 scripts/build_field.py --check'))
      }
      const weeks = Array.isArray(field.weeks) ? field.weeks : []
      const coverage = field.coverage || { registered: 0, recent: 0, stale: 0, left: 0 }
      const rowStyle = { display: 'flex', alignItems: 'baseline', gap: 8, padding: '3px 0', borderTop: '1px solid var(--hair)', flexWrap: 'wrap', minWidth: 0 }
      const muted = { fontSize: 'var(--t-sm)', color: T.text2 }
      // host 已经把逐部署的 id / owner / 指标剥掉；这里只拿到覆盖计数。
      const coverageBlock = coverage.registered
        ? React.createElement('div', { style: { fontSize: 'var(--t-tiny)', color: T.text2, paddingTop: 3 } },
            '覆盖：' + coverage.registered + ' 台报过 · ' + coverage.recent + ' 台近期上报'
            + (coverage.stale ? ' · ' + coverage.stale + ' 台超期' : ''))
        : null
      const weekRow = (w) => {
        const debt = (Number(w.unreported_hits) ? ' · 未回报命中 ' + w.unreported_hits : '')
          + (Number(w.pending_hit_sessions)
            ? ' · 挂账待回报 ' + w.pending_hit_sessions + '（最久 ' + nText(w.oldest_pending_days) + ' 天）' : '')
        return React.createElement('div', { key: 'wk:' + w.week, style: rowStyle },
          React.createElement('code', { className: 'sleu-mono', style: { fontSize: 'var(--t-sm)', flexShrink: 0 } }, w.week),
          React.createElement('span', { style: muted }, (Number(w.deployment_count) || 0) + ' 台部署'),
          React.createElement('span', { style: { fontSize: 'var(--t-sm)' } },
            '诊断 ' + nText(w.sessions_total)
            + (Number(w.sessions_in_progress) ? '（在办 ' + w.sessions_in_progress + '）' : '')
            + (Number(w.sessions_duplicate) ? '（重复 ' + w.sessions_duplicate + '）' : '')
            + ' · 命中 ' + nText(w.tier2_hit)
            + ' · 命中单占比 ' + fmtRatio(w.hit_rate)
            + ' · 命中后解决率 ' + fmtRatio(w.resolution_rate)
            + ' · 误诊 ' + fmtRatio(w.misdiagnosis_rate)
            + ' · 路由 ' + fmtRatio(w.routed_accuracy)
            + debt),
        )
      }
      const reviewWindow = Number(field.reviewWindowDays) || 90
      const weekEnd = (week) => {
        const m = /^(\d{4})-W(\d{2})$/.exec(String(week || ''))
        if (!m) return null
        const year = Number(m[1])
        const num = Number(m[2])
        // ISO 周：1 月 4 日所在周是第 1 周；周一为第 0 天。
        const jan4 = new Date(Date.UTC(year, 0, 4))
        const dow = (jan4.getUTCDay() + 6) % 7
        const monday = new Date(jan4.getTime() - dow * 86400000 + (num - 1) * 7 * 86400000)
        return new Date(monday.getTime() + 6 * 86400000)
      }
      const recent = (week) => {
        const end = weekEnd(week)
        return end ? (Date.now() - end.getTime()) <= reviewWindow * 86400000 : false
      }
      const entries = Array.isArray(field.entries) ? field.entries : []
      const references = Array.isArray(field.references) ? field.references : []
      const caseReview = entries.filter(e => Number(e.case_error) > 0 && recent(e.last_bad_week))
      const execLeads = entries.filter(e => Number(e.case_error) === 0
        && Number(e.execution_error) > 0 && recent(e.last_bad_week))
      const refLeads = references.filter(r => Number(r.fix_basis) > 0 && recent(r.last_bad_week))
      const reviewRow = (item, kind) => {
        const title = item.title ? (item.id + ' · ' + item.title) : item.id
        const denom = (Number(item.resolved) || 0) + (Number(item.misdiagnosed) || 0)
        const detail = kind === 'ref'
          ? 'fix_basis ' + nText(item.fix_basis) + ' 次 · 命中 ' + nText(item.hit) + ' / 查询 ' + nText(item.lookups)
          : '误诊 ' + nText(item.misdiagnosed) + ' / 已结局 ' + denom
            + ' · case_error ' + nText(item.case_error) + ' · execution_error ' + nText(item.execution_error)
        return React.createElement('div', { key: kind + ':' + item.id, style: rowStyle },
          React.createElement('code', { className: 'sleu-mono', title: item.id, style: { fontSize: 'var(--t-sm)', flexShrink: 0, maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis' } }, title),
          item.category ? React.createElement('span', { style: muted }, item.category) : null,
          kind === 'ref' ? React.createElement('span', { style: tinyBadge('var(--d-purple)'), title: 'fix 依据疑似失效：这是线索，不是 reference 错的判决；不自动退役' }, '疑似失效')
            : (Number(item.case_error) === 0 ? React.createElement('span', { style: tinyBadge('var(--d-amber)'), title: '这些误诊归因为执行错：下一步改 skill 或流程，不要改 case' }, '执行错为主') : null),
          React.createElement('span', { style: { fontSize: 'var(--t-sm)' } }, detail),
          React.createElement('span', { style: { ...muted, flexShrink: 0 } },
            '部署 ' + nText(item.deployments) + ' 台 · 最后 ' + (item.last_bad_week || '——')),
        )
      }
      const reviewEmpty = (caseReview.length + execLeads.length + refLeads.length) === 0
      const reviewBlock = (entries.length + references.length) > 0
        ? React.createElement(React.Fragment, null,
            React.createElement('div', { style: { fontSize: 'var(--t-tiny)', color: T.text2, paddingTop: 8 } },
              '待复审（最近 ' + reviewWindow + ' 天；只列有坏结局的条目，计数累计）'),
            reviewEmpty
              ? React.createElement('div', { style: { ...muted, paddingTop: 2 } },
                  '近期没有待复审条目；累计 ' + (entries.length + references.length) + ' 条坏条目已退出行动面。')
              : React.createElement(React.Fragment, null,
                  caseReview.map(e => reviewRow(e, 'case')),
                  execLeads.map(e => reviewRow(e, 'exec')),
                  refLeads.map(r => reviewRow(r, 'ref')),
                ),
          )
        : null
      const asOf = fmtDate(field.asOf) || (field.asOf ? String(field.asOf) : null)
      return React.createElement(Block, {
        title,
        accent: 'var(--acc-blue)',
        right: React.createElement('span', { style: { fontSize: 'var(--t-tiny)', color: T.text2 } },
          '累计口径' + (asOf ? ' · 截至 ' + asOf : '')),
      },
        !coverage.registered
          ? React.createElement('div', { style: { fontSize: 'var(--t-md)', lineHeight: 'var(--lh-base)', color: T.text2 } },
              '还没有部署上报。知识整理收尾跑一次 ',
              React.createElement('code', { className: 'sleu-mono', style: { userSelect: 'all' } }, 'python3 scripts/metrics_field.py --apply'),
              ' 即可。')
          : coverageBlock,
        reviewBlock,
        weeks.length
          ? React.createElement(React.Fragment, null,
              React.createElement('div', { style: { fontSize: 'var(--t-tiny)', color: T.text2, paddingTop: 8 } }, '按周累计（把截至当周各部署的最新计数相加）'),
              weeks.map(weekRow),
            )
          : null,
        React.createElement('div', { style: { marginTop: 7, fontSize: 'var(--t-tiny)', color: T.text2, lineHeight: 'var(--lh-base)' } },
          '口径：每台部署取最新一份全量累计，按周把各部署计数相加；比率按分母加权，缺分母写「缺分母」不写 0。趋势点是累计值，不是当周增量。待复审列表只出跨部署合计，不出按部署的条目明细。来源 scripts/build_field.py（读 metrics/field.d/ 与 metrics/entry-activity.d/）。'),
      )
    }

    function EntryActivityBoard({ ea, health, verdict, onCopy, copied }) {
      if (!ea) return null
      const refTitles = (health && health.references && health.references.titles) || null
      const caseTotal = (health && health.cases && typeof health.cases.total === 'number') ? health.cases.total : null
      const copyBtn = (text, key) => React.createElement('button', {
        type: 'button', onClick: () => onCopy(text, key),
        style: { background: 'transparent', border: '1px solid ' + T.border, color: T.text2, borderRadius: 'var(--r-pill)', padding: '0 8px', fontSize: 'var(--t-tiny)', cursor: 'pointer', flexShrink: 0 },
      }, copied === key ? '已复制' : '复制')
      if (!ea.ok) {
        return React.createElement(Block, { title: '累计读数', accent: 'var(--acc-amber)' },
          React.createElement(MissingProduct, {
            what: '条目使用记录的生成物（' + ea.dir + '/<部署>.yaml）',
            path: (ea.files && ea.files.length ? ea.dir + '/' + ea.files.join('、') : ea.dir + '/<部署>.yaml'),
            rebuild: ea.rebuild, detail: ea.error,
          }))
      }
      // —— ① 覆盖 ——
      const wk = ea.weeks.length ? ea.weeks[ea.weeks.length - 1] : null
      const cover = React.createElement(Block, {
        title: '累计读数', accent: 'var(--acc-blue)',
        right: React.createElement('span', { style: { fontSize: 'var(--t-tiny)', color: T.text2 } }, ea.file || ''),
      },
        React.createElement('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: '2px 14px' } },
          React.createElement(Cell, { label: '部署', value: ea.covered.deployment, mono: true }),
          React.createElement(Cell, { label: '期号', value: ea.weeks.length ? ea.weeks.join('、') : null, note: ea.weeks.length ? '共 ' + ea.weeks.length + ' 期' : '生成物没记期号' }),
          React.createElement(Cell, { label: '记录运行次数', value: ea.covered.runs !== null ? thousands(ea.covered.runs) + ' 次' : null }),
          React.createElement(Cell, { label: '检出', value: ea.covered.checkouts.length ? ea.covered.checkouts.join('、') : null, mono: true }),
          React.createElement(Cell, { label: '本机明细', value: ea.localDetailCount !== null ? thousands(ea.localDetailCount) + ' 份' : null, note: '每份 = 一次诊断（与上面的运行次数不是一个量）' }),
          React.createElement(Cell, { label: '全库案例', value: caseTotal !== null ? thousands(caseTotal) + ' 条' : null, note: '读侧视图里的条目数，用作零选中的分母' }),
        ))
      // —— ② 不可解读：缺分母的读数（不写 0）——
      const unread = []
      const rd = (verdict && verdict.readability) || {}
      for (const k of Object.keys(rd)) {
        if (rd[k] && rd[k].readable === false) unread.push({ label: rd[k].label || k, why: rd[k].why || '分母为 0' })
      }
      if (!verdict) unread.push({ label: '缺分母的读数', why: '体检判决不可用或还没回来：哪条读数缺分母、缺的是哪个，这一步判不了' })
      if (!ea.weeks.length) unread.push({ label: '本期增量', why: '生成物里没有任何期号，读不出"本期"' })
      if (caseTotal === null) unread.push({ label: '长期零选中的分母', why: '知识库读侧视图读不到（knowledge/_index/*.list），全库案例数取不到' })
      if (ea.caseMetaError) unread.push({ label: '条目标题', why: ea.caseMetaError + '：标题与分数读不到，排行仍按 id 与计数显示' })
      // —— ④ 两张榜的数据 ——
      const metaOf = (id) => (ea.caseMeta && ea.caseMeta[id]) ? ea.caseMeta[id] : null
      const titleOf = (id) => {
        const m = metaOf(id)
        if (m && m.title) return m.title
        if (refTitles && refTitles[id]) return refTitles[id]
        return null
      }
      const nText = (v) => (v === null || v === undefined) ? NOT_RECORDED : String(v)
      const caseCounts = (c) => '选中 ' + nText(c.selected) + ' · 读正文 ' + nText(c.loaded) + ' · 解决 ' + nText(c.resolved)
        + ' · 误诊 ' + nText(c.misdiagnosed) + ' · 自证 ' + nText(c.selfResolved) + ' · 排除 ' + nText(c.excluded)
      const refCounts = (r) => '查询 ' + nText(r.lookups) + ' · 命中 ' + nText(r.hit) + ' · 未命中 ' + nText(r.miss) + ' · 未查 ' + nText(r.skipped)
      const weeklyCases = []
      const weeklyRefs = []
      if (wk) {
        for (const c of ea.cases) {
          if (c.baseline) continue
          const w = c.byWeek[wk] || {}
          const cw = {
            id: c.id, title: titleOf(c.id), baseline: c.baseline,
            selected: w.selected === undefined ? 0 : w.selected, loaded: w.loaded === undefined ? 0 : w.loaded,
            resolved: w.resolved === undefined ? 0 : w.resolved, misdiagnosed: w.misdiagnosed === undefined ? 0 : w.misdiagnosed,
            selfResolved: w.selfResolved === undefined ? 0 : w.selfResolved, excluded: w.excluded === undefined ? 0 : w.excluded,
          }
          const sum = (cw.selected || 0) + (cw.loaded || 0) + (cw.resolved || 0) + (cw.misdiagnosed || 0) + (cw.excluded || 0)
          if (sum > 0) weeklyCases.push(cw)
        }
        for (const r of ea.references) {
          const w = r.byWeek[wk] || {}
          const rw = {
            id: r.id, title: titleOf(r.id),
            lookups: w.lookups === undefined ? 0 : w.lookups, hit: w.hit === undefined ? 0 : w.hit,
            miss: w.miss === undefined ? 0 : w.miss, skipped: w.skipped === undefined ? 0 : w.skipped,
            lastWeek: r.lastWeek,
          }
          if ((rw.lookups || 0) + (rw.hit || 0) + (rw.miss || 0) > 0) weeklyRefs.push(rw)
        }
        weeklyCases.sort((a, b) => (b.selected + b.excluded) - (a.selected + a.excluded))
        weeklyRefs.sort((a, b) => b.lookups - a.lookups)
      }
      const cumCases = ea.cases.slice()
        .sort((a, b) => (b.selected || 0) - (a.selected || 0) || String(a.id).localeCompare(String(b.id)))
        .map(c => Object.assign({}, c, { title: titleOf(c.id) }))
      const cumRefs = ea.references.slice()
        .sort((a, b) => (b.lookups || 0) - (a.lookups || 0) || String(a.id).localeCompare(String(b.id)))
        .map(r => Object.assign({}, r, { title: titleOf(r.id) }))
      // 样本量：案例按选中次数、先验按查询次数。小于 5 的标「小样本」——计数照读，比率不要读。
      const sampleOf = (x, kind) => kind === 'ref'
        ? (x.lookups || 0)
        : (x.selected === null || x.selected === undefined ? 0 : x.selected) + (x.resolved || 0) + (x.misdiagnosed || 0)
      // 「最后」列：案例行读 last_hit，先验行读 recent 里最近一次运行所处的周。
      // 两条"没有值"的原因要分开说——「还没有解决或误诊的记录」是**真实状态**，
      // 「本次没记」是生成物没写下这一格；写成一个词会让读者以为后者也只是"还没有"。
      const lastTextOf = (x, kind) => {
        const v = kind === 'case' ? x.lastHit : x.lastWeek
        if (v) return v
        if (kind === 'case') {
          return ((x.resolved || 0) + (x.misdiagnosed || 0)) > 0 ? NOT_RECORDED : '还没有解决或误诊的记录'
        }
        return (x.lookups || 0) > 0 ? NOT_RECORDED : '还没有查询记录'
      }
      const rankRow = (x, kind, cumulative) => {
        const small = cumulative && sampleOf(x, kind) > 0 && sampleOf(x, kind) < 5
        return React.createElement('div', { key: kind + ':' + x.id, style: { display: 'flex', alignItems: 'baseline', gap: 8, padding: '3px 0', borderTop: '1px solid var(--hair)', flexWrap: 'wrap', minWidth: 0 } },
          React.createElement('code', { className: 'sleu-mono', style: { fontSize: 'var(--t-sm)', flexShrink: 0, maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis' }, title: x.id }, x.id),
          React.createElement('span', { style: { flex: '1 1 140px', minWidth: 0, fontSize: 'var(--t-sm)', color: T.text2, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }, title: x.title || '' }, x.title || '（标题未读到）'),
          x.baseline ? React.createElement('span', { style: tinyBadge('var(--d-gray)'), title: '这一行的计数来自搬运行（kind: baseline），不计入本期增量' }, '基线') : null,
          small ? React.createElement('span', { style: tinyBadge('var(--d-amber)'), title: '这一条的样本量小于 5：计数可以读，比率不要读' }, '小样本') : null,
          React.createElement('span', { className: 'sleu-num', style: { fontSize: 'var(--t-sm)', color: T.text } }, kind === 'case' ? caseCounts(x) : refCounts(x)),
          cumulative ? React.createElement('span', { style: { fontSize: 'var(--t-tiny)', color: T.text2, flexShrink: 0 } },
            '最后 ' + lastTextOf(x, kind)) : null,
        )
      }
      // 一张表 + 本期/累计双列（评审建议的形态 1）。
      // 为什么改：四张榜平铺时，"本期 vs 累计"要跨两段比对；而且只有一周记录时两段内容几乎相同。
      // 并成一张表后，同一行内直接看到"这周用了几次 / 历史上用了多少次"。
      // 三条约束来自评审：① 没有回报就不写 0，写「无人回报」；② 本期为 0 而累计 > 0 的行标出来；
      // ③ 并列时不假装有名次，只按累计降序 + id，并写明"并列"。
      const TIE = (rows, key) => {
        const seen = {}
        for (const r of rows) { const v = r[key] || 0; if (v > 0) seen[v] = (seen[v] || 0) + 1 }
        return Object.keys(seen).some(v => seen[v] > 1)
      }
      const weekCaseMap = {}
      for (const w of weeklyCases) weekCaseMap[w.id] = w
      const weekRefMap = {}
      for (const w of weeklyRefs) weekRefMap[w.id] = w
      const anyFeedback = ea.cases.some(c => (c.resolved || 0) + (c.misdiagnosed || 0) > 0)
      const cell = (v, opts) => React.createElement('span', {
        className: 'sleu-num',
        style: { textAlign: 'right', fontSize: 'var(--t-tiny)', color: (opts && opts.dim) ? T.text2 : T.text, whiteSpace: 'nowrap' },
      }, v)
      const headRow = (cols) => React.createElement('div', { style: { display: 'grid', gridTemplateColumns: cols.map(c => c.w).join(' '), gap: 8, padding: '0 0 4px', borderBottom: '1px solid ' + T.border } },
        cols.map(c => React.createElement('span', { key: c.k, style: { fontSize: 'var(--t-md2)', color: T.text2, textAlign: c.r ? 'right' : 'left' } }, c.k)))
      const caseCols = [{ k: '条目', w: 'minmax(0,1fr)' }, { k: '本期', w: '42px', r: 1 }, { k: '累计', w: '42px', r: 1 },
        { k: anyFeedback ? '解决' : '回报', w: anyFeedback ? '42px' : '58px', r: 1 },
        { k: anyFeedback ? '误诊' : '', w: anyFeedback ? '42px' : '0px', r: 1 },
        { k: '排除', w: '42px', r: 1 }, { k: '最后', w: '62px', r: 1 }]
      const refCols = [{ k: '先验条目', w: 'minmax(0,1fr)' }, { k: '本期', w: '42px', r: 1 }, { k: '累计', w: '42px', r: 1 },
        { k: '命中', w: '42px', r: 1 }, { k: '未命中', w: '48px', r: 1 }, { k: '未查', w: '42px', r: 1 }, { k: '最后', w: '62px', r: 1 }]
      const mergedRow = (x, kind) => {
        const isRef = kind === 'ref'
        const w = isRef ? weekRefMap[x.id] : weekCaseMap[x.id]
        const now = isRef ? ((w && w.lookups) || 0) : ((w && w.selected) || 0)
        const cum = isRef ? (x.lookups || 0) : (x.selected || 0)
        const cols = isRef ? refCols : caseCols
        const title = x.title || ''
        return React.createElement('div', { key: x.id, style: { display: 'grid', gridTemplateColumns: cols.map(c => c.w).join(' '), gap: 8, padding: '3px 0', borderBottom: '1px solid ' + T.bg2, alignItems: 'baseline' } },
          React.createElement('span', { title: title, style: { minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } },
            React.createElement('code', { className: 'sleu-mono', style: { fontSize: 'var(--t-tiny)', color: T.text } }, x.id),
            title ? React.createElement('span', { style: { fontSize: 'var(--t-tiny)', color: T.text2, marginLeft: 6 } }, title.slice(0, 42)) : null),
          cell(now || (cum ? '—' : '0'), { dim: !now }),
          cell(cum),
          ...(isRef
            ? [cell(x.hit || 0), cell(x.miss || 0), cell(x.skipped || 0)]
            : (anyFeedback
                ? [cell(x.resolved || 0), cell(x.misdiagnosed || 0)]
                : [React.createElement('span', { key: 'fb', style: { textAlign: 'right', fontSize: 'var(--t-md2)', color: T.text2, whiteSpace: 'nowrap' } }, '无人回报'), null])),
          cell(isRef ? (x.lastWeek || '—') : (x.lastHit || '—'), { dim: true }))
      }
      const section = (label, kind, rows, cols) => React.createElement('div', { style: { marginTop: 8 } },
        React.createElement('div', { style: { fontSize: 'var(--t-sm)', fontWeight: 600, marginBottom: 3 } }, label),
        rows.length
          ? React.createElement('div', null, headRow(cols), rows.slice(0, 12).map(x => mergedRow(x, kind)),
              rows.length > 12 ? React.createElement('div', { style: { fontSize: 'var(--t-tiny)', color: T.text2, marginTop: 3 } }, '另有 ' + (rows.length - 12) + ' 条未列出（按累计降序）') : null)
          : React.createElement('div', { style: { fontSize: 'var(--t-sm)', color: T.text2, marginTop: 3 } }, NOT_RECORDED + '：这一期没有任何条目被用到'))
      const usage = React.createElement(Block, {
        title: '条目使用', accent: 'var(--acc-green)',
        right: React.createElement('span', { style: { fontSize: 'var(--t-tiny)', color: T.text2 } },
          wk ? ('「本期」= ' + wk + ' · 「累计」= 全部期') : '生成物没有期号'),
      },
        wk ? null : React.createElement('div', { style: { fontSize: 'var(--t-sm)', color: T.text2, marginTop: 3 } }, UNREADABLE + '：生成物没有期号，本期列不可读'),
        section('案例' + (TIE(cumCases, 'selected') ? '（按累计选中降序；并列的按 id，不代表名次）' : ''), 'case', cumCases, caseCols),
        section('先验' + (TIE(cumRefs, 'lookups') ? '（按累计查询降序；并列的按 id，不代表名次）' : ''), 'ref', cumRefs, refCols),
        React.createElement('div', { style: { marginTop: 5, color: T.text2, fontSize: 'var(--t-tiny)', lineHeight: 'var(--lh-base)' } },
          anyFeedback
            ? '「解决 / 误诊」由现场回报派生；「排除」是被候选过滤丢掉，与「被使用」是两件事。'
            : '「解决 / 误诊」这一列本期没有任何回报，所以写「无人回报」而不是 0——0 会被读成"用了但没用"。'),
      )
      // —— ⑤ 长期零选中（不据此退休）——
      const neverSelected = ea.cases.filter(c => c.selected === 0 && !c.baseline)
      const neverIds = neverSelected.slice(0, 8).map(c => c.id)
      const baselineRows = ea.cases.filter(c => c.baseline).length
      const zeroBlock = React.createElement(Block, { title: '长期零选中', accent: 'var(--acc-gray)' },
        React.createElement('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: '2px 14px' } },
          React.createElement(Cell, {
            label: '本期与跨期都没被选中的案例',
            value: caseTotal !== null ? thousands(neverSelected.length) + ' 条' : null,
            note: caseTotal !== null ? (caseTotal ? '分母 ' + thousands(caseTotal) + ' 条（全库案例）' : null) : null,
          }),
          React.createElement(Cell, { label: '生成物的 cold（另一口径）', value: ea.coldCases !== null ? thousands(ea.coldCases) + ' 条' : null, note: '按有没有非搬运行记录算，与上面的集合不同' }),
          React.createElement(Cell, { label: '从未被查过的先验', value: ea.coldNeverLookedUp.length ? thousands(ea.coldNeverLookedUp.length) + ' 条' : null }),
          React.createElement(Cell, { label: '只有搬运行的案例', value: baselineRows ? thousands(baselineRows) + ' 条' : '0 条', note: '它们的计数来自搬运行，不参与"有没有被选中"的判断' }),
        ),
        neverIds.length ? React.createElement(LineRow, { label: '举例' },
          neverIds.map(id => React.createElement('code', { key: id, className: 'sleu-mono', style: { marginRight: 8, color: T.text2 } }, id))
          .concat(neverSelected.length > neverIds.length ? [React.createElement('span', { key: 'more', style: { color: T.text2 } }, '等 ' + neverSelected.length + ' 条')] : [])) : null,
        React.createElement('div', { style: { marginTop: 5, fontSize: 'var(--t-sm)', color: T.warn, lineHeight: 'var(--lh-base)' } },
          '不据此退休：零选中只说明这一期没有被用到，先查症状词面与标签是否覆盖，再决定动不动条目。'),
      )
      // —— ⑥ 过程动作成本（按工具；生成物只有按工具的分位，逐次明细在本机）——
      // 过程动作成本：**按 p90 排**（回答"哪个动作最费时间"），并把「等人的 / 等后台任务」
      // 单列出去——ask_user_question 的 p50 是十几分钟，混进来会把模型动作全压成 0。
      const WAIT_TOOLS = { ask_user_question: '等人回答', job_output: '等后台任务', job_kill: '等后台任务' }
      const allTools = ea.tools.slice()
      const actTools = allTools.filter(t => !WAIT_TOOLS[t.name])
        .sort((a, b) => (b.p90 || b.p50 || 0) - (a.p90 || a.p50 || 0))
      const waitTools = allTools.filter(t => WAIT_TOOLS[t.name])
        .sort((a, b) => (b.p90 || b.p50 || 0) - (a.p90 || a.p50 || 0))
      const maxP90 = Math.max(1, ...actTools.map(t => t.p90 || t.p50 || 0))
      // 异常值：p90 超过一小时的多半是"并行调用被拉长"或"等了很久"，不是工具本身慢。
      // 标出来而不是照原值印，否则读者会把 11.2 h 当成"读文件要 11 小时"。
      const OUTLIER = 60 * 60 * 1000
      const toolLine = (t, isWait) => React.createElement('div', {
        key: t.name, style: { display: 'grid', gridTemplateColumns: 'minmax(0,1fr) 62px 96px 76px', gap: 8, alignItems: 'center', padding: '3px 0', borderTop: '1px solid var(--hair)' },
      },
        React.createElement('div', { style: { minWidth: 0, display: 'flex', gap: 6, alignItems: 'baseline' } },
          React.createElement('code', { title: t.name, className: 'sleu-mono', style: { fontSize: 'var(--t-sm)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0 } }, t.name),
          isWait ? React.createElement('span', { style: { fontSize: 'var(--t-md2)', color: T.text2, whiteSpace: 'nowrap' } }, WAIT_TOOLS[t.name]) : null),
        React.createElement('span', { className: 'sleu-num', style: { fontSize: 'var(--t-tiny)', textAlign: 'right', color: T.text2 } }, nText(t.calls) + ' 次'),
        React.createElement('div', { style: { height: 8, background: 'var(--hair)', borderRadius: 2, overflow: 'hidden' } },
          React.createElement('i', { style: { display: 'block', height: '100%', width: Math.max(2, Math.round((t.p90 || t.p50 || 0) / maxP90 * 100)) + '%', background: isWait ? 'var(--acc-amber, ' + T.warn + ')' : 'var(--acc-purple, #7c3aed)', opacity: 0.8 } })),
        React.createElement('span', { className: 'sleu-num', style: { fontSize: 'var(--t-tiny)', textAlign: 'right', color: (t.p90 || 0) > OUTLIER ? T.warn : T.text } },
          'p90 ' + (msText(t.p90) || NOT_RECORDED) + ((t.p90 || 0) > OUTLIER ? ' ⚠' : '')))
      const toolsBlock = React.createElement(Block, {
        title: '过程动作成本', accent: 'var(--acc-purple)',
        right: React.createElement('span', { style: { fontSize: 'var(--t-tiny)', color: T.text2 } }, '按 p90 排（越靠上越费时间）'),
      },
        actTools.length
          ? React.createElement('div', null, actTools.slice(0, 8).map(t => toolLine(t, false)))
          : React.createElement('div', { style: { fontSize: 'var(--t-sm)', color: T.text2, marginTop: 3 } },
              NOT_RECORDED + '：生成物的 tools 段是空的（本机没有可汇总的逐次工具调用明细）'),
        waitTools.length ? React.createElement('div', { style: { marginTop: 8 } },
          React.createElement('div', { style: { fontSize: 'var(--t-md2)', letterSpacing: '.1em', color: T.text2, marginBottom: 2 } }, '等人的 / 等后台任务（不与上面比）'),
          waitTools.map(t => toolLine(t, true))) : null,
        React.createElement('div', { style: { marginTop: 6, color: T.text2, fontSize: 'var(--t-md2)', lineHeight: 'var(--lh-base)' } },
          'p50 / p90 是跨运行按调用次数加权的均值，量级读数。带 ⚠ 的 p90 超过一小时——多半是并行调用被拉长或等了很久，不是工具本身慢。'))
      // —— ⑦ 变差的读数（读数 · 阈值或对照 · 一条动作）——
      const fails = (verdict && Array.isArray(verdict.findings) ? verdict.findings : []).filter(f => f.level === 'fail')
      const worseBlock = React.createElement(Block, {
        title: '变差的读数', accent: 'var(--acc-amber)',
        right: React.createElement('span', { style: { fontSize: 'var(--t-tiny)', color: T.text2 } }, fails.length ? fails.length + ' 条越界或退化' : '本期没有越界'),
      },
        fails.length
          ? React.createElement('div', null, fails.map((f, i) => React.createElement('div', {
              key: i, style: { padding: '5px 0', borderTop: i ? '1px solid var(--hair)' : 'none' },
            },
              React.createElement('div', { style: { fontSize: 'var(--t-sm)', color: T.text, lineHeight: 'var(--lh-base)' } }, f.plain || f.text),
              f.plain && f.text && f.plain !== f.text ? React.createElement('div', { style: { fontSize: 'var(--t-tiny)', color: T.text2, marginTop: 2, lineHeight: 'var(--lh-base)' } }, '读数：' + f.text) : null,
              React.createElement('div', { style: { fontSize: 'var(--t-sm)', color: T.text2, marginTop: 3, display: 'flex', alignItems: 'baseline', gap: 6, flexWrap: 'wrap' } },
                React.createElement('span', { style: { color: T.warn, flexShrink: 0 } }, '动作'),
                React.createElement('span', { style: { flex: '1 1 200px', minWidth: 0, wordBreak: 'break-word' } }, f.action || '（判据没给动作，分母补上后这一项才算得出来）'),
                f.action ? copyBtn(f.action, 'ea-worse:' + i) : null,
              ),
            )))
          : React.createElement('div', { style: { fontSize: 'var(--t-sm)', color: T.text2, marginTop: 3 } },
              '体检判决里没有 fail 项。这一格只说"没报越界"，判据覆盖面见上面的「需处理」。'),
      )
      // —— ⑧ 本期该做（三到五条；凑不满就照实少写，不补凑数条目）——
      const todos = []
      for (const f of fails) if (f.action && todos.indexOf(f.action) < 0) todos.push(f.action)
      const cc = (verdict && Array.isArray(verdict.candidate_commands)) ? verdict.candidate_commands : []
      for (const c of cc) {
        const t = (c.label ? c.label + '：' : '') + (c.command || '')
        if (t && todos.indexOf(t) < 0) todos.push(t)
      }
      const todoTop = todos.slice(0, 5)
      const todoBlock = React.createElement(Block, {
        title: '本期该做', accent: 'var(--acc-red)',
        right: React.createElement('span', { style: { fontSize: 'var(--t-tiny)', color: T.text2 } }, todoTop.length ? todoTop.length + ' 条' : '无'),
      },
        todoTop.length
          ? React.createElement('div', null, todoTop.map((t, i) => React.createElement('div', {
              key: i, style: { display: 'flex', alignItems: 'baseline', gap: 8, marginTop: 4, minWidth: 0 },
            },
              React.createElement('span', { className: 'sleu-num', style: { color: T.text2, fontSize: 'var(--t-sm)', flexShrink: 0 } }, (i + 1) + '.'),
              React.createElement('span', { style: { flex: 1, minWidth: 0, fontSize: 'var(--t-sm)', lineHeight: 'var(--lh-base)', wordBreak: 'break-word' } }, t),
              copyBtn(t, 'ea-todo:' + i),
            )))
          : React.createElement('div', { style: { fontSize: 'var(--t-sm)', color: T.text2, marginTop: 3 } }, '没有要做的：判决没有越界，也没有候补命令。'),
        todos.length > todoTop.length
          ? React.createElement('div', { style: { marginTop: 4, fontSize: 'var(--t-tiny)', color: T.text2 } }, '另 ' + (todos.length - todoTop.length) + ' 条在判决区，未重复列出。')
          : null,
      )
      // —— ③ 需处理：条数与判据评估进度（"没报越界"与"没被检查"分开）——
      const cov = (verdict && verdict.coverage) || {}
      const needBlock = React.createElement(Block, { title: '需处理', accent: 'var(--acc-blue)' },
        React.createElement('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: '2px 14px' } },
          React.createElement(Cell, {
            label: '待处理',
            value: verdict ? (fails.length ? fails.length + ' 项越界或退化' : '0 项越界') : null,
            missingText: UNREADABLE, note: verdict ? null : '体检判决不可用或还没回来',
          }),
          React.createElement(Cell, {
            label: '判据评估进度',
            value: (cov.gates_total !== undefined && cov.gates_total !== null) ? (cov.gates_evaluated + ' / ' + cov.gates_total + ' 条判据已评估') : null,
            missingText: UNREADABLE,
          }),
          React.createElement(Cell, {
            label: '可解读性',
            value: (cov.readability_total !== undefined && cov.readability_total !== null) ? (cov.readability_evaluated + ' / ' + cov.readability_total + ' 条已判') : null,
            missingText: UNREADABLE,
          }),
        ))
      const unreadableBlock = React.createElement(Block, { title: '不可解读', accent: 'var(--acc-purple)' },
        unread.length
          ? React.createElement('div', null, unread.map((u, i) => React.createElement('div', { key: i, style: { marginTop: i ? 5 : 2, minWidth: 0 } },
              React.createElement('div', { style: { fontSize: 'var(--t-sm)', fontWeight: 600 } }, u.label),
              React.createElement('div', { style: { fontSize: 'var(--t-tiny)', color: T.text2, lineHeight: 'var(--lh-base)', marginTop: 1 } }, '缺的分母或来源：' + u.why),
            )))
          : React.createElement('div', { style: { fontSize: 'var(--t-sm)', color: T.text2, marginTop: 3 } }, '这一期没有缺分母的读数。'),
        React.createElement('div', { style: { marginTop: 5, fontSize: 'var(--t-tiny)', color: T.text2, lineHeight: 'var(--lh-base)' } },
          '不可解读 ≠ 0：没有数据与"读数是 0"是两件事。样本量小于 5 的条目在榜上标「小样本」。'))
      return React.createElement('div', { style: { marginBottom: 12 } },
        // 「变差的读数」与「本期该做」不再单独出块：判决里已经逐条给了判据、处置与可复制指令，
        // 同一批 fail 在四处各说一遍是这一屏最大的重复来源（评审逐行列了四处行号）。
        cover, unreadableBlock, needBlock, usage, zeroBlock, toolsBlock)
    }


    function MetricsView(props) {
      const sessionId = props && props.sessionId
      const [state, setState] = React.useState({ loading: true, data: null })
      const [health, setHealth] = React.useState(null)
      const [proc, setProc] = React.useState(null)
      // 判决（闭环体检）：首屏的真正主角。缺它时如实报"体检不可用"，不假装一切正常。
      const [verdict, setVerdict] = React.useState(null)
      const [kindFilter, setKindFilter] = React.useState('live')
      const [showDataNote, setShowDataNote] = React.useState(false)
      const [fbCmd, setFbCmd] = React.useState(false)
      const [copied, setCopied] = React.useState(null)
      // 展开的期（默认只展开最近 2 个 live 期——"变了什么"优先，历史期收起来）
      const [openPeriods, setOpenPeriods] = React.useState(null)
      const [histOpen, setHistOpen] = React.useState(false)
      // 体检中：只在**显式重跑**时为真（首屏那次由 verdict 为 null 表达"读取中"，见 verdictPending）
      const [verdictBusy, setVerdictBusy] = React.useState(false)
      // 重跑体检：`refresh: true` 让 host 绕过复用窗口（窗口内切走再切回不重跑，见 panel-host.js）。
      // 原先读者没有任何出口——host 按 cwd 永久缓存，改了脚本或数据也只能重载插件。
      const refreshVerdict = () => {
        setVerdictBusy(true)
        setVerdict(null)
        host.call('ascend-metrics-verdict', { sessionId: sessionId || null, refresh: true })
          .then(r => setVerdict(r && r.ok ? r.verdict : { __error: (r && r.error) || '体检无返回' }))
          .catch(e => setVerdict({ __error: 'RPC 失败: ' + String(e && e.message || e) }))
          .then(() => setVerdictBusy(false))
      }
      React.useEffect(() => {
        let alive = true
        host.call('ascend-metrics-load', { sessionId: sessionId || null })
          .then(r => { if (alive) setState({ loading: false, data: r }) })
          .catch(() => { if (alive) setState({ loading: false, data: { ok: false, error: 'Host RPC 失败' } }) })
        host.call('ascend-kb-health', { sessionId: sessionId || null })
          .then(r => { if (alive) setHealth(r && r.ok ? r : null) })
          .catch(() => { if (alive) setHealth(null) })
        host.call('ascend-process-health', { sessionId: sessionId || null })
          .then(r => { if (alive) setProc(r && r.ok ? r : null) })
          .catch(() => { if (alive) setProc(null) })
        host.call('ascend-metrics-verdict', { sessionId: sessionId || null })
          .then(r => { if (alive) setVerdict(r && r.ok ? r.verdict : { __error: (r && r.error) || '体检无返回' }) })
          .catch(e => { if (alive) setVerdict({ __error: 'RPC 失败: ' + String(e && e.message || e) }) })
        return () => { alive = false }
      }, [sessionId])

      const base = { fontFamily: 'var(--font-sans)', fontSize: 'var(--t-base)', color: T.text }
      if (state.loading) return React.createElement('div', { className: 'sleu', style: { ...base, padding: 20 } },
        [0, 1, 2].map(i => React.createElement('div', { key: i, className: 'sleu-skel', style: { height: i === 0 ? 40 : 64, marginBottom: 10 } })))
      const r = state.data
      // timeline 读不到时**不再整页早退**：判决、知识库健康、累计读数都不经过 timeline
      // （host 侧就是这么分的），早退等于把"能用的一半"也一起藏了——旧实现如此，并且
      // host 的提示文案还写着"闭环判决仍然可用"，界面与承诺相反。
      const timelineError = (!r || !r.ok) ? ((r && r.error) || '未知错误') : null
      const timelineUnparsed = !timelineError && !!(r && r.integrity === 'unparsed')
      // 判决与 timeline 是两条独立 RPC；verdict 仍为 null 表示"还没回来"，不是"没问题"。
      const verdictPending = verdict === null

      const verdictErr = verdict && verdict.__error ? verdict.__error : null
      const vd = verdictErr ? null : verdict
      // 不可解读指标（gates.yaml 的 readability 判据，由 metrics_health.py 判定、host 透传）：
      // 分母为 0 的指标必须被标出来，绝不能安静地显示成 0——"没人回报"≠"没有误诊"。
      const unreadable = {}
      if (vd && vd.readability) {
        Object.keys(vd.readability).forEach(k => {
          if (vd.readability[k] && vd.readability[k].readable === false) unreadable[k] = vd.readability[k].why || true
        })
      }
      const isUnreadable = (key, metricName) => !!(unreadable[key] || unreadable[metricName])

      const periods = (!timelineError && r && Array.isArray(r.periods)) ? r.periods : []
      // 指标强度档（3.6 的最后一问「这个数怎么来的」）：随 timeline 一并从 gates.yaml 带下来。
      // 取不到就是空表——那时不挂强度徽标（不默认成确定性），并在期卡顶部汇总一次缺口。
      const strengthOf = (!timelineError && r && r.metricStrength && typeof r.metricStrength === 'object') ? r.metricStrength : {}
      // 强度缺口的**唯一**提示位：把没在 gates.yaml 里声明强度的指标名字列一次。
      // 逐行挂徽标时它会被读成"面板坏了"（知识库健康那些计数行根本不参与强度体系）。
      const strengthMissing = (function () {
        const seen = {}
        for (const p of periods) for (const k of Object.keys(p.metrics || {})) {
          if (!(k in (typeof strengthOf === 'object' && strengthOf ? strengthOf : {}))) seen[k] = 1
        }
        return Object.keys(seen)
      })()
      const liveCount = periods.filter(p => p.kind === 'live').length
      const order = { live: 0, replay: 1, example: 2 }
      // 期次新旧：**以期号里的周序为主、recorded_at 为辅**。只用 recorded_at 会有并列：
      // 实测 2026-W35-live1 与 2026-W36-live2 的 recorded_at 都是 2026-08-31（早期补录），
      // 并列时稳定排序保留文件顺序，于是"最新两期"里混进 W35（比 W36 旧一周）。
      const weekKey = (p) => {
        const w = /(\d{4})-W(\d{2})/.exec(String((p && p.period) || ''))
        return w ? Number(w[1]) * 100 + Number(w[2]) : -1
      }
      const dateKey = (p) => {
        const ra = /^(\d{4})-(\d{2})-(\d{2})/.exec(String((p && p.recorded_at) || ''))
        return ra ? Number(ra[1] + ra[2] + ra[3]) : -1
      }
      const newer = (a, b) => (weekKey(a) - weekKey(b)) || (dateKey(a) - dateKey(b))
        || String(a && a.period).localeCompare(String(b && b.period))
      // 展示顺序：kind 优先（live 在前），同 kind 内**按时间倒序**——默认展开的两期必须是
      // 最新的两期。旧实现只按 kind 排（稳定排序保留文件顺序 = 最旧在前），于是
      // `recent = shown.slice(0, 2)` 展开的是最老的两期，最新一期反被收进「历史快照」，
      // 而正上方「本期变化」讲的正是那一期（实测 2026-W37-live 被折叠、趋势条从最旧起步）。
      const allShown = [...periods].sort((a, b) =>
        ((order[a.kind] ?? 3) - (order[b.kind] ?? 3)) || newer(b, a))
      const shown = kindFilter === 'all' ? allShown : allShown.filter(p => p.kind === kindFilter)
      const filterChips = ['all', 'live', 'replay', 'example']
      // 筛选用中文：kindMeta 里已经备好了 label，别把 live/replay/example 原文甩给读者
      const filterLabels = { all: '全部', live: kindMeta.live.label, replay: kindMeta.replay.label, example: kindMeta.example.label }

      // live 期按时间升序：`lastLive`（判新鲜度）与「本期变化」都依赖"哪个最新"，
      // 不依赖文件里的先后（生成物的顺序是构建产物，不是契约）。
      const livePeriods = periods.filter(p => p.kind === 'live').slice().sort((a, b) => newer(a, b))
      const lastLive = livePeriods.length ? livePeriods[livePeriods.length - 1] : null
      let feedbackAlert = null
      {
        const fieldView = (r && r.field && r.field.ok) ? r.field : null
        const fieldWeeks = fieldView && Array.isArray(fieldView.weeks) ? fieldView.weeks : []
        const latestField = fieldWeeks.length ? fieldWeeks[fieldWeeks.length - 1] : null
        const fb = latestField && latestField.feedback_capture
        const hits = Number(latestField && latestField.tier2_hit) || 0
        const fbTotal = (fb && typeof fb === 'object')
          ? ['resolved', 'not_resolved', 'partial'].reduce((n, k) => n + (Number(fb[k]) || 0), 0)
          : 0
        if (latestField && hits > 0 && fbTotal === 0) {
          const fbCmdText = '回报 fix 结果：请逐个确认 traces/ 中已定位 case 的 session（含 feedback.outcome: pending 的）fix 应用后是否解决。按 resolved / not_resolved / partial 用面板回报或 trace_note 记 feedback 事件；随后知识整理的结算会把计数写进条目使用记录与现场读数。'
          feedbackAlert = React.createElement('div', { style: { marginBottom: 12, border: '1px solid ' + T.warn, borderRadius: 'var(--r-md)', overflow: 'hidden' } },
            React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, padding: '7px 12px', background: 'color-mix(in srgb, ' + T.warn + ' 8%, transparent)' } },
              React.createElement(Dot, { color: T.warn }),
              React.createElement('span', { style: { fontSize: 'var(--t-md)', fontWeight: 700, color: T.warn, whiteSpace: 'nowrap' } }, '现场读数最新一周的反馈捕获为 0'),
              React.createElement('span', { style: { fontSize: 'var(--t-md)', color: T.text, flex: 1 } },
                hits + ' 个命中单还没人回报结果——「命中后解决率」「误诊率」现在没有分母（那不是 0，是没数据）'),
              React.createElement('button', { type: 'button', onClick: () => { setFbCmd(!fbCmd); setCopied(null) }, style: fbCmd ? btnPurple : btnGhost }, fbCmd ? '隐藏指令' : '回报'),
            ),
            fbCmd ? React.createElement('div', { style: { padding: '8px 12px', background: T.bg, borderTop: '1px solid ' + T.warn, fontSize: 'var(--t-sm)' } },
              React.createElement('div', { style: { display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 5 } },
                React.createElement('span', { style: { color: T.warn, fontWeight: 600 } }, '粘贴到对话即可触发回报'),
                React.createElement('button', { type: 'button', onClick: () => doCopy(fbCmdText, 'fb'), style: copied === 'fail' ? { ...btnRed, background: 'var(--d-red)' } : btnPurple },
                  copied === 'fb' ? '已复制' : (copied === 'fail' ? '失败' : '复制')),
              ),
              React.createElement('code', { style: { userSelect: 'all', background: T.bg2, border: '1px solid ' + T.border, borderRadius: 'var(--r-xs)', padding: '5px 8px', display: 'block', fontSize: 'var(--t-md)', fontFamily: 'var(--font-mono)' } },
                fbCmdText),
            ) : null,
          )
        }
      }

      // 复制反馈：2 秒后自己复位（指标 tab 只有一处复制入口，失败仍用 'fail' 标记）。
      function doCopy(txt, key) {
        copyText(txt).then(ok => {
          setCopied(ok ? key : 'fail')
          if (timer && typeof timer.timeout === 'function') timer.timeout(() => setCopied(null), 2000)
        })
      }

      // timeline 的三种结局分开渲染：**读不到** / **解析不出期次** / 正常。
      // 中间那一态是本轮实测出来的缺口：解析器与文件结构不符时，旧实现拿到空数组，
      // 于是显示「尚无 live 快照」——文件里 3 期 live 摆着，面板说没有。数据在、结论假，
      // 与"没报越界"被读成"没越界"属同一类，所以这里也单独给一句不可解读声明。
      const timelineWarnCard = (title, body, command) => React.createElement('div', { style: { marginBottom: 10, padding: '9px 11px', background: 'color-mix(in srgb, ' + T.warn + ' 8%, transparent)', border: '1px solid ' + T.warn, borderRadius: 'var(--r-md)', fontSize: 'var(--t-md)', color: T.text, lineHeight: 'var(--lh-base)' } },
        React.createElement('div', { style: { fontWeight: 700, color: T.warn, marginBottom: 3 } }, title),
        React.createElement('div', { style: { color: T.text } }, body),
        command ? React.createElement('code', { style: { display: 'block', marginTop: 6, userSelect: 'all', background: T.bg, border: '1px solid var(--hair)', borderRadius: 'var(--r-xs)', padding: '5px 8px', fontSize: 'var(--t-sm)', fontFamily: 'var(--font-mono)' } }, command) : null,
      )
      const periodCards = shown.length === 0
        ? React.createElement('div', { style: { color: T.text2, padding: '24px 0', textAlign: 'center', fontSize: 'var(--t-sm)' } }, '无该类型快照')
        : React.createElement('div', null, (() => {
            // 默认展开：最近 2 期；历史期收进"历史快照"折叠区（顺序见 allShown 的注释）
            const recent = shown.slice(0, 2)
            const older = shown.slice(2)
            const isOpen = (p) => openPeriods === null ? recent.indexOf(p) >= 0 : !!openPeriods[p.period]
            const toggle = (p) => setOpenPeriods(Object.assign({}, openPeriods === null ? Object.fromEntries(recent.map(x => [x.period, true])) : openPeriods, { [p.period]: !isOpen(p) }))
            return React.createElement(React.Fragment, null,
              recent.map((p, i) => React.createElement(PeriodCard, { key: 'r' + i, p: p, open: isOpen(p), onToggle: () => toggle(p), isUnreadable: isUnreadable, strengthOf: strengthOf })),
              older.length ? React.createElement('div', null,
                React.createElement('button', {
                  type: 'button', 'aria-expanded': histOpen,
                  onClick: () => setHistOpen(!histOpen),
                  style: { ...btnGhost, width: '100%', textAlign: 'left', display: 'flex', alignItems: 'center', gap: 6, marginBottom: histOpen ? 8 : 0 },
                },
                  React.createElement(Chevron, { open: histOpen, color: T.text2 }),
                  '历史快照 ' + older.length + ' 期',
                  React.createElement('span', { style: { marginLeft: 'auto', color: T.text2, fontWeight: 400 } }, histOpen ? '收起' : '展开'),
                ),
                histOpen ? React.createElement('div', { style: { marginTop: 8 } },
                  older.map((p, i) => React.createElement(PeriodCard, { key: 'o' + i, p: p, open: isOpen(p), onToggle: () => toggle(p), isUnreadable: isUnreadable, strengthOf: strengthOf }))) : null,
              ) : null,
            )
          })())
      const timelineBlock = timelineError
        ? timelineWarnCard(
            '期次与趋势不可读',
            'metrics/timeline.yaml 读不到：' + timelineError + '。上面的判决与累计读数不经过它，仍按各自的数据源显示。',
            null)
        : (timelineUnparsed
            ? timelineWarnCard(
                '期次一条都没解析出来，这不是"没有数据"',
                'metrics/timeline.yaml 里声明了 periods，面板的解析器却一期都没读出来。所以「本期变化」「历史快照」「容量趋势条」这一块不可解读，不要把它读成"没有期次"。',
                'python3 scripts/build_timeline.py --check')
            : React.createElement(React.Fragment, null,
                // 本期 vs 上期差分（阈值语义在判决条里，这里只回答"动了什么"）
                React.createElement(CompareStrip, { prev: livePeriods.length >= 2 ? livePeriods[livePeriods.length - 2] : null, cur: livePeriods[livePeriods.length - 1] || null, isUnreadable: isUnreadable }),
                React.createElement('div', { style: { display: 'flex', gap: 6, marginBottom: 10, flexWrap: 'wrap' } },
                  filterChips.map(k => React.createElement('button', { key: k, type: 'button', onClick: () => setKindFilter(k), style: k === kindFilter ? { ...btnPrimary, padding: '3px 12px', borderRadius: 'var(--r-pill)' } : { ...btnGhost, padding: '3px 12px', borderRadius: 'var(--r-pill)' } }, filterLabels[k])),
                ),
                liveCount === 0 ? React.createElement('div', { style: { marginBottom: 10, padding: 10, background: 'color-mix(in srgb, ' + T.warn + ' 8%, transparent)', border: '1px solid ' + T.border, borderRadius: 'var(--r-md)', fontSize: 'var(--t-md)', color: T.text2 } },
                  '尚无 live 快照。首次活诊断后由 owner 追加（docs/guide/metrics.md 汇总职责）。') : null,
                // 强度缺口只在这里说一次（不再逐行挂「未声明强度」）
                strengthMissing.length ? React.createElement('div', { style: { marginBottom: 10, padding: '8px 10px', background: 'color-mix(in srgb, ' + T.warn + ' 8%, transparent)', border: '1px solid ' + T.border, borderRadius: 'var(--r-md)', fontSize: 'var(--t-sm)', color: T.text2, lineHeight: 'var(--lh-base)' } },
                  '有 ' + strengthMissing.length + ' 个指标没在 metrics/gates.yaml 里声明强度档，它们的数不标徽标（不默认成确定性）：',
                  React.createElement('span', { className: 'sleu-mono', style: { marginLeft: 4 } }, strengthMissing.slice(0, 8).join('、') + (strengthMissing.length > 8 ? ' 等' : ''))) : null,
                periodCards))

      return React.createElement('div', { className: 'sleu', style: { ...base, padding: 20 } },
        React.createElement('div', { style: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 } },
          React.createElement('div', { style: { fontSize: 'var(--t-md)', fontWeight: 700, display: 'flex', alignItems: 'center', gap: 8 } },
            React.createElement('span', { style: { width: 8, height: 16, borderRadius: 'var(--r-xs)', background: 'var(--acc-green)', display: 'inline-block' } }),
            'ascend-sleuth 指标'),
          React.createElement('span', { style: { fontSize: 'var(--t-md)', color: T.text2, background: T.bg2, border: '1px solid ' + T.border, borderRadius: 'var(--r-pill)', padding: '2px 10px' } },
            timelineError ? '期次不可读'
              : (timelineUnparsed ? '期次解析失败'
                : (periods.length + ' 期 · live ' + liveCount))),
        ),
        // ① 状态条：快照新鲜度 + 索引/磁盘 drift + 一句判读
        React.createElement(StatusBar, { verdict: vd, error: verdictErr, onRefresh: refreshVerdict, refreshing: verdictBusy }),
        // ①' 判决：**首屏第一块落到动作**。它原来排在四张榜之后，读者要滚过一整屏读数
        // 才看到"这周该做什么"；而它是全屏唯一带可复制指令的块。
        React.createElement(VerdictCard, { verdict: vd, error: verdictErr, pending: verdictPending, copiedKey: copied, onCopy: doCopy }),
        // ② 累计读数（条目使用记录）：读数与明细。判决已经给出"该做什么"，这里是"凭什么"。
        // 生成物读不到时只报缺件与重建命令（不解析源文件自行求和）。
        React.createElement(EntryActivityBoard, {
          ea: (r && r.entryActivity) || null, health: health, verdict: vd,
          onCopy: doCopy, copied: copied,
        }),
        // ②' 现场读数（跨部署）：中心能看到的命中率/误诊率/路由准确率来自各部署自报的聚合。
        React.createElement(FieldBoard, { field: (r && r.field) || null }),
        // ③ 闭环检验（判据全貌，含正常项）+ 容量视图（**逐格**，与判据同口径）
        // ③ 体检器失效时，判决条的"处置"含义完全不同——单独说清，不让读者把
        // "没有结论"读成"没有问题"（这一条正是假绿的反面：宁可吵，不可静默）
        React.createElement(BrokenDetector, { verdict: vd, error: verdictErr }),
        React.createElement(CheckLedger, { verdict: vd, error: verdictErr }),
        React.createElement(CapacityLedger, { cells: vd && vd.capacity_cells, gates: vd && vd.gates, periods: periods }),
        // ④ 存量体检：回答"库里什么不健康"（与判决互补；容量口径不在两处各写一份）
        React.createElement('div', { style: { display: 'grid', gridTemplateColumns: 'minmax(0,1fr) minmax(0,1fr)', gap: 12, alignItems: 'start' } },
          React.createElement(HealthPanel, { health: health }),
          React.createElement(ProcessPanel, { proc: proc }),
        ),
        feedbackAlert,
        // ⑥ 趋势：本期 vs 上期差分 + 期卡（timeline 不可读 / 解析不出期次时**分开说清**）
        timelineBlock,
      )
    }


    // ── 会话行的「待回报」标记：L2 行首空心点 + L1 悬停卡一行 ──────────────────────
    //
    // 数据只有一条瘦 RPC（`ascend-session-marks`）：哪几个会话欠回报、欠了多久、命中哪个 case。
    // 侧栏每行都渲染这两个组件，所以取数**必须共享**：模块级一份状态 + 一处在途请求，
    // N 行只读同一次结果。逐行发请求会把 RPC 打成筛子（几百行），这是设计约束不是优化。
    //
    // 刷新：首次挂载取一次，30 秒内复用（与面板的复用窗口同一量级）；过期后下一次挂载再取。
    // 取不到时**保留上一次结果**：清空会把"读不到"显示成"没有欠账"。
    const MARK_TTL_MS = 30000
    const markState = { at: 0, marks: Object.create(null) }
    const markWaiters = new Set()
    let markRequest = null

    function refreshMarks(force) {
      const fresh = !force && markState.at > 0 && (Date.now() - markState.at) < MARK_TTL_MS
      if (fresh) return Promise.resolve()
      if (markRequest !== null) return markRequest
      markRequest = host.call('ascend-session-marks', {})
        .then((r) => {
          if (r && r.ok && Array.isArray(r.marks)) {
            const next = Object.create(null)
            for (const m of r.marks) if (m && m.sessionId) next[String(m.sessionId)] = m
            markState.marks = next
          }
          markState.at = Date.now()
          for (const fn of markWaiters) { try { fn() } catch (e) { /* 一个订阅者失败不阻塞其余 */ } }
          markWaiters.clear()
        })
        .catch(() => {
          markState.at = Date.now()
          markWaiters.clear()
        })
        .then(() => { markRequest = null })
      return markRequest
    }

    // 一行一个订阅：挂载时同步读共享状态，取数回来后由 markWaiters 通知重渲染。
    // 没有全局定时器（动态沙箱不提供），所以刷新只发生在挂载与明确调用处。
    function useTraceMark(sessionId) {
      const [mark, setMark] = React.useState(null)
      React.useEffect(() => {
        let alive = true
        const sync = () => { if (alive) setMark(markState.marks[String(sessionId)] || null) }
        markWaiters.add(sync)
        sync()
        refreshMarks(false)
        return () => { alive = false; markWaiters.delete(sync) }
      }, [sessionId])
      return mark
    }

    // 记号的文案片段。悬停卡很窄（侧栏 280px 里的一张卡），所以不用一整句：
    // 一行说"该不该管"，一行说起算日与命中，第三行只在两轴并存时说明它们不矛盾。
    // 迁移期兜底：与 trace-status.yaml 的 label 保持一致（侧栏拿不到投影时用）。
    // 只有这一张兜底表（卡片、侧栏共用），不再各写一份。
    const FALLBACK_STATUS_LABEL = { resolved: '已定位', in_progress: '进行中', escalated: '已转交他人', archived: '不再跟进', unknown: '状态未记录' }
    function markBits(mark) {
      if (!mark) return null
      const t = mark.since ? new Date(mark.since).getTime() : NaN
      const valid = !isNaN(t)
      let debt = '欠账天数未记录'
      let since = '起算日未记录'
      if (valid) {
        const d = new Date(t)
        const p = n => String(n).padStart(2, '0')
        debt = '欠 ' + Math.max(0, Math.floor((Date.now() - t) / 86400000)) + ' 天'
        since = '自 ' + p(d.getMonth() + 1) + '-' + p(d.getDate())
      }
      const hit = mark.kind === 'case' && mark.caseId ? '命中 ' + mark.caseId : '未命中 case'
      const pending = mark.mark === 'pending'
      // 标题：待回报给"欠多久"（要人做的动作），可复用给"是什么"（能拿来用的东西）
      const title = pending ? '待回报 · ' + debt : '知识库可复用'
      let detail = since + ' · ' + hit
      if (!pending) {
        const bits2 = []
        if (mark.caseId) bits2.push('命中 ' + mark.caseId + '（库中已有）')
        if (mark.sedimented) bits2.push('已沉淀')
        detail = bits2.length ? bits2.join(' · ') : '知识库里有可复用的条目'
      }
      // 第三行只在"已收尾但还欠回报"时出现：这正是读者会读成矛盾的组合。
      const axis = (pending && mark.status === 'resolved')
        ? '诊断状态 ' + (FALLBACK_STATUS_LABEL[mark.status] || mark.status) + '（收尾与回报是两条轴）'
        : ''
      return { pending: pending, title: title, detail: detail, axis: axis, debt: debt, since: since, hit: hit }
    }

    // L1：悬停卡里的两到三行（悬停 800ms 后出现；侧栏自己的卡已有标题与时间，这里只加欠账/可复用）
    function TraceRowHover(props) {
      const mark = useTraceMark(props && props.sessionId)
      if (!mark) return null
      const bits = markBits(mark)
      return React.createElement('div', { className: 'sleu-hover-mark' },
        React.createElement('div', { className: 'sleu-hover-title' }, bits.title),
        React.createElement('div', { className: 'sleu-hover-detail' }, bits.detail),
        bits.axis ? React.createElement('div', { className: 'sleu-hover-axis' }, bits.axis) : null,
      )
    }

    // L2：行首记号。两种形状——缺环（待回报，等人）与实心菱形（知识库可复用，值得点开），
    // 靠形状与颜色**双通道**区分。DSH 只在"空闲且已读"的行渲染这个位置（运行中/未读先让给
    // 它的状态点），所以这是尽力而为的标记，不是每行都有的徽标。
    function TraceRowLeading(props) {
      const mark = useTraceMark(props && props.sessionId)
      if (!mark) return null
      const bits = markBits(mark)
      const label = [bits.title, bits.detail, bits.axis].filter(Boolean).join(' · ')
      return React.createElement('span', {
        className: bits.pending ? 'sleu-row-dot' : 'sleu-row-gem',
        role: 'img',
        'aria-label': label,
        title: label,
      })
    }

    // 会话 tab 只留「诊断」：它读的是这一单的轨迹。

    // ============ 侧栏「诊断记录」（页脚入口 + 帧级浮层）============
    // 为什么是这两处而不是会话列表本身：侧栏的会话行没有插件槽位，能注册的只有
    // 「整个浏览区」（`sidebar.workspaces`，注册进去 = 接管自带列表）。所以走
    // `sidebar.footer.action`（附加一个入口，不占自带那一格）+ `shell.overlay`
    // （帧级浮层，点击穿透的附加层，无自带 occupant）。会话本身用 `sessions.open` 切过去。
    function LedgerEntryButton(props) {
      const wide = !!(props && props.wide)
      const open = useLedgerOpen()
      return React.createElement('button', {
        type: 'button',
        title: '诊断记录：列出本工作区的诊断会话，可按时间或按价值排序，点一行直接切过去',
        'aria-label': '诊断记录', 'aria-expanded': open ? 'true' : 'false',
        onClick: () => setLedgerOpen(!ledger.open),
        style: {
          display: 'flex', alignItems: 'center', justifyContent: wide ? 'flex-start' : 'center',
          gap: 8, width: wide ? '100%' : 32, height: 32, padding: wide ? '0 10px' : 0,
          boxSizing: 'border-box', border: '1px solid ' + T.border, borderRadius: 'var(--r-md)',
          background: open ? 'color-mix(in srgb, ' + T.brand + ' 12%, transparent)' : 'transparent',
          color: T.text, font: 'inherit', fontSize: 'var(--t-sm)', cursor: 'pointer',
          transition: 'background-color var(--m-fast) var(--e-out)',
        },
      },
        React.createElement('span', { 'aria-hidden': 'true', style: { fontSize: 'var(--t-md)', lineHeight: 1 } }, '☰'),
        wide ? React.createElement('span', null, '诊断记录') : null)
    }

    // 回报债的天数：起算日优先用 trace 的 `feedback_pending_since`（skill 写的），
    // 没有再退到更新时间。两个都没有就说「天数未记录」——写 0 会被读成"今天刚欠下"。
    function ledgerDebtText(s) {
      const raw = (s && (s.feedbackPendingSince || s.updatedAt || s.createdAt)) || ''
      const t = raw ? new Date(raw).getTime() : NaN
      if (isNaN(t)) return '天数未记录'
      return '欠 ' + Math.max(0, Math.floor((Date.now() - t) / 86400000)) + ' 天'
    }

    // 诊断记录面板（点侧栏底部「诊断记录」弹出来的那张卡）。数据走与「诊断」tab 同一条 RPC
    // （`ascend-traces-list`）；「按价值」用的 `valueRankOf` 与「诊断」tab 是同一份——两处各算
    // 一份就会给出两套"价值"。「按时间」按行尾那一列（最后更新时间）倒序：时间列不降序会被读成
    // 排序坏了（这张卡曾只有价值序，最新开工的两单因为没有结论落在最底一档），所以默认按时间。
    // 用 `updatedAt` 当主键与 host 的取舍不同（`panel-host.js` 的 listTraces 按 `created_at` 排，
    // 因为那一列承担"何时开始诊断"的语义，而 `updated_at` 由 agent 手填、写错就会改次序）；这里
    // 排序与行尾显示的是同一个字段，两者不一致才是缺陷。
    // 这里是**只读 + 导航**：不写 trace、不生成指令，指令仍然在「诊断」tab 里。
    //
    // 键盘按一等用法设计：打开即聚焦搜索框，↑↓ 选行、Enter 打开、Esc 关闭、Tab 在卡内循环。
    // 用它的人在做"批量翻"——一条条鼠标点开再关掉，比键盘慢一个数量级。
    const LEDGER_FILTERS = [
      { id: 'all', label: '全部', test: () => true },
      { id: 'pending', label: '待回报', test: s => !!s.feedbackPending },
      { id: 'reusable', label: '可复用', test: s => sedStateOf(s) !== 'none' || !!s.activeCaseInKb },
      { id: 'open', label: '未收尾', test: s => isOpenOf(s) },
      { id: 'recent', label: '近 30 天',
        // 这一格按开始时间算（与列表默认的"最后更新时间"不是同一列），所以给一句 tooltip。
        title: '按开始时间（created_at）算：最近 30 天开工的单',
        test: s => {
          const t = new Date(s.createdAt || s.updatedAt || 0).getTime()
          return !isNaN(t) && (Date.now() - t) <= 30 * 86400000
        } },
    ]

    // 会话列表快照：面板要标出"你已经在这一条里"（否则点一行没反应，读起来像坏了），
    // 底部计数则回答"还有多少会话根本没有诊断记录"。服务不在时返回 null，两边都只说能说的。
    function sessionListSnapshot() {
      try {
        const svc = sessionsService()
        if (!svc || !svc.list || typeof svc.list.getSnapshot !== 'function') return null
        return svc.list.getSnapshot() || null
      } catch (e) {
        return null
      }
    }

    function LedgerPanel() {
      const open = useLedgerOpen()
      const [state, setState] = React.useState({ loading: false, data: null })
      const [q, setQ] = React.useState('')
      const [navMsg, setNavMsg] = React.useState(null)
      const [filter, setFilter] = React.useState('all')
      const [sortBy, setSortBy] = React.useState('time')
      const [active, setActive] = React.useState(0)
      const snap = sessionListSnapshot()
      const currentId = snap && snap.current ? String(snap.current) : ''
      const workspaceTotal = snap && Array.isArray(snap.ids) ? snap.ids.length : null

      React.useEffect(() => {
        if (!open) return undefined
        let alive = true
        // 刷新时保留手上那份（切走再切回不必空一屏）；`prev` 仍然防一手——
        // 首帧之外没人保证它是本组件写进去的对象。
        setState(prev => ({ loading: true, data: (prev && prev.data) || null }))
        host.call('ascend-traces-list', { sessionId: null })
          .then(res => {
            if (alive) setState({ loading: false, data: res })
          })
          .catch(() => {
            if (alive) setState({ loading: false, data: { ok: false, error: 'Host RPC 失败' } })
          })
        return () => { alive = false }
      }, [open])

      // 读到什么就当什么：面板渲染检查用共享 hook 槽的 mock，这里拿到的值可能来自别的组件
      // （真实 React 不会），不该因此把整个面板拖崩。
      const st = (state && typeof state === 'object') ? state : { loading: true, data: null }
      const qText = typeof q === 'string' ? q : ''
      const r = st.data
      const all = (r && r.ok && Array.isArray(r.sessions)) ? r.sessions : []
      const KW_LIMIT = 40
      const kw = qText.trim().toLowerCase()
      const searched = kw
        ? all.filter(s => [s.sessionId, s.summarySnippet, s.activeCase, s.framework, s.platform, s.domain, s.layer, s.status]
            .filter(Boolean).join(' ').toLowerCase().includes(kw))
        : all
      const activeFilter = LEDGER_FILTERS.filter(f => f.id === filter)[0] || LEDGER_FILTERS[0]
      const filtered = filter === 'all' ? searched : searched.filter(activeFilter.test)
      const sorted = filtered.slice().sort(sortBy === 'value'
        ? (a, b) => valueRankOf(b) - valueRankOf(a) || updatedTsOf(b) - updatedTsOf(a)
        : (a, b) => updatedTsOf(b) - updatedTsOf(a) || createdTsOf(b) - createdTsOf(a))
      const shown = sorted.slice(0, KW_LIMIT)
      const counts = {}
      for (const f of LEDGER_FILTERS) counts[f.id] = f.id === 'all' ? searched.length : searched.filter(f.test).length

      const close = () => { setNavMsg(null); setLedgerOpen(false) }
      const openRow = row => {
        if (!row) return
        const target = row.harnessSession ? String(row.harnessSession) : ''
        if (currentId && target && target === currentId) {
          setNavMsg('你已经在这一条会话里了')
          return
        }
        if (!target) {
          setNavMsg('这单的轨迹顶层没有 harness_session，定位不到会话（session_id 不是 DSH 会话号）。'
            + '可能是建会话时漏写，也可能是旧单；补法：'
            + 'python3 scripts/link_harness_sessions.py --trace ' + String(row.file || '') + ' --session-id "$DSH_SESSION_ID" --apply')
          return
        }
        openSession(target).then(res => {
          if (res.ok) close()
          else setNavMsg(res.reason)
        })
      }

      // 键盘：Esc 关、↑↓ 选、Enter 开、Tab 在卡内循环。没有键盘出口的模态会把键盘用户困住，
      // 而这里的主要用法本来就是键盘。
      React.useEffect(() => {
        if (!open || typeof document === 'undefined') return undefined
        const search = document.querySelector('[data-ledger-search]')
        if (search && typeof search.focus === 'function') search.focus()
        const onKey = e => {
          // 焦点在 <select> 里时，方向键与 Enter 是它自己的用法（换选项、展开列表）；抢过来会
          // 变成"移动行高亮 / 打开行"，读者会以为面板在乱跳。**Tab 除外**：它由下面那段焦点环
          // 接管，否则从这道下拉 Shift+Tab 出去会把焦点带到 aria-modal 卡片外的页面上。
          const tag = e && e.target && e.target.tagName ? String(e.target.tagName).toLowerCase() : ''
          if (e.key === 'Escape') { e.preventDefault(); setNavMsg(null); setLedgerOpen(false); return }
          if (tag === 'select' && e.key !== 'Tab') return
          if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault()
            const step = e.key === 'ArrowDown' ? 1 : -1
            setActive(i => Math.max(0, Math.min(shown.length - 1, (typeof i === 'number' ? i : 0) + step)))
            return
          }
          if (e.key === 'Enter') {
            e.preventDefault()
            openRow(shown[typeof active === 'number' ? active : 0])
            return
          }
          if (e.key !== 'Tab') return
          const card = document.querySelector('[data-ledger-card]')
          if (!card || typeof card.querySelectorAll !== 'function') return
          // `select` 必须在圈里：排序开关是卡片里唯一的下拉，漏了它，纯键盘用户切不了排序。
          const focusables = card.querySelectorAll('button, input, select, [tabindex]:not([tabindex="-1"])')
          if (!focusables.length) return
          const first = focusables[0]
          const last = focusables[focusables.length - 1]
          const here = document.activeElement
          if (e.shiftKey && here === first) { e.preventDefault(); last.focus() }
          else if (!e.shiftKey && here === last) { e.preventDefault(); first.focus() }
        }
        document.addEventListener('keydown', onKey)
        return () => { document.removeEventListener('keydown', onKey) }
      }, [open, active, shown])

      // 选中的行滚进视野（键盘翻页时不能让高亮跑到卡外）。
      React.useEffect(() => {
        if (!open || typeof document === 'undefined') return undefined
        const el = document.querySelector('[data-ledger-row="' + String(active) + '"]')
        if (el && typeof el.scrollIntoView === 'function') {
          try { el.scrollIntoView({ block: 'nearest' }) } catch (e) { /* 老浏览器不支持对象参数就跳过 */ }
        }
        return undefined
      }, [open, active])

      if (!open) return null
      return React.createElement('div', {
        className: 'sleu sleu-ledger-backdrop',
        // 点遮罩关闭：只在遮罩自身被点中时触发，卡片内部的点击不会冒泡成关闭。
        onMouseDown: e => { if (e.target === e.currentTarget) close() },
      },
        React.createElement('div', { className: 'sleu-ledger-card', role: 'dialog', 'aria-modal': 'true', 'aria-label': '诊断记录', 'data-ledger-card': 'true' },
          React.createElement('div', { className: 'sleu-ledger-head' },
            React.createElement('span', { style: { fontSize: 'var(--t-lg)', fontWeight: 700 } }, '诊断记录'),
            React.createElement('span', { style: { color: T.text2, fontSize: 'var(--t-tiny)' } },
              (r && r.ok)
                ? (all.length + ' 条诊断记录' + (workspaceTotal === null ? '' : ' · 本工作区 ' + workspaceTotal + ' 个会话'))
                : '读不到诊断记录'),
            // 排序与搜索并排：两个都是"这一屏怎么读"的开关，分开摆会被当成两套设置。
            React.createElement('select', {
              value: sortBy, 'aria-label': '诊断记录排序', 'data-ledger-sort': 'true',
              title: sortBy === 'value'
                ? '按价值：' + VALUE_ORDER_TEXT
                : '按时间：行尾那一列（最后更新时间）倒序',
              onChange: e => { setSortBy(e.target.value); setActive(0) },
              style: { marginLeft: 'auto', padding: '5px 8px', fontSize: 'var(--t-tiny)', borderRadius: 'var(--r-md)', border: '1px solid var(--hair)', background: T.bg, color: T.text, cursor: 'pointer' },
            }, [['time', '排序：按时间'], ['value', '排序：按价值']].map(p => React.createElement('option', { key: p[0], value: p[0] }, p[1]))),
            React.createElement('input', {
              value: qText, placeholder: '过滤会话号 / 背景 / 案例', 'aria-label': '过滤诊断记录', 'data-ledger-search': 'true',
              onChange: e => { setQ(e.target.value); setActive(0) },
              style: { width: 190, padding: '6px 9px', fontSize: 'var(--t-sm)', borderRadius: 'var(--r-md)', border: '1px solid var(--hair)', background: T.bg, color: T.text },
            }),
            React.createElement('button', {
              type: 'button', onClick: close, title: '关闭（Esc）', 'aria-label': '关闭诊断记录',
              style: { border: 'none', background: 'transparent', color: T.text2, cursor: 'pointer', fontSize: 'var(--t-lg)', lineHeight: 1, padding: '2px 6px' },
            }, '×'),
          ),
          // 五个筛选：计数按搜索后的集合算，所以"待回报 3"始终和旁边的"全部 12"同一口径。
          React.createElement('div', { className: 'sleu-ledger-chips' },
            LEDGER_FILTERS.map(f => React.createElement('button', {
              key: f.id, type: 'button', className: 'sleu-ledger-chip', title: f.title || null,
              'aria-pressed': f.id === filter ? 'true' : 'false',
              onClick: () => { setFilter(f.id); setActive(0) },
            }, f.label + (counts[f.id] ? ' ' + counts[f.id] : ''))),
            React.createElement('span', { className: 'sleu-ledger-hint' }, '↑↓ 选行 · Enter 打开 · Esc 关闭'),
          ),
          navMsg ? React.createElement('div', { style: { padding: '6px 14px', color: 'var(--c-amber)', fontSize: 'var(--t-tiny)' } }, navMsg) : null,
          st.loading && !r ? React.createElement('div', { className: 'sleu-ledger-empty' }, '正在读诊断记录…')
            : (!r || !r.ok)
              ? React.createElement('div', { className: 'sleu-ledger-empty' },
                  '读不到诊断记录：' + String((r && r.error) || 'Host RPC 失败')
                  + '。这一层只读 traces/；目录不在时先在仓库里跑一次诊断。')
              : !all.length
                ? React.createElement('div', { className: 'sleu-ledger-empty' },
                    '这个工作区还没有诊断记录。跑一次 /diagnose 之后会出现在这里。')
                : React.createElement('div', { className: 'sleu-ledger-body' },
                    shown.length
                      ? shown.map((s, i) => {
                          const meta = statusMeta[String(s.status || 'unknown')] || statusMeta.unknown
                          const hit = caseKindOf(s) === 'case'
                          const isCurrent = !!(currentId && s.harnessSession && String(s.harnessSession) === currentId)
                          const isActive = i === (typeof active === 'number' ? active : 0)
                          return React.createElement('button', {
                            key: s.file || s.sessionId, type: 'button',
                            className: 'sleu-ledger-row' + (isActive ? ' is-active' : ''),
                            'data-ledger-row': String(i),
                            'aria-selected': isActive ? 'true' : 'false',
                            onMouseEnter: () => setActive(i),
                            title: s.harnessSession
                              ? (isCurrent ? '你已经在这一条会话里' : '切到会话 ' + String(s.harnessSession))
                              : '这单没记 harness_session，点一下会说明补法',
                            onClick: () => openRow(s),
                          },
                            React.createElement('span', { style: { display: 'flex', alignItems: 'center', gap: 6, color: meta.color, fontSize: 'var(--t-sm)', fontWeight: 700, whiteSpace: 'nowrap' } },
                              React.createElement(Dot, { color: meta.color, hollow: (s.state && s.state.displayTone) ? !!s.state.displayTone.hollow : s.status === 'unknown' }), meta.label),
                            React.createElement('span', { className: 'sleu-ledger-sid', title: String(s.sessionId || '') }, String(s.sessionId || '—')),
                            React.createElement('span', { className: 'sleu-ledger-sum', title: s.summarySnippet || s.lastOutput || '' },
                              s.summarySnippet || s.lastOutput || '（没有背景段）'),
                            React.createElement('span', { style: { display: 'flex', alignItems: 'center', gap: 6, justifyContent: 'flex-end', whiteSpace: 'nowrap' } },
                              hit ? React.createElement('span', { style: Object.assign(tinyBadge(s.activeCaseInKb ? 'var(--d-green)' : 'var(--d-amber)'), { fontSize: 'var(--t-tiny)' }),
                                title: s.activeCaseInKb ? '命中的案例知识库里已有（可直接对照）' : '命中了案例，但知识库里还没有它（新形态，值得先看）',
                              }, String(s.activeCase) + (s.activeCaseInKb ? '' : ' · 新形态')) : null,
                              s.feedbackPending ? React.createElement('span', {
                                style: Object.assign(tinyBadge('var(--d-amber)'), { fontSize: 'var(--t-tiny)' }),
                                title: '轨迹里 feedback.outcome 还是 pending：给了 fix，现场还没回报是否生效。'
                                  + '它与收尾状态（status）是两条独立的轴——已定位表示这次诊断已收尾，'
                                  + '待回报表示那个 fix 还没被验证。侧栏行首的琥珀色缺环就是这一条。',
                              }, '待回报 · ' + ledgerDebtText(s)) : null,
                              sedStateOf(s) !== 'none' ? React.createElement('span', { style: Object.assign(tinyBadge('var(--d-purple)'), { fontSize: 'var(--t-tiny)' }) }, '已沉淀') : null,
                              isCurrent ? React.createElement('span', { style: Object.assign(tinyBadge('var(--d-blue)'), { fontSize: 'var(--t-tiny)' }) }, '当前') : null,
                              React.createElement('span', { style: { color: T.text2, fontSize: 'var(--t-tiny)' } }, relTime(s.updatedAt || s.createdAt) || '—')),
                            React.createElement('span', { 'aria-hidden': 'true', style: { color: T.text2, fontSize: 'var(--t-md)' } }, '→'))
                        })
                      : React.createElement('div', { className: 'sleu-ledger-empty' },
                          kw ? '没有匹配「' + qText.trim() + '」的会话。' : '「' + activeFilter.label + '」下没有会话。'),
                  ),
          React.createElement('div', { className: 'sleu-ledger-foot' },
            React.createElement('span', null, sortBy === 'value'
              ? '排序：' + VALUE_ORDER_TEXT + '。'
              : '排序：按最后更新时间倒序，行尾那一列就是这个时间。'),
            React.createElement('span', null, '只读 traces/，写操作仍在「诊断」tab 里生成指令。'),
            sorted.length > KW_LIMIT ? React.createElement('span', null, '当前只列前 ' + KW_LIMIT + ' 条，搜索或筛选可收窄。') : null),
        ),
      )
    }


    // 自动收尾 tab：只读记录与 sweep-log，展示待收尾项与最近运行。
    // 定时器与开关在独立插件 dsh-sleuth-autoclose 里，这里不改它的状态。
    function AutoCloseView(props) {
      const sessionId = props && props.sessionId
      const [state, setState] = React.useState({ loading: true, data: null })
      const [config, setConfig] = React.useState(null)
      const [configError, setConfigError] = React.useState('')
      const [configNote, setConfigNote] = React.useState('')
      const [saving, setSaving] = React.useState(false)
      const [refreshing, setRefreshing] = React.useState(false)
      const [refreshToken, setRefreshToken] = React.useState(0)
      const [copied, setCopied] = React.useState('')
      React.useEffect(() => {
        let alive = true
        let pollDispose = null
        const schedule = () => {
          // 动态客户端包没有全局定时器；轮询走注入的 timer 服务，缺席就只保留手动刷新。
          if (!alive || !timer || typeof timer.timeout !== 'function') return
          if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
          pollDispose = timer.timeout(() => { load() }, 30_000)
        }
        function load() {
          if (!alive) return
          setRefreshing(true)
          host.call('ascend-autoclose-state', { sessionId: sessionId || null })
            .then(r => {
              if (!alive) return
              setState({ loading: false, data: r })
              if (r && r.config) setConfig(r.config)
              setRefreshing(false)
              schedule()
            })
            .catch(() => {
              if (!alive) return
              setState({ loading: false, data: { ok: false, error: 'Host RPC 失败' } })
              setRefreshing(false)
              schedule()
            })
        }
        load()
        return () => {
          alive = false
          if (pollDispose) pollDispose()
        }
      }, [sessionId, refreshToken])
      const base = { fontFamily: 'var(--font-sans)', fontSize: 'var(--t-base)', color: T.text }
      if (state.loading) {
        return React.createElement('div', { className: 'sleu', style: { ...base, padding: 20 } },
          React.createElement('div', { style: { fontSize: 'var(--t-2xl)', fontWeight: 700, marginBottom: 12 } }, '自动收尾'),
          [0, 1, 2].map(i => React.createElement('div', { key: i, className: 'sleu-skel', style: { height: 40, marginBottom: 8 } })))
      }
      const data = state.data || {}
      const merged = Array.isArray(data.merged) ? data.merged : []
      const pending = Array.isArray(data.pending) ? data.pending : []
      const noDraft = Array.isArray(data.noDraft) ? data.noDraft : []
      const closed = Array.isArray(data.closed) ? data.closed : []
      const log = Array.isArray(data.log) ? data.log : []
      const manualErrors = Array.isArray(data.manualErrors) ? data.manualErrors : []
      const last = data.last || null
      const note = data.error ? data.error : null
      const plugin = data.plugin || null
      const cfg = config || data.config || { enabled: true, intervalMinutes: 1440 }
      const counts = data.counts && typeof data.counts === 'object' ? data.counts : {}
      const mergedCount = Number.isFinite(Number(counts.merged)) ? Number(counts.merged) : merged.length
      const pendingCount = Number.isFinite(Number(counts.pending)) ? Number(counts.pending) : pending.length
      const closedCount = Number.isFinite(Number(counts.closed)) ? Number(counts.closed) : closed.length
      const noDraftCount = Number.isFinite(Number(counts.noDraft)) ? Number(counts.noDraft) : noDraft.length
      const cleanupPending = Number.isFinite(Number(counts.cleanupPending)) ? Number(counts.cleanupPending) : 0
      const doneOnly = Number.isFinite(Number(counts.doneOnly)) ? Number(counts.doneOnly) : 0
      const cleanupItems = closed.filter(item => item.cleanupComplete === false)
      const lastCleanup = data.lastCleanup && typeof data.lastCleanup === 'object'
        ? data.lastCleanup : null
      const firstRunPending = !!(plugin && plugin.firstRunPending
        && plugin.firstRunConfirmed !== true)
      const preview = plugin && plugin.preview && typeof plugin.preview === 'object'
        ? plugin.preview : null
      // 与上方 select 的选项文案对齐：整小时显示小时，其余显示分钟。
      const intervalText = minutes => {
        const value = Number(minutes)
        if (!Number.isFinite(value) || value <= 0) return ''
        return value % 60 === 0 ? (value / 60) + ' 小时' : value + ' 分钟'
      }
      const formatTime = value => {
        const text = String(value || '')
        const at = Date.parse(text)
        if (!Number.isFinite(at)) return text || '—'
        try { return new Date(at).toLocaleString('zh-CN', { hour12: false }) } catch { return text }
      }
      const formatCount = value => {
        const number = Number(value)
        if (!Number.isFinite(number) || number < 0) return '0'
        if (number < 10000) return number.toLocaleString('zh-CN')
        const wan = number / 10000
        return (wan >= 100 ? String(Math.round(wan)) : wan.toFixed(1).replace(/\.0$/, '')) + ' 万'
      }
      const exactCount = value => {
        const number = Number(value)
        return Number.isFinite(number) ? number.toLocaleString('zh-CN') : '0'
      }
      const SOURCE_LABELS = { plugin: '插件', manual: '手动', session: '会话', plugin_self: '插件', config: '配置', cwd: '进程' }
      const sourceLabel = value => SOURCE_LABELS[String(value || '')] || String(value || '未知')
      const pluginInterval = plugin ? intervalText(plugin.intervalMinutes) : ''
      const intervalOptions = [[1, '1 分钟'], [720, '12 小时'], [1440, '24 小时'], [4320, '72 小时']]
      const currentMinutes = Number(cfg.intervalMinutes)
      const intervalMenu = intervalOptions.some(([value]) => value === currentMinutes)
        ? intervalOptions
        : [[currentMinutes, intervalText(currentMinutes) + '（当前）'], ...intervalOptions]
      // 待本地处理项的状态文案：失败原因由 host 从 sweep-log 或插件 lastFailure 带过来。
      const FAILURE_LABELS = {
        failed: '收尾失败',
        error: '收尾失败',
        'cleanup-failed': '清理未完成',
        'missing-evidence': '缺合入信息',
        'git-suspected': '疑似合入，平台未确认',
        'identity-mismatch': '身份不一致',
        'skipped-not-merged': '同 PR 有未合入结论',
        'no-repo': '未找到检出',
        'no-python': '未找到 Python',
        'shell-error': '运行失败',
      }
      const statusText = item => {
        const status = String(item.lastStatus || '')
        const reason = String(item.lastReason || '').trim()
        const label = FAILURE_LABELS[status] || ''
        if (status === 'missing-evidence' && !reason) {
          return ' · 缺合入信息：最近一次检查没拿到合入提交'
        }
        if (!label && !reason) return ''
        return ' · ' + (label || status) + (reason ? '：' + reason.slice(0, 200) : '')
      }
      const closeCommand = item => {
        const repo = (plugin && plugin.repo) || '<主检出>'
        const merge = item.mergeCommit || '<合入提交>'
        return 'python scripts/groom_close_after_merge.py --repo "' + repo + '" --merge '
          + merge + ' --draft-key ' + item.draft + ' --apply'
      }
      const copyText = (text, key) => {
        try {
          if (typeof navigator !== 'undefined' && navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text)
            setCopied(key)
            if (timer && typeof timer.timeout === 'function') timer.timeout(() => setCopied(''), 1500)
          }
        } catch (e) { /* 剪贴板不可用：不报错 */ }
      }
      const saveConfig = patch => {
        if (saving) return
        setSaving(true)
        setConfigError('')
        setConfigNote('')
        host.call('ascend-autoclose-config', {
          sessionId: sessionId || null, action: 'save', ...patch,
        })
          .then(r => {
            setSaving(false)
            if (r && r.ok) {
              setConfig({ enabled: r.enabled, intervalMinutes: r.intervalMinutes })
              setConfigNote('已保存，最多 30 秒生效')
              setRefreshToken(token => token + 1)
            } else {
              setConfigError((r && r.error) || '保存失败')
            }
          })
          .catch(() => {
            setSaving(false)
            setConfigError('保存失败')
          })
      }
      const resumePlugin = () => {
        if (saving) return
        setSaving(true)
        setConfigError('')
        setConfigNote('')
        host.call('ascend-autoclose-config', {
          sessionId: sessionId || null, action: 'save', resume: true,
        })
          .then(r => {
            setSaving(false)
            if (r && r.ok) {
              setConfigNote('已请求恢复，最多 30 秒生效')
              setRefreshToken(token => token + 1)
            } else {
              setConfigError((r && r.error) || '恢复失败')
            }
          })
          .catch(() => {
            setSaving(false)
            setConfigError('恢复失败')
          })
      }
      const runNowPlugin = () => {
        if (saving) return
        setSaving(true)
        setConfigError('')
        setConfigNote('')
        host.call('ascend-autoclose-config', {
          sessionId: sessionId || null, action: 'save', runNow: true,
        })
          .then(r => {
            setSaving(false)
            if (r && r.ok) {
              setConfigNote(plugin && plugin.paused
                ? '已请求立即运行；暂停状态下只跑这一轮，恢复调度请用「恢复调度」'
                : '已请求立即运行，最多 30 秒生效')
              setRefreshToken(token => token + 1)
            } else {
              setConfigError((r && r.error) || '运行请求失败')
            }
          })
          .catch(() => {
            setSaving(false)
            setConfigError('运行请求失败')
          })
      }
      const confirmFirstRun = () => {
        if (saving) return
        setSaving(true)
        setConfigError('')
        setConfigNote('')
        host.call('ascend-autoclose-config', {
          sessionId: sessionId || null, action: 'save', confirmFirstRun: true,
        })
          .then(r => {
            setSaving(false)
            if (r && r.ok) {
              setConfigNote('已确认，最多 30 秒开始执行')
              setRefreshToken(token => token + 1)
            } else {
              setConfigError((r && r.error) || '确认失败')
            }
          })
          .catch(() => {
            setSaving(false)
            setConfigError('确认失败')
          })
      }
      const hint = { color: T.text2, fontSize: 'var(--t-tiny)', lineHeight: 1.6 }
      const card = { marginTop: 14, padding: '16px 18px', border: '1px solid ' + T.border,
                     borderRadius: 'var(--r-md)', background: T.bg, boxShadow: 'var(--elev-1)' }
      const statCard = { padding: '14px 16px', border: '1px solid ' + T.border,
                         borderRadius: 'var(--r-md)', background: T.bg, boxShadow: 'var(--elev-1)' }
      const statValue = { marginTop: 6, fontFamily: 'var(--font-mono)', fontSize: 'var(--t-xl)',
                          fontWeight: 650, fontVariantNumeric: 'tabular-nums',
                          maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }
      const statLabel = { fontSize: 'var(--t-tiny)', color: T.text2 }
      const accentLabel = { ...statLabel, color: 'var(--acc-blue)', fontWeight: 600 }
      const accentValue = { ...statValue, color: 'var(--acc-blue)' }
      const rowStyle = { padding: '10px 0', borderTop: '1px solid var(--hair)' }
      const linkStyle = { color: 'var(--acc-blue)', textDecoration: 'underline', wordBreak: 'break-all' }
      const historyEntry = (entry, index) => {
        const results = Array.isArray(entry && entry.results) ? entry.results : []
        return React.createElement('div', { key: 'history-' + index,
          style: { padding: '6px 0', borderTop: '1px solid var(--hair)', fontSize: 'var(--t-sm)', color: T.text2 } },
          React.createElement('div', { style: { color: T.text } },
            formatTime(entry && entry.at) + ' · ' + sourceLabel(entry && entry.source)
            + ' · ' + (entry && entry.ok ? '成功' : '失败')
            + (entry && entry.merged !== undefined ? ' · 合入 ' + entry.merged : '')),
          results.slice(0, 5).map((result, index) => {
            const drafts = Array.isArray(result && result.drafts) && result.drafts.length
              ? result.drafts : [result && result.draft]
            return React.createElement('div', { key: String(index) },
              drafts.filter(Boolean).join('、') + ' · ' + String(result && result.status || '')
              + (result && result.reason ? '：' + String(result.reason).slice(0, 160) : ''))
          }),
          entry && entry.note ? React.createElement('div', null, String(entry.note)) : null)
      }
      return React.createElement('div', { className: 'sleu',
        style: { ...base, padding: '24px 20px 40px', maxWidth: 1180, margin: '0 auto' } },
        React.createElement('div', { style: { display: 'flex', alignItems: 'baseline', gap: 12, flexWrap: 'wrap' } },
          React.createElement('span', { style: { fontSize: 'var(--t-2xl)', fontWeight: 700 } }, '自动收尾'),
          React.createElement('span', { style: { color: T.text2, fontSize: 'var(--t-sm)' } },
            '定时检查合入，确认后才出队草稿'),
          React.createElement('button', { type: 'button', onClick: () => setRefreshToken(token => token + 1),
            disabled: refreshing, style: { ...btnGhost, marginLeft: 'auto',
              border: '2px solid var(--acc-blue)', color: 'var(--acc-blue)',
              fontWeight: 600, background: T.bg2 } },
          refreshing ? '刷新中…' : '刷新'),
          React.createElement('button', { type: 'button', onClick: runNowPlugin, disabled: saving,
            style: { ...btnGhost, border: '1px solid var(--acc-blue)',
              color: 'var(--acc-blue)', fontWeight: 600 } }, '立即运行一次')),
        React.createElement('div', { style: { marginTop: 12, padding: '12px 14px', border: '1px solid ' + T.border,
          borderRadius: 'var(--r-sm)', background: T.bg2, fontSize: 'var(--t-sm)', lineHeight: 1.6, color: T.text2 } },
          '插件按下面的间隔检查已合入的 PR；合入和本地评估核对通过后，把草稿移入已收尾区，并删除评估与快照。',
          '这个页面只读运行结果；自动收尾开关和收尾间隔改的是插件配置，最多 30 秒生效。'),
        React.createElement('details', { style: { marginTop: 8, fontSize: 'var(--t-sm)', color: T.text2 } },
          React.createElement('summary', { style: { cursor: 'pointer' } }, '技术说明'),
          React.createElement('div', { style: { marginTop: 4, lineHeight: 1.6 } },
            '内部流程：groom_sweep 检查 PR 记录（.groom/pr-state.json）；收尾后草稿进入 postmortems/inbox/.done；',
            'cleanup 删除评估与快照，运行记录写 .groom/sweep-log.jsonl 与 cleanup-log.jsonl。')),
        note ? React.createElement('div', { style: { marginTop: 10, padding: '10px 12px',
          border: '1px solid ' + T.error, borderRadius: 'var(--r-sm)', color: T.error, fontSize: 'var(--t-sm)' } },
          note + '（点右上角「刷新」重试）') : null,
        firstRunPending ? React.createElement('div', { style: { ...card, marginTop: 12,
          borderColor: 'var(--acc-blue)' } },
          React.createElement('div', { style: { fontSize: 'var(--t-lg)', fontWeight: 700 } }, '首次运行尚未执行'),
          React.createElement('div', { style: { marginTop: 6, fontSize: 'var(--t-sm)', color: T.text2, lineHeight: 1.6 } },
            '插件已经做过预览：将处理 ' + formatCount(preview && preview.total) + ' 项。',
            '确认后才会把草稿移入已收尾区、删除评估与快照；不确认就只保留预览。'),
          preview && Array.isArray(preview.ready) && preview.ready.length
            ? React.createElement('div', { style: { marginTop: 4, fontSize: 'var(--t-sm)', color: T.text2 } },
                '将处理：' + preview.ready.slice(0, 5).map(item => item.draft).filter(Boolean).join('、')
                + (preview.ready.length > 5 ? ' 等' : ''))
            : React.createElement('div', { style: { marginTop: 4, fontSize: 'var(--t-sm)', color: T.text2 } },
                '这次预览没有待处理项，确认后只启用自动收尾。'),
          React.createElement('div', { style: { marginTop: 10, display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' } },
            React.createElement('button', { type: 'button', disabled: saving, onClick: confirmFirstRun,
              style: { ...btnGhost, border: '1px solid var(--acc-blue)', color: 'var(--acc-blue)', fontWeight: 600 } },
            '确认并执行'),
            React.createElement('span', { style: { fontSize: 'var(--t-sm)', color: T.text2 } },
              '确认后最多 30 秒开始；不会先删除再给你看。'))) : null,
        React.createElement('div', { style: card },
          React.createElement('div', { style: { fontSize: 'var(--t-lg)', fontWeight: 700 } }, '自动收尾'),
          React.createElement('div', { style: { marginTop: 2, fontSize: 'var(--t-sm)', color: T.text2 } },
            '自动收尾与收尾间隔改的是插件配置；1 分钟用于测试，其余按小时。关闭只停下一轮，不撤销已完成的删除。'),
          React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 12, marginTop: 14, flexWrap: 'wrap' } },
            React.createElement('span', { style: { color: T.text2 } }, '自动收尾'),
            React.createElement('button', {
              type: 'button',
              role: 'switch',
              'aria-checked': cfg.enabled,
              disabled: saving,
              onClick: () => saveConfig({ enabled: !cfg.enabled }),
              style: { position: 'relative', width: 44, height: 24, borderRadius: 999,
                       border: 0, padding: 0, cursor: saving ? 'default' : 'pointer',
                       background: cfg.enabled
                         ? 'var(--acc-blue)' : 'var(--dsw-alias-bg-layer-2)',
                       transition: 'background .16s ease', opacity: saving ? 0.6 : 1 },
            }, React.createElement('span', { style: {
              position: 'absolute', top: 3, left: cfg.enabled ? 23 : 3,
              width: 18, height: 18, borderRadius: '50%', background: '#fff',
              boxShadow: '0 1px 2px rgba(0,0,0,.25)', transition: 'left .16s ease',
            } })),
            React.createElement('span', { style: { color: T.text2 } }, cfg.enabled ? '开' : '关'),
            React.createElement('span', { style: { color: T.text2 } }, '收尾间隔'),
            React.createElement('select', {
              value: String(currentMinutes),
              disabled: saving,
              onChange: event => saveConfig({ intervalMinutes: Number(event.target.value) }),
              style: { ...btnGhost, padding: '4px 8px' },
            }, intervalMenu.map(([value, label]) => React.createElement('option', { key: value, value }, label))),
            saving ? React.createElement('span', { style: { color: T.text2 } }, '保存中…')
              : (configNote ? React.createElement('span', { style: { color: T.text2 } }, configNote) : null),
            configError ? React.createElement('span', { style: { color: T.error } }, configError) : null)),
        React.createElement('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(180px,1fr))',
          gap: 12, marginTop: 14 } },
          React.createElement('div', { style: statCard },
            React.createElement('div', { style: accentLabel }, '待本地处理'),
            React.createElement('div', { style: accentValue, title: exactCount(pendingCount) }, formatCount(pendingCount)),
            React.createElement('div', { style: { ...statLabel, marginTop: 4 } },
              '有本地草稿、未出队；下一次自动检查会尝试收尾')),
          React.createElement('div', { style: statCard },
            React.createElement('div', { style: statLabel }, '累计合入'),
            React.createElement('div', { style: statValue, title: exactCount(mergedCount) }, formatCount(mergedCount)),
            React.createElement('div', { style: { ...statLabel, marginTop: 4 } },
              'PR 记录里已合入的总数（含已出队、无本地草稿）')),
          React.createElement('div', { style: statCard },
            React.createElement('div', { style: statLabel }, '累计出队'),
            React.createElement('div', { style: statValue, title: exactCount(closedCount) }, formatCount(closedCount)),
            React.createElement('div', { style: { ...statLabel, marginTop: 4 } },
              '本地已收尾区数' + (doneOnly ? '（其中记录外 ' + formatCount(doneOnly) + '）' : '')
              + (cleanupPending ? ' · 清理未完成 ' + formatCount(cleanupPending) : '')))),
        React.createElement('div', { style: { marginTop: 8, fontSize: 'var(--t-sm)', color: T.text2, lineHeight: 1.6 } },
          '待本地处理 = 有本地草稿且未出队；累计合入 = PR 记录已合入；累计出队 = 本地已收尾区；',
          '无本地草稿不计入待处理，也不会自动收尾。'),
        React.createElement('div', { style: { marginTop: 6, fontSize: 'var(--t-sm)', color: T.text2, lineHeight: 1.6 } },
          '数据来源：PR 记录 + 本地收件箱 + 自动检查/清理日志。待本地处理是其中「有本地草稿」的子集；',
          'Copilot 的「已合入 · 待收尾」来自同一份 PR 记录，出队以本地已收尾区为准。'),
        noDraftCount ? React.createElement('div', { style: { marginTop: 6, fontSize: 'var(--t-sm)', color: T.text2 } },
          '无本地草稿 ' + formatCount(noDraftCount) + '：'
          + noDraft.slice(0, 5).map(item => item.draft).filter(Boolean).join('、')
          + (noDraftCount > 5 ? ' 等' : '') + '（这些不会自动收尾）') : null,
        cleanupPending ? React.createElement('div', { style: { marginTop: 6, fontSize: 'var(--t-sm)', color: T.warn || '#b45309' } },
          '清理未完成 ' + formatCount(cleanupPending) + '：'
          + cleanupItems.slice(0, 5).map(item => item.draft).filter(Boolean).join('、')
          + (cleanupItems.length > 5 ? ' 等' : '') + '（评估/快照没删干净，下一次自动检查会补清）') : null,
        lastCleanup ? React.createElement('details', { style: { ...card, marginTop: 10, padding: '12px 16px' } },
          React.createElement('summary', { style: { cursor: 'pointer', fontSize: 'var(--t-sm)', color: T.text2 } },
            '最近一次清理（删除清单）'),
          React.createElement('div', { style: { marginTop: 6, fontSize: 'var(--t-sm)', color: T.text2, lineHeight: 1.8 } },
            '时间：' + formatTime(lastCleanup.at)
            + ' · 结果：' + (lastCleanup.complete ? '完成' : '未完成')
            + (lastCleanup.pr ? ' · PR ' + lastCleanup.pr : ''),
            React.createElement('div', null,
              '删除评估：' + (((lastCleanup.deleted && lastCleanup.deleted.assessments) || []).join('、') || '无')),
            React.createElement('div', null,
              '删除快照：' + (((lastCleanup.deleted && lastCleanup.deleted.snapshots) || []).join('、') || '无')),
            React.createElement('div', null,
              '保留：' + (((lastCleanup.deleted && lastCleanup.deleted.kept) || []).map(item =>
                item + (lastCleanup.kept_reasons && lastCleanup.kept_reasons[item]
                  ? '（' + lastCleanup.kept_reasons[item] + '）' : '')).join('、') || '无')))) : null,
        React.createElement('div', { style: card },
          React.createElement('div', { style: { fontSize: 'var(--t-lg)', fontWeight: 700 } }, '待本地处理'),
          pendingCount === 0
            ? React.createElement('div', { style: { marginTop: 6, fontSize: 'var(--t-sm)', color: T.text2 } },
                '没有待本地处理的已合入 PR。自动任务会重试；手动收尾入口在 Copilot 的「已合入 · 待收尾」。')
            : React.createElement('div', null,
                pending.map(item => React.createElement('div', { key: item.draft, style: rowStyle },
                  React.createElement('div', { style: { fontWeight: 600 } }, item.draft),
                  React.createElement('div', { style: { marginTop: 2, fontSize: 'var(--t-sm)', color: T.text2 } },
                    (/^https?:\/\//i.test(String(item.url || ''))
                      ? React.createElement('a', { href: item.url, target: '_blank', rel: 'noreferrer', style: linkStyle }, item.url)
                      : (item.url || '（缺 PR 链接）')) + statusText(item)),
                  React.createElement('div', { style: { marginTop: 4, display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' } },
                    React.createElement('button', { type: 'button', style: { ...btnGhost, fontSize: 'var(--t-tiny)' },
                      onClick: () => copyText(closeCommand(item), item.draft) }, '复制收尾指令'),
                    React.createElement('button', { type: 'button', disabled: saving,
                      style: { ...btnGhost, fontSize: 'var(--t-tiny)' }, onClick: runNowPlugin }, '重试'),
                    copied === item.draft ? React.createElement('span', { style: { fontSize: 'var(--t-tiny)', color: T.text2 } }, '已复制') : null))),
                pendingCount > pending.length
                  ? React.createElement('div', { style: { marginTop: 6, fontSize: 'var(--t-sm)', color: T.text2 } },
                      '显示前 ' + pending.length + ' 条，共 ' + formatCount(pendingCount) + ' 条。')
                  : null)),
        React.createElement('div', { style: card },
          React.createElement('div', { style: { fontSize: 'var(--t-lg)', fontWeight: 700 } }, '运行状态'),
          React.createElement('div', { style: { marginTop: 6, fontSize: 'var(--t-sm)', color: T.text2, lineHeight: 1.6 } },
            note ? note
              : last ? '最近运行：' + sourceLabel(last.source) + ' · ' + (last.ok ? '成功' : '失败')
                + ' · ' + formatTime(last.at)
                : '还没有运行记录。'),
          plugin
            ? React.createElement('div', { style: { marginTop: 4, fontSize: 'var(--t-sm)', color: T.text2, lineHeight: 1.6 } },
                '当前检出：' + (plugin.repo || '未解析') + '（' + sourceLabel(plugin.repoSource) + '）'
                + ' · 解释器：' + (plugin.python || '未探测'))
            : React.createElement('div', { style: { marginTop: 4, fontSize: 'var(--t-sm)', color: T.warn || '#b45309', lineHeight: 1.6 } },
                '还没有插件状态（autoclose-state.json 不存在）：自动收尾可能未安装或未加载；下面的数字来自已有记录；首次运行会先预览，确认后才删除。'),
          plugin ? React.createElement('div', { style: { marginTop: 4, fontSize: 'var(--t-sm)', color: T.text2, lineHeight: 1.6 } },
            '插件：' + (plugin.enabled ? '开' : '关')
            + (plugin.paused ? ' · 已暂停' : '')
            + (pluginInterval ? ' · 间隔 ' + pluginInterval : '')
            + ' · 下次运行：' + (plugin.nextRun ? formatTime(plugin.nextRun) : '—')) : null,
          plugin && plugin.lastSummary ? React.createElement('div', { style: { marginTop: 4, fontSize: 'var(--t-sm)',
            color: plugin.lastOk === false ? T.error : T.text2, lineHeight: 1.6 } },
            '最近一次结果：' + plugin.lastSummary) : null,
          data.failures ? React.createElement('div', { style: { marginTop: 8, fontSize: 'var(--t-sm)', color: T.warn || '#b45309' } },
            '连续失败 ' + data.failures + '/3 次' + (plugin && plugin.paused ? '，自动任务已暂停' : '')) : null,
          plugin && plugin.paused ? React.createElement('div', { style: { marginTop: 8 } },
            React.createElement('button', { type: 'button', disabled: saving, onClick: resumePlugin,
              style: { ...btnGhost, borderColor: 'var(--acc-blue)' } }, '恢复调度'),
            React.createElement('span', { style: { marginLeft: 8, fontSize: 'var(--t-sm)', color: T.text2 } },
              '恢复后最多 30 秒重新开始调度，并跑一轮；「立即运行一次」只跑这一轮，不改暂停状态。')) : null,
          manualErrors.length ? React.createElement('div', { style: { marginTop: 8, fontSize: 'var(--t-sm)', color: T.warn || '#b45309' } },
            '最近手动收尾失败：' + manualErrors.slice(-1).map(item =>
              (item.draft || '（未知草稿）') + '：' + (item.reason || item.status)).join('')) : null,
          log.length ? React.createElement('details', { style: { marginTop: 10 } },
            React.createElement('summary', { style: { cursor: 'pointer', fontSize: 'var(--t-sm)', color: T.text2 } },
              '最近运行（' + log.length + '）'),
            React.createElement('div', { style: { marginTop: 6 } }, log.slice().reverse().map(historyEntry))) : null))
    }

    slots.inject('conversation.view', () => slots.register(
      { name: 'conversation.view', id: 'ascend-diagnose', order: 20, label: '诊断' },
      (props) => React.createElement(TraceView, props),
    ))
    // 指标读的是全库（metrics/ 与判据），与当前会话无关，所以常驻包把它交给整页「Ascend Sleuth」
    // （dsh-plugins/sleuth-console）：没有会话也能打开，会话里不再多一个只显示全库数据的 tab。
    // 动态热加载路径没有整页容器（SLEUTH_VIEWS 不存在），退回原来的 conversation.view tab。
    if (typeof SLEUTH_VIEWS !== 'undefined' && SLEUTH_VIEWS !== null) {
      SLEUTH_VIEWS.metrics = (props) => React.createElement(MetricsView, props)
      // 整页的第四个 tab：自动收尾（指标 / 自演进 / 知识库之后）。
      SLEUTH_VIEWS.autoclose = (props) => React.createElement(AutoCloseView, props)
    } else {
      slots.inject('conversation.view', () => slots.register(
        { name: 'conversation.view', id: 'ascend-metrics', order: 21, label: '指标' },
        (props) => React.createElement(MetricsView, props),
      ))
    }

    // 自动收尾是整页「Ascend Sleuth」的子页，不挂在会话的 conversation.view 上。

    // 侧栏两个座位：行首小点（只在空闲已读的行出现）与悬停卡一行。都只读。
    slots.inject('sidebar.session.row.leading', () => slots.register(
      { name: 'sidebar.session.row.leading', id: 'ascend-pending' },
      (props) => React.createElement(TraceRowLeading, props),
    ))
    slots.inject('sidebar.session.row.hover', () => slots.register(
      { name: 'sidebar.session.row.hover', id: 'ascend-pending' },
      (props) => React.createElement(TraceRowHover, props),
    ))
    // 侧栏页脚：诊断记录入口。它是**附加**项（新 id 落在自带项旁边，不替换任何一格）；
    // 侧栏收起时只剩图标（`wide: false`）。
    slots.inject('sidebar.footer.action', () => slots.register(
      { name: 'sidebar.footer.action', id: 'sleu-ledger-entry', order: 30, label: '诊断记录' },
      (props) => React.createElement(LedgerEntryButton, props),
    ))
    // 帧级浮层：诊断记录本体。`shell.overlay` 是点击穿透的附加层，所以浮层自己打开 pointer-events。
    slots.inject('shell.overlay', () => slots.register(
      { name: 'shell.overlay', id: 'sleu-ledger-overlay', order: 40, label: '诊断记录' },
      () => React.createElement(LedgerPanel),
    ))
  },
}
// ---- 原文结束 ----
        })()
      },
    },
    {
      id: 'ev-panel',
      build(host, styles) {
        return (function () {
// ---- dsh-plugins/ev-panel/panel-client.js (sha256:1605da12d89b) 原文开始 ----
// ev-panel client —— 自演进看板（conversation.view 第三个 tab「自演进」）
// 数据经 host.call('ev-board-load') 从 scripts/ev_board_data.py 汇总；
// 单卡全文经 host.call('ev-idea-detail') 点开时才拉（列表页只带摘要）。
// 纯 React.createElement，无 JSX/TS。主题用 --dsw-alias-* CSS 变量（与 ascend-panel 一致）。
//
// 设计取向（2026-09 重做）：
//   ① 信息架构：待办/待审优先（现在该看哪张卡）→ 可展开决策流（到底是什么、改了什么）
//      → 自演进度量（而不是"一共几张卡"）。已采纳且无缺口的卡收进归档，不刷屏。
//   ② 视觉：**精密仪器感**——发丝线分隔、等宽数字对齐、克制的状态色、紧凑的竖向节奏。
//      样式走 styles.insert(css) 的 class 体系（内联 style 做不到 hover/focus/过渡），
//      颜色一律用主题变量 + color-mix 派生，亮/暗两套主题都不崩。
//   ③ 动效：120-200ms ease-out 的微交互（hover 抬升、展开淡入、chevron 旋转、
//      首屏分段浮现），尊重 prefers-reduced-motion。
return {
  apply(ctx) {
    const slots = ctx.get('slots')
    if (slots === undefined) return

    const mono = 'ui-monospace,SFMono-Regular,Menlo,monospace'

    // EV 卡状态词表 v5 —— 以 scripts/verify_proposals.py 的 VALID_STATUS 为准。
    // 旧版的 candidate/proposed/pending_merge/adopted/rolled_back 是 v1 词表，v5 下永不出现；
    // rejected/superseded 反而是合法终态却被漏渲染。这里只列真实存在的四个状态。
    const STATUS_META = {
      in_experiment: { label: '实验中', color: 'var(--c-blue)', fill: 'var(--fill-blue)', acc: 'var(--acc-blue)', hint: '已产出卡片，正在执行与验证' },
      validated: { label: '已采纳', color: 'var(--c-green)', fill: 'var(--fill-green)', acc: 'var(--acc-green)', hint: '验证通过，改动保留' },
      rejected: { label: '未采纳', color: 'var(--c-gray)', fill: 'var(--fill-gray)', acc: 'var(--acc-gray)', hint: '验证未通过，改动未保留' },
      superseded: { label: '已替代', color: 'var(--c-gray)', fill: 'var(--fill-gray)', acc: 'var(--acc-gray)', hint: '改由后续卡片接手' },
    }
    const LAYER_LABELS = { L1: '内容', L2: '流程', L3: '机制' }
    const AUTH_META = {
      auto: { label: 'auto', color: 'var(--c-green)', hint: '低风险且可回退，自动合入' },
      review: { label: 'review', color: 'var(--c-blue)', hint: '中等风险，人工审阅 PR' },
      dual: { label: 'dual', color: 'var(--c-red)', hint: '高风险，需双人签核' },
    }
    const METHOD_LABELS = {
      golden_replay: 'golden 回放', metrics_compare: '指标对照',
      issue_replay: 'issue 回放', scan_review: '扫描 + 人审',
    }
    const DEC_TYPE = {
      proposal: { label: '提案', color: 'var(--c-purple)', acc: 'var(--acc-purple)' },
      action: { label: '执行', color: 'var(--c-blue)', acc: 'var(--acc-blue)' },
      eval: { label: '验证', color: 'var(--c-amber)', acc: 'var(--acc-amber)' },
      decision: { label: '判断', color: 'var(--c-green)', acc: 'var(--acc-green)' },
    }
    const GAP_META = {
      no_decision: { label: '缺决策', color: 'var(--c-red)' },
      no_cost: { label: '缺成本', color: 'var(--c-amber)' },
      status_lag: { label: '状态滞后', color: 'var(--c-amber)' },
      stale: { label: '超期未闭合', color: 'var(--c-red)' },
    }

    // ============ 样式表（class 体系） ============
    // 内联 style 无法表达 hover/focus/transition/keyframes，所以视觉层集中在这里。
    // 变量：--b/--b2/--bd 为表面与边框；状态色直接用主题 state token。
    const CSS = `
.ev-root{
  --b:var(--dsw-alias-bg-layer-1);--b2:var(--dsw-alias-bg-layer-2);
  --bd:var(--dsw-alias-border-l1);--bd2:var(--dsw-alias-border-l2);
  --tx:var(--dsw-alias-label-primary);--tx2:var(--dsw-alias-label-secondary);
  --br:var(--dsw-alias-brand-primary);
  --ok:var(--dsw-alias-state-success-primary);
  --wn:var(--dsw-alias-state-warn-primary);
  --er:var(--dsw-alias-state-error-primary);
  --mono:ui-monospace,SFMono-Regular,Menlo,monospace;
  /* 亮色主题下 bg-layer-1 与 -2 是同一个白（design-platform.css），纯靠底色分层会
     完全失效；用一层极淡的叠加色当"表面"变量，暗色主题下置空。 */
  --surf:rgba(15,17,21,.028);
  /* 亮色下 border-l1 只有 4% 黑，发丝线几乎不可见——补一档可见的分隔线。 */
  --hair:color-mix(in srgb,var(--tx) 9%,transparent);
  /* 面板统一色语（与 ascend-panel 同一套角色，见 scripts/check_panel_tokens.py）：
       --c-*    文字色（需过 WCAG AA，所以用深一档的同色相）
       --acc-*  装饰色（点/条/边框/渐变——大块面，用面板共用的亮色）
     亮色下 bg-layer-1 与 -2 是同一个白，靠 --surf 叠加层分层；--hair 补可见发丝线。 */
  --c-blue:#1d4ed8; --c-green:#15803d; --c-purple:#7c3aed;
  --c-amber:#92400e; --c-red:#b91c1c; --c-gray:#64748b;
  --acc-blue:#3b82f6; --acc-green:#22c55e; --acc-purple:#8b5cf6;
  --acc-amber:#f59e0b; --acc-red:#ef4444; --acc-gray:#9ca3af;
  /* 实心徽标底：深到白字过 AA（原色 #3b82f6 配白字只有 3.68:1） */
  --fill-blue:#1d4ed8; --fill-green:#15803d; --fill-purple:#6d28d9;
  --fill-amber:#b45309; --fill-red:#b91c1c; --fill-gray:#475569;
  --link:var(--c-blue);
  --tint:9%;
  /* ── 字号尺度（与「指标」面板同一套 8 档；2026-09 补）───────────────────
     为什么要补：本面板原先**没有尺度**，17 个散落的 font-size（8.5–17px）各自为政，
     最小的 8.5px 给了趋势的期间标签——中文在这个尺寸下笔画会糊成一团，是本面板
     "字小、看不懂"的直接原因。同一套档位也让两个面板读起来像同一个产品
     （色语已经在 check_panel_tokens 里统一，排版的道理相同）。
     基准 14.5：面板信息密度高，而中文在 11–12px 下会糊（指标面板实测过）。
     用法：内联值只允许取这 8 档（回归闸门会拦新档位）。 */
  --t-md2:10.5px;     /* 徽章、角标 */
  --t-tiny:11.5px;    /* chip、时间戳、计数 */
  --t-sm:12.5px;      /* 密集行、注释、摘要 */
  --t-md:13.5px;      /* 行主体（密集正文） */
  --t-base:14.5px;    /* 正文、判据行、卡正文 */
  --t-lg:15px;        /* 区块标题、卡片主标题 */
  --t-xl:16.5px;      /* 主数值 */
  --t-2xl:18px;       /* 视图标题 */
  /* ── 行高：中文需要更松（1.5 会挤）────────────────────────────── */
  --lh-tight:1.35;
  --lh-base:1.6;
  --lh-prose:1.75;
  padding:10px 12px 18px;display:flex;flex-direction:column;gap:10px;
  color:var(--tx);font-size:var(--t-base);line-height:var(--lh-base);
  -webkit-font-smoothing:antialiased;
}
/* 主题判定跟随 DSH 的机制（body[data-ds-dark-theme]），不用 prefers-color-scheme：
   系统主题与 DSH 主题可以不一致，用系统偏好判断会在"暗系统 + 亮 DSH"时错配。 */
body[data-ds-dark-theme] .ev-root{--surf:transparent;--hair:var(--bd);
  /* 暗色：文字色反相为亮而饱和的色值；装饰色提亮一档保持同一色相 */
  --c-blue:#7db3fc; --c-green:#5cd68f; --c-purple:#b39bfb;
  --c-amber:#fbbf24; --c-red:#fb8a8a; --c-gray:#a8b0bd;
  --acc-blue:#60a5fa; --acc-green:#4ade80; --acc-purple:#a78bfa;
  --acc-amber:#fbbf24; --acc-red:#f87171; --acc-gray:#9ca3af;
  --fill-blue:#7db3fc; --fill-green:#5cd68f; --fill-purple:#b39bfb;
  --fill-amber:#fbbf24; --fill-red:#fb8a8a; --fill-gray:#a8b0bd;
  --link:var(--c-blue)}
/* 暗色下实心徽标用"浅底深字"：白字配浅色底只有 2:1，深字才过 AA */
body[data-ds-dark-theme] .ev-pill.solid{background:var(--pc);border-color:var(--pc);color:#111318}
body[data-ds-dark-theme] .ev-btn.on{background:var(--br);border-color:var(--br);color:#111318}
.ev-root *,.ev-root *::before,.ev-root *::after{box-sizing:border-box}
.ev-root ::selection{background:color-mix(in srgb,var(--br) 24%,transparent)}

/* —— 段落浮现（首屏分段进场）—— */
.ev-rise{animation:ev-rise .34s cubic-bezier(.22,1,.36,1) both}
.ev-rise:nth-child(1){animation-delay:0ms}
.ev-rise:nth-child(2){animation-delay:45ms}
.ev-rise:nth-child(3){animation-delay:90ms}
.ev-rise:nth-child(4){animation-delay:135ms}
.ev-rise:nth-child(5){animation-delay:180ms}
.ev-rise:nth-child(6){animation-delay:225ms}
@keyframes ev-rise{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}

/* —— 顶栏 —— */
.ev-top{display:flex;align-items:baseline;gap:9px;flex-wrap:wrap;padding-bottom:2px}
.ev-mark{width:8px;height:16px;border-radius:4px;flex-shrink:0;
  background:linear-gradient(180deg,var(--acc-blue),var(--acc-purple))}
.ev-title{font-size:var(--t-base);font-weight:700;letter-spacing:-.01em}
.ev-meta{font-size:var(--t-tiny);color:var(--tx2);font-variant-numeric:tabular-nums}
.ev-meta b{color:var(--tx);font-weight:650}

/* —— 区块 —— */
.ev-sec{background-color:var(--b);background-image:linear-gradient(var(--surf),var(--surf));
  border:1px solid var(--hair);border-radius:12px;
  padding:11px 13px;box-shadow:0 1px 2px rgba(0,0,0,.035)}
.ev-sec-hd{display:flex;align-items:center;gap:8px;margin-bottom:9px}
.ev-sec-hd.has-body{margin-bottom:9px}
.ev-sec-t{font-size:var(--t-md);font-weight:680;letter-spacing:.005em}
.ev-sec-r{margin-left:auto;font-size:var(--t-tiny);color:var(--tx2);font-variant-numeric:tabular-nums}
.ev-label{font-size:var(--t-md2);font-weight:700;letter-spacing:.09em;text-transform:uppercase;
  color:var(--tx2);margin-bottom:5px}

/* —— 按钮 —— */
.ev-btn{font:inherit;font-size:var(--t-sm);font-weight:600;cursor:pointer;
  border:1px solid var(--hair);background:transparent;color:var(--tx2);
  border-radius:7px;padding:3px 11px;letter-spacing:.01em;
  transition:color .14s ease,border-color .14s ease,background-color .14s ease,transform .14s ease}
.ev-btn:hover{color:var(--tx);border-color:var(--bd2);
  background:color-mix(in srgb,var(--tx) 5%,transparent)}
.ev-btn:active{transform:translateY(.5px)}
.ev-btn:focus-visible{outline:2px solid var(--br);outline-offset:2px}
.ev-btn.on{background:color-mix(in srgb,var(--br) 72%,#000);
  border-color:color-mix(in srgb,var(--br) 72%,#000);color:#fff}
.ev-btn.on:hover{background:color-mix(in srgb,var(--br) 60%,#000);
  border-color:color-mix(in srgb,var(--br) 60%,#000);color:#fff}
.ev-btn.on:focus-visible{outline-color:color-mix(in srgb,var(--br) 55%,transparent)}
.ev-btn .n{font-variant-numeric:tabular-nums;opacity:.75;margin-left:4px;font-weight:500}
.ev-btn.wide{width:100%;text-align:left;display:flex;align-items:center;gap:7px;padding:6px 11px}
.ev-btn.wide .ev-sec-r{margin-left:auto}

/* —— 待办条 —— */
.ev-stats{display:flex;gap:16px;flex-wrap:wrap;margin-top:9px;font-size:var(--t-tiny);color:var(--tx2)}
.ev-stats b{color:var(--tx);font-weight:680;font-variant-numeric:tabular-nums}

/* —— 状态点 —— */
.ev-dot{width:7px;height:7px;border-radius:999px;background:var(--dc);flex-shrink:0;display:inline-block}
.ev-dot.pulse{animation:ev-pulse 2.2s ease-in-out infinite}
@keyframes ev-pulse{0%,100%{box-shadow:0 0 0 0 color-mix(in srgb,var(--dc) 45%,transparent)}
  50%{box-shadow:0 0 0 3.5px color-mix(in srgb,var(--dc) 0%,transparent)}}

/* —— 徽标 —— */
.ev-pill{font-size:var(--t-tiny);line-height:var(--lh-prose);padding:0 7px;border-radius:999px;white-space:nowrap;
  flex-shrink:0;letter-spacing:.01em;font-weight:550;
  color:var(--pc);background:color-mix(in srgb,var(--pc) var(--tint),transparent);
  border:1px solid color-mix(in srgb,var(--pc) 26%,transparent)}
.ev-pill.solid{color:#fff;background:var(--pc);border-color:var(--pc)}

/* —— 筛选行 —— */
.ev-chips{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px}

/* —— 卡 —— */
.ev-card{background-color:var(--b2);background-image:linear-gradient(var(--surf),var(--surf));border:1px solid var(--hair);border-radius:10px;
  margin-bottom:6px;overflow:hidden;
  transition:border-color .16s ease,box-shadow .16s ease}
.ev-card:hover{border-color:var(--bd2);box-shadow:0 2px 10px rgba(0,0,0,.05)}
.ev-card.gap{border-color:color-mix(in srgb,var(--wn) 38%,transparent)}
.ev-card.gap:hover{border-color:color-mix(in srgb,var(--wn) 60%,transparent)}
.ev-card.open{border-color:color-mix(in srgb,var(--sc) 40%,transparent)}
.ev-head{display:block;width:100%;text-align:left;font:inherit;color:inherit;background:none;
  border:0;padding:9px 11px;cursor:pointer;
  transition:background-color .14s ease}
.ev-head:hover{background:color-mix(in srgb,var(--tx) 3.5%,transparent)}
.ev-head:focus-visible{outline:2px solid var(--br);outline-offset:-2px}
.ev-hrow{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.ev-id{font-family:var(--mono);font-size:var(--t-sm);font-weight:700;color:var(--link);letter-spacing:-.01em}
.ev-age{margin-left:auto;font-size:var(--t-tiny);color:var(--tx2);white-space:nowrap;
  font-variant-numeric:tabular-nums}
.ev-ctitle{margin-top:5px;font-size:var(--t-md);font-weight:600;line-height:var(--lh-base);color:var(--tx)}
.ev-csum{margin-top:4px;font-size:var(--t-sm);color:var(--tx2);line-height:var(--lh-base);
  overflow:hidden;text-overflow:ellipsis;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
.ev-csum .t{font-weight:700}
.ev-csum .c{font-family:var(--mono);margin-left:6px;opacity:.85}
.ev-chev{width:0;height:0;border-left:5px solid var(--cc,var(--tx2));
  border-top:4.5px solid transparent;border-bottom:4.5px solid transparent;
  transform:rotate(0deg);transition:transform .2s cubic-bezier(.22,1,.36,1);flex-shrink:0}
.ev-chev.open{transform:rotate(90deg)}

/* 展开体：grid-rows 过渡（不动画 height，避免 layout 抖动） */
.ev-bodywrap{display:grid;grid-template-rows:0fr;
  transition:grid-template-rows .2s cubic-bezier(.22,1,.36,1)}
.ev-bodywrap.open{grid-template-rows:1fr}
.ev-body{overflow:hidden}
.ev-bodyin{border-top:1px solid var(--bd);padding:11px 12px 13px;
  display:flex;flex-direction:column;gap:12px;
  opacity:0;transform:translateY(-3px);
  transition:opacity .22s ease,transform .26s cubic-bezier(.22,1,.36,1)}
.ev-bodywrap.open .ev-bodyin{opacity:1;transform:none;transition-delay:.06s}

.ev-txt{font-size:var(--t-md);line-height:var(--lh-prose);color:var(--tx);white-space:pre-wrap;word-break:break-word}
.ev-effect{display:flex;align-items:baseline;gap:7px;flex-wrap:wrap;font-size:var(--t-md)}
.ev-effect .m{font-weight:680}
.ev-effect .from{color:var(--tx2);font-family:var(--mono);font-size:var(--t-sm)}
.ev-effect .arrow{color:var(--tx2);margin:0 1px}
.ev-effect .to{color:var(--ok);font-weight:700;font-family:var(--mono);font-size:var(--t-sm)}
.ev-kv{font-size:var(--t-sm);line-height:var(--lh-base);color:var(--tx)}
.ev-kv .k{color:var(--tx2)}
.ev-box{background-color:var(--b);background-image:linear-gradient(var(--surf),var(--surf));border:1px solid var(--hair);border-radius:9px;
  padding:9px 11px;display:flex;flex-direction:column;gap:6px}

/* 信号 */
.ev-sig{margin-bottom:8px}
.ev-sig:last-child{margin-bottom:0}
.ev-sigrow{display:flex;align-items:flex-start;gap:7px}
.ev-sigev{font-size:var(--t-sm);line-height:var(--lh-base);color:var(--tx);flex:1;min-width:0}
.ev-traj{margin-top:4px;padding-left:9px;border-left:1px solid var(--hair)}
.ev-traj div{font-size:var(--t-tiny);color:var(--tx2);font-family:var(--mono);line-height:var(--lh-prose);word-break:break-all}

/* 决策链：发丝轨 + 阶段点 */
.ev-chain{display:flex;flex-direction:column}
.ev-dec{display:flex;gap:10px;padding-bottom:11px}
.ev-dec:last-child{padding-bottom:0}
.ev-rail{display:flex;flex-direction:column;align-items:center;width:9px;flex-shrink:0}
.ev-rail i{width:6px;height:6px;border-radius:999px;background:var(--dc);margin-top:5px;
  flex-shrink:0;box-shadow:0 0 0 2.5px color-mix(in srgb,var(--dc) 14%,transparent)}
.ev-rail s{flex:1;width:1px;background:var(--hair);margin-top:4px}
.ev-decbody{flex:1;min-width:0}
.ev-dechd{display:flex;align-items:center;gap:7px;flex-wrap:wrap}
.ev-decwho{font-size:var(--t-sm);color:var(--tx2)}
.ev-decwhen{font-size:var(--t-tiny);color:var(--tx2);font-family:var(--mono);font-variant-numeric:tabular-nums}
.ev-decct{margin-top:4px;font-size:var(--t-md);line-height:var(--lh-prose);color:var(--tx);
  white-space:pre-wrap;word-break:break-word}

.ev-skel{display:flex;flex-direction:column;gap:9px;padding:2px 0}
.ev-skel-line{height:10px;border-radius:4px;
  background:linear-gradient(90deg,color-mix(in srgb,var(--hair) 60%,transparent) 25%,
    color-mix(in srgb,var(--hair) 120%,transparent) 37%,
    color-mix(in srgb,var(--hair) 60%,transparent) 63%);
  background-size:400% 100%;animation:ev-shimmer 1.1s ease-in-out infinite}
@keyframes ev-shimmer{0%{background-position:100% 0}100%{background-position:0 0}}

/* —— 进度量 —— */
.ev-grid2{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:14px}
@media (max-width:520px){.ev-grid2{grid-template-columns:minmax(0,1fr)}}
.ev-bar{height:3px;border-radius:2px;margin-top:4px;overflow:hidden;
  background:color-mix(in srgb,var(--bd) 55%,transparent)}
.ev-bar i{display:block;height:100%;border-radius:2px;background:var(--dc);
  transition:width .4s cubic-bezier(.22,1,.36,1)}
.ev-krow{display:flex;justify-content:space-between;gap:8px;font-size:var(--t-sm);padding:2.5px 0}
.ev-krow .k{color:var(--tx2);min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ev-krow .v{font-family:var(--mono);font-variant-numeric:tabular-nums;color:var(--tx);flex-shrink:0}
.ev-note{font-size:var(--t-tiny);color:var(--tx2);margin-top:7px;line-height:var(--lh-base)}

/* —— 趋势（旧 sparkline 的 .ev-bar* 已随 2026-09 重写删除；现用 .ev-trend/.ev-tbar）—— */
.ev-empty{font-size:var(--t-sm);color:var(--tx2);padding:6px 0;line-height:var(--lh-base)}
.ev-err{font-size:var(--t-sm);color:var(--er);line-height:var(--lh-base)}

/* ---- 判决面（2026-09 新增）：首屏只放要动作的 ---- */
.ev-verdict{display:flex;align-items:center;gap:9px;flex-wrap:wrap;
  padding:9px 12px;border-radius:9px;background-image:var(--surf);
  border:1px solid var(--hair)}
.ev-verdict-t{font-size:var(--t-md);font-weight:650;color:var(--tx)}
.ev-verdict-s{font-size:var(--t-tiny);color:var(--tx2);font-variant-numeric:tabular-nums}
.ev-num{font-size:var(--t-tiny);color:var(--tx2);font-variant-numeric:tabular-nums}

/* ---- 指标趋势（2026-09 重写：一行一期，含量与分母与变化量）---- */
.ev-trend{margin-top:2px}
.ev-thead,.ev-trow{display:grid;gap:8px;align-items:center}
.ev-thead{padding-bottom:4px;border-bottom:1px solid var(--hair)}
.ev-thead > span{font-size:var(--t-tiny);color:var(--tx2);font-weight:600}
.ev-trow{padding:5px 0;border-bottom:1px dashed var(--bd)}
.ev-trow:last-child{border-bottom:0}
.ev-tper{font-size:var(--t-sm);color:var(--tx2);font-family:var(--mono);white-space:nowrap}
.ev-tc{display:flex;align-items:center;gap:7px;min-width:0}
.ev-tbar{flex:1;min-width:16px;height:8px;border-radius:4px;background:var(--bd);overflow:hidden}
.ev-tbar i{display:block;height:100%;border-radius:4px}
.ev-tnum{font-size:var(--t-sm);color:var(--tx);font-family:var(--mono);
  font-variant-numeric:tabular-nums;white-space:nowrap}
.ev-tdl{font-size:var(--t-tiny);color:var(--tx2);font-family:var(--mono);
  font-variant-numeric:tabular-nums;white-space:nowrap}
.ev-tdl.up{color:var(--c-green)}
.ev-tdl.down{color:var(--c-red)}
.ev-find{display:flex;gap:9px;align-items:flex-start;padding:8px 0;
  border-bottom:1px dashed var(--bd)}
.ev-find:last-child{border-bottom:0}
.ev-find-hd{display:flex;gap:7px;align-items:baseline;flex-wrap:wrap}
.ev-find-t{font-size:var(--t-sm);font-weight:640;color:var(--tx)}
.ev-find-r{font-size:var(--t-tiny);color:var(--tx2);font-family:var(--mono);
  font-variant-numeric:tabular-nums}
.ev-find-act{font-size:var(--t-tiny);color:var(--tx2);line-height:var(--lh-prose);margin-top:3px}
.ev-find-act b{color:var(--tx);font-weight:600}
.ev-surf{margin-top:2px}
.ev-surf-row{display:grid;grid-template-columns:64px 1fr auto;gap:8px;
  align-items:center;padding:3px 0}
.ev-surf-k{font-size:var(--t-sm);color:var(--tx)}
.ev-surf-track{height:9px;border-radius:5px;background:var(--bd);overflow:hidden;
  display:flex}
.ev-surf-track i{display:block;height:100%;opacity:.42}
.ev-surf-track i.now{opacity:1}
.ev-surf-v{font-size:var(--t-tiny);color:var(--tx2);font-family:var(--mono);
  font-variant-numeric:tabular-nums;white-space:nowrap}
.ev-caveat{font-size:var(--t-tiny);color:var(--tx2);line-height:var(--lh-prose);margin-top:7px;
  padding-left:9px;border-left:2px solid var(--hair)}
.ev-caveat b{color:var(--tx);font-weight:600}
.ev-drawer-hd{display:flex;align-items:center;gap:8px;width:100%;
  background:none;border:0;padding:7px 8px;border-radius:8px;cursor:pointer;
  color:var(--tx);font:inherit;text-align:left}
.ev-drawer-hd:hover{background-image:var(--surf)}
.ev-drawer-hd:focus-visible{outline:2px solid var(--acc-blue);outline-offset:1px}
.ev-drawer-bd{margin-top:6px}

/* ---- 判决面颜色角色（只用既有 12 角色，不新增——check_panel_tokens 要求两面板角色集一致） ---- */
.ev-verdict.ok{border-color:color-mix(in srgb,var(--acc-green) 34%,transparent)}
.ev-verdict.warn{border-color:color-mix(in srgb,var(--acc-amber) 38%,transparent)}
.ev-verdict.bad{border-color:color-mix(in srgb,var(--acc-red) 38%,transparent)}
.ev-verdict.broken{border-color:color-mix(in srgb,var(--acc-purple) 40%,transparent)}

@media (prefers-reduced-motion:reduce){
  .ev-rise,.ev-dot.pulse{animation:none!important}
  .ev-root *{transition-duration:.01ms!important}
}
`
    const cssDisposer = styles.insert(CSS)

    function relTime(iso) {
      if (!iso) return null
      const t = new Date(String(iso)).getTime()
      if (isNaN(t)) return null
      const diff = Math.max(0, Date.now() - t)
      const m = Math.floor(diff / 60000)
      if (m < 1) return '刚刚'
      if (m < 60) return m + ' 分钟前'
      const h = Math.floor(m / 60)
      return h < 24 ? h + ' 小时前' : Math.floor(h / 24) + ' 天前'
    }
    function fmtTokens(n) {
      if (n === null || n === undefined) return '—'
      if (n >= 1000) return (Math.round(n / 100) / 10) + 'k'
      return String(n)
    }
    function copyText(text) {
      if (typeof navigator !== 'undefined' && navigator.clipboard && navigator.clipboard.writeText) {
        return navigator.clipboard.writeText(text).then(() => true).catch(() => false)
      }
      return Promise.resolve(false)
    }

    // ============ 基础件 ============
    function Dot({ color, pulse, size }) {
      return React.createElement('span', {
        className: 'ev-dot' + (pulse ? ' pulse' : ''),
        style: { '--dc': color, width: size, height: size },
      })
    }
    function Pill({ color, fill, children, title, solid }) {
      // solid：底色用 fill（深到白字过 AA），边框/文字色语义不变
      return React.createElement('span', {
        className: 'ev-pill' + (solid ? ' solid' : ''),
        title: title || undefined,
        style: { '--pc': solid ? (fill || color) : color },
      }, children)
    }
    function Chevron({ open, color }) {
      return React.createElement('span', {
        className: 'ev-chev' + (open ? ' open' : ''),
        style: { '--cc': color },
      })
    }
    function SectionLabel({ children, color }) {
      return React.createElement('div', {
        className: 'ev-label',
        style: color ? { color } : undefined,
      }, children)
    }
    function EmptyBox({ text }) {
      return React.createElement('div', { className: 'ev-empty' }, text)
    }
    function Section({ title, right, children, className }) {
      return React.createElement('div', { className: 'ev-sec' + (className ? ' ' + className : '') },
        React.createElement('div', { className: 'ev-sec-hd' },
          React.createElement('span', { className: 'ev-sec-t' }, title),
          right ? React.createElement('span', { className: 'ev-sec-r' }, right) : null,
        ),
        children,
      )
    }

    // ============ ② 可展开决策流 ============
    function DecisionChain({ decisions }) {
      if (!decisions || !decisions.length) return React.createElement(EmptyBox, { text: '无决策记录' })
      return React.createElement('div', { className: 'ev-chain' },
        decisions.map((d, i) => {
          const tm = DEC_TYPE[d.type] || { label: d.type || '—', color: 'var(--tx2)' }
          return React.createElement('div', { key: i, className: 'ev-dec' },
            React.createElement('div', { className: 'ev-rail' },
              React.createElement('i', { style: { '--dc': tm.acc || tm.color } }),
              i < decisions.length - 1 ? React.createElement('s', null) : null,
            ),
            React.createElement('div', { className: 'ev-decbody' },
              React.createElement('div', { className: 'ev-dechd' },
                React.createElement(Pill, { color: tm.color }, tm.label),
                React.createElement('span', { className: 'ev-decwho' }, d.who || '—'),
                d.when ? React.createElement('span', { className: 'ev-decwhen' }, String(d.when)) : null,
              ),
              React.createElement('div', { className: 'ev-decct' }, d.conclusion || ''),
            ),
          )
        }),
      )
    }

    // memo：展开/收起只影响一张卡，但父级 setState 会让 36 张卡全部重渲染
    // （实测展开时 319 个 DOM 节点全部重算，是卡顿主因之一）。
    // React.memo 不在 Builtin 声明里（只保证 createElement/useState/useEffect），
    // 所以留兜底：拿不到就退化成普通组件，功能不受影响。
    const memoize = typeof React.memo === 'function' ? React.memo : (fn => fn)
    const IdeaCard = memoize(function IdeaCard({ idea, sessionId }) {
      const [open, setOpen] = React.useState(false)
      const [detail, setDetail] = React.useState(null)
      const [loading, setLoading] = React.useState(false)
      const meta = STATUS_META[idea.status] || { label: idea.status || '未知', color: 'var(--tx2)', hint: '' }
      const auth = AUTH_META[idea.authorization] || { label: idea.authorization || '—', color: 'var(--tx2)' }
      const gaps = idea.gaps || []
      const cost = idea.actual_cost && idea.actual_cost.tokens !== undefined && idea.actual_cost.tokens !== null
        ? idea.actual_cost.tokens : null
      const costSource = idea.actual_cost && idea.actual_cost.source
      const lastDec = idea.decisions && idea.decisions.length ? idea.decisions[idea.decisions.length - 1] : null

      // 决策链全文按需拉取：列表页只带 60 字摘要。
      // 悬停就预取——点开时数据已就绪，避免"展开 → 等 RPC → 内容插入"的二次跳动
      // （实测首开有一次 49.9ms 帧尖峰，就来自首帧插入整块内容）。
      function fetchDetail() {
        if (detail !== null || loading) return
        setLoading(true)
        host.call('ev-idea-detail', { sessionId: sessionId || null, ideaId: idea.id })
          .then(r => { setLoading(false); setDetail(r && r.ok ? r.idea : { __error__: (r && r.error) || '读取失败' }) })
          .catch(e => { setLoading(false); setDetail({ __error__: 'RPC 失败: ' + String(e && e.message || e) }) })
      }

      function toggle() {
        if (open) { setOpen(false); return }
        setOpen(true)
        fetchDetail()
      }

      // 收起态：一行看懂"哪张卡、什么状态、在做什么"
      const head = React.createElement('button', {
        type: 'button', className: 'ev-head', onClick: toggle,
        onPointerEnter: fetchDetail, onFocus: fetchDetail,
        'aria-expanded': open ? 'true' : 'false',
      },
        React.createElement('div', { className: 'ev-hrow' },
          React.createElement(Chevron, { open: open, color: meta.color }),
          React.createElement('span', { className: 'ev-id' }, idea.id),
          React.createElement(Pill, { color: meta.color, fill: meta.fill, solid: true, title: meta.hint }, meta.label),
          React.createElement(Pill, { color: 'var(--tx2)' }, LAYER_LABELS[idea.layer] || idea.layer || '—'),
          React.createElement(Pill, { color: auth.color, title: auth.hint }, auth.label),
          idea.risk === 'high' ? React.createElement(Pill, { color: 'var(--c-red)' }, 'HIGH') : null,
          gaps.map(g => React.createElement(Pill, { key: g.kind, color: (GAP_META[g.kind] || {}).color || 'var(--wn)', title: g.text }, (GAP_META[g.kind] || {}).label || g.kind)),
          idea.pr_refs && idea.pr_refs.length ? React.createElement(Pill, { color: 'var(--c-purple)', title: '决策链里提到的 PR/issue 号' }, 'PR #' + idea.pr_refs.join(' #')) : null,
          React.createElement('span', { className: 'ev-age' },
            idea.days_open !== null && idea.days_open !== undefined ? idea.days_open + ' 天前' : (relTime(idea.created_at) || '')),
        ),
        React.createElement('div', { className: 'ev-ctitle' }, idea.title),
        // 收起态也给一行"结论摘要"：不展开也知道这张卡最后判了什么
        lastDec ? React.createElement('div', { className: 'ev-csum' },
          React.createElement('span', { className: 't', style: { color: 'var(--c-' + ((lastDec.type === 'proposal') ? 'purple' : lastDec.type === 'action' ? 'blue' : lastDec.type === 'eval' ? 'amber' : 'green') + ')' } },
            (DEC_TYPE[lastDec.type] || {}).label || '—'),
          ' · ',
          lastDec.summary,
          lastDec.length > 60 ? '…' : '',
          React.createElement('span', { className: 'c' }, '共 ' + idea.decisions.length + ' 条'),
        ) : null,
      )

      const d = detail && !detail.__error__ ? detail : null
      const body = React.createElement('div', { className: 'ev-body' },
        React.createElement('div', { className: 'ev-bodyin' },
          // 占位块：让 grid 展开有个稳定目标高度，detail 到达时不再二次跳高
          loading ? React.createElement('div', { className: 'ev-skel' },
            React.createElement('div', { className: 'ev-skel-line', style: { width: '42%' } }),
            React.createElement('div', { className: 'ev-skel-line', style: { width: '88%' } }),
            React.createElement('div', { className: 'ev-skel-line', style: { width: '74%' } }),
          ) : null,
          detail && detail.__error__ ? React.createElement('div', { className: 'ev-err' }, '读取失败：' + detail.__error__) : null,
          // —— 假设与预期：回答"想改什么、预期什么效果"
          (d && d.hypothesis) ? React.createElement('div', null,
            React.createElement(SectionLabel, { color: 'var(--c-purple)' }, '假设'),
            React.createElement('div', { className: 'ev-txt' }, d.hypothesis),
          ) : null,
          (d && d.predicted_effect) ? React.createElement('div', null,
            React.createElement(SectionLabel, { color: 'var(--c-blue)' }, '预期效果'),
            React.createElement('div', { className: 'ev-effect' },
              React.createElement('span', { className: 'm' }, d.predicted_effect.metric || ''),
              React.createElement('span', { className: 'from' }, String(d.predicted_effect.from === undefined ? '—' : d.predicted_effect.from)),
              React.createElement('span', { className: 'arrow' }, '→'),
              React.createElement('span', { className: 'to' }, String(d.predicted_effect.to === undefined ? '—' : d.predicted_effect.to)),
            ),
          ) : null,
          // —— 验证与门控：回答"凭什么说它成了"
          (d && (d.validation || d.gate)) ? React.createElement('div', { className: 'ev-box' },
            React.createElement('div', { className: 'ev-hrow' },
              React.createElement(SectionLabel, null, '验证'),
              d.validation && d.validation.method ? React.createElement(Pill, { color: 'var(--c-amber)' }, METHOD_LABELS[d.validation.method] || d.validation.method) : null,
              cost !== null ? React.createElement(Pill, { color: 'var(--tx2)', title: 'actual_cost' }, '成本 ' + fmtTokens(cost) + ' tok' + (costSource ? ' · ' + costSource : '')) : null,
            ),
            d.validation && d.validation.success_criteria ? React.createElement('div', { className: 'ev-kv' },
              React.createElement('span', { className: 'k' }, '成功判据：'), d.validation.success_criteria) : null,
            d.validation && d.validation.baseline ? React.createElement('div', { className: 'ev-kv' },
              React.createElement('span', { className: 'k' }, '基线：'), d.validation.baseline) : null,
            d.gate ? React.createElement('div', { className: 'ev-kv' },
              React.createElement('span', { className: 'k' }, '门控：'), typeof d.gate === 'string' ? d.gate : (d.gate.condition || JSON.stringify(d.gate))) : null,
            d.validation && d.validation.rollback ? React.createElement('div', { className: 'ev-kv' },
              React.createElement('span', { className: 'k' }, '回滚：'), d.validation.rollback) : null,
          ) : null,
          // —— 结论回读：按卡号绑定的 Conclusion
          (d && d.conclusions && d.conclusions.length) ? React.createElement('div', { className: 'ev-box' },
            React.createElement(SectionLabel, null, '结论回读'),
            d.conclusions.map((c, i) => React.createElement('div', { key: i, className: 'ev-kv' },
              React.createElement(Pill, {
                color: c.decision === 'accept' ? 'var(--c-green)' : c.decision === 'reject' ? 'var(--c-red)' : 'var(--c-amber)',
              }, c.decision || '—'),
              ' ', c.b + '/' + c.c + '/' + c.n + ' · ',
              c.model || 'unknown',
              c.cost && c.cost.baseline !== undefined
                ? ' · 成本 ' + fmtTokens(c.cost.baseline) + '→' + fmtTokens(c.cost.candidate)
                : '',
            )),
          ) : null,
          // —— 触发信号：回答"为什么会有这张卡"
          (d && d.source_signals && d.source_signals.length) ? React.createElement('div', null,
            React.createElement(SectionLabel, { color: 'var(--br)' }, '触发信号'),
            d.source_signals.map((s, i) => React.createElement('div', { key: i, className: 'ev-sig' },
              React.createElement('div', { className: 'ev-sigrow' },
                React.createElement(Pill, { color: 'var(--br)' }, s.signal || 'signal'),
                React.createElement('span', { className: 'ev-sigev' }, s.evidence || ''),
              ),
              (s.trajectory || []).length ? React.createElement('div', { className: 'ev-traj' },
                s.trajectory.map((t, j) => React.createElement('div', { key: j }, t))) : null,
            )),
          ) : null,
          // —— 决策链：核心，回答"到底是什么、改了什么"
          React.createElement('div', null,
            React.createElement('div', { className: 'ev-hrow', style: { marginBottom: 7 } },
              React.createElement(SectionLabel, null, '决策链'),
              React.createElement('span', { style: { fontSize:'var(--t-tiny)', color: 'var(--tx2)' } }, '只追加不修改——提案 → 执行 → 验证 → 判断'),
            ),
            d ? React.createElement(DecisionChain, { decisions: d.decisions })
              : (idea.decisions || []).map((x, i) => React.createElement('div', { key: i, className: 'ev-kv' }, x.summary + (x.length > 60 ? '…' : ''))),
          ),
          // —— 元信息
          (d && (d.principle_refs || []).length) ? React.createElement('div', { style: { fontSize:'var(--t-tiny)', color: 'var(--tx2)' } },
            '设计原则：', d.principle_refs.map(n => '原则' + n).join(' · '),
            d.file ? React.createElement('span', { style: { marginLeft: 8, fontFamily: mono } }, d.file) : null,
          ) : null,
        ),
      )

      return React.createElement('div', {
        className: 'ev-card' + (gaps.length ? ' gap' : '') + (open ? ' open' : ''),
        style: { '--sc': meta.color },
      },
        head,
        React.createElement('div', { className: 'ev-bodywrap' + (open ? ' open' : '') }, body),
      )
    })

    function DecisionFeed({ ideas, sessionId, filter, setFilter, archivedOpen, setArchivedOpen }) {
      const live = ideas.filter(c => c.status === 'in_experiment')
      const gaps = ideas.filter(c => (c.gaps || []).length)
      const adopted = ideas.filter(c => c.status === 'validated')
        .sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')))

      const filters = [
        { id: 'focus', label: '待办优先', n: live.length + gaps.length },
        { id: 'exp', label: '实验中', n: live.length },
        { id: 'gap', label: '审计缺口', n: gaps.length },
        { id: 'adopted', label: '已采纳', n: adopted.length },
        { id: 'all', label: '全部', n: ideas.length },
      ]
      let shown = ideas
      if (filter === 'focus') shown = ideas.filter(c => c.status === 'in_experiment' || (c.gaps || []).length)
      if (filter === 'exp') shown = live
      if (filter === 'gap') shown = gaps
      if (filter === 'adopted') shown = adopted
      shown = shown.slice().sort((a, b) => {
        const rank = c => (c.status === 'in_experiment' ? 0 : (c.gaps || []).length ? 1 : 2)
        const dr = rank(a) - rank(b)
        return dr !== 0 ? dr : String(b.created_at || '').localeCompare(String(a.created_at || ''))
      })
      // 归档折叠：已采纳且无缺口的卡默认收进"归档"，避免只增不减的墙
      const isArchived = c => c.status === 'validated' && !(c.gaps || []).length
      const archived = shown.filter(isArchived)
      const primary = shown.filter(c => !isArchived(c))

      return React.createElement(Section, {
        title: '决策流',
        right: shown.length + ' 张',
      },
        React.createElement('div', { className: 'ev-chips' },
          filters.map(f => React.createElement('button', {
            key: f.id, type: 'button', onClick: () => setFilter(f.id),
            className: 'ev-btn' + (f.id === filter ? ' on' : ''),
          }, f.label, f.n ? React.createElement('span', { className: 'n' }, f.n) : null)),
        ),
        shown.length === 0
          ? React.createElement(EmptyBox, { text: filter === 'focus' ? '无待办卡（没有实验中的卡，也没有审计缺口）' : '该筛选下没有卡片' })
          : React.createElement('div', null,
              primary.map(c => React.createElement(IdeaCard, { key: c.id, idea: c, sessionId: sessionId })),
              archived.length ? React.createElement('div', null,
                React.createElement('button', {
                  type: 'button', onClick: () => setArchivedOpen(!archivedOpen),
                  className: 'ev-btn wide',
                },
                  React.createElement(Chevron, { open: archivedOpen, color: 'var(--tx2)' }),
                  '归档 · 已采纳且无缺口 ' + archived.length + ' 张',
                  React.createElement('span', { className: 'ev-sec-r' }, archivedOpen ? '收起' : '展开'),
                ),
                archivedOpen
                  ? React.createElement('div', { style: { marginTop: 7 } },
                      archived.map(c => React.createElement(IdeaCard, { key: c.id, idea: c, sessionId: sessionId })))
                  : null,
              ) : null,
            ),
      )
    }


    const SAMPLE_STATE_LABEL = {
      ready: '可提交', needs_answer: '待补根因与修复', needs_sanitize: '待脱敏',
      needs_source: '缺来源', non_diagnostic: '无可判别现象', duplicate: '已存在同来源',
      absorbed: '已进知识库', stale: '来源失效', unknown: '未知',
    }

    let sampleQueueError = ''
    let sampleQueueBusy = false

    function SampleQueue({ samples, sessionId, onReload }) {
      const data = samples || {}
      const items = data.items || []
      const counts = items.reduce((acc, item) => {
        acc[item.status] = (acc[item.status] || 0) + 1
        return acc
      }, {})
      function act(item, action) {
        if (sampleQueueBusy) return
        sampleQueueBusy = true
        host.call('ev-sample-action', {
          sessionId, id: item.id, action,
          export: action === 'promote' && (item.purpose === 'test' || item.purpose === 'regression'),
        }).then(r => {
          if (r && r.ok) {
            sampleQueueError = ''
          } else {
            sampleQueueError = (r && r.error) || '样本操作失败'
          }
          sampleQueueBusy = false
          if (onReload) onReload()
        }).catch(e => {
          sampleQueueError = String((e && e.message) || e)
          sampleQueueBusy = false
          if (onReload) onReload()
        })
      }
      return React.createElement(Section, { title: '评测样本' },
        React.createElement('div', { className: 'ev-kv', style: { paddingBottom: 6 } },
          '候选 ', React.createElement('b', null, counts.candidate || 0),
          ' · 已入池 ', React.createElement('b', null, counts.active || 0),
          ' · 共 ', React.createElement('b', null, items.length), ' 条'),
        data.present === false ? React.createElement('div', { className: 'ev-empty' }, data.note || '样本库不可用') : null,
        sampleQueueError ? React.createElement('div', { className: 'ev-err', style: { padding: '4px 0' } }, sampleQueueError) : null,
        items.slice(0, 12).map((item) => React.createElement('div', {
          key: item.id, className: 'ev-kv',
          style: { padding: '4px 0', borderBottom: '1px dashed var(--bd)' },
          title: item.source + (item.duplicates && item.duplicates.length ? ' · 重复：' + item.duplicates.join(', ') : ''),
        },
          React.createElement('b', null, item.id), ' · ',
          SAMPLE_STATE_LABEL[item.state] || item.state,
          ' · ', item.status + '/' + item.purpose,
          ' · ', String(item.source || '').slice(-48),
          item.status === 'candidate' ? React.createElement('span', { style: { marginLeft: 8 } },
            React.createElement('button', {
              type: 'button', className: 'ev-btn', style: { padding: '1px 6px' },
              disabled: sampleQueueBusy,
              onClick: () => act(item, 'approve'),
            }, '通过复核'),
            React.createElement('button', {
              type: 'button', className: 'ev-btn', style: { padding: '1px 6px', marginLeft: 4 },
              disabled: sampleQueueBusy,
              onClick: () => act(item, 'reject'),
            }, '退回修改')) : null,
          item.status === 'active' && item.origin === 'field' ? React.createElement('button', {
            type: 'button', className: 'ev-btn', style: { marginLeft: 8, padding: '1px 6px' },
            disabled: sampleQueueBusy,
            onClick: () => act(item, 'promote'),
          }, '升 core') : null)))
    }

    // ============ ③ 自演进度量 ============
    function StatsPanel({ stats }) {
      if (!stats) return null
      const byMethod = stats.by_method || {}
      const bySignal = stats.by_signal || {}
      const signals = Object.keys(bySignal).sort((a, b) => bySignal[b] - bySignal[a]).slice(0, 6)
      const statuses = Object.keys(stats.by_status || {})
      return React.createElement(Section, { title: '自演进度量' },
        React.createElement('div', { className: 'ev-grid2' },
          React.createElement('div', null,
            React.createElement(SectionLabel, { color: 'var(--c-green)' }, '状态分布（v5 词表）'),
            statuses.map(st => {
              const m = STATUS_META[st] || { label: st, color: 'var(--tx2)' }
              const n = stats.by_status[st]
              const ratio = stats.total ? n / stats.total : 0
              return React.createElement('div', { key: st, style: { marginBottom: 7 } },
                React.createElement('div', { className: 'ev-krow' },
                  React.createElement('span', { className: 'k', style: { display: 'flex', alignItems: 'center', gap: 6 } },
                    React.createElement(Dot, { color: m.acc || m.color }), m.label),
                  React.createElement('span', { className: 'v' }, n),
                ),
                React.createElement('div', { className: 'ev-bar' },
                  React.createElement('i', { style: { '--dc': m.acc || m.color, width: (ratio * 100) + '%' } })),
              )
            }),
            React.createElement('div', { className: 'ev-note' },
              '采纳率 ', React.createElement('b', { style: { color: 'var(--tx)' } }, stats.adoption_rate === null ? '—' : Math.round(stats.adoption_rate * 100) + '%'),
              '（只在终态卡上计算，实验中的卡未判决，不计入分母）。',
              React.createElement('b', { style: { color: 'var(--c-amber)' } }, '采纳率 100% 表示没有否决记录'),
              '：终态卡中不采纳 0 张、换方向 0 张，该项见「① 要处理的」。'),
          ),
          React.createElement('div', null,
            React.createElement(SectionLabel, { color: 'var(--c-amber)' }, '验证方式分布'),
            Object.keys(byMethod).sort((a, b) => byMethod[b] - byMethod[a]).map(k => React.createElement('div', { key: k, className: 'ev-krow' },
              React.createElement('span', { className: 'k' }, METHOD_LABELS[k] || k),
              React.createElement('span', { className: 'v' }, byMethod[k]))),
            React.createElement('div', { style: { marginTop: 10 } },
              React.createElement(SectionLabel, { color: 'var(--br)' }, '信号来源（前 6）'),
              signals.map(k => React.createElement('div', { key: k, className: 'ev-krow' },
                React.createElement('span', { className: 'k', style: { fontFamily: mono } }, k),
                React.createElement('span', { className: 'v' }, bySignal[k]))),
            ),
          ),
        ),
      )
    }

    // ============ 指标趋势 ============
    // 2026-09 重写（旧版为什么看不懂，三条实测原因）：
    //   ① **分母丢了**：collect_timeline 把 {ok,total} 压成 ok，于是三期 live 的
    //      「3/3」渲染成三根等高的柱子加一个孤零零的「3」——比例没有分母不可解读
    //      （metrics.md 的口径纪律：比例类务必连同分母解读）。数据面已修，这里消费分母。
    //   ② **没有说话的部分**：只有一组柱，没有刻度、没有变化量、没有说明哪个读数在动。
    //   ③ **期间标签 8.5px**：中文在这个尺寸下认不出（已并入 --t-* 档位，现为 --t-sm）。
    // 现在的形态是一行一期 × 一列一指标，逐格给「含量与分母」与「相对上期的变化量」；
    // 恒定或分母过小时用一行注记明说，不靠柱高差暗示趋势（原则十）。
    const TREND_METRICS = [
      { key: 'routed_accuracy', label: '路由准确率', acc: 'var(--acc-blue)' },
      { key: 'tier2_hit', label: 'Tier2 命中', acc: 'var(--acc-green)' },
      { key: 'sessions_total', label: '会话数', acc: 'var(--acc-purple)', delta: true },
    ]

    function ratioText(v) {
      if (!v || v.ok === null || v.ok === undefined) return '—'
      return (v.total === null || v.total === undefined) ? String(v.ok) : v.ok + '/' + v.total
    }
    function ratioPct(v) {
      if (!v || !v.total) return null
      return Math.max(0, Math.min(1, v.ok / v.total))
    }

    function TimelineTrend({ timeline }) {
      const all = timeline || []
      const live = all.filter(p => p.kind === 'live')
      const rows = (live.length ? live : all).slice(-8)
      if (!rows.length) return React.createElement(Section, { title: '指标趋势' },
        React.createElement(EmptyBox, { text: 'timeline 无数据（跑一次周批生成快照：python3 scripts/metrics_snapshot.py）' }))

      // 一行一期，逐指标给出「读数（含分母）+ 相对上期的变化量」。
      // 恒定与样本不足用注记明说，不靠图上的高度差暗示趋势（原则十）。
      const cols = TREND_METRICS.filter(m => rows.some(r => r[m.key] !== undefined))
      if (!cols.length) return React.createElement(Section, { title: '指标趋势' },
        React.createElement(EmptyBox, { text: '近期快照缺路由准确率、Tier2 命中与会话数三项，无法成表' }))
      const grid = { gridTemplateColumns: 'auto repeat(' + cols.length + ',minmax(0,1fr))' }
      const maxOf = key => Math.max(1, ...rows.map(r => {
        const v = r[key]
        if (v && typeof v === 'object') return v.total || v.ok || 0
        return typeof v === 'number' ? v : 0
      }))
      const textOf = (key, v) => {
        if (v && typeof v === 'object') return ratioText(v)
        return typeof v === 'number' ? String(v) : '—'
      }
      const pctOf = (key, v) => {
        if (v && typeof v === 'object') return ratioPct(v)
        if (typeof v === 'number') return Math.max(0, Math.min(1, v / maxOf(key)))
        return null
      }

      // 注记：把"能不能读出趋势"这件事直接写在图上，而不是留给读者猜
      const notes = []
      cols.filter(c => c.key !== 'sessions_total').forEach(c => {
        const texts = rows.map(r => textOf(c.key, r[c.key]))
        const present = texts.filter(t => t !== '—')
        if (present.length > 1 && present.every(t => t === present[0])) {
          notes.push(c.label + ' 各期恒为 ' + present[0])
        }
      })
      const sess = rows.map(r => r.sessions_total).filter(v => typeof v === 'number')
      if (sess.length > 1) notes.push('会话数 ' + sess.join(' → '))
      const smallDen = rows.some(r => r.routed_accuracy && r.routed_accuracy.total
        && r.routed_accuracy.total < 10)
      if (smallDen) notes.push('路由准确率的分母小于 10，跨期波动不可解读')
      const fcs = rows.map(r => r.feedback_capture_total).filter(v => typeof v === 'number')
      if (fcs.length && fcs.every(v => v === 0)) {
        notes.push('反馈捕获各期均为 0，故命中率/误诊率没有分母（不可解读）')
      }
      const constantOnly = cols.every(c => c.key === 'sessions_total'
        || rows.map(r => textOf(c.key, r[c.key])).every(t => t === textOf(c.key, rows[0][c.key])))

      return React.createElement(Section, {
        title: '指标趋势',
        right: (live.length ? 'live 期 ' + rows.length + ' 期' : 'replay/示例参考（live 期不足）'),
      },
        React.createElement('div', { className: 'ev-trend' },
          React.createElement('div', { className: 'ev-thead', style: grid },
            React.createElement('span', null, '期间'),
            cols.map(c => React.createElement('span', { key: c.key }, c.label)),
          ),
          rows.map((p, i) => {
            const prev = i > 0 ? rows[i - 1] : null
            return React.createElement('div', { key: String(p.period) + i, className: 'ev-trow', style: grid },
              React.createElement('span', {
                className: 'ev-tper',
                title: String(p.period) + ' · ' + (p.title || ''),
              }, String(p.period || '').replace(/^2026-/, '')),
              cols.map(c => {
                const v = p[c.key]
                const pct = pctOf(c.key, v)
                const cur = typeof v === 'number' ? v : null
                const pre = prev && typeof prev[c.key] === 'number' ? prev[c.key] : null
                const delta = (c.delta && cur !== null && pre !== null) ? cur - pre : null
                return React.createElement('div', { key: c.key, className: 'ev-tc' },
                  React.createElement('span', { className: 'ev-tbar' },
                    React.createElement('i', {
                      style: {
                        width: (pct === null ? 0 : Math.max(4, pct * 100)) + '%',
                        background: pct === null ? 'var(--bd)' : c.acc,
                      },
                    })),
                  React.createElement('span', { className: 'ev-tnum' }, textOf(c.key, v)),
                  delta !== null && delta !== 0
                    ? React.createElement('span', {
                        className: 'ev-tdl ' + (delta > 0 ? 'up' : 'down'),
                      }, (delta > 0 ? '+' : '') + delta)
                    : null,
                )
              }),
            )
          }),
        ),
        notes.length
          ? React.createElement('div', { className: 'ev-note', style: { marginTop: 7 } },
              (constantOnly
                ? '注：表中读数各期没有变化，无法据此判断趋势——'
                : '注：') + notes.join('；') + '。')
          : null,
      )
    }

    // ============ 容量（与「指标」tab 有重叠，此处只报压力） ============
    function CapacitySummary({ capacity }) {
      const nss = Object.keys(capacity || {})
      if (!nss.length) return React.createElement(Section, { title: '知识库容量' }, React.createElement(EmptyBox, { text: '容量数据未生成（build_index 头注缺失）' }))
      const rows = []
      nss.forEach(ns => {
        const cells = capacity[ns] || {}
        Object.keys(cells).forEach(cat => {
          const cell = cells[cat]
          // 判据量是**查一次问题要读进来多少字**（token），阈值在 metrics/gates.yaml；
          // 条数只作观察值。这里不重算阈值——面板拿不到 gates.yaml，只按"有没有值"排序，
          // 越线的判定与文案由「指标」tab 的体检判决给出（两处必须说同一件事：都按 token）。
          rows.push({ ns, cat, ...cell, tok: typeof cell.tok === 'number' ? cell.tok : null })
        })
      })
      rows.sort((a, b) => (b.tok || 0) - (a.tok || 0))
      // 「需要看的」= 有读入成本的格子（按成本从高到低）；阈值判定归体检，此处不猜线。
      const near = rows.filter(r => r.tok != null).slice(0, 3)
      return React.createElement(Section, {
        title: '知识库容量',
        right: rows.length + ' 格 · 逐格读入成本与越线判定见「指标」tab',
      },
        near.length
          ? React.createElement('div', { style: { display: 'flex', gap: 6, flexWrap: 'wrap' } },
              near.map(r => React.createElement(Pill, {
                key: r.ns + r.cat, color: 'var(--c-amber)',
                title: r.ns + ' · ' + r.cat + '：' + r.count + ' 条，查一次读进来约 ' + r.tok + ' tok',
              }, r.ns.split('/').pop() + ' · ' + r.cat + ' ' + r.count + ' 条 / ' + r.tok + ' tok')))
          : React.createElement(EmptyBox, { text: '读入成本未生成（先跑 python3 scripts/build_index.py 与 index_read_cost.py）' }),
      )
    }

    // ============ 流程演进信号（无数据不占位） ============
    // 聚合会为每个归因组件建行；attribution_kind 不是 execution 的组件计数为 0。
    // 全 0 行是「有归因事件、无硬归因」，铺成表格会被读成有信号——
    // 与 panel_render_check 用同一判据（有非零计数才算有信号）决定占不占位。
    function TallySection({ tally, s2Attrib }) {
      const tallyRows = (tally || []).filter(c => (c.trace_mis || 0) > 0 || (c.prior_basis || 0) > 0 || (c.s2_candidate || 0) > 0)
      const hasTally = tallyRows.length > 0
      const hasS2 = s2Attrib && s2Attrib.length
      if (!hasTally && !hasS2) {
        return React.createElement(Section, { title: '流程演进信号' },
          React.createElement('div', { className: 'ev-empty' },
            '尚无归因事件（需现场反馈归因或 issue 回放路由未命中累积后产生）。'),
        )
      }
      return React.createElement(Section, { title: '流程演进信号' },
        hasTally ? React.createElement('div', { style: { marginBottom: hasS2 ? 9 : 0 } },
          React.createElement(SectionLabel, null, '归因事件（按需聚合）'),
          tallyRows.map(c => React.createElement('div', { key: c.id, className: 'ev-krow', style: { borderBottom: '1px dashed var(--bd)' } },
            React.createElement('span', { className: 'k', style: { fontFamily: mono, color: 'var(--tx)' } }, c.id),
            React.createElement('span', { className: 'v', style: { color: 'var(--c-red)', fontWeight: 700 } }, 'mis=' + (c.trace_mis || 0)),
            (c.prior_basis || 0) > 0 ? React.createElement('span', { className: 'k', style: { color: 'var(--c-amber, #b45309)' } }, '先验=' + c.prior_basis) : null,
            React.createElement('span', { className: 'k', style: { marginLeft: 'auto' } }, (c.traces || c.source_traces || []).length + ' 来源'),
          ))) : null,
        hasS2 ? React.createElement('div', null,
          React.createElement(SectionLabel, null, 'issue 回放路由归因'),
          s2Attrib.map((a, i) => React.createElement('div', { key: i, className: 'ev-kv', style: { padding: '3px 0' } },
            '#' + a.issue + ' → ' + a.component + '：' + (a.note || '')))) : null,
      )
    }

    // ============ ④ 执行现场（exec-log：evolve-check 到底跑没跑） ============
    // 2026-09-10 审计发现的盲区：exec-log 先前只有 evolve-check 第 1 步读它，面板与 metrics
    // 都不看——于是"收尾跑了但无演进信号"与"根本没跑"在数据上完全不可区分。这一格把现场
    // 端到人眼前（无信号收尾也落记录，所以它同样可见）。
    // 同日的第二个修正：exec-log 原先写在**各 worktree 的检出内**且是 .gitignore 件，而
    // 代理都按仓库纪律在 worktree 里干活 → 代理落的记录这份面板（读用户会话 cwd）根本读不到，
    // 这一格常年空着。现在改为主检出共享件（同一克隆所有 worktree 共写共读）。
    function ExecLogSection({ execLog }) {
      if (!execLog) return null
      const note = execLog.note || '同一克隆共享（主检出 metrics/）'
      if (!execLog.present) {
        return React.createElement(Section, { title: '执行现场（exec-log）', right: '同一克隆共享' },
          React.createElement('div', { className: 'ev-empty' },
            '无执行记录（' + (execLog.state === 'missing' ? '尚无任何收尾记录'
              : execLog.state === 'unavailable' ? execLog.note : '记录文件解析失败') + '）。'
            + '内容流程收尾时应写入一条 exec-log，evolve-check 才能读到本轮现场。'),
          React.createElement('div', { className: 'ev-note', style: { marginTop: 6 } }, note))
      }
      const rows = execLog.recent || []
      const runs = execLog.evolve_check_runs || 0
      const silent = execLog.evolve_check_no_signal || 0
      return React.createElement(Section, {
        title: '执行现场（exec-log）',
        right: '共 ' + (execLog.total || 0) + ' 条',
      },
        React.createElement('div', { className: 'ev-krow' },
          React.createElement('span', { className: 'k', style: { display: 'flex', alignItems: 'center', gap: 6 } },
            React.createElement(Dot, { color: runs ? 'var(--c-green)' : 'var(--c-amber)' }),
            'evolve-check 收尾'),
          React.createElement('span', { className: 'v' }, runs + ' 次' + (silent ? '（其中无信号 ' + silent + '）' : '')),
        ),
        runs ? null : React.createElement('div', { className: 'ev-note', style: { color: 'var(--c-amber)' } },
          'exec-log 中没有 evolve-check 的收尾记录。缺少这条记录时，'
          + '"运行但无演进信号"与"未运行"无法区分。内容流程收尾应写入一条（见 skills/evolve-check）。'),
        React.createElement('div', { style: { marginTop: 8 } },
          React.createElement(SectionLabel, { color: 'var(--br)' }, '最近执行（尾部 ' + rows.length + ' 条）'),
          rows.map(r => React.createElement('div', {
            key: String(r.seq), className: 'ev-kv', style: { padding: '3px 0', borderBottom: '1px dashed var(--bd)' },
          },
            React.createElement('span', { style: { fontFamily: mono, color: 'var(--tx)' } },
              '[' + r.seq + '] ' + r.skill),
            React.createElement('span', { style: { marginLeft: 8, color: 'var(--tx2)' } },
              String(r.at || '').replace('T', ' ').slice(0, 16)),
            r.products && r.products.length
              ? React.createElement('span', { style: { marginLeft: 8 } }, '→ ' + r.products.join('、'))
              : null,
            r.decision_reason
              ? React.createElement('span', { style: { marginLeft: 8, color: 'var(--tx2)' } },
                  '（' + String(r.decision_reason).slice(0, 46) + '）')
              : null,
          )),
        ),
        React.createElement('div', { className: 'ev-note', style: { marginTop: 6 } }, note
          + '。内容流程（issue-ingest / to-reference / to-postmortem / knowledge-groom）与 evolve-check '
          + '各自收尾各写一条，无演进信号时也写。本记录跨克隆与跨机不聚合，'
          + '跨机口径需用 `--summary` 的汇总值写入 metrics/timeline.yaml'),
      )
    }

    // ============ 判决面（2026-09 新增）：首屏只放要动作的 ============
    // 为什么重排：旧首屏是"状态分组 + 卡片平铺"，实测退化成一堵只增不减的墙——56/57 validated、
    // 0 rejected、采纳率 100%，于是任何聚合读数都是常数，人读不出信息、也不再读。而人的注意力
    // 是硬预算（原则九）：一批几十张卡的决策链合计约数万字，远超"批级人审"的带宽。所以正确的
    // 分工是**判决层上屏、卡降为按需展开的 diff 日志**（与「指标」tab 的 VerdictCard 同形）。
    // 判决由 scripts/evolution_health.py 算（判据在 proposals/gates.yaml），面板只渲染不重算。
    const VERDICT_META = {
      clean: { label: '本期无阻塞项', color: 'var(--c-green)', acc: 'var(--acc-green)', cls: 'ok' },
      violations: { label: '有判据被违反', color: 'var(--c-amber)', acc: 'var(--acc-amber)', cls: 'warn' },
      broken: { label: '体检器失效', color: 'var(--c-purple)', acc: 'var(--acc-purple)', cls: 'broken' },
      incomplete: { label: '数据缺口，结论不可用', color: 'var(--c-amber)', acc: 'var(--acc-amber)', cls: 'warn' },
    }

    // 预测实测记录：`ev_measure.py --run` 的执行次数与结果分布。这一层原先没有观测面
    // （`--run` 只往 stdout 打印），于是"卡片写了判据命令、但从未执行"在数据上不可区分。
    // 记录文件在 metrics/ev-measure-log.yaml（同一克隆共享，只追加）。
    const MEASURE_LABEL = { PASS: '符合', FAIL: '被证伪', ERROR: '无法判定' }
    const LEDGER_LABEL = { ok: '正常', missing: '尚无记录文件', unparsable: '记录文件解析失败',
      unavailable: '路径解析不可用' }
    function measureLine(health) {
      const ro = (health && health.readouts) || {}
      const mv = ro.measure_by_verdict || {}
      const runs = ro.measure_runs || 0
      const ledger = LEDGER_LABEL[(ro.measure_ledger || {}).state] || '状态未知'
      if (!runs) {
        const pending = ro.runnable_cards || 0
        return React.createElement('div', { className: 'ev-note', style: { marginTop: 8 } },
          '预测实测记录：0 次执行（' + pending + ' 张卡片写了判据命令）',
          React.createElement('br', null),
          '执行方式：python3 scripts/ev_measure.py <卡号> --run；执行次数与结果会记入 '
          + 'metrics/ev-measure-log.yaml。')
      }
      const parts = ['PASS', 'FAIL', 'ERROR'].filter(k => mv[k]).map(k => MEASURE_LABEL[k] + ' ' + mv[k])
      return React.createElement('div', { className: 'ev-note', style: { marginTop: 8 } },
        '预测实测记录：', React.createElement('b', { style: { color: 'var(--tx)' } }, runs + ' 次执行'),
        '（', parts.join(' · '), '）。记录文件：', ledger,
        React.createElement('br', null),
        '「被证伪」表示卡片写下的判据命令不再成立，需按卡片结论重新评估或回退改动。')
    }

    function HealthPanel({ health }) {
      if (!health) return null
      const cov = health.coverage || {}
      const findings = health.findings || []
      const fails = findings.filter(f => f.level === 'fail')
      const others = findings.filter(f => f.level !== 'fail')
      const vm = VERDICT_META[health.check_verdict] || VERDICT_META.violations
      const unreadable = Object.keys(health.readability || {})
        .filter(k => health.readability[k] && health.readability[k].readable === false)
        .map(k => health.readability[k].label || k)
      const broken = (health.broken || []).concat(health.errors || [])

      const verdict = React.createElement('div', { className: 'ev-verdict ' + vm.cls },
        React.createElement(Dot, { color: vm.acc, pulse: health.check_verdict !== 'clean' }),
        React.createElement('span', { className: 'ev-verdict-t' }, vm.label),
        React.createElement('span', null, fails.length
          ? React.createElement('b', { style: { color: vm.color } }, fails.length + ' 项要处理')
          : '0 项要处理'),
        React.createElement('span', { className: 'ev-verdict-s' },
          '判据 ', (cov.gates_evaluated || 0) + '/' + (cov.gates_total || 0), ' 条已评估'),
        unreadable.length
          ? React.createElement(Pill, { color: 'var(--c-amber)', fill: 'var(--fill-amber)' },
              '读数不可解读：' + unreadable.join('、'))
          : null,
        broken.length
          ? React.createElement(Pill, { color: 'var(--c-purple)', fill: 'var(--fill-purple)' },
              broken.length + ' 条判据未评估，结论不成立')
          : null,
      )

      const row = f => React.createElement('div', { key: f.id || f.title, className: 'ev-find' },
        React.createElement(Dot, { color: f.level === 'fail' ? 'var(--acc-amber)' : 'var(--acc-gray)' }),
        React.createElement('div', { style: { flex: 1, minWidth: 0 } },
          React.createElement('div', { className: 'ev-find-hd' },
            React.createElement('span', { className: 'ev-find-t' }, f.title),
            f.reading ? React.createElement('span', { className: 'ev-find-r' }, f.reading) : null,
          ),
          f.action ? React.createElement('div', { className: 'ev-find-act' },
            React.createElement('b', null, '→ '), f.action) : null,
        ),
      )

      return React.createElement('div', null,
        verdict,
        React.createElement('div', { style: { marginTop: 8 } },
          React.createElement(Section, {
            title: '① 要处理的',
            right: fails.length + ' 项' + (others.length ? '，另 ' + others.length + ' 项供参考' : ''),
          },
            fails.length
              ? fails.map(row)
              : React.createElement('div', { className: 'ev-empty' },
                  '本期无判据越界。读数是否可用见上方结论条：判据未全部评估时结论不成立。'),
            others.length ? others.map(row) : null,
            broken.length ? React.createElement('div', { className: 'ev-note', style: { marginTop: 8, color: 'var(--c-purple)' } },
              '体检器问题：' + broken.join('；')) : null,
            measureLine(health),
          ),
        ),
      )
    }

    // ============ ② 改动落在哪一层（按卡片正文的仓库路径归类） ============
    const SURFACE_META = {
      '判断更准': { acc: 'var(--acc-blue)', hint: '知识内容与检索路由（triage-tree.yaml / knowledge / references）' },
      '闸门更硬': { acc: 'var(--acc-purple)', hint: 'CI 校验与评测资产（eval / verify_* / gates）' },
      '看得见': { acc: 'var(--acc-green)', hint: '脚本、面板与观测记录（scripts / dsh-plugins / traces）' },
      '走得顺': { acc: 'var(--acc-amber)', hint: 'skill 流程与文档（skills / docs）' },
      '未归因': { acc: 'var(--acc-gray)', hint: '卡片正文未出现仓库路径，无法归类' },
    }

    function SurfacePanel({ stats }) {
      if (!stats) return null
      const cum = stats.by_surface || {}
      const rec = stats.by_surface_recent || {}
      const win = stats.surface_window_days || 7
      const order = ['判断更准', '闸门更硬', '看得见', '走得顺', '未归因']
      const keys = order.filter(k => (cum[k] || 0) + (rec[k] || 0) > 0)
        .concat(Object.keys(cum).filter(k => order.indexOf(k) < 0))
      // 没有卡片时整个区块 return null 会让编号从 ① 跳到 ③，读者会以为是渲染故障；
      // 因此改为给出空态说明，与其余区块的处理一致。
      if (!keys.length) {
        return React.createElement(Section, { title: '② 改动落在哪一层' },
          React.createElement('div', { className: 'ev-empty' },
            '暂无卡片，因此没有这一层读数（本表按 proposals/ideas/ 下卡片正文出现的仓库路径统计）。'))
      }
      const max = Math.max(1, ...keys.map(k => cum[k] || 0))
      const basis = stats.by_basis_field || {}
      const BASIS_LABEL = {
        action: '改动说明', title: '卡片标题', hypothesis: '假设',
        success_criteria: '成功判据', trajectory: '证据引用', 'card-text': '全文兜底',
      }
      const top = stats.top_signal
      return React.createElement(Section, {
        title: '② 改动落在哪一层',
        right: '近 ' + win + ' 天 ' + (Object.keys(rec).reduce((a, k) => a + rec[k], 0))
          + ' 张 · 累计 ' + (stats.total || 0) + ' 张',
      },
        React.createElement('div', { className: 'ev-surf' },
          keys.map(k => {
            const acc = (SURFACE_META[k] || {}).acc || 'var(--acc-gray)'
            const c = cum[k] || 0
            const now = rec[k] || 0
            const prev = Math.max(0, c - now)
            return React.createElement('div', { key: k, className: 'ev-surf-row', title: (SURFACE_META[k] || {}).hint || '' },
              React.createElement('span', { className: 'ev-surf-k' },
                React.createElement(Dot, { color: acc }), ' ' + k),
              React.createElement('div', { className: 'ev-surf-track' },
                React.createElement('i', { style: { '--dc': acc, background: acc, width: (prev / max * 100) + '%' } }),
                React.createElement('i', { className: 'now', style: { '--dc': acc, background: acc, width: (now / max * 100) + '%' } }),
              ),
              React.createElement('span', { className: 'ev-surf-v' }, now + ' / ' + c),
            )
          }),
        ),
        React.createElement('div', { className: 'ev-caveat' },
          '说明：本表按卡片正文出现的仓库路径归类，表示改动落在哪一层，不表示改善幅度。',
          React.createElement('br', null),
          '改善幅度属能力轴，当前无数据：现场反馈捕获为 0，命中率与误诊率都没有分母。',
        ),
        Object.keys(basis).length
          ? React.createElement('div', { className: 'ev-note', style: { marginTop: 6 } },
              '归类依据：' + Object.keys(basis).sort((a, b) => basis[b] - basis[a])
                .map(k => (BASIS_LABEL[k] || k) + ' ' + basis[k] + ' 张').join(' · ')
              + '（依据取自「证据引用」或「全文兜底」时，可能不是实际改动位置）')
          : null,
        top
          ? React.createElement('div', { className: 'ev-note' },
              '触发信号：本期最多的是 ', React.createElement('b', { style: { color: 'var(--tx)' } }, top.signal),
              '（', top.cards, ' 张，占 ', Math.round((stats.top_signal_share || 0) * 100), '%，',
              top.first, ' 至 ', top.last, '）')
          : null,
      )
    }

    // ============ 卡区抽屉：默认收起（判决上屏、卡按需） ============
    function CardDrawer({ ideas, sessionId }) {
      const [open, setOpen] = React.useState(false)
      const [filter, setFilter] = React.useState('focus')
      const [archivedOpen, setArchivedOpen] = React.useState(false)
      const gaps = ideas.filter(c => (c.gaps || []).length).length
      const live = ideas.filter(c => c.status === 'in_experiment').length
      return React.createElement('div', null,
        React.createElement('button', {
          type: 'button', className: 'ev-drawer-hd', 'aria-expanded': open,
          onClick: () => setOpen(!open),
        },
          React.createElement(Chevron, { open: open, color: 'var(--tx2)' }),
          React.createElement('span', { className: 'ev-sec-t' }, '④ 卡片档案'),
          React.createElement('span', { className: 'ev-num' },
            ideas.length + ' 张 · 实验中 ' + live + ' · 审计缺口 ' + gaps
            + ' · 已采纳且无缺口 ' + ideas.filter(c => c.status === 'validated' && !(c.gaps || []).length).length),
          React.createElement('span', { className: 'ev-sec-r' }, open ? '收起' : '展开'),
        ),
        open
          ? React.createElement('div', { className: 'ev-drawer-bd' },
              React.createElement(DecisionFeed, {
                ideas: ideas, sessionId: sessionId, filter: filter, setFilter: setFilter,
                archivedOpen: archivedOpen, setArchivedOpen: setArchivedOpen,
              }))
          : null,
      )
    }

    // ============ 主视图 ============
    function BoardView(props) {
      const sessionId = props && props.sessionId
      const [state, setState] = React.useState({ loading: true, data: null, error: null })
      const [health, setHealth] = React.useState(null)

      // 判决与数据分两次拉：判决来自 evolution_health.py（与「指标」tab 拉 metrics_health 同形），
      // 一次失败不影响另一块——判决拿不到时如实缺省，不拿卡数冒充判决。
      // `force`：host 侧结果在 30 秒窗口内复用（切走再切回不重跑脚本），
      // 「刷新」按钮走 force=true 显式绕过窗口；首屏那次不强制。
      const load = React.useCallback((force) => {
        const refresh = force === true
        setState({ loading: true, data: null, error: null })
        setHealth(null)
        host.call('ev-board-load', { sessionId: sessionId, refresh: refresh }).then(r => {
          if (r && r.ok) setState({ loading: false, data: r.data, error: null })
          else setState({ loading: false, data: null, error: (r && r.error) || '读取失败' })
        }).catch(e => setState({ loading: false, data: null, error: String(e && e.message || e) }))
        host.call('ev-health-load', { sessionId: sessionId, refresh: refresh }).then(r => {
          if (r && r.ok) setHealth(r.data)
        }).catch(() => {})
      }, [sessionId])

      React.useEffect(() => { load(false) }, [load])

      if (state.loading) return React.createElement('div', { className: 'ev-root' },
        React.createElement('div', { className: 'ev-empty', style: { textAlign: 'center', padding: 24 } }, '加载自演进数据…'))
      if (state.error) return React.createElement('div', { className: 'ev-root' },
        React.createElement('div', { className: 'ev-err', style: { padding: 14 } }, '数据加载失败：' + state.error))

      const data = state.data || {}
      const ideas = data.ideas || []

      return React.createElement('div', { className: 'ev-root' },
        React.createElement('div', { className: 'ev-top ev-rise' },
          React.createElement('span', { className: 'ev-mark' }),
          React.createElement('span', { className: 'ev-title' }, '自演进 · 体检'),
          React.createElement('span', { className: 'ev-meta' },
            'EV 卡 ', React.createElement('b', null, data.idea_count || 0), ' 张 · 数据 ',
            (data.generated_at || '').replace('T', ' ')),
          React.createElement('button', {
            type: 'button', className: 'ev-btn', onClick: () => load(true), style: { marginLeft: 'auto' },
            title: '重跑 scripts/ev_board_data.py 与 evolution_health.py。数据在 30 秒内复用上次结果'
              + '（切走再切回不重跑），点此绕过窗口立即重跑',
          }, '刷新'),
        ),
        // ① 判决（要处理的）+ 结论条
        React.createElement('div', { className: 'ev-rise' },
          React.createElement(HealthPanel, { health: health })),
        // ② 这批补在哪一层（触及面，确定性派生）
        React.createElement('div', { className: 'ev-rise' },
          React.createElement(SurfacePanel, { stats: data.stats })),
        // ③ 现场：演进到底在不在跑
        React.createElement('div', { className: 'ev-rise' },
          React.createElement(ExecLogSection, { execLog: data.skill_exec })),
        // ④ 卡片：默认收起（判决上屏、卡按需展开为 diff 日志）
        React.createElement('div', { className: 'ev-rise' },
          React.createElement(CardDrawer, { ideas: ideas, sessionId: sessionId })),
        // 明细（按需往下看）
        React.createElement('div', { className: 'ev-rise' },
          React.createElement(StatsPanel, { stats: data.stats })),
        React.createElement('div', { className: 'ev-rise' },
          React.createElement(TimelineTrend, { timeline: data.timeline })),
        React.createElement('div', { className: 'ev-rise' },
          React.createElement(CapacitySummary, { capacity: data.capacity })),
        React.createElement('div', { className: 'ev-rise' },
          React.createElement(SampleQueue, { samples: data.samples, sessionId: sessionId, onReload: () => load(true) })),
        React.createElement('div', { className: 'ev-rise' },
          React.createElement(TallySection, { tally: data.tally, s2Attrib: data.s2_attrib })),
      )
    }

    ctx.effect(() => () => { if (cssDisposer) cssDisposer() })

    // 自演进看板读的是全库的卡与体检判决，与当前会话无关：常驻包把它交给整页「Ascend Sleuth」
    // （dsh-plugins/sleuth-console）；动态热加载路径没有整页容器，退回 conversation.view tab。
    if (typeof SLEUTH_VIEWS !== 'undefined' && SLEUTH_VIEWS !== null) {
      SLEUTH_VIEWS.evolve = (props) => React.createElement(BoardView, props)
    } else {
      slots.inject('conversation.view', () => slots.register(
        { name: 'conversation.view', id: 'ascend-evolve', order: 22, label: '自演进' },
        (props) => React.createElement(BoardView, props),
      ))
    }
  },
}
// ---- 原文结束 ----
        })()
      },
    },
    {
      id: 'sleuth-console',
      build(host, styles) {
        return (function () {
// ---- dsh-plugins/sleuth-console/console-client.js (sha256:9c7f47c807fe) 原文开始 ----
// sleuth-console/console-client.js —— 常驻包里的整页「Ascend Sleuth」（client-only）
//
// 为什么单有这一页：指标与自演进读的是**全库**（`metrics/`、`proposals/`、`knowledge/`），
// 与当前会话无关。挂在 `conversation.view` 上等于"必须先开一单诊断才能看库"，而且每个会话
// 各记一份"停在哪个全局页"。整页挂在 `main` + `sidebar.panellist`：左侧多一个图标，没有会话
// 也能打开；会话里只留「诊断」一个 tab。
//
// 两个子页的组件不在这里。两个面板 apply 时把视图登记进 `SLEUTH_VIEWS`（常驻包的生成器在
// 包里建这个对象）；动态热加载路径没有它，面板会退回 `conversation.view`，这一页也就不挂载。
//
// 只读边界：渲染 RPC 读到的数据 + 给可复制指令，不在浏览器里碰文件或命令。
// 唯一写动作是知识库页的「安装/更新 DSH 插件」：经 host 的 ascend-plugins-apply 调
// scripts/plugins_sync.py（写当前 DSH profile 的插件登记与待重启标记）。

return {
  apply(ctx) {
    // 动态热加载路径没有整页容器：安静退出，面板自己注册 tab。
    if (typeof SLEUTH_VIEWS === 'undefined' || SLEUTH_VIEWS === null) return
    const slots = ctx.get('slots')
    if (slots === undefined) return

    const PANEL_ID = 'ascend-sleuth-console'
    const PANEL_LABEL = 'Ascend Sleuth'

    // 顺序即 tab 顺序，第一项是打开整页时的默认子页。
    const VIEWS = [
      { id: 'knowledge', label: '知识库' },
      { id: 'metrics', label: '指标' },
      { id: 'evolve', label: '自演进' },
      { id: 'autoclose', label: '自动收尾' },
    ]

    const styleHost = typeof styles !== 'undefined' && styles !== null ? styles : ctx.get('styles')
    const CSS = `
      .sleu-console{height:100%;box-sizing:border-box;overflow:auto;padding:18px 0 40px;
        font-family:var(--font-sans);color:var(--dsw-alias-label-primary);
        background:var(--dsw-alias-bg-layer-1)}
      .sleu-console-inner{max-width:1180px;margin:0 auto;padding:0 20px}
      .sleu-console-head{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap}
      .sleu-console-title{font-size:var(--t-2xl);font-weight:700;letter-spacing:.2px}
      .sleu-console-sub{margin-top:3px;font-size:var(--t-sm);color:var(--dsw-alias-label-secondary)}
      .sleu-console-tabs{display:flex;gap:18px;margin-top:14px;border-bottom:1px solid var(--hair)}
      .sleu-console-tab{appearance:none;border:0;border-bottom:2px solid transparent;background:none;
        padding:6px 2px 9px;font:inherit;font-size:var(--t-md);color:var(--dsw-alias-label-secondary);
        cursor:pointer;transition:color .16s ease,border-color .16s ease}
      .sleu-console-tab:hover{color:var(--dsw-alias-label-primary)}
      .sleu-console-tab[data-on="1"]{color:var(--dsw-alias-label-primary);font-weight:600;border-bottom-color:var(--acc-blue)}
      .sleu-console-tab:focus-visible{outline:none;border-radius:var(--r-xs);
        box-shadow:0 0 0 3px color-mix(in srgb, var(--acc-blue) 22%, transparent)}
      .sleu-console-body{padding-top:2px}
      .sleu-console-empty{padding:20px 0;font-size:var(--t-md);color:var(--dsw-alias-label-secondary)}

      /* ── 知识库子页 ─────────────────────────────────────────────────────
         四块：读数、状态提示条、同步源、四个开关与检查间隔。配色沿用两个面板的角色
         （--c-* 文字 / --tint-* 大块底 / --hair 描边），不新增色值。 */
      .sleu-kb{padding-top:14px}
      .sleu-kb-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
      .sleu-kb-stat{padding:12px 14px;border:1px solid var(--hair);border-radius:var(--r-md);
        background:var(--dsw-alias-bg-layer-1);box-shadow:var(--elev-1)}
      .sleu-kb-k{font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-v{margin-top:5px;font-family:var(--font-mono);font-size:var(--t-xl);font-weight:650;
        letter-spacing:-.01em;font-variant-numeric:tabular-nums}
      .sleu-kb-v.is-warn{color:var(--c-amber)}
      .sleu-kb-v.is-ok{color:var(--c-green)}
      .sleu-kb-v.is-muted{color:var(--dsw-alias-label-secondary);font-size:var(--t-lg)}
      .sleu-kb-v-unit{margin-left:4px;font-family:var(--font-sans);font-size:var(--t-tiny);
        font-weight:400;color:var(--dsw-alias-label-secondary)}
      .sleu-kb-note{margin-top:3px;font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-banner{display:flex;align-items:flex-start;gap:9px;margin-top:12px;padding:10px 12px;
        border:1px solid var(--hair);border-radius:var(--r-sm);font-size:var(--t-sm);
        line-height:var(--lh-base);color:var(--dsw-alias-label-secondary);background:var(--dsw-alias-bg-layer-2)}
      .sleu-kb-banner.is-warn{background:var(--tint-amber);border-color:color-mix(in srgb,var(--acc-amber) 34%,transparent);color:var(--c-amber)}
      .sleu-kb-banner.is-ok{background:var(--tint-green);border-color:color-mix(in srgb,var(--acc-green) 34%,transparent);color:var(--c-green)}
      .sleu-kb-banner.is-err{background:var(--tint-red);border-color:color-mix(in srgb,var(--acc-red) 34%,transparent);color:var(--c-red)}
      .sleu-kb-bmain{min-width:0;flex:1}
      .sleu-kb-bdot{width:7px;height:7px;margin-top:5px;flex:0 0 auto;border-radius:var(--r-pill);background:currentColor}
      .sleu-kb-bhint{margin-top:3px;font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-bdetail{margin-top:5px;font-family:var(--font-mono);font-size:var(--t-tiny);
        color:var(--dsw-alias-label-secondary);overflow-wrap:anywhere;white-space:pre-wrap}
      .sleu-kb-bact{flex:0 0 auto}
      .sleu-kb-cmd{display:inline-block;margin-top:5px;padding:2px 6px;border:1px solid var(--hair);
        border-radius:var(--r-xs);background:var(--dsw-alias-bg-layer-1);font-family:var(--font-mono);
        font-size:var(--t-tiny);color:var(--dsw-alias-label-primary);overflow-wrap:anywhere}
      .sleu-kb-card{margin-top:12px;padding:14px 16px;border:1px solid var(--hair);
        border-radius:var(--r-md);background:var(--dsw-alias-bg-layer-1);box-shadow:var(--elev-1)}
      .sleu-kb-card-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex-wrap:wrap}
      .sleu-kb-card-t{font-size:var(--t-lg);font-weight:700;color:var(--dsw-alias-label-primary)}
      .sleu-kb-card-sub{margin-top:2px;font-size:var(--t-sm);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-row{display:flex;align-items:flex-end;gap:12px;flex-wrap:wrap;margin-top:12px}
      .sleu-kb-field{display:flex;flex-direction:column;gap:4px;min-width:0}
      .sleu-kb-field>label{font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-select{appearance:none;min-width:150px;max-width:100%;padding:6px 10px;
        border:1px solid var(--hair);border-radius:var(--r-sm);background:var(--dsw-alias-bg-layer-2);
        color:var(--dsw-alias-label-primary);font:inherit;font-size:var(--t-md)}
      .sleu-kb-select:disabled{opacity:.55;cursor:not-allowed}
      .sleu-kb-hint{font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary);padding-bottom:7px}
      .sleu-kb-dirty{margin-top:10px;font-size:var(--t-tiny);color:var(--c-amber)}
      .sleu-kb-empty{padding:12px 0 2px;font-size:var(--t-md);color:var(--dsw-alias-label-secondary);
        line-height:var(--lh-prose)}
      .sleu-kb-switch-row{display:flex;align-items:flex-start;justify-content:space-between;gap:18px;padding:12px 0;
        border-top:1px solid var(--hair)}
      .sleu-kb-switch-row:first-child{padding-top:0;border-top:0}
      .sleu-kb-switch-main{min-width:0}
      .sleu-kb-switch-t{font-size:var(--t-md);font-weight:600;color:var(--dsw-alias-label-primary)}
      .sleu-kb-switch-d{margin-top:4px;max-width:620px;font-size:var(--t-sm);
        color:var(--dsw-alias-label-secondary);line-height:var(--lh-base)}
      .sleu-kb-switch-src{margin-top:5px;font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-switch{position:relative;flex:0 0 auto;width:38px;height:22px;margin-top:2px;padding:0;
        border:1px solid var(--hair);border-radius:var(--r-pill);background:var(--dsw-alias-bg-layer-2);
        cursor:pointer;transition:background-color var(--m-fast) var(--e-out),border-color var(--m-fast) var(--e-out)}
      .sleu-kb-switch::after{content:'';position:absolute;top:2px;left:2px;width:16px;height:16px;
        border-radius:var(--r-pill);background:#fff;box-shadow:var(--elev-1);
        transition:transform var(--m-fast) var(--e-out)}
      .sleu-kb-switch[aria-checked="true"]{background:var(--acc-blue);border-color:var(--acc-blue)}
      .sleu-kb-switch[aria-checked="true"]::after{transform:translateX(16px)}
      .sleu-kb-switch:disabled{opacity:.5;cursor:not-allowed}
      .sleu-kb-foot{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:12px;
        font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-code{padding:1px 6px;border:1px solid var(--hair);border-radius:var(--r-xs);
        background:var(--dsw-alias-bg-layer-2);font-family:var(--font-mono);font-size:var(--t-tiny)}
      /* 页脚常驻的归属仓行：只读时是一行事实，点「修改」在同排展开远端下拉。 */
      .sleu-kb-idrow{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:12px;
        font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-id{overflow-wrap:anywhere}
      .sleu-kb-idrow.is-warn .sleu-kb-id{color:var(--c-amber)}
      .sleu-kb-spin{display:inline-block;width:10px;height:10px;margin-right:6px;box-sizing:border-box;
        border:1.5px solid currentColor;border-right-color:transparent;border-radius:var(--r-pill);
        vertical-align:-1px;animation:sleu-kb-rot .9s linear infinite}
      @keyframes sleu-kb-rot{to{transform:rotate(360deg)}}
      /* 提示条里的 spinner：与按钮里的 .sleu-kb-spin 同一圈线，只是按提示条的基线对齐。 */
      .sleu-kb-bspin{width:10px;height:10px;margin-top:5px;flex:0 0 auto;box-sizing:border-box;
        border:1.5px solid currentColor;border-right-color:transparent;border-radius:var(--r-pill);
        animation:sleu-kb-rot .9s linear infinite}
      /* DSH 插件块：同步区下方常驻一行状态 + 按钮，明细可展开。 */
      .sleu-kb-plugins{margin-top:12px;padding:12px 14px;border:1px solid var(--hair);
        border-radius:var(--r-md);background:var(--dsw-alias-bg-layer-1);box-shadow:var(--elev-1)}
      .sleu-kb-plugins-head{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}
      .sleu-kb-plugins-t{font-size:var(--t-md);font-weight:700;color:var(--dsw-alias-label-primary)}
      .sleu-kb-plugins-sum{font-size:var(--t-sm);color:var(--dsw-alias-label-secondary);line-height:var(--lh-base)}
      .sleu-kb-plugins-row{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:9px}
      .sleu-kb-plugins-fold{appearance:none;border:0;background:none;padding:0;font:inherit;
        font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary);cursor:pointer}
      .sleu-kb-plugins-fold:hover{color:var(--c-blue)}
      .sleu-kb-plugins-list{margin:8px 0 0;padding-left:18px;font-size:var(--t-sm);
        line-height:var(--lh-base);color:var(--dsw-alias-label-primary)}
      .sleu-kb-plugins-list li{margin-top:4px}
      .sleu-kb-plugins-msg{margin-top:8px;font-size:var(--t-sm);line-height:var(--lh-base);
        color:var(--dsw-alias-label-secondary)}
      .sleu-kb-plugins-msg.is-ok{color:var(--c-green)}
      .sleu-kb-plugins-msg.is-warn{color:var(--c-amber)}
      .sleu-kb-plugins-msg.is-err{color:var(--c-red)}
      .sleu-kb-plugins-pending{margin-top:8px;padding:8px 10px;border-radius:var(--r-sm);
        background:var(--tint-amber);color:var(--c-amber);font-size:var(--t-sm);line-height:var(--lh-base)}
      /* 加载中：页面结构照常出，只有读数是占位条。占位条沿用两个面板的 .sleu-skel（同一套微光），
         这里只定对齐，不另起一套动效。 */
      .sleu-kb-bar{display:inline-block;vertical-align:middle}
      /* 读数到位时淡入一次：只在「加载中 → 有数据」那一次触发，动作后的刷新不重播。 */
      .sleu-kb.is-ready .sleu-kb-v,.sleu-kb.is-ready .sleu-kb-banner{animation:sleu-kb-in var(--m-base) var(--e-out)}
      @keyframes sleu-kb-in{from{opacity:0}to{opacity:1}}
      @media (prefers-reduced-motion: reduce){
        .sleu-console,.sleu-console *{transition-duration:.001ms !important;animation-duration:.001ms !important;animation-delay:0ms !important}
      }

      /* ── 知识库条目视图 ─────────────────────────────────────────────────
         分段控件、筛选 chips、列表行（id mono + 评分右对齐 + 两行截断标题 + 徽标）、
         分页与状态行。配色沿用面板角色：interrupt 红 / precision 紫 / performance 蓝，
         来源徽标用欠账琥珀（外部导入）与可复用绿（诊断沉淀）。 */
      .sleu-kb-seg{display:inline-flex;margin-top:14px;padding:3px;gap:2px;border:1px solid var(--hair);
        border-radius:var(--r-md);background:var(--dsw-alias-bg-layer-2)}
      .sleu-kb-seg button{appearance:none;border:0;background:none;padding:6px 16px;border-radius:var(--r-sm);
        font:inherit;font-size:var(--t-md);color:var(--dsw-alias-label-secondary);cursor:pointer;
        transition:background-color var(--m-fast) var(--e-out),color var(--m-fast) var(--e-out)}
      .sleu-kb-seg button:hover{color:var(--dsw-alias-label-primary)}
      .sleu-kb-seg button[data-on="1"]{background:var(--dsw-alias-bg-layer-1);color:var(--dsw-alias-label-primary);
        font-weight:600;box-shadow:var(--elev-1)}
      .sleu-kb-seg-count{margin-left:7px;padding:1px 7px;border-radius:var(--r-pill);font-size:var(--t-tiny);
        font-weight:600;background:color-mix(in srgb,var(--acc-blue) 14%,transparent);color:var(--c-blue)}
      .sleu-kb-search{display:flex;align-items:center;gap:8px;margin-top:12px;padding:8px 12px;
        border:1px solid var(--hair);border-radius:var(--r-md);background:var(--dsw-alias-bg-layer-2)}
      .sleu-kb-search:focus-within{border-color:color-mix(in srgb,var(--acc-blue) 45%,transparent)}
      .sleu-kb-search input{flex:1;min-width:0;border:0;background:none;font:inherit;font-size:var(--t-md);
        color:var(--dsw-alias-label-primary);outline:none}
      .sleu-kb-search input::placeholder{color:var(--dsw-alias-label-secondary)}
      .sleu-kb-search kbd{padding:1px 6px;border:1px solid var(--hair);border-radius:var(--r-xs);
        font-family:var(--font-mono);font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-chips{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}
      .sleu-kb-chip{appearance:none;border:1px solid var(--hair);background:var(--dsw-alias-bg-layer-1);
        padding:3px 12px;border-radius:var(--r-pill);font:inherit;font-size:var(--t-sm);
        color:var(--dsw-alias-label-secondary);cursor:pointer;
        transition:border-color var(--m-fast) var(--e-out),color var(--m-fast) var(--e-out),background-color var(--m-fast) var(--e-out)}
      .sleu-kb-chip:hover{color:var(--dsw-alias-label-primary)}
      .sleu-kb-chip[data-on="1"]{border-color:color-mix(in srgb,var(--acc-blue) 45%,transparent);
        background:color-mix(in srgb,var(--acc-blue) 10%,transparent);color:var(--c-blue);font-weight:600}
      .sleu-kb-group{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:18px}
      .sleu-kb-sortctl{display:flex;align-items:center;gap:6px}
      .sleu-kb-group-t{font-size:var(--t-md);font-weight:700;color:var(--dsw-alias-label-primary)}
      .sleu-kb-group-n{font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      /* 可折叠组头（最近入库）：整行可点，箭头随开合转。按钮 reset 后沿用组头排版。 */
      .sleu-kb-fold{display:flex;align-items:baseline;gap:8px;appearance:none;border:0;background:none;
        padding:0;font:inherit;cursor:pointer;text-align:left}
      .sleu-kb-fold:focus-visible{outline:none;border-radius:var(--r-xs);
        box-shadow:0 0 0 3px color-mix(in srgb, var(--acc-blue) 22%, transparent)}
      .sleu-kb-fold:hover .sleu-kb-group-t{color:var(--c-blue)}
      .sleu-kb-fold-arrow{display:inline-block;width:12px;color:var(--dsw-alias-label-secondary);
        transition:transform var(--m-fast) var(--e-out)}
      .sleu-kb-fold[aria-expanded="true"] .sleu-kb-fold-arrow{transform:rotate(0deg)}
      .sleu-kb-item{padding:11px 2px;border-bottom:1px solid var(--hair);cursor:pointer}
      .sleu-kb-item:hover .sleu-kb-item-id{color:var(--c-blue)}
      .sleu-kb-item-head{display:flex;align-items:baseline;justify-content:space-between;gap:12px}
      .sleu-kb-item-id{font-family:var(--font-mono);font-size:var(--t-sm);font-weight:600;
        color:var(--dsw-alias-label-primary);transition:color var(--m-fast) var(--e-out)}
      .sleu-kb-item-score{font-family:var(--font-mono);font-size:var(--t-sm);
        color:var(--dsw-alias-label-secondary);font-variant-numeric:tabular-nums}
      .sleu-kb-item-title{margin-top:3px;font-size:var(--t-md);line-height:var(--lh-base);
        color:var(--dsw-alias-label-primary);
        display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
      .sleu-kb-badges{display:flex;gap:6px;flex-wrap:wrap;margin-top:7px}
      .sleu-kb-badge{display:inline-flex;align-items:center;gap:5px;padding:2px 9px;border-radius:var(--r-pill);
        font-size:var(--t-tiny);border:1px solid var(--hair);color:var(--dsw-alias-label-secondary);
        background:var(--dsw-alias-bg-layer-2)}
      .sleu-kb-badge i{width:6px;height:6px;border-radius:var(--r-pill);background:var(--acc-gray);flex:0 0 auto}
      .sleu-kb-badge.is-interrupt i{background:var(--acc-red)}
      .sleu-kb-badge.is-precision i{background:var(--acc-purple)}
      .sleu-kb-badge.is-performance i{background:var(--acc-blue)}
      /* 细分（框架/域）主徽标：实底蓝 tint、加粗——案例最重要的归属信息 */
      .sleu-kb-badge.is-sub{background:color-mix(in srgb,var(--acc-blue) 12%,transparent);
        border-color:color-mix(in srgb,var(--acc-blue) 40%,transparent);color:var(--c-blue);font-weight:700}
      /* 性质徽标带浅底：与点色同源的 tint */
      .sleu-kb-badge.is-interrupt{background:var(--tint-red);border-color:color-mix(in srgb,var(--acc-red) 34%,transparent);color:var(--c-red)}
      .sleu-kb-badge.is-precision{background:var(--tint-purple);border-color:color-mix(in srgb,var(--acc-purple) 34%,transparent);color:var(--c-purple)}
      .sleu-kb-badge.is-performance{background:var(--tint-blue);border-color:color-mix(in srgb,var(--acc-blue) 34%,transparent);color:var(--c-blue)}
      .sleu-kb-badge.is-interrupt i,.sleu-kb-badge.is-precision i,.sleu-kb-badge.is-performance i{background:currentColor}
      /* 行动信号：数据风险红 / 需重启琥珀 */
      .sleu-kb-badge.is-sev-data-loss-risk{background:var(--tint-red);border-color:color-mix(in srgb,var(--acc-red) 40%,transparent);color:var(--c-red);font-weight:700}
      .sleu-kb-badge.is-sev-service-affecting{background:var(--tint-amber);border-color:color-mix(in srgb,var(--acc-amber) 40%,transparent);color:var(--c-amber)}
      /* 兼容版本：mono 小字 */
      .sleu-kb-badge.is-compat{font-family:var(--font-mono)}
      /* chips 行首维度标签 */
      .sleu-kb-chips-label{flex:0 0 auto;width:32px;font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary);
        padding-top:3px}
      .sleu-kb-badge.is-source-import{background:var(--tint-amber);border-color:color-mix(in srgb,var(--acc-amber) 34%,transparent);color:var(--c-amber)}
      .sleu-kb-badge.is-source-diag{background:var(--tint-green);border-color:color-mix(in srgb,var(--acc-green) 34%,transparent);color:var(--c-green)}
      .sleu-kb-pager{display:flex;align-items:center;gap:10px;margin-top:14px}
      .sleu-kb-pager-n{font-size:var(--t-sm);color:var(--dsw-alias-label-secondary);font-variant-numeric:tabular-nums}
      .sleu-kb-status{display:flex;align-items:center;gap:7px;margin-top:12px;
        font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-status i{width:6px;height:6px;border-radius:var(--r-pill);flex:0 0 auto;background:var(--acc-gray)}
      .sleu-kb-status.is-ok i{background:var(--acc-green)}
      .sleu-kb-status.is-stale i{background:var(--acc-amber)}
      .sleu-kb-meta{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:8px 16px;margin-top:12px;
        padding:12px 14px;border:1px solid var(--hair);border-radius:var(--r-md);background:var(--dsw-alias-bg-layer-2)}
      .sleu-kb-meta-k{font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-meta-v{margin-top:2px;font-size:var(--t-sm);color:var(--dsw-alias-label-primary);overflow-wrap:anywhere}
      .sleu-kb-sec{margin-top:16px}
      .sleu-kb-sec-t{font-size:var(--t-md);font-weight:700;color:var(--dsw-alias-label-primary)}
      .sleu-kb-pre{margin-top:8px;padding:10px 12px;border:1px solid var(--hair);border-radius:var(--r-sm);
        background:var(--dsw-alias-bg-layer-2);font-family:var(--font-mono);font-size:var(--t-tiny);
        line-height:var(--lh-base);color:var(--dsw-alias-label-primary);overflow-wrap:anywhere;white-space:pre-wrap}
      .sleu-kb-sec-n{margin-top:2px;font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-diag{margin:8px 0 0;padding-left:20px;font-size:var(--t-sm);line-height:var(--lh-base);color:var(--dsw-alias-label-primary)}
      .sleu-kb-diag li{margin-top:6px}
      .sleu-kb-back{margin-top:4px}
      .sleu-kb-inline-code{padding:1px 5px;border:1px solid var(--hair);border-radius:var(--r-xs);
        background:var(--dsw-alias-bg-layer-2);font-family:var(--font-mono);font-size:var(--t-tiny);
        color:var(--dsw-alias-label-primary);overflow-wrap:anywhere}
      .sleu-kb-md strong{font-weight:700;color:var(--dsw-alias-label-primary)}
      .sleu-kb-pre-wrap{position:relative}
      .sleu-kb-pre-copy{position:absolute;top:6px;right:8px;appearance:none;border:1px solid var(--hair);
        border-radius:var(--r-xs);background:var(--dsw-alias-bg-layer-1);padding:2px 9px;
        font:inherit;font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary);cursor:pointer;
        transition:color var(--m-fast) var(--e-out),border-color var(--m-fast) var(--e-out)}
      .sleu-kb-pre-copy:hover{color:var(--c-blue);border-color:color-mix(in srgb,var(--acc-blue) 45%,transparent)}
      .sleu-mono{font-family:var(--font-mono);font-variant-numeric:tabular-nums}
    `
    let cssDisposer = null
    if (styleHost !== undefined && styleHost !== null && typeof styleHost.insert === 'function') {
      cssDisposer = styleHost.insert(CSS)
    }

    // 图标与 dsh-plugins/sleuth-console/icon.svg 同形（render_check 会逐条比对 path 数据）：
    // 方框取芯片的形，里面一条体检读数线——读的是全库健康，不是某一单的轨迹。
    function ConsoleIcon(props) {
      const size = props && typeof props.size === 'number' ? props.size : 18
      return React.createElement('svg', {
        viewBox: '0 0 24 24', width: size, height: size, fill: 'none',
        stroke: 'currentColor', strokeWidth: 1.6, strokeLinecap: 'round', strokeLinejoin: 'round',
        'aria-hidden': 'true',
      },
        React.createElement('rect', { x: 3.6, y: 3.6, width: 16.8, height: 16.8, rx: 5 }),
        React.createElement('path', { d: 'M6.4 12h2.1l1.5-3.1 2.3 6.2 1.5-3.1h3.8' }),
      )
    }

    // ── 知识库子页 ────────────────────────────────────────────────────────────
    //
    // 读数全部由 host 的 `ascend-kb-sync-*` 与 `ascend-plugins-*` 端点给：脚本产出，面板不读文件、不碰 git。
    // 打开本页只跑 `--show` / `--status`（读本机状态，不 fetch 远端）；点「立即同步」才跑 `--merge`，
    // 点「安装/更新 DSH 插件」才跑 `--apply`。
    // 失败按原因给一句中文（无远端 / 超时 / 非检出 / 工作区不干净……），内部错误码不上屏。
    const KB_SETTINGS_PATH = '.local/settings.json'
    const KB_REASON = {
      E_NO_SCRIPT: '本机检出里没有同步脚本 scripts/kb_sync.py',
      E_NOT_GIT: '当前目录不是 git 检出',
      E_NO_REMOTE: '本机没有这个远端',
      E_NETWORK: '连不上远端',
      E_CREDENTIAL: '拿不到 git 凭据（SSH 主机密钥校验失败或密钥不可用，或 https 认证失败）',
      E_TIMEOUT: '请求超时',
      E_DIRTY: '工作区有未提交改动',
      E_UNTRACKED: '本地有未跟踪的同名文件或目录会挡住合并',
      E_NOT_FF: '本地提交不能快进',
      E_WORKTREE: '当前在 worktree 里',
      E_PERM: '当前会话不能写仓库',
      E_UNSUPPORTED: '本机脚本还不支持这个操作',
      E_BAD_OUTPUT: '脚本输出不是 JSON',
      E_NO_CWD: '解析不到仓库目录',
      E_SHELL: 'shell 服务不可用',
      E_PYTHON: '找不到 Python 3 解释器',
      E_ARGS: '远端或分支名不完整',
      E_LOCK: '远端的引用锁被占用',
      E_DISABLED: '同步已关闭（个人设置）',
      E_OFFLINE: '离线部署',
      E_BRANCH: '当前不在配置分支上',
      E_MERGE_IN_PROGRESS: '上一次合并还没结束',
      E_AUTO_MERGE_OFF: '自动合并已关闭',
      E_SAME_REPO: '同步源与归属仓不同源',
      E_IDENTITY: '归属仓解析不到，未自动合并',
      E_FETCH: '拉取失败',
      E_CAS: '设置文件刚被改过，刷新后重试',
      E_SCRIPT: '本机脚本报错',
    }
    function kbReasonOf(r) {
      if (!r) return '本机脚本报错'
      const key = String(r.code || r.reason_code || '')
      if (KB_REASON[key]) return KB_REASON[key]
      const msg = String(r.message || r.reason || '').trim()
      if (msg) return msg.replace(/[。！？]$/, '')
      return '本机脚本报错'
    }
    // 失败后给一条能立刻做的动作。只对"读者能处理"的原因给，其余只说原因。
    function kbHintFor(code) {
      if (code === 'E_NO_SCRIPT') return '先更新检出；脚本到位后重开本页。'
      if (code === 'E_NOT_GIT') return '在仓库根目录打开面板。'
      if (code === 'E_PYTHON') return '装好 Python 3，并确保在 PATH 里。'
      if (code === 'E_TIMEOUT') return '检查网络与 git 凭据后重试。'
      if (code === 'E_NETWORK') return '检查网络与代理；修好后点「立即同步」重试。'
      if (code === 'E_FETCH') return '检查网络与 git 凭据；修好后点「立即同步」重试。'
      if (code === 'E_CREDENTIAL') {
        return '检查 git 凭据（SSH 密钥、known_hosts）；后台检查可在下方打开「后台检查用完全权限」。'
      }
      if (code === 'E_SKIPPED') return '过一会儿再点「立即同步」。'
      if (code === 'E_NO_REMOTE') return '在仓库根目录执行 git remote add <名字> <地址>，再刷新本页。'
      if (code === 'E_DIRTY') return '先提交或 git stash，再点「立即同步」。'
      if (code === 'E_UNTRACKED') return '把这些文件移走或提交后，再点「立即同步」。'
      if (code === 'E_NOT_FF') return '本地提交不能快进；处理后再同步。'
      if (code === 'E_WORKTREE') return '在 worktree 里不自动合并；回主检出再试。'
      if (code === 'E_SAME_REPO') return '把同步源设为归属仓，或把同步源换到与归属仓同源的远端。'
      if (code === 'E_IDENTITY') return '改回 origin（默认），或把该远端补回来。'
      return ''
    }
    function kbShortRev(v) {
      const s = String(v || '').trim()
      if (!s) return ''
      return s.length > 9 ? s.slice(0, 7) : s
    }
    function kbPad(n) { return String(n).padStart(2, '0') }
    // 「上次核对」与「上次使用」共用：当天与昨天带时刻，更早给日期。
    function kbStamp(value) {
      if (!value) return ''
      const t = new Date(value).getTime()
      if (isNaN(t)) return ''
      const d = new Date(t)
      const hm = kbPad(d.getHours()) + ':' + kbPad(d.getMinutes())
      const now = new Date()
      const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
      if (t >= today) return '今天 ' + hm
      if (t >= today - 86400000) return '昨天 ' + hm
      return d.getFullYear() + '-' + kbPad(d.getMonth() + 1) + '-' + kbPad(d.getDate())
    }
    // 距离上一次核对多久。超过 7 天转日期：'93 天前' 读不出是哪一天。
    function kbAgo(value) {
      if (!value) return ''
      const t = new Date(value).getTime()
      if (isNaN(t)) return ''
      const diff = Math.max(0, Date.now() - t)
      const m = Math.floor(diff / 60000)
      if (m < 1) return '刚刚'
      if (m < 60) return m + ' 分钟前'
      const h = Math.floor(m / 60)
      if (h < 24) return h + ' 小时前'
      const d = Math.floor(h / 24)
      if (d > 7) return kbStamp(value)
      return d + ' 天前'
    }
    // 检查间隔的可选项（分钟）：默认 30。设置里是别的整数（命令行写的）时照实显示，
    // 不静默换成 30——那会让下次保存把读者的设置改掉。
    const KB_CHECK_MINUTES = [15, 30, 60, 120]
    function kbCheckMinutesOf(value) {
      const n = Number(value)
      return Number.isInteger(n) && n >= 5 && n <= 720 ? n : 30
    }
    // 草稿：界面上的选择与开关。配置没读到就按"都没开"显示，不假装是默认值；
    // 提醒检查例外：脚本的缺省是开，缺字段时按生效值显示为开。
    function kbDraftOf(payload) {
      const sync = payload && payload.sync && payload.sync.ok === true ? payload.sync.data : null
      const targets = payload && payload.targets && payload.targets.ok === true ? payload.targets.data : null
      const cfg = sync && sync.config ? sync.config : null
      const rec = targets && targets.recommendation ? targets.recommendation : null
      const target = targets && targets.target ? targets.target : null
      const remote = (sync && sync.remote) || (cfg && cfg.remote) || (rec && rec.remote)
        || (target && target.remote) || ''
      const branch = (sync && sync.branch) || (cfg && cfg.branch) || (rec && rec.base)
        || (target && target.base) || ''
      return {
        remote: String(remote || ''),
        branch: String(branch || ''),
        autoCheck: !!(cfg && cfg.auto_check),
        autoMerge: !!(cfg && cfg.auto_merge),
        checkEnabled: !(cfg && cfg.check_enabled === false),
        // 后台检查默认以完全权限跑；缺字段按默认（开），不把旧设置读成受限档。
        checkFullAccess: !(cfg && cfg.check_full_access === false),
        checkMinutes: kbCheckMinutesOf(cfg && cfg.check_minutes),
      }
    }
    // 合并/保存的结果 → 一条提示。成功要给到"到了哪一版、从哪一版来、差多少"。
    function kbMergeFlash(r) {
      // 旧脚本被失败缓存挡下：这次没有 fetch，不是同步失败，用提示而不是错误。
      if (r && r.ok !== true && r.code === 'E_SKIPPED') {
        return { kind: 'warn', code: 'E_SKIPPED', text: '上次失败还在 10 分钟缓存里，本次没有重试。',
          hint: kbHintFor('E_SKIPPED'), detail: r.detail ? String(r.detail) : '' }
      }
      if (!r || r.ok !== true) {
        return { kind: 'err', code: (r && r.code) || '', text: '同步失败：' + kbReasonOf(r) + '。',
          hint: kbHintFor(r && r.code), detail: r && r.detail ? String(r.detail) : '' }
      }
      if (r.merged === false) {
        const why = r.reason_text ? String(r.reason_text).replace(/[。！？]$/, '') : kbReasonOf({ code: r.reason_code })
        if (!r.reason_code && !r.reason_text) {
          return { kind: 'ok', code: '', text: '已经是最新，没有要合并的提交。' }
        }
        // 来源有三种：自动归档目录以外的同名文件、清单超限、归档失败。下一步不同，分开说。
        if (r.reason_code === 'E_UNTRACKED') {
          const blockedPaths = Array.isArray(r.blocking_paths) ? r.blocking_paths : []
          const moved = Array.isArray(r.rescued) && r.rescued.length
            ? ' 已归档 ' + r.rescued.length + ' 个本地未入库信号到 ' + r.archive_dir + '。' : ''
          if (r.archive_error) {
            return { kind: 'warn', code: 'E_UNTRACKED',
              text: '没有自动合并：归档本地未入库信号失败。' + moved,
              hint: '检查 .local/kb-sync-archive 的写权限后重试。',
              detail: '归档失败：' + String(r.archive_error) }
          }
          if (r.collisions_truncated) {
            return { kind: 'warn', code: 'E_UNTRACKED',
              text: '没有自动合并：未跟踪同名文件超过上限。',
              hint: '先在终端跑 python3 scripts/kb_sync.py --show 看清单。' }
          }
          return { kind: 'warn', code: 'E_UNTRACKED',
            text: '没有自动合并：本地有' + (blockedPaths.length ? ' ' + blockedPaths.length + ' 个' : '')
              + '未跟踪的同名文件或目录会挡住合并。',
            hint: kbHintFor('E_UNTRACKED'), detail: blockedPaths.join('\n') }
        }
        const moved = Array.isArray(r.rescued) && r.rescued.length
          ? ' 已归档 ' + r.rescued.length + ' 个本地未入库信号到 ' + r.archive_dir + '。' : ''
        return { kind: 'warn', code: r.reason_code ? String(r.reason_code) : '',
          text: '没有自动合并：' + why + '。' + moved,
          hint: '处理工作区或本地提交后，再点「立即同步」。' }
      }
      const to = kbShortRev(r.merged_rev)
      const from = kbShortRev(r.previous_rev)
      const behind = typeof r.behind === 'number' ? r.behind : null
      let text = '已同步'
      if (to) text += '到 v' + to
      if (from || behind !== null) {
        const inner = []
        if (from) inner.push('原 v' + from)
        if (behind !== null) inner.push('落后 ' + behind + ' 个提交')
        text += '（' + inner.join('，') + '）'
      }
      text += '。知识立即生效；流程文件下次会话生效。'
      // 面板代码也是这份检出的一部分：界面改动刷新页面就能加载，宿主半有没有改静态分不出，
      // 所以按实际情况提示；从插件页装的那一份不是仓库副本，要先重装。
      if (r.surface && Number(r.surface.panel) > 0) text += '面板代码也会更新：刷新页面加载界面改动，宿主半有改动需重启 DSH；从插件页装的要先重装。'
      // 合并前归档掉的本机文件：回执里说清数量与目录，读者知道去哪找。
      if (Array.isArray(r.rescued) && r.rescued.length) {
        text += '已归档 ' + r.rescued.length + ' 个本地未入库信号到 ' + r.archive_dir + '。'
      }
      return { kind: 'ok', code: '', text: text, hint: '回滚：git reset --hard ORIG_HEAD' }
    }

    const KB_BTN = {
      border: '1px solid var(--hair)', borderRadius: 'var(--r-sm)', padding: '5px 12px',
      font: 'inherit', fontSize: 'var(--t-tiny)', fontWeight: 600, cursor: 'pointer',
      background: 'transparent', color: 'var(--dsw-alias-label-secondary)',
      transition: 'background-color var(--m-fast) var(--e-out),border-color var(--m-fast) var(--e-out)',
    }
    const KB_BTN_PRIMARY = Object.assign({}, KB_BTN, {
      border: '1px solid transparent', fontWeight: 700,
      background: 'linear-gradient(135deg,var(--btn-blue-a),var(--btn-blue-b))',
      color: '#fff', boxShadow: '0 1px 3px rgba(37,99,235,.3)',
    })

    function KbStat(props) {
      return React.createElement('div', { className: 'sleu-kb-stat' },
        React.createElement('div', { className: 'sleu-kb-k' }, props.label),
        React.createElement('div', { className: 'sleu-kb-v' + (props.tone ? ' is-' + props.tone : '') },
          props.value,
          props.unit ? React.createElement('span', { className: 'sleu-kb-v-unit' }, props.unit) : null),
        props.note ? React.createElement('div', { className: 'sleu-kb-note' }, props.note) : null,
      )
    }

    // 加载中的占位条：顶替读数的位置，尺寸照真读数给，数据到位时不跳版。
    function KbBar(props) {
      return React.createElement('span', {
        className: 'sleu-kb-bar sleu-skel', 'aria-hidden': 'true',
        style: { width: props.width, height: props.height },
      })
    }

    function KbBanner(props) {
      // key 从 props 透到根节点：KbBanner 是直接调用的函数，props.key 原样传进来，createElement
      // 把它取作根元素的 key。两条提示条同屏时它们是同一个数组里的元素，真实 React 要求数组元素带 key。
      return React.createElement('div', { key: props.key, className: 'sleu-kb-banner is-' + (props.kind || 'muted'), role: 'status' },
        props.pending
          ? React.createElement('span', { className: 'sleu-kb-bspin', 'aria-hidden': 'true' })
          : React.createElement('span', { className: 'sleu-kb-bdot', 'aria-hidden': 'true' }),
        React.createElement('div', { className: 'sleu-kb-bmain' },
          React.createElement('div', null, props.text),
          props.hint ? React.createElement('div', { className: 'sleu-kb-bhint' }, props.hint) : null,
          props.cmd ? React.createElement('code', { className: 'sleu-kb-cmd' }, props.cmd) : null,
          props.detail ? React.createElement('div', { className: 'sleu-kb-bdetail' }, props.detail) : null,
        ),
        props.action ? React.createElement('div', { className: 'sleu-kb-bact' }, props.action) : null,
      )
    }

    // 开关用 button + role=switch：与上下文的按钮同一套键盘行为，不引入新的表单控件。
    function KbSwitch(props) {
      const checked = !!props.checked
      return React.createElement('button', {
        type: 'button',
        role: 'switch',
        'aria-checked': checked ? 'true' : 'false',
        'aria-label': props.label,
        disabled: !!props.disabled,
        className: 'sleu-kb-switch',
        onClick: () => { if (!props.disabled && typeof props.onChange === 'function') props.onChange(!checked) },
      })
    }

    // 同步页读数的进程内缓存（15 秒）：切 tab 回来不重跑三个子进程。按会话键控——
    // 换会话（换检出）不能拿上一个会话的读数充数。
    let KB_SHOW_MEM = { at: 0, sid: null, payload: null }
    const KB_SHOW_MEM_TTL = 15000

    function KnowledgeView(props) {
      const sessionId = props && props.sessionId ? String(props.sessionId) : null
      const [status, setStatus] = React.useState(null)
      const [loading, setLoading] = React.useState(true)
      const [loadError, setLoadError] = React.useState(null)
      const [draft, setDraft] = React.useState(null)
      const [dirty, setDirty] = React.useState(false)
      const [busy, setBusy] = React.useState('')
      const [flash, setFlash] = React.useState(null)
      const [identityEdit, setIdentityEdit] = React.useState(false)
      const [identityPick, setIdentityPick] = React.useState('')
      // DSH 插件块：状态由 host 的 ascend-plugins-status 给，安装/更新走 ascend-plugins-apply。
      const [plugins, setPlugins] = React.useState(null)
      const [pluginsLoading, setPluginsLoading] = React.useState(true)
      const [pluginsError, setPluginsError] = React.useState(null)
      const [pluginsBusy, setPluginsBusy] = React.useState('')
      const [pluginsFlash, setPluginsFlash] = React.useState(null)
      const [pluginsOpen, setPluginsOpen] = React.useState(false)

      // 重读请求的序号：只有最后发出的那一条能结束加载中。两条重读叠在一起（换会话时上一条
      // 还没回）时，先回来的那条不能提前放开锁，也不能把旧读数写回页面。
      const [seq] = React.useState(() => ({ n: 0 }))
      // 首屏读数回来之前不换整页：页面结构照常出，只有读数是占位条，提示条说「正在读取」。
      // 动作之后的刷新都走 silent：保留已有读数、结果提示与卡片，原地换新。同步进行中也不回占位——
      // 按钮与 aria-busy 表达"正在做"。
      const adopt = React.useCallback((payload, keepDraft) => {
        setStatus(payload)
        setDraft((prev) => (keepDraft && prev ? prev : kbDraftOf(payload)))
        setDirty((prev) => (keepDraft ? prev : false))
      }, [])
      // 重读中：手上已有上次读数（落盘缓存），页面照常显示，只在提示条标「刷新中」。
      const [refreshing, setRefreshing] = React.useState(false)
      const [staleAt, setStaleAt] = React.useState('')
      // 重读失败但读数还在：提示条给出原因与「重试」，不清空页面。
      const [refreshError, setRefreshError] = React.useState(null)
      // 上次同步读数的落盘时间（kb_sync --cached）：首屏加载期间先在提示条标「刷新中」，
      // 让进页的人在骨架条之外先看到「有过读数、正在更新」。
      const [preAt, setPreAt] = React.useState('')
      // 重读完成后的落点（公共）：更新读数与记忆缓存。force 表示动作（同步/保存）之后的
      // 刷新——动作改了仓库状态，15 秒记忆缓存必须作废。
      const finishShow = React.useCallback((id, payload, keepDraft) => {
        const seqObj = (seq && typeof seq === 'object') ? seq : { n: 0 }
        if (id !== seqObj.n) return
        KB_SHOW_MEM = { at: Date.now(), sid: sessionId, payload: payload }
        adopt(payload, !!keepDraft); setLoading(false); setLoadError(null)
        setRefreshing(false); setRefreshError(null); setStaleAt(''); setPreAt('')
      }, [adopt, seq])
      const readFull = React.useCallback((id, withSkeleton, keepDraft) => {
        const seqObj = (seq && typeof seq === 'object') ? seq : { n: 0 }
        if (withSkeleton) setLoading(true)
        return host.call('ascend-kb-sync-show', { sessionId })
          .then((payload) => finishShow(id, payload, keepDraft))
          .catch((e) => {
            if (id !== seqObj.n) return
            const msg = String((e && e.message) || e)
            // 手上已有读数（缓存先出的那次）：失败不清空页面，提示条给原因。
            if (withSkeleton) { setLoadError(msg); setLoading(false) }
            else { setRefreshing(false); setRefreshError(msg) }
          })
      }, [sessionId, finishShow])
      const load = React.useCallback((silent, opts) => {
        const seqObj = (seq && typeof seq === 'object') ? seq : { n: 0 }
        const id = ++seqObj.n
        const force = !!(opts && opts.force)
        // 15 秒内存缓存：切 tab 回来不重跑三个子进程。动作之后的刷新带 force，不作此捷径。
        if (!force && Date.now() - KB_SHOW_MEM.at < KB_SHOW_MEM_TTL
          && KB_SHOW_MEM.sid === sessionId && KB_SHOW_MEM.payload) {
          adopt(KB_SHOW_MEM.payload, !!silent); setLoading(false)
          return
        }
        if (silent) { setRefreshing(true); readFull(id, false, true); return }
        // 重试（force）直接重读，不先出任何缓存：按下重试的人要的是新读数。
        if (force) { readFull(id, true); return }
        // 首次进页：骨架照出，同时问落盘缓存的上次读数时间——它在就先标「刷新中」，
        // 全量读数回来后这条让位。
        host.call('ascend-kb-sync-cached', { sessionId })
          .then((c) => {
            if (id === seqObj.n && c && c.cached === true && c.at) setPreAt(String(c.at))
          })
          .catch(() => { /* 没有缓存或快查失败：骨架照旧，不编「上次读数」 */ })
        readFull(id, true)
      }, [sessionId, adopt, seq, readFull])
      React.useEffect(() => { load() }, [load])
      // 两种加载中：还没有任何读数（读数位用占位条），与已有读数正在重读（读数留着）。
      // 后者只从「重试」和换会话进来。两者都要在提示条上给进行中反馈并锁住动作：
      // 一次重读在宿主起三个 Python 子进程，连点会重复起。
      const pending = loading && !status
      const locked = loading || !!busy
      // 整条读取失败、没有任何读数可看（调用不到端点，或端点报失败）：各槽位统一说「读不到」，
      // 不写「从未核对」「未记录」这类没读到就下的结论。已有读数时重读失败不算：那时读数与
      // 开关仍是上次读到的，来源照那次说。
      const readFailed = status ? status.ok === false : !!loadError

      const sync = status && status.sync ? status.sync : null
      const data = sync && sync.ok === true ? sync.data : null
      const syncState = sync && sync.ok === true ? String(sync.state || 'ok') : ''
      const syncError = sync && sync.ok === true && sync.error ? sync.error : null
      const targetsPart = status && status.targets ? status.targets : null
      const targets = targetsPart && targetsPart.ok === true ? targetsPart.data : null
      const remotes = targets && Array.isArray(targets.remotes) ? targets.remotes : []
      // 三个状态读脚本的真实字段：offline / enabled / same_repo。关闭与离线是两回事，
      // 前者是个人设置，后者是部署声明；同源校验不一致时脚本不自动合并，页面只说这一行。
      const offline = !!(data && data.offline)
      const disabled = !!(data && data.enabled === false)
      const sameRepoMismatch = !!(data && data.same_repo === false)
      const config = data && data.config ? data.config : null
      const cfgSource = readFailed
        ? '这次没读到'
        : offline
          ? '部署声明（offline）'
          : (config ? (config.source === 'default' ? '默认值（未写入 .local/settings.json）' : '个人设置') : '未读到配置')
      // 归属仓：脚本给 identity_* 四项。旧脚本没有这四项时如实说读不到，不拿同步源冒充。
      const identityRemote = data ? String(data.identity_remote || '') : ''
      const identityUrl = data ? String(data.identity_url || '') : ''
      const identityExplicit = !!(data && data.identity_explicit === true)
      const identityResolved = data && data.identity_resolved === false
        ? false
        : (data && data.identity_resolved === true ? true : null)
      const identityRemoteObj = remotes.filter(r => r && r.name === identityRemote)[0] || null
      const identityWhere = identityUrl || (identityRemoteObj
        ? String(identityRemoteObj.url || identityRemoteObj.host || '') : '')
      // 只有**显式配置**的归属仓解析不到才算异常：默认 origin 在本机不存在（单远端检出）时
      // 后端按设计放行合并，identity_resolved 同样是 false，不能误报成「未自动合并」。
      const identityUnresolved = (identityExplicit && identityResolved === false)
        || !!(syncState === 'error' && syncError && syncError.code === 'E_IDENTITY')
      const identityIssue = sameRepoMismatch || identityUnresolved
      const syncRemoteForIdentity = (data && data.remote) || (draft && draft.remote) || ''

      const pluginsSeq = React.useState(() => ({ n: 0 }))[0]
      const loadPlugins = React.useCallback(() => {
        const id = ++pluginsSeq.n
        setPluginsLoading(true)
        return host.call('ascend-plugins-status', { sessionId })
          .then((r) => {
            if (id !== pluginsSeq.n) return null
            setPluginsLoading(false)
            if (!r || r.ok !== true || typeof r.state !== 'string') {
              if (r && r.ok !== true) setPluginsError(String(r.message || r.error || '插件状态端点返回失败'))
              else setPluginsError(null)
              setPlugins(null)
              return null
            }
            setPluginsError(null)
            setPlugins(r)
            return r
          })
          .catch((e) => {
            if (id !== pluginsSeq.n) return null
            setPluginsLoading(false)
            setPluginsError(String((e && e.message) || e))
            return null
          })
      }, [sessionId, pluginsSeq])
      React.useEffect(() => { loadPlugins() }, [loadPlugins])

      function doApplyPlugins() {
        if (pluginsBusy || locked) return
        setPluginsBusy('apply')
        setPluginsFlash(null)
        host.call('ascend-plugins-apply', { sessionId })
          .then((r) => {
            setPluginsBusy('')
            if (!r || r.ok !== true) {
              const why = String((r && (r.message || r.error)) || '插件安装端点返回失败')
              setPluginsFlash({ kind: 'err', text: '安装/更新失败：' + why + '。',
                hint: '也可以在终端执行 python3 scripts/install.py --no-update --no-doctor',
                cmd: 'python3 scripts/install.py --no-update --no-doctor' })
              return
            }
            if (typeof r.state !== 'string') {
              setPluginsFlash({ kind: 'err', text: '插件安装端点返回了不认识的格式。' })
              return
            }
            if (r.status && typeof r.status === 'object') {
              setPlugins(r.status); setPluginsError(null); setPluginsLoading(false)
            } else {
              loadPlugins()
            }
            if (r.state === 'no-node' || r.state === 'no-dsh' || r.state === 'status-failed' || r.state === 'no-channel') {
              setPluginsFlash({ kind: 'warn', text: (r.message || r.reason || '这台机器暂时不能安装 DSH 插件') + '。',
                hint: '也可以在终端执行 python3 scripts/install.py --no-update --no-doctor',
                cmd: r.state === 'no-channel' ? 'python3 scripts/install.py --no-update --no-doctor' : '' })
              return
            }
            if (r.state === 'noop') {
              setPluginsFlash({ kind: 'ok', text: r.message || 'DSH 插件已是最新。' })
              return
            }
            if (r.state === 'partial') {
              setPluginsOpen(true)
              const detail = (Array.isArray(r.actions) ? r.actions : [])
                .filter(a => a && !a.ok && a.output_tail)
                .map(a => String(a.name) + '：' + String(a.output_tail).split('\n').slice(-3).join(' / '))
                .join('\n')
              setPluginsFlash({ kind: 'err', text: (r.message || '部分插件没装成功') + '。', detail: detail,
                hint: '也可以在终端执行 python3 scripts/install.py --no-update --no-doctor',
                cmd: 'python3 scripts/install.py --no-update --no-doctor' })
              return
            }
            const restart = r.restart && typeof r.restart === 'object' ? r.restart : {}
            const need = Array.isArray(restart.need_restart) ? restart.need_restart : []
            const msg = restart.message
              ? ((r.message ? String(r.message) + ' ' : '') + String(restart.message))
              : String(r.message || '插件已更新。')
            const deferredCount = Array.isArray(r.deferred) ? r.deferred.length : 0
            setPluginsFlash({ kind: (need.length || deferredCount) ? 'warn' : 'ok', text: msg })
          })
          .catch((e) => {
            setPluginsBusy('')
            setPluginsFlash({ kind: 'err', text: '安装/更新失败：调用不到插件端点。',
              detail: String((e && e.message) || e) })
          })
      }

      function doMerge() {
        if (busy) return
        setBusy('merge')
        setFlash(null)
        host.call('ascend-kb-sync-merge', { sessionId })
          .then((r) => {
            setBusy('')
            const baseFlash = kbMergeFlash(r)
            setFlash(baseFlash)
            load(true, { force: true })
            loadPlugins().then((pluginStatus) => {
              const pending = pluginStatus && pluginStatus.state === 'ok'
                ? Number(pluginStatus.pending_count || 0) : 0
              if (pending > 0 && r && r.ok === true && r.merged === true) {
                setFlash(Object.assign({}, baseFlash, {
                  text: String(baseFlash.text || '') + '有 ' + pending + ' 个 DSH 插件待更新，见下方插件块。',
                }))
              }
            })
          })
          .catch((e) => {
            setBusy('')
            setFlash({ kind: 'err', text: '同步失败：调用不到同步端点。', detail: String((e && e.message) || e) })
          })
      }
      function doSave() {
        if (busy || !draft) return
        setBusy('save')
        setFlash(null)
        host.call('ascend-kb-sync-save', {
          sessionId: sessionId,
          remote: draft.remote,
          branch: draft.branch,
          autoCheck: !!draft.autoCheck,
          autoMerge: !!draft.autoMerge,
          checkEnabled: !!draft.checkEnabled,
          checkFullAccess: !!draft.checkFullAccess,
          checkMinutes: kbCheckMinutesOf(draft.checkMinutes),
          expectSha256: status && status.settings_sha256 ? String(status.settings_sha256) : '',
        })
          .then((r) => {
            setBusy('')
            if (!r || r.ok !== true) {
              setFlash({ kind: 'err', text: '保存失败：' + kbReasonOf(r) + '。', hint: kbHintFor(r && r.code),
                detail: r && r.detail ? String(r.detail) : '' })
              return
            }
            setFlash({ kind: 'ok', text: '已保存到 ' + KB_SETTINGS_PATH + '。修改下次开单生效。' })
            setDirty(false)
            load(true, { force: true })
          })
          .catch((e) => {
            setBusy('')
            setFlash({ kind: 'err', text: '保存失败：调用不到保存端点。', detail: String((e && e.message) || e) })
          })
      }
      // 写归属仓：页脚「修改」与两条不一致提示共用的动作，走 `ascend-kb-sync-identity`。
      function doIdentity(target) {
        const name = String(target || '').trim()
        if (busy) return
        if (!name) {
          setFlash({ kind: 'err', text: '没有选远端，无法设为归属仓。' })
          return
        }
        setBusy('identity')
        setFlash(null)
        host.call('ascend-kb-sync-identity', {
          sessionId: sessionId,
          remote: name,
          expectSha256: status && status.settings_sha256 ? String(status.settings_sha256) : '',
        })
          .then((r) => {
            setBusy('')
            if (!r || r.ok !== true) {
              setFlash({ kind: 'err', text: '没能设为归属仓：' + kbReasonOf(r) + '。',
                hint: kbHintFor(r && r.code),
                // 参数错误的原文是中文说明（如「远端不存在」），比脚本输出信封更好读；其余保留原文。
                detail: r && r.detail
                  ? (r.code === 'E_ARGS' && r.message ? String(r.message) : String(r.detail))
                  : '' })
              return
            }
            setIdentityEdit(false)
            setFlash({ kind: 'ok', text: '已把 ' + name + ' 设为归属仓。' })
            load(true, { force: true })
          })
          .catch((e) => {
            setBusy('')
            setFlash({ kind: 'err', text: '没能设为归属仓：调用不到设置端点。',
              detail: String((e && e.message) || e) })
          })
      }
      // 同源分歧只出一条提示：原因 + 一句下一步 + 按钮。「改回 origin」是解析不到时的出口。
      function identityPrompt(kind) {
        const reset = kind === 'reset'
        const target = reset ? 'origin' : syncRemoteForIdentity
        return {
          kind: 'warn',
          code: reset ? 'E_IDENTITY' : 'E_SAME_REPO',
          text: reset ? '归属仓解析不到，未自动合并。' : '同步源与归属仓不同源，未自动合并。',
          hint: reset ? '改回 origin（默认），或把该远端补回来。'
            : '把同步源设为归属仓，或把同步源换到与归属仓同源的远端。',
          action: target ? React.createElement('button', {
            type: 'button', style: KB_BTN, disabled: locked, onClick: () => doIdentity(target),
          }, busy === 'identity' ? '设置中' : (reset ? '改回 origin' : '把 ' + target + ' 设为归属仓')) : null,
        }
      }
      function setRemote(name) {
        const picked = remotes.filter(r => r && r.name === name)[0]
        setDraft(Object.assign({}, draft, { remote: name, branch: (picked && picked.base) || (draft && draft.branch) || '' }))
        setDirty(true)
      }
      function setBranch(name) {
        setDraft(Object.assign({}, draft, { branch: name }))
        setDirty(true)
      }
      function setSwitch(key, value) {
        setDraft(Object.assign({}, draft, { [key]: value }))
        setDirty(true)
      }
      function setCheckMinutes(value) {
        setDraft(Object.assign({}, draft, { checkMinutes: kbCheckMinutesOf(value) }))
        setDirty(true)
      }

      const syncAction = (kind) => React.createElement('button', {
        type: 'button',
        style: kind === 'primary' ? KB_BTN_PRIMARY : KB_BTN,
        disabled: locked,
        onClick: doMerge,
      }, busy === 'merge'
        ? [React.createElement('span', { key: 'spin', className: 'sleu-kb-spin', 'aria-hidden': 'true' }), '同步中']
        : '立即同步')

      // 「重试」与「立即同步」同一做法：动作进行中不消失，置灰不可点。
      // 「重试」要点名重读：带 force 绕过 15 秒记忆缓存，也不先出落盘缓存——
      // 按下重试的人要的是新读数，先给旧读数再报失败等于没重试。
      const retryAction = () => React.createElement('button', {
        type: 'button', style: KB_BTN, disabled: locked, onClick: () => load(null, { force: true }),
      }, '重试')

      // 一块状态区（四个状态共用）：提示条只换样式与文案，动作位放「立即同步」。
      // 动作位单独算：同步可做时任何一条提示都带着它，做完一次动作不必先关掉提示才能再做。
      let banner = null
      if (loading) {
        // 提示条加载中就说加载中：读数回来后同一条位置换成真实状态，读者不必重新找。
        // 重读时也走这一条：「重试」按钮随提示条一起让位，连点不到。
        banner = { kind: 'muted', pending: true, text: '正在读取本机状态' }
      } else if (flash) {
        // 同源分歧只出一条：结果提示若是这类原因，直接换成带按钮的那条，不再另起一行。
        banner = flash.code === 'E_SAME_REPO' ? identityPrompt('same')
          : (flash.code === 'E_IDENTITY' ? identityPrompt('reset') : Object.assign({}, flash))
      } else if (status && status.ok === false) {
        banner = { kind: 'err', text: '读取失败：' + kbReasonOf(status) + '。',
          hint: kbHintFor(status.code), detail: status.detail ? String(status.detail) : '' }
      } else if (!sync) {
        banner = null
      } else if (sync.ok !== true) {
        banner = { kind: 'err', text: '读不到同步状态：' + kbReasonOf(sync) + '。',
          hint: kbHintFor(sync.code), detail: sync.detail ? String(sync.detail) : '' }
      } else if (syncState === 'offline' || offline) {
        banner = { kind: 'muted', text: '离线部署（' + (data.offline_source || 'deployment.yaml') + '）：不检查更新，也不合并。诊断照常。' }
      } else if (syncState === 'disabled' || disabled) {
        // 「自动检查更新」只管开单自动拉取 / 自动合并；后台提醒检查与手动同步不受它影响。
        banner = { kind: 'muted', text: '已关闭（个人设置）：开单时不自动拉取，也不自动合并。',
          hint: '后台提醒检查与「立即同步」不受这个开关影响。' }
      } else if (syncState === 'error') {
        const errCode = syncError && syncError.code
        banner = errCode === 'E_SAME_REPO' ? identityPrompt('same')
          : (errCode === 'E_IDENTITY' ? identityPrompt('reset')
            : { kind: 'err', text: '同步失败：' + kbReasonOf(syncError) + '。',
              hint: kbHintFor(syncError && syncError.code) })
      } else if (sameRepoMismatch) {
        banner = identityPrompt('same')
      } else if (identityUnresolved) {
        // 显式配置的归属仓解析不到：打开本页就该看到可操作的出口，不能只等点同步后才报。
        banner = identityPrompt('reset')
      } else if (syncState === 'no-remote') {
        banner = remotes.length
          ? { kind: 'muted', text: '还没有配置同步源。选一个远端后点「保存」。' }
          : { kind: 'warn', text: '本机没有配置远端。同步源无处可选。',
            hint: '添加远端后刷新本页。', cmd: 'git remote add origin <地址>' }
      } else if (syncState === 'unfetched') {
        banner = { kind: 'muted', text: '远端分支还没拉取过（' + (data.remote || '?') + '/' + (data.branch || '?') + '）。',
          hint: '点「立即同步」拉一次远端，再按配置合并。' }
      } else if (data.last_failure) {
        // 上一次 fetch 失败过（脚本从状态文件读出）：重新打开本页也显示原因与 git 原始输出。
        // 失败的来源也可能是后台提醒检查（kb_sync 记 `last_source: check`）：那不是用户的
        // 同步失败，标题要分开说。提醒检查关掉后这条不再用失败横幅催人，只留一句说明。
        const fromCheck = data.last_source === 'check'
        const checkOff = fromCheck && draft && draft.checkEnabled === false
        if (checkOff) {
          banner = { kind: 'muted',
            text: '提醒检查已关闭，上次后台检查失败：' + kbReasonOf(data.last_failure) + '。',
            detail: data.last_error ? String(data.last_error) : '' }
        } else {
          // 凭据类失败的下一步取决于开关：没开完全权限就先指到开关；开了还失败说明凭据本身
          // 有问题，指到终端复核。
          const credentialHint = fromCheck && data.last_failure.code === 'E_CREDENTIAL'
            ? (draft && draft.checkFullAccess === false
              ? '后台检查没开完全权限，受限档位里拿不到凭据；可在下方打开「后台检查用完全权限」，或去终端跑 python3 scripts/kb_sync.py --merge --force。'
              : '当前设置已用完全权限；上次失败可能发生在打开开关之前，先去终端跑 python3 scripts/kb_sync.py --merge --force 复核 git 凭据。')
            : (fromCheck ? (kbHintFor(data.last_failure.code) || '点「立即同步」重试。') : '点「立即同步」重试。')
          banner = { kind: 'warn',
            text: (fromCheck ? '上次后台检查失败：' : '上次同步失败：') + kbReasonOf(data.last_failure) + '。',
            hint: credentialHint,
            detail: data.last_error ? String(data.last_error) : '' }
        }
      } else if (!targetsPart || targetsPart.ok !== true) {
        banner = { kind: 'err', text: '读不到远端列表：' + kbReasonOf(targets || {}) + '。',
          hint: kbHintFor(targetsPart && targetsPart.code), detail: targetsPart && targetsPart.detail ? String(targetsPart.detail) : '' }
      } else if (!remotes.length) {
        banner = { kind: 'warn', text: '本机没有配置远端。同步源无处可选。',
          hint: '添加远端后刷新本页。', cmd: 'git remote add origin <地址>' }
      } else if (!data.last_checked) {
        banner = { kind: 'muted', text: '还没有核对过远端。',
          hint: '点「立即同步」拉一次远端，再按配置合并。' }
      } else if (data.behind === null) {
        banner = { kind: 'muted', text: '读不到落后的提交数（git rev-list 没有给出数字）。',
          hint: '稍后再点「立即同步」重试。' }
      } else if (typeof data.behind === 'number' && data.behind > 0) {
        // 改动面的计数来自 kb_sync 的 --show：只列这次真会带进来的目录，不写死一份目录名。
        // 面板代码在 dsh-plugins/ 下，它更新时旧面板要重启才换，所以在合并前就把这一步说清楚。
        const KB_SURFACE_DIRS = [
          ['knowledge', 'knowledge/'], ['routing', 'triage-tree.d/'], ['reference', 'references/'],
          ['methodology', 'skills/'], ['panel', 'dsh-plugins/'], ['other', '其他文件'],
        ]
        const surface = data.surface && typeof data.surface === 'object' ? data.surface : null
        const incoming = surface
          ? KB_SURFACE_DIRS
            .filter((item) => Number(surface[item[0]]) > 0)
            .map((item) => item[1] + ' ' + Number(surface[item[0]]))
          : []
        const knowledgeish = surface
          ? ['knowledge', 'routing', 'reference', 'methodology']
            .some((key) => Number(surface[key]) > 0)
          : true
        const panelIncoming = !!(surface && Number(surface.panel) > 0)
        // 合并前同名文件：本地已有、上游这次会带上的未跟踪文件。proposals/signals/ 下的
        // 点同步时归档，其余会挡住合并；提前说清，用户不用点一次才知道。
        const archiveSoon = Array.isArray(data.collisions_archive) ? data.collisions_archive : []
        const blockNow = Array.isArray(data.collisions_block) ? data.collisions_block : []
        let collisionNote = ''
        if (Number(data.ahead) === 0) {
          if (data.collisions_truncated) {
            collisionNote = ' 未跟踪同名文件超过上限，本次不会自动合并。'
          } else {
            if (archiveSoon.length) {
              collisionNote += ' 这次同步会先把 ' + archiveSoon.length
                + ' 个本地未入库信号归档到 .local/kb-sync-archive/<时间戳>/，再合并。'
            }
            if (blockNow.length) {
              collisionNote += ' 本地还有 ' + blockNow.length + ' 个未跟踪的同名文件或目录会挡住合并：'
                + blockNow.slice(0, 3).join('、') + (blockNow.length > 3 ? ' 等' : '') + '。'
            }
          }
        }
        banner = {
          kind: 'warn',
          text: '落后 ' + data.behind + ' 个提交。'
            + (incoming.length
              ? '本次合并会带进：' + incoming.join('、') + '。'
              : '本次合并会把 knowledge/、references/ 与 skills/ 一起更新。')
            + (knowledgeish ? '知识立即生效，流程文件下次会话生效。' : '')
            + (panelIncoming ? '面板代码也会更新：刷新页面加载界面改动，宿主半有改动需重启 DSH；从插件页装的要先重装。' : '')
            + collisionNote,
        }
      } else {
        banner = { kind: 'ok', text: '本机与远端一致。' }
      }
      // 手动同步走 `--merge --force`，不受「自动检查更新」（sync.enabled）拦：关着也给按钮。
      const canSync = !offline && remotes.length > 0 && sync && sync.ok === true
      // 同步进行中也保留这颗按钮（文案变「同步中」+ spinner，禁用），页面不换骨架屏。
      // 加载中那条提示条不带动作：读数还没核对完，「立即同步」与「重试」都不该出现在它旁边。
      if (banner && !banner.action && !loading && canSync) {
        banner.action = syncAction('quiet')
      } else if (banner && !banner.action && banner.kind === 'err' && !loadError) {
        // 这次读取已经失败时「重试」在上面那条，这里不再重复一颗。
        banner.action = retryAction()
      }
      // 读取本身失败（调用不到端点）与读到的状态是两件事，分两条提示条说：这次失败单独一条
      // 放在最上面，状态照上次读到的分段结果说，不让这次的失败顶掉分段原因与原文。
      let readFailure = null
      if (loadError && !loading) {
        readFailure = status
          ? { kind: 'err', text: '重读失败：' + loadError + '。', hint: '下面仍是上次读到的状态。' }
          : { kind: 'err', text: '读取失败：' + loadError + '。', hint: '检查本页所在目录是不是仓库根，再刷新本页。' }
        readFailure.action = retryAction()
      }
      // 缓存与重读的反馈，独立于上面的状态提示条：首屏加载中若落盘缓存说有过上次读数，
      // 标「刷新中」；缓存先出后的重读同理；失败说原因。失败态只在手上已有读数时出现
      // （首次进页的失败走 readFailure）。
      let refreshStrip = null
      if (loading && preAt) {
        refreshStrip = { kind: 'muted', pending: true,
          text: '上次同步读数（' + kbStamp(preAt) + '）· 刷新中' }
      } else if (!loading && (refreshing || refreshError)) {
        refreshStrip = refreshing
          ? { kind: 'muted', pending: true, text: '上次读数' + (staleAt ? '（' + kbStamp(staleAt) + '）' : '') + ' · 刷新中' }
          : { kind: 'warn', text: '刷新失败：' + refreshError + '。',
            hint: staleAt ? '下面仍是上次读数（' + kbStamp(staleAt) + '）。' : '' }
        if (refreshStrip && !refreshing) refreshStrip.action = retryAction()
      }
      const refreshNode = refreshStrip ? KbBanner(Object.assign({ key: 'refresh-strip' }, refreshStrip)) : null
      const bannerNode = readFailure
        ? [KbBanner(Object.assign({ key: 'read-failure' }, readFailure)),
          banner ? KbBanner(Object.assign({ key: 'status' }, banner)) : null]
        : (banner ? KbBanner(banner) : null)
      const statusNode = bannerNode
        ? (Array.isArray(bannerNode) ? [refreshNode].concat(bannerNode) : [refreshNode, bannerNode])
        : refreshNode

      const remoteValue = draft ? draft.remote : ''
      const remoteOptions = pending
        ? [React.createElement('option', { key: 'r-pending', value: '' }, '读取中')]
        : remotes.map(r => React.createElement('option', { key: 'r-' + r.name, value: r.name },
          r.name + (r.host ? ' · ' + r.host : '') + (r.last_used ? ' · 上次使用 ' + kbStamp(r.last_used) : '')))
      if (!pending && remoteValue && !remotes.some(r => r && r.name === remoteValue)) {
        remoteOptions.unshift(React.createElement('option', { key: 'r-stale', value: remoteValue },
          remoteValue + ' · 本机没有这个远端'))
      }
      const selected = remotes.filter(r => r && r.name === remoteValue)[0] || null
      const branches = []
      if (selected && selected.base) branches.push(selected.base)
      if (draft && draft.branch) branches.push(draft.branch)
      if (targets && targets.target && targets.target.base) branches.push(targets.target.base)
      const branchList = branches.filter((b, i) => b && branches.indexOf(b) === i)
      const lastUsed = selected && selected.last_used ? kbStamp(selected.last_used) : ''
      const canSave = !offline && remotes.length > 0 && !!draft && !!draft.remote && !locked

      const sourceCard = React.createElement('div', { className: 'sleu-kb-card' },
        React.createElement('div', { className: 'sleu-kb-card-head' },
          React.createElement('div', null,
            React.createElement('div', { className: 'sleu-kb-card-t' }, '同步源'),
            React.createElement('div', { className: 'sleu-kb-card-sub' }, '这个远端会 merge 进本机检出。列事实，不预设用途。')),
          React.createElement('button', {
            type: 'button',
            style: Object.assign({}, KB_BTN, (!canSave || !dirty) ? { opacity: 0.55, cursor: 'not-allowed' } : {}),
            disabled: !canSave || !dirty,
            onClick: doSave,
          }, busy === 'save' ? '保存中' : '保存')),
        remotes.length === 0 && !pending
          ? React.createElement('div', { className: 'sleu-kb-empty' },
            readFailed
              ? '这次没读到本机状态。按提示条里的原因处理后，点「重试」。'
              : offline
                ? '离线部署：不读同步源。'
                : (!targetsPart || targetsPart.ok !== true)
                  ? '读不到远端列表。先修好 scripts/pr_status.py 的调用，再刷新本页。'
                  : '本机没有配置远端。先在仓库根目录执行 git remote add <名字> <地址>，再刷新本页。')
          : React.createElement('div', { className: 'sleu-kb-row' },
            React.createElement('div', { className: 'sleu-kb-field' },
              React.createElement('label', { htmlFor: 'sleu-kb-remote' }, '远端'),
              React.createElement('select', {
                id: 'sleu-kb-remote',
                className: 'sleu-kb-select',
                'aria-label': '同步源远端',
                value: remoteValue,
                disabled: offline || locked,
                onChange: (e) => setRemote(e.target.value),
              }, remoteOptions)),
            React.createElement('div', { className: 'sleu-kb-field' },
              React.createElement('label', { htmlFor: 'sleu-kb-branch' }, '分支'),
              React.createElement('select', {
                id: 'sleu-kb-branch',
                className: 'sleu-kb-select',
                'aria-label': '同步源分支',
                value: draft ? draft.branch : '',
                disabled: offline || locked || branchList.length === 0,
                onChange: (e) => setBranch(e.target.value),
              }, pending
                ? React.createElement('option', { key: 'b-pending', value: '' }, '读取中')
                : (branchList.length
                  ? branchList.map(b => React.createElement('option', { key: 'b-' + b, value: b }, b))
                  : React.createElement('option', { value: '' }, '远端没给分支')))),
            lastUsed ? React.createElement('div', { className: 'sleu-kb-hint' }, '上次使用：' + lastUsed) : null),
        dirty ? React.createElement('div', { className: 'sleu-kb-dirty' },
          '有未保存的改动。点「保存」写进 ' + KB_SETTINGS_PATH + '。') : null,
      )

      // 「来源：」这一行加载中是占位条：有读数前不写「未读到配置」，那会被读成读失败。
      const sourceLine = () => React.createElement('div', { className: 'sleu-kb-switch-src' },
        pending ? '来源：' : '来源：' + cfgSource,
        pending ? React.createElement(KbBar, { width: 96, height: 10 }) : null)

      const switchRow = (title, desc, key) => React.createElement('div', { className: 'sleu-kb-switch-row', key: key },
        React.createElement('div', { className: 'sleu-kb-switch-main' },
          React.createElement('div', { className: 'sleu-kb-switch-t' }, title),
          React.createElement('div', { className: 'sleu-kb-switch-d' }, desc),
          sourceLine()),
        React.createElement(KbSwitch, {
          label: title,
          checked: !!(draft && draft[key]),
          disabled: offline || !draft || locked,
          onChange: (v) => setSwitch(key, v),
        }))

      const checkChoices = KB_CHECK_MINUTES.slice()
      if (draft && checkChoices.indexOf(draft.checkMinutes) < 0) checkChoices.push(draft.checkMinutes)
      const switches = React.createElement('div', { className: 'sleu-kb-card' },
        switchRow('自动检查更新', '诊断开单时 fetch 一次，并按配置自动合并。关闭后开单不自动拉取、不自动合并；不影响「提醒检查」与「立即同步」。', 'autoCheck'),
        switchRow('自动合并', '仅当工作区干净、当前在配置分支上、且可快进时合并。不满足只提示，不 rebase。', 'autoMerge'),
        switchRow('提醒检查', '后台定期检查知识库是否落后，落后时在诊断状态条提示。关闭后后台不再检查、不再提示；不影响开单自动拉取与「立即同步」。', 'checkEnabled'),
        switchRow('后台检查用完全权限', '后台提醒检查默认以完全权限跑 scripts/kb_sync.py --check（只 fetch、不改检出），不经过 DSH 沙箱。关闭后按 DSH 部署默认的权限模式跑；受限权限模式可能拿不到 git 凭据。只影响这一条检查。', 'checkFullAccess'),
        React.createElement('div', { className: 'sleu-kb-switch-row', key: 'checkMinutes' },
          React.createElement('div', { className: 'sleu-kb-switch-main' },
            React.createElement('div', { className: 'sleu-kb-switch-t' }, '检查间隔'),
            React.createElement('div', { className: 'sleu-kb-switch-d' }, '「提醒检查」打开时按这个间隔检查一次。'),
            sourceLine()),
          React.createElement('select', {
            className: 'sleu-kb-select',
            'aria-label': '检查间隔',
            value: draft ? String(draft.checkMinutes) : '30',
            disabled: offline || !draft || locked || !(draft && draft.checkEnabled),
            onChange: (e) => setCheckMinutes(e.target.value),
          }, checkChoices.map(n => React.createElement('option', { key: 'm-' + n, value: String(n) }, n + ' 分钟')))),
      )

      const pluginsOk = !!(plugins && plugins.state === 'ok')
      const pluginPendingCount = pluginsOk ? Number(plugins.pending_count || 0) : 0
      const pluginCanApply = pluginsOk && plugins.can_apply === true && !locked && !pluginsBusy && !pluginsLoading
      let pluginsSummary = ''
      if (pluginsLoading) pluginsSummary = '正在检查插件状态…'
      else if (pluginsError) pluginsSummary = '插件状态查询失败：' + pluginsError
      else if (!plugins) pluginsSummary = '插件状态尚未检查'
      else if (plugins.state === 'no-node') pluginsSummary = '无法检查：' + (plugins.reason || '本机没有 Node')
      else if (plugins.state === 'no-dsh') pluginsSummary = '无法检查：' + (plugins.reason || '找不到 DSH profile')
      else if (plugins.state === 'status-failed') pluginsSummary = '无法检查：' + (plugins.reason || '现状快检失败')
      else if (plugins.state === 'ok') pluginsSummary = plugins.summary || '已检查'
      else pluginsSummary = plugins.reason || '插件状态未就绪'
      const pluginsCard = React.createElement('div', { className: 'sleu-kb-plugins', 'aria-label': 'DSH 插件' },
        React.createElement('div', { className: 'sleu-kb-plugins-head' },
          React.createElement('div', { className: 'sleu-kb-plugins-t' }, 'DSH 插件'),
          React.createElement('div', { className: 'sleu-kb-plugins-sum' }, pluginsSummary)),
        React.createElement('div', { className: 'sleu-kb-plugins-row' },
          pluginsOk && pluginPendingCount > 0 && pluginCanApply
            ? React.createElement('button', { type: 'button', style: KB_BTN_PRIMARY,
                disabled: !pluginCanApply, onClick: doApplyPlugins },
              pluginsBusy === 'apply' ? '安装中' : '安装/更新 DSH 插件')
            : React.createElement('button', { type: 'button', style: KB_BTN,
                disabled: locked || pluginsLoading || !!pluginsBusy,
                onClick: () => { setPluginsFlash(null); loadPlugins() } },
              pluginsBusy === 'apply' ? '处理中' : (pluginsLoading ? '检查中' : '重新检查')),
          pluginsOk && Array.isArray(plugins.packages) && plugins.packages.length
            ? React.createElement('button', { type: 'button', className: 'sleu-kb-plugins-fold',
                'aria-expanded': pluginsOpen ? 'true' : 'false', onClick: () => setPluginsOpen(!pluginsOpen) },
              (pluginsOpen ? '▾ ' : '▸ ') + '七个包明细')
            : null),
        pluginsOk && pluginPendingCount > 0 && !plugins.can_apply
          ? React.createElement('div', { className: 'sleu-kb-plugins-msg is-warn' },
            (plugins.apply_block_reason ? plugins.apply_block_reason + '；' : '')
            + '当前不能直接安装：在终端执行 python3 scripts/install.py --no-update --no-doctor，或在 DSH 会话里调用 /preload-panel。')
          : null,
        pluginsOk && pluginsOpen && Array.isArray(plugins.packages)
          ? React.createElement('ul', { className: 'sleu-kb-plugins-list' },
            plugins.packages.map(p => React.createElement('li', { key: 'pkg-' + p.name }, p.text || p.name)))
          : null,
        pluginsOk && plugins.restart_pending && plugins.restart_pending.active
          ? React.createElement('div', { className: 'sleu-kb-plugins-pending' },
            plugins.restart_pending.message || '已安装或更新插件，需完全退出并重开 DSH Desktop 生效。')
          : null,
        pluginsFlash
          ? React.createElement('div', { className: 'sleu-kb-plugins-msg is-' + (pluginsFlash.kind === 'err' ? 'err' : (pluginsFlash.kind === 'warn' ? 'warn' : 'ok')) },
            pluginsFlash.text,
            pluginsFlash.hint ? React.createElement('div', null, pluginsFlash.hint) : null,
            pluginsFlash.cmd ? React.createElement('code', { className: 'sleu-kb-cmd' }, pluginsFlash.cmd) : null,
            pluginsFlash.detail ? React.createElement('div', null, pluginsFlash.detail) : null)
          : null)

      // 页脚常驻的归属仓一行：读事实；「修改」在同排展开远端下拉，写入走新端点。
      // 与同步源不一致时这行用警示色，但不再复制一条带按钮的提示（同源分歧的提示只留一条）。
      let identityText = readFailed ? '归属仓：读不到（这次读取失败）' : '归属仓：读不到'
      if (data) {
        if (identityRemote) {
          identityText = '归属仓：' + identityRemote + '（' + (identityWhere || '地址未知') + '）'
            + (identityExplicit ? '' : ' · 默认')
        } else {
          identityText = '归属仓：读不到（同步脚本还没给这一项）'
        }
        if (identityUnresolved) identityText += ' · 解析不到'
        else if (sameRepoMismatch) identityText += ' · 与同步源不同源'
      }
      const identityOptions = remotes.map(r => React.createElement('option',
        { key: 'ident-' + r.name, value: r.name }, r.name + (r.host ? ' · ' + r.host : '')))
      const identityRow = React.createElement('div', {
        className: 'sleu-kb-idrow' + (identityIssue ? ' is-warn' : ''),
      },
        React.createElement('span', { className: 'sleu-kb-id' },
          pending ? '归属仓：' : identityText,
          pending ? React.createElement(KbBar, { width: 180, height: 11 }) : null),
        data ? React.createElement('button', {
          type: 'button', style: KB_BTN, disabled: locked,
          onClick: () => {
            if (identityEdit) { setIdentityEdit(false); return }
            setIdentityPick(identityRemote || (remotes[0] && remotes[0].name) || '')
            setIdentityEdit(true)
          },
        }, identityEdit ? '收起' : '修改') : null,
        identityEdit && remotes.length
          ? React.createElement('select', {
            className: 'sleu-kb-select',
            'aria-label': '归属仓远端',
            value: identityPick,
            disabled: locked,
            onChange: (e) => setIdentityPick(e.target.value),
          }, identityOptions)
          : null,
        identityEdit && remotes.length
          ? React.createElement('button', {
            type: 'button', style: KB_BTN, disabled: locked || !identityPick,
            onClick: () => doIdentity(identityPick),
          }, busy === 'identity' ? '设置中' : '设为归属仓')
          : null,
        identityEdit && !remotes.length
          ? React.createElement('span', { className: 'sleu-kb-hint' }, '没有可选的远端。')
          : null,
      )

      const behindKnown = data && typeof data.behind === 'number'
      const behindTone = !behindKnown ? 'muted' : (data.behind > 0 ? 'warn' : 'ok')
      const behindNote = data && typeof data.skipped === 'number' && data.skipped > 0
        ? '另有 ' + data.skipped + ' 个提交跳过'
        : ''
      // 同步状态这一段没读到时，四个读数统一说「读不到」：「未记录」「从未核对」是读到之后的结论。
      const unread = !data
      const localRev = data && data.local_rev ? data.local_rev : ''
      const remoteRev = data && data.remote_rev ? data.remote_rev : ''
      const lastChecked = data && data.last_checked ? data.last_checked : ''

      return React.createElement('div', {
        className: 'sleu-kb' + (pending ? '' : ' is-ready'),
        'aria-busy': locked ? 'true' : 'false',
      },
        React.createElement('div', { className: 'sleu-kb-grid' },
          React.createElement(KbStat, { key: 'local', label: '本机版本',
            value: pending ? React.createElement(KbBar, { width: 76, height: 18 })
              : (unread ? '读不到' : (localRev ? 'v' + kbShortRev(localRev) : '未记录')),
            tone: pending ? '' : (unread || !localRev ? 'muted' : '') }),
          React.createElement(KbStat, { key: 'remote', label: '远端版本',
            value: pending ? React.createElement(KbBar, { width: 76, height: 18 })
              : (unread ? '读不到' : (remoteRev ? 'v' + kbShortRev(remoteRev) : (offline ? '不检查' : '未核对'))),
            tone: pending ? '' : (unread || !remoteRev ? 'muted' : '') }),
          React.createElement(KbStat, { key: 'behind', label: '落后',
            value: pending ? React.createElement(KbBar, { width: 44, height: 18 })
              : (unread ? '读不到' : (behindKnown ? String(data.behind) : (lastChecked ? '读不出' : '未核对'))),
            unit: !pending && behindKnown ? '个提交' : '',
            tone: pending ? '' : behindTone,
            note: pending ? '' : behindNote }),
          React.createElement(KbStat, { key: 'checked', label: '上次核对',
            value: pending ? React.createElement(KbBar, { width: 76, height: 18 })
              : (unread ? '读不到' : (lastChecked ? kbAgo(lastChecked) : '从未核对')),
            tone: pending ? '' : (unread || !lastChecked ? 'muted' : '') })),
        statusNode,
        sourceCard,
        switches,
        pluginsCard,
        identityRow,
        React.createElement('div', { className: 'sleu-kb-foot' },
          React.createElement('span', null, '配置'),
          React.createElement('code', { className: 'sleu-kb-code' }, KB_SETTINGS_PATH),
          React.createElement('span', null, '·'),
          React.createElement('span', null, '修改下次开单生效'),
          React.createElement('span', { style: { marginLeft: 'auto' } }, '打开本页不联网；「立即同步」才请求')),
      )
    }

    // 视图由本页自己登记：整页是唯一持有它的地方，不像指标/自演进那样由面板登记。
    // ── 知识库条目视图：浏览整库 case（含无 trace 的外部导入条目）────────────
    //
    // 诊断列表只读 traces/，groom / issue-ingest 导入的 case（无 source_session）在面板
    // 任何地方都看不到。这一段读读侧视图 knowledge/_index/*.list，把整库列出来。
    function kbCopyText(text) {
      function fallbackCopy() {
        if (typeof document === 'undefined') return false
        try {
          const ta = document.createElement('textarea')
          ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0'
          document.body.appendChild(ta); ta.select()
          const ok = document.execCommand('copy')
          document.body.removeChild(ta)
          return ok
        } catch (e) { return false }
      }
      if (typeof navigator !== 'undefined' && navigator.clipboard && navigator.clipboard.writeText) {
        return navigator.clipboard.writeText(text).then(() => true).catch(() => fallbackCopy())
      }
      return Promise.resolve(fallbackCopy())
    }

    function KbCatBadge(props) {
      const cat = String(props.category || '')
      if (!cat) return null
      return React.createElement('span', { className: 'sleu-kb-badge is-' + cat },
        React.createElement('i', { 'aria-hidden': 'true' }), cat)
    }

    function KbSourceBadge(props) {
      // 来源徽标：source_session 有值 → 「诊断沉淀」（绿）；缺省 → 「外部导入」（琥珀）。
      return String(props.sourceSession || '')
        ? React.createElement('span', { className: 'sleu-kb-badge is-source-diag' }, '诊断沉淀')
        : React.createElement('span', { className: 'sleu-kb-badge is-source-import' }, '外部导入')
    }

    function KbEntryRow(props) {
      const e = props.entry
      const last = e.score !== null && e.score !== undefined || (props.dateKey === 'date' && e.date)
      // 信息层级：细分（框架/域）是最重要的归属 → 实底主徽标与 id 同行；性质 / 来源 /
      // 行动信号 / 验证 / 兼容版本为次级徽标行。severity 是行动信号：数据风险红、
      // 需重启琥珀，benign 不占位。
      const sev = e.severity === 'data-loss-risk' ? '数据风险'
        : (e.severity === 'service-affecting' ? '需重启' : '')
      return React.createElement('div', {
        className: 'sleu-kb-item', role: 'button', tabIndex: 0,
        onClick: props.onOpen,
        onKeyDown: (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); props.onOpen() } },
      },
        React.createElement('div', { className: 'sleu-kb-item-head' },
          e.ns ? React.createElement('span', { className: 'sleu-kb-badge is-sub' }, e.ns) : null,
          React.createElement('span', { className: 'sleu-kb-item-id' }, e.id),
          React.createElement('span', { className: 'sleu-kb-item-score' },
            props.dateKey === 'date' && e.date ? e.date
              : (e.score !== null && e.score !== undefined ? Number(e.score).toFixed(2) : ''))),
        e.title ? React.createElement('div', { className: 'sleu-kb-item-title' }, e.title) : null,
        React.createElement('div', { className: 'sleu-kb-badges' },
          e.domain === 'hardware'
            ? (e.category ? React.createElement('span', { className: 'sleu-kb-badge' }, e.category) : null)
            : React.createElement(KbCatBadge, { category: e.category }),
          React.createElement(KbSourceBadge, { sourceSession: e.source_session }),
          sev ? React.createElement('span', { className: 'sleu-kb-badge is-sev-' + e.severity }, sev) : null,
          e.verification ? React.createElement('span', { className: 'sleu-kb-badge' }, e.verification) : null,
          e.compat ? React.createElement('span', { className: 'sleu-kb-badge is-compat' }, e.compat) : null),
      )
    }

    function KbEntriesView(props) {
      const sessionId = props && props.sessionId ? String(props.sessionId) : null

      const [data, setData] = React.useState(null)
      const [loading, setLoading] = React.useState(true)
      const [error, setError] = React.useState(null)
      const [page, setPage] = React.useState(1)
      // 筛选三段：域（全部/软件/硬件）→ 细分（随域变化：框架或硬件域）→ 性质（只对软件侧）。
      const [domain, setDomain] = React.useState('')
      const [sub, setSub] = React.useState('')
      const [cat, setCat] = React.useState('')
      const [searchInput, setSearchInput] = React.useState('')
      const [searchQ, setSearchQ] = React.useState('')
      const [sort, setSort] = React.useState('score')
      const [dir, setDir] = React.useState('desc')
      // 搜索去抖 250ms：host 端过滤，前端只管节流按键。
      React.useEffect(() => {
        const t = setTimeout(() => { setSearchQ(String(searchInput || '').trim()); setPage(1) }, 250)
        return () => clearTimeout(t)
      }, [searchInput])
      const [seq] = React.useState(() => ({ n: 0 }))
      const load = React.useCallback(() => {
        const seqObj = (seq && typeof seq === 'object') ? seq : { n: 0 }
        const id = ++seqObj.n
        host.call('ascend-kb-entries-list', { sessionId: sessionId, page: page, search: searchQ, domain: domain, sub: sub, category: cat, sort: sort, order: dir })
          .then((payload) => {
            if (id !== seqObj.n) return
            setData(payload); setLoading(false); setError(null)
          })
          .catch((e) => {
            if (id !== seqObj.n) return
            setError(String((e && e.message) || e)); setLoading(false)
          })
      }, [sessionId, page, searchQ, domain, sub, cat, sort, dir, seq])
      React.useEffect(() => { load() }, [load])
      const [recent, setRecent] = React.useState(null)
      // 组头默认收起：会话内 state，不进 localStorage（容器刷新即回默认，保持简单）。
      const [recentOpen, setRecentOpen] = React.useState(false)
      React.useEffect(() => {
        host.call('ascend-kb-recent-cases', { sessionId: sessionId })
          .then((r) => setRecent(r && Array.isArray(r.recent) ? r.recent : []))
          .catch(() => setRecent([]))
      }, [sessionId])

      // 详情（替换列表，不是弹窗）：字段从 case 本体读，端点单独一条。
      const [detail, setDetail] = React.useState(null)   // { file, id }
      const [detailData, setDetailData] = React.useState(null)
      const [detailLoading, setDetailLoading] = React.useState(false)
      const [detailError, setDetailError] = React.useState(null)
      const [copied, setCopied] = React.useState(false)
      const [copiedReset, setCopiedReset] = React.useState(null)
      const openDetail = React.useCallback((file, id) => {
        setDetail({ file: file, id: id }); setDetailData(null); setDetailError(null); setDetailLoading(true)
        if (props.onDetailChange) props.onDetailChange({ kind: 'case', file: file, id: id })
        host.call('ascend-kb-entry-detail', { sessionId: sessionId, file: file, id: id })
          .then((payload) => {
            if (payload && payload.ok === true) { setDetailData(payload.entry); setDetailLoading(false) }
            else { setDetailError(String((payload && payload.message) || '读不到 case 本体')); setDetailLoading(false) }
          })
          .catch((e) => { setDetailError(String((e && e.message) || e)); setDetailLoading(false) })
      }, [sessionId])
      const closeDetail = React.useCallback(() => {
        setDetail(null); setDetailData(null); setDetailError(null); setDetailLoading(false)
        if (props.onDetailChange) props.onDetailChange(null)
      }, [])
      // 返回语义：由跳转进来的详情，返回键回退跳转栈而不是回列表。
      const closeOrBack = React.useCallback(() => {
        if (props.jumpDepth > 0 && props.onJumpBack) props.onJumpBack()
        else closeDetail()
      }, [props.jumpDepth, props.onJumpBack, closeDetail])
      // 跳转落点：从案例分段（或相关词条链）跳过来时，挂载即打开目标词条详情。
      // 跳转只带 id 不带路径：ref-detail 端点会按 id 扫顶层目录兜底。
      const jumpTarget = props && props.jumpTarget
      React.useEffect(() => {
        if (jumpTarget && jumpTarget.kind === 'ref' && jumpTarget.id) {
          openDetail(jumpTarget.file || ('references/' + jumpTarget.id + '.yaml'), jumpTarget.id)
        }
      }, [jumpTarget && jumpTarget.n])
      const copyId = React.useCallback(() => {
        if (!detailData) return
        kbCopyText(detailData.id).then((ok) => {
          setCopied(!!ok)
          if (copiedReset) clearTimeout(copiedReset)
          setCopiedReset(setTimeout(() => setCopied(false), 2000))
        })
      }, [detailData, copiedReset])

      const openInEditor = React.useCallback((file) => {
        host.call('ascend-open-evidence', { sessionId: sessionId, path: file })
      }, [sessionId])

      const totalPages = data && data.total > 0 ? Math.ceil(data.total / (data.page_size || 50)) : 1
      const rows = data && Array.isArray(data.rows) ? data.rows : []

      if (detail) {
        // 详情视图：替换列表。返回保留列表的筛选与页码——它们还在各 state 里。
        const e = detailData
        return React.createElement('div', { className: 'sleu-kb-entries' },
          React.createElement('div', { className: 'sleu-kb-back' },
            React.createElement('button', { type: 'button', style: KB_BTN, onClick: closeOrBack },
              props.jumpDepth > 0 ? '← 返回上一层' : '← 返回列表')),
          detailLoading ? React.createElement('div', { style: { marginTop: 16 } },
            [0, 1, 2].map(i => React.createElement('div', { key: i, className: 'sleu-skel', style: { height: 18, marginBottom: 8 } })))
            : null,
          detailError && !detailLoading
            ? React.createElement('div', { className: 'sleu-kb-empty' },
              'case 本体读不到：' + detailError + '。列表行还在，点「← 返回列表」继续浏览。')
            : null,
          e ? React.createElement('div', null,
            React.createElement('div', { className: 'sleu-kb-item-head', style: { marginTop: 10 } },
              React.createElement('span', { className: 'sleu-kb-item-id', style: { fontSize: 'var(--t-md)' } }, e.id),
              React.createElement('div', { className: 'sleu-kb-badges', style: { marginTop: 0 } },
                React.createElement('button', { type: 'button', style: KB_BTN, onClick: copyId },
                  copied ? '已复制' : '复制 case id'),
                React.createElement('button', { type: 'button', style: KB_BTN,
                  onClick: () => openInEditor(e.file) }, '打开文件')),
            ),
            e.title ? React.createElement('div', { className: 'sleu-kb-card-t', style: { marginTop: 6, lineHeight: 'var(--lh-base)' } }, e.title) : null,
            React.createElement('div', { className: 'sleu-kb-badges', style: { marginTop: 10 } },
              React.createElement(KbSourceBadge, { sourceSession: e.source_session }),
              e.domain === 'hardware'
                ? React.createElement('span', { className: 'sleu-kb-badge' }, e.category)
                : React.createElement(KbCatBadge, { category: e.category }),
              e.severity === 'data-loss-risk' ? React.createElement('span', { className: 'sleu-kb-badge is-sev-data-loss-risk' }, '数据风险')
                : (e.severity === 'service-affecting' ? React.createElement('span', { className: 'sleu-kb-badge is-sev-service-affecting' }, '需重启') : null),
              e.verification ? React.createElement('span', { className: 'sleu-kb-badge' }, e.verification) : null,
              e.compat ? React.createElement('span', { className: 'sleu-kb-badge is-compat' }, e.compat) : null),
            // 来源说明：外部导入的条目没有诊断 session，这里把这一层说破，不让人去找。
            !e.source_session ? React.createElement('div', { className: 'sleu-kb-note', style: { marginTop: 6 } },
              '没有诊断 session；由 issue-ingest / groom 导入，source_session 缺省。') : null,
            React.createElement('div', { className: 'sleu-kb-meta' },
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '命名空间'),
                React.createElement('div', { className: 'sleu-kb-meta-v' }, e.ns || '—')),
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '性质'),
                // hardware 条目的 category 承载的是域名，如实写域路径，不冒充三性质。
                React.createElement('div', { className: 'sleu-kb-meta-v' },
                  e.domain === 'hardware' ? (e.domain + '/' + (e.category || '—')) : (e.category || '—'))),
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '评分'),
                React.createElement('div', { className: 'sleu-kb-meta-v' }, e.score !== null && e.score !== undefined ? Number(e.score).toFixed(2) : '—')),
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '验证'),
                React.createElement('div', { className: 'sleu-kb-meta-v' }, e.verification || '—')),
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '兼容'),
                React.createElement('div', { className: 'sleu-kb-meta-v' }, e.compat || '—')),
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '文件路径'),
                React.createElement('div', { className: 'sleu-kb-meta-v sleu-mono' }, e.file))),
            // 关联先验知识：case 的 ref_knowledge（CI 强校验引用存在性，点过去必命中）。
            (e.ref_knowledge || []).length ? React.createElement('div', { className: 'sleu-kb-sec' },
              React.createElement('div', { className: 'sleu-kb-sec-t' }, '关联先验知识'),
              React.createElement('div', { className: 'sleu-kb-badges', style: { marginTop: 8 } },
                e.ref_knowledge.map((x, i) => React.createElement('button', {
                  key: x.ref + '-' + i, type: 'button', className: 'sleu-kb-chip',
                  onClick: () => { if (props.onJumpRef) props.onJumpRef(x.ref) },
                },
                  React.createElement('span', { className: 'sleu-kb-seg-count' }, REF_ROLE_LABEL[x.role] || x.role || '关联'),
                  x.ref)))) : null,
            Array.isArray(e.symptoms) && e.symptoms.length
              ? React.createElement('div', { className: 'sleu-kb-sec' },
                React.createElement('div', { className: 'sleu-kb-sec-t' }, '症状'),
                React.createElement('ul', { className: 'sleu-kb-diag' },
                  e.symptoms.map((s, i) => React.createElement('li', { key: i }, s))))
              : null,
            e.quickly_check && (e.quickly_check.primary || e.quickly_check.fallback)
              ? React.createElement('div', { className: 'sleu-kb-sec' },
                React.createElement('div', { className: 'sleu-kb-sec-t' }, 'quickly_check'),
                e.quickly_check.primary
                  ? React.createElement(React.Fragment, null,
                    React.createElement('div', { className: 'sleu-kb-sec-n' }, 'primary' + (e.quickly_check.primary.rank_selector ? ' · ' + e.quickly_check.primary.rank_selector : '')),
                    React.createElement(KbCopyPre, { text: e.quickly_check.primary.command_template
                      + (e.quickly_check.primary.expected ? '\n期望匹配：' + e.quickly_check.primary.expected : '') }))
                  : null,
                e.quickly_check.fallback
                  ? React.createElement(React.Fragment, null,
                    React.createElement('div', { className: 'sleu-kb-sec-n' }, 'fallback' + (e.quickly_check.fallback.rank_selector ? ' · ' + e.quickly_check.fallback.rank_selector : '')),
                    React.createElement(KbCopyPre, { text: e.quickly_check.fallback.command_template
                      + (e.quickly_check.fallback.expected ? '\n期望匹配：' + e.quickly_check.fallback.expected : '') }))
                  : null)
              : null,
            Array.isArray(e.diagnosis) && e.diagnosis.length
              ? React.createElement('div', { className: 'sleu-kb-sec' },
                React.createElement('div', { className: 'sleu-kb-sec-t' }, '诊断步骤'),
                React.createElement('ol', { className: 'sleu-kb-diag' },
                  e.diagnosis.map((s, i) => React.createElement('li', { key: i },
                    s.check + (s.expected ? '（' + s.expected + '）' : '')))))
              : null,
            e.root_cause ? React.createElement('div', { className: 'sleu-kb-sec' },
              React.createElement('div', { className: 'sleu-kb-sec-t' }, '根因'),
              React.createElement('div', { className: 'sleu-kb-sec-n', style: { lineHeight: 'var(--lh-base)', color: 'var(--dsw-alias-label-primary)', fontSize: 'var(--t-sm)' } }, e.root_cause)) : null,
            e.fix ? React.createElement('div', { className: 'sleu-kb-sec' },
              React.createElement('div', { className: 'sleu-kb-sec-t' }, '修复'),
              React.createElement('div', { className: 'sleu-kb-sec-n', style: { lineHeight: 'var(--lh-base)', color: 'var(--dsw-alias-label-primary)', fontSize: 'var(--t-sm)' } }, e.fix),
              e.severity === 'data-loss-risk'
                ? React.createElement('div', { className: 'sleu-kb-note', style: { color: 'var(--c-red)', marginTop: 6 } },
                  'data-loss-risk：先停训练、保留现场、通知 owner，不直接应用修复。')
                : (e.fix_side_effects && e.fix_side_effects.length
                  ? React.createElement('div', { className: 'sleu-kb-note', style: { color: 'var(--c-amber)', marginTop: 6 } },
                    'fix 副作用：' + e.fix_side_effects.join('、') + '。')
                  : null)) : null)
            : null,
        )
      }

      const recentRows = Array.isArray(recent) ? recent : null
      return React.createElement('div', { className: 'sleu-kb-entries' },
        React.createElement('div', { className: 'sleu-kb-search' },
          React.createElement('span', { 'aria-hidden': 'true', style: { color: 'var(--dsw-alias-label-secondary)' } }, '⌕'),
          React.createElement('input', {
            type: 'search', placeholder: '搜索 id / 标题 / 症状 / 报错字面量', value: searchInput,
            'aria-label': '搜索知识库条目',
            onChange: (ev) => setSearchInput(ev.target.value),
          }),
          React.createElement('kbd', null, '/')),
        React.createElement('div', { className: 'sleu-kb-chips' },
          React.createElement('span', { className: 'sleu-kb-chips-label' }, '域'),
          [['', '全部'], ['software', '软件侧'], ['hardware', '硬件侧']].map(p =>
            React.createElement('button', { key: p[0] || 'all', type: 'button', className: 'sleu-kb-chip', 'data-on': domain === p[0] ? '1' : '0',
              onClick: () => { setDomain(p[0]); setSub(''); setCat(''); setPage(1) } }, p[1]))),
        React.createElement('div', { className: 'sleu-kb-chips' },
          React.createElement('span', { className: 'sleu-kb-chips-label' }, domain === 'hardware' ? '域' : '框架'),
          (data && Array.isArray(data.subs) ? data.subs : []).map(s =>
            React.createElement('button', { key: s.name, type: 'button', className: 'sleu-kb-chip', 'data-on': sub === s.name ? '1' : '0',
              onClick: () => { setSub(s.name); setPage(1) } },
              s.name, React.createElement('span', { className: 'sleu-kb-seg-count' }, s.count)))),
        // 性质行只对软件侧条目有意义（hardware 条目的 category 承载域名），硬件侧整行隐藏。
        domain !== 'hardware'
          ? React.createElement('div', { className: 'sleu-kb-chips' },
            React.createElement('span', { className: 'sleu-kb-chips-label' }, '性质'),
            React.createElement('button', { type: 'button', className: 'sleu-kb-chip', 'data-on': cat === '' ? '1' : '0',
              onClick: () => { setCat(''); setPage(1) } }, '全部'),
            (data && Array.isArray(data.categories) ? data.categories : []).map(c =>
              React.createElement('button', { key: c, type: 'button', className: 'sleu-kb-chip', 'data-on': cat === c ? '1' : '0',
                onClick: () => { setCat(c); setPage(1) } }, c)))
          : null,
        error && !loading
          ? React.createElement('div', { className: 'sleu-kb-banner is-err', role: 'status' },
            React.createElement('span', { className: 'sleu-kb-bdot', 'aria-hidden': 'true' }),
            React.createElement('div', { className: 'sleu-kb-bmain' },
              React.createElement('div', null, '条目读不到：' + error),
              React.createElement('div', { className: 'sleu-kb-bhint' }, '先跑 python3 scripts/build_index.py 生成读侧视图，再刷新本页。')))
          : null,
        loading && !data
          ? React.createElement('div', { style: { marginTop: 16 } },
            [0, 1, 2].map(i => React.createElement('div', { key: i, className: 'sleu-skel', style: { height: 64, marginBottom: 10 } })))
          : null,
        data && data.ok === false
          ? React.createElement('div', { className: 'sleu-kb-empty' }, '条目读不到：' + String(data.message || '') + (data.hint ? '。' + data.hint + '。' : ''))
          : null,
        data && data.ok !== false && recentRows && recentRows.length
          ? React.createElement(React.Fragment, null,
            // 组头默认收起（React state，不持久化）：展开是主动动作，不把一批收尾条目
            // 永远压在筛选与列表之间。右侧给条数与最近一批的日期。
            React.createElement('div', { className: 'sleu-kb-group' },
              React.createElement('button', {
                type: 'button', className: 'sleu-kb-fold', 'aria-expanded': recentOpen ? 'true' : 'false',
                onClick: () => setRecentOpen(!recentOpen),
              },
                React.createElement('span', { className: 'sleu-kb-fold-arrow', 'aria-hidden': 'true' }, recentOpen ? '▾' : '▸'),
                React.createElement('span', { className: 'sleu-kb-group-t' }, '最近入库'),
                React.createElement('span', { className: 'sleu-kb-group-n' },
                  recentRows.length + ' 条 · 最近 ' + kbStamp(recentRows[0].at)))),
            recentOpen ? recentRows.map((r, i) => React.createElement('div', {
              key: r.id + '-' + i, className: 'sleu-kb-item',
              onClick: () => { if (r.file) openDetail(r.file, r.id) },
              role: r.file ? 'button' : undefined, tabIndex: r.file ? 0 : undefined,
              onKeyDown: (ev) => { if (r.file && (ev.key === 'Enter' || ev.key === ' ')) { ev.preventDefault(); openDetail(r.file, r.id) } },
              style: r.file ? null : { cursor: 'default' },
            },
              React.createElement('div', { className: 'sleu-kb-item-head' },
                React.createElement('span', { className: 'sleu-kb-item-id' }, r.id),
                r.at ? React.createElement('span', { className: 'sleu-kb-item-score' }, kbAgo(r.at)) : null),
              React.createElement('div', { className: 'sleu-kb-badges' },
                React.createElement(KbCatBadge, { category: r.category })))) : null)
          : null,
        data && data.ok !== false
          ? React.createElement(React.Fragment, null,
            React.createElement('div', { className: 'sleu-kb-group' },
              React.createElement('span', { className: 'sleu-kb-group-t' }, '全部条目'),
              React.createElement('div', { className: 'sleu-kb-sortctl' },
                React.createElement('select', { className: 'sleu-kb-select', style: { minWidth: 0, appearance: 'auto' },
                  'aria-label': '排序方式', value: sort,
                  onChange: (ev) => {
                    const k = ev.target.value
                    setSort(k); setDir(k === 'id' ? 'asc' : 'desc'); setPage(1)
                  } },
                  React.createElement('option', { value: 'score' }, '评分'),
                  React.createElement('option', { value: 'time' }, '时间'),
                  React.createElement('option', { value: 'id' }, 'id')),
                React.createElement('button', {
                  type: 'button', className: 'sleu-kb-chip', 'aria-label': '排序方向',
                  title: dir === 'desc' ? '倒序（点击切换为顺序）' : '顺序（点击切换为倒序）',
                  onClick: () => { setDir(dir === 'desc' ? 'asc' : 'desc'); setPage(1) },
                }, dir === 'desc' ? '↓ 倒序' : '↑ 顺序'),
                React.createElement('span', { className: 'sleu-kb-group-n' },
                  (data.total === data.count ? data.count + ' 条' : data.total + ' 条 / 全库 ' + data.count + ' 条')))),
            rows.map(e => React.createElement(KbEntryRow, { key: e.id, entry: e, dateKey: sort === 'time' ? 'date' : '', onOpen: () => openDetail(e.file, e.id) })),
            rows.length === 0
              ? React.createElement('div', { className: 'sleu-kb-empty' }, '没有命中的条目。换个搜索词，或清掉筛选 chips。')
              : null,
            React.createElement('div', { className: 'sleu-kb-pager' },
              React.createElement('button', { type: 'button', style: KB_BTN, disabled: page <= 1 || loading,
                onClick: () => setPage(page - 1) }, '上一页'),
              React.createElement('span', { className: 'sleu-kb-pager-n' }, page + ' / ' + totalPages),
              React.createElement('button', { type: 'button', style: KB_BTN, disabled: page >= totalPages || loading,
                onClick: () => setPage(page + 1) }, '下一页'),
              React.createElement('span', { className: 'sleu-kb-pager-n' }, (data.page_size || 50) + ' 条/页')),
            React.createElement('div', { className: 'sleu-kb-status' + (data.synced === true ? ' is-ok' : (data.index_rev ? ' is-stale' : '')) },
              React.createElement('i', { 'aria-hidden': 'true' }),
              React.createElement('span', null,
                '索引 ' + (data.index_rev || '未知') + ' · ' + data.count + ' 条 · '
                + (data.synced === true ? '与远端一致' : (data.index_rev ? '落后 origin/main，跑 python3 scripts/rebuild_generated.py --sync 后合并' : 'git 读不到，比不了远端')))))
          : null,
      )
    }

    // 知识库 tab 的分段：同步设置（原页面）与条目浏览。分段状态不进 URL，切走再回来
    // 由 React 状态保留；条目视图的数据自己有缓存，切分段不重读。
    // ── 先验知识视图（reference 背景类）────────────────────────────────────
    // v1 范围 = summary 索引的背景类三型；summary 本身就是知识内容，列表行两行截断
    // 让多数条目不用点开就能扫到答案；查表类不在此视图（浏览单元是族表）。
    // ── 词条本体的 content 渲染 ────────────────────────────────────────────
    // 三型三形态：fact=claim/evidence/details、methodology=flow[] 步骤、
    // tool=invocation/commands/output_meaning/pitfalls。结论展开，证据与细节默认收起。
    // 代码块 + 右上角一键复制：命令在词条里出现的意义就是要被拿去执行。
    function KbCopyPre(props) {
      const [copied, setCopied] = React.useState(false)
      const [reset, setReset] = React.useState(null)
      const copy = () => {
        kbCopyText(String(props.text || '')).then((ok) => {
          setCopied(!!ok)
          if (reset) clearTimeout(reset)
          setReset(setTimeout(() => setCopied(false), 2000))
        })
      }
      return React.createElement('div', { className: 'sleu-kb-pre-wrap' },
        React.createElement('pre', { className: 'sleu-kb-pre', style: props.style || null }, String(props.text || '')),
        React.createElement('button', {
          type: 'button', className: 'sleu-kb-pre-copy', onClick: copy, 'aria-label': '复制命令',
        }, copied ? '已复制' : '复制'))
    }

    // ref_knowledge.role → 中文标签；未登记的 role 原样显示（不丢数据）。
    const REF_ROLE_LABEL = {
      'signature-source': '签名来源',
      'fix-methodology': '修复方法论',
      'root-cause-context': '根因背景',
    }

    function kbMdLite(text) {
      // 轻量渲染：只处理 **粗体** 与 `code` 两种标记（词条正文的高频用法）；
      // 其余字符原样，不引 markdown 库。
      const s = String(text || '')
      const out = []
      const re = /(\*\*[^*]+\*\*|`[^`]+`)/g
      let last = 0
      let m = null
      let k = 0
      while ((m = re.exec(s)) !== null) {
        if (m.index > last) out.push(s.slice(last, m.index))
        if (m[0].charCodeAt(0) === 42) out.push(React.createElement('strong', { key: k++ }, m[0].slice(2, -2)))
        else out.push(React.createElement('code', { key: k++, className: 'sleu-kb-inline-code' }, m[0].slice(1, -1)))
        last = m.index + m[0].length
      }
      if (last < s.length) out.push(s.slice(last))
      return out
    }

    function KbRefFold(props) {
      const [open, setOpen] = React.useState(false)
      return React.createElement('div', { className: 'sleu-kb-sec' },
        React.createElement('button', {
          type: 'button', className: 'sleu-kb-fold', 'aria-expanded': open ? 'true' : 'false',
          onClick: () => setOpen(!open),
        },
          React.createElement('span', { className: 'sleu-kb-fold-arrow', 'aria-hidden': 'true' }, open ? '▾' : '▸'),
          React.createElement('span', { className: 'sleu-kb-group-t' }, props.label)),
        open ? React.createElement('div', { className: 'sleu-kb-md', style: { marginTop: 8 } }, props.children) : null)
    }

    function KbRefContent(props) {
      const c = props.content
      if (!c || typeof c !== 'object') return null
      const isFact = c.claim !== undefined || c.evidence !== undefined
      const isFlow = Array.isArray(c.flow)
      const isTool = c.tool_name !== undefined || c.invocation !== undefined || c.commands !== undefined
      const TABLE_KEYS = ['errors', 'patterns', 'variables', 'matrix', 'side_effects']
      const tables = TABLE_KEYS.filter(k => Array.isArray(c[k]) && c[k].length
        && c[k].every(x => x === null || typeof x !== 'object' ? false : true))
      if (!isFact && !isFlow && !isTool && !tables.length) return null
      const list = (arr) => React.createElement('ul', { className: 'sleu-kb-diag' },
        arr.map((x, i) => React.createElement('li', { key: i }, kbMdLite(x))))
      const steps = isFlow ? c.flow.filter(x => x && typeof x === 'object') : []
      return React.createElement('div', null,
        isFact ? React.createElement(React.Fragment, null,
          c.claim ? React.createElement('div', { className: 'sleu-kb-sec' },
            React.createElement('div', { className: 'sleu-kb-sec-t' }, '结论'),
            React.createElement('div', { className: 'sleu-kb-md', style: { marginTop: 6, fontSize: 'var(--t-md)', lineHeight: 'var(--lh-prose)' } }, kbMdLite(c.claim))) : null,
          c.details ? React.createElement(KbRefFold, { label: '细节' }, kbMdLite(c.details)) : null,
          c.evidence ? React.createElement(KbRefFold, { label: '原文证据' }, kbMdLite(c.evidence)) : null)
          : null,
        isFlow ? React.createElement('div', { className: 'sleu-kb-sec' },
          React.createElement('div', { className: 'sleu-kb-sec-t' }, '排查步骤'),
          steps.map((s, i) => React.createElement('div', { key: i, style: { marginTop: 10 } },
            React.createElement('div', { style: { fontWeight: 700, fontSize: 'var(--t-sm)' } },
              'Step ' + (s.step != null ? s.step : i + 1) + ' · ' + kbMdLite(s.name || '')),
            s.action ? React.createElement('div', { style: { marginTop: 4, fontSize: 'var(--t-sm)', lineHeight: 'var(--lh-base)' } }, kbMdLite(s.action)) : null,
            s.check ? React.createElement(KbCopyPre, { text: s.check }) : null,
            s.when_to_use ? React.createElement('div', { className: 'sleu-kb-note', style: { marginTop: 4 } }, '适用：' + s.when_to_use) : null)))
          : null,
        tables.length ? React.createElement(React.Fragment, null,
          tables.map(k => React.createElement('div', { key: k, className: 'sleu-kb-sec' },
            React.createElement('div', { className: 'sleu-kb-sec-t' }, '族表 · ' + k),
            React.createElement('div', null, c[k].filter(x => x && typeof x === 'object').map((r, i) => {
              const keys = Object.keys(r)
              const headKey = keys.find(kk => kk !== undefined && String(r[kk]).length > 0) || keys[0]
              const head = headKey ? String(r[headKey]) : '#' + (i + 1)
              const rest = keys.filter(kk => kk !== headKey && r[kk] !== null && r[kk] !== undefined
                && !(Array.isArray(r[kk]) && !r[kk].length) && String(Array.isArray(r[kk]) ? r[kk].join(' / ') : r[kk]).length > 0)
              return React.createElement('div', { key: i, style: { marginTop: 10 } },
                React.createElement('div', { style: { fontWeight: 700, fontSize: 'var(--t-sm)' } },
                  React.createElement('code', { className: 'sleu-kb-inline-code' }, head)),
                React.createElement('div', { style: { marginTop: 4, fontSize: 'var(--t-sm)', lineHeight: 'var(--lh-base)' } },
                  rest.map(kk => React.createElement('div', { key: kk },
                    React.createElement('span', { style: { color: 'var(--dsw-alias-label-secondary)' } }, kk + '：'),
                    kbMdLite(Array.isArray(r[kk]) ? r[kk].join(' / ') : String(r[kk])))))
              )
            }))))) : null,
        isTool ? React.createElement(React.Fragment, null,
          c.tool_name ? React.createElement('div', { className: 'sleu-kb-sec' },
            React.createElement('div', { className: 'sleu-kb-sec-t' }, '工具'),
            React.createElement('div', { className: 'sleu-kb-md', style: { marginTop: 6, fontSize: 'var(--t-md)', lineHeight: 'var(--lh-prose)' } }, kbMdLite(c.tool_name))) : null,
          c.invocation ? React.createElement('div', { className: 'sleu-kb-sec' },
            React.createElement('div', { className: 'sleu-kb-sec-t' }, '使用场景'),
            React.createElement('div', { className: 'sleu-kb-md', style: { marginTop: 6, fontSize: 'var(--t-sm)', lineHeight: 'var(--lh-base)' } }, kbMdLite(c.invocation))) : null,
          c.commands && typeof c.commands === 'object' && !Array.isArray(c.commands) ? React.createElement('div', { className: 'sleu-kb-sec' },
            React.createElement('div', { className: 'sleu-kb-sec-t' }, '命令'),
            Object.keys(c.commands).map(k => React.createElement('div', { key: k, style: { marginTop: 8 } },
              React.createElement('div', { className: 'sleu-kb-sec-n' }, k),
              React.createElement(KbCopyPre, { text: String(c.commands[k]) })))) : null,
          Array.isArray(c.output_meaning) && c.output_meaning.length ? React.createElement('div', { className: 'sleu-kb-sec' },
            React.createElement('div', { className: 'sleu-kb-sec-t' }, '产物与含义'),
            list(c.output_meaning)) : null,
          Array.isArray(c.pitfalls) && c.pitfalls.length ? React.createElement('div', { className: 'sleu-kb-sec' },
            React.createElement('div', { className: 'sleu-kb-sec-t' }, '坑'),
            React.createElement('ul', { className: 'sleu-kb-diag' },
              c.pitfalls.map((x, i) => React.createElement('li', { key: i, style: { color: 'var(--c-amber)' } }, kbMdLite(x))))) : null,
          c.details ? React.createElement(KbRefFold, { label: '细节' }, kbMdLite(c.details)) : null)
          : null)
    }

    function KbRefEntryRow(props) {
      const e = props.entry
      return React.createElement('div', {
        className: 'sleu-kb-item', role: 'button', tabIndex: 0,
        onClick: props.onOpen,
        onKeyDown: (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); props.onOpen() } },
      },
        React.createElement('div', { className: 'sleu-kb-item-head' },
          React.createElement('span', { className: 'sleu-kb-item-id' }, e.id),
          React.createElement('span', { className: 'sleu-kb-item-score' },
            (props.dateKey === 'verified' && e.verified) ? e.verified : null),
          React.createElement('span', { className: 'sleu-kb-badge' }, e.type || '—')),
        e.title ? React.createElement('div', { className: 'sleu-kb-item-title' }, e.title) : null,
        e.summary ? React.createElement('div', { className: 'sleu-kb-item-title', style: { color: 'var(--dsw-alias-label-secondary)', fontSize: 'var(--t-sm)' } }, e.summary) : null,
        e.platforms && e.platforms.length
          ? React.createElement('div', { className: 'sleu-kb-badges' },
            e.platforms.map(p => React.createElement('span', { key: p, className: 'sleu-kb-badge' }, p)))
          : null,
      )
    }

    function KbRefEntriesView(props) {
      const sessionId = props && props.sessionId ? String(props.sessionId) : null
      const [data, setData] = React.useState(null)
      const [loading, setLoading] = React.useState(true)
      const [error, setError] = React.useState(null)
      const [page, setPage] = React.useState(1)
      const [type, setType] = React.useState('')
      const [platform, setPlatform] = React.useState('')
      const [searchInput, setSearchInput] = React.useState('')
      const [searchQ, setSearchQ] = React.useState('')
      const [sort, setSort] = React.useState('id')
      const [dir, setDir] = React.useState('asc')
      React.useEffect(() => {
        const t = setTimeout(() => { setSearchQ(String(searchInput || '').trim()); setPage(1) }, 250)
        return () => clearTimeout(t)
      }, [searchInput])
      const [seq] = React.useState(() => ({ n: 0 }))
      const load = React.useCallback(() => {
        const seqObj = (seq && typeof seq === 'object') ? seq : { n: 0 }
        const id = ++seqObj.n
        host.call('ascend-ref-list', { sessionId: sessionId, page: page, search: searchQ, type: type, platform: platform, sort: sort, order: dir })
          .then((payload) => {
            if (id !== seqObj.n) return
            setData(payload); setLoading(false); setError(null)
          })
          .catch((e) => {
            if (id !== seqObj.n) return
            setError(String((e && e.message) || e)); setLoading(false)
          })
      }, [sessionId, page, searchQ, type, platform, sort, dir, seq])
      React.useEffect(() => { load() }, [load])

      const [detail, setDetail] = React.useState(null)
      const [detailData, setDetailData] = React.useState(null)
      const [detailLoading, setDetailLoading] = React.useState(false)
      const [detailError, setDetailError] = React.useState(null)
      const [copied, setCopied] = React.useState(false)
      const [copiedReset, setCopiedReset] = React.useState(null)
      const openDetail = React.useCallback((file, id) => {
        setDetail({ file: file }); setDetailData(null); setDetailError(null); setDetailLoading(true)
        if (props.onDetailChange) props.onDetailChange({ kind: 'ref', file: file, id: id })
        host.call('ascend-ref-detail', { sessionId: sessionId, file: file, id: id })
          .then((payload) => {
            if (payload && payload.ok === true) { setDetailData(payload.entry); setDetailLoading(false) }
            else { setDetailError(String((payload && payload.message) || '读不到词条本体')); setDetailLoading(false) }
          })
          .catch((e) => { setDetailError(String((e && e.message) || e)); setDetailLoading(false) })
      }, [sessionId])
      const closeDetail = React.useCallback(() => {
        setDetail(null); setDetailData(null); setDetailError(null); setDetailLoading(false)
        if (props.onDetailChange) props.onDetailChange(null)
      }, [])
      // 返回语义：由跳转进来的详情，返回键回退跳转栈而不是回列表。
      const closeOrBack = React.useCallback(() => {
        if (props.jumpDepth > 0 && props.onJumpBack) props.onJumpBack()
        else closeDetail()
      }, [props.jumpDepth, props.onJumpBack, closeDetail])
      // 跳转落点：从案例分段（或相关词条链）跳过来时，挂载即打开目标词条详情。
      // 跳转只带 id 不带路径：ref-detail 端点会按 id 扫顶层目录兜底。
      const jumpTarget = props && props.jumpTarget
      React.useEffect(() => {
        if (jumpTarget && jumpTarget.kind === 'ref' && jumpTarget.id) {
          openDetail(jumpTarget.file || ('references/' + jumpTarget.id + '.yaml'), jumpTarget.id)
        }
      }, [jumpTarget && jumpTarget.n])
      const copyId = React.useCallback(() => {
        if (!detailData) return
        kbCopyText(detailData.id).then((ok) => {
          setCopied(!!ok)
          if (copiedReset) clearTimeout(copiedReset)
          setCopiedReset(setTimeout(() => setCopied(false), 2000))
        })
      }, [detailData, copiedReset])
      const openInEditor = React.useCallback((file) => {
        host.call('ascend-open-evidence', { sessionId: sessionId, path: file })
      }, [sessionId])

      const totalPages = data && data.total > 0 ? Math.ceil(data.total / (data.page_size || 50)) : 1
      const rows = data && Array.isArray(data.rows) ? data.rows : []

      if (detail) {
        const e = detailData
        return React.createElement('div', { className: 'sleu-kb-entries' },
          React.createElement('div', { className: 'sleu-kb-back' },
            React.createElement('button', { type: 'button', style: KB_BTN, onClick: closeOrBack },
              props.jumpDepth > 0 ? '← 返回上一层' : '← 返回列表')),
          detailLoading ? React.createElement('div', { style: { marginTop: 16 } },
            [0, 1, 2].map(i => React.createElement('div', { key: i, className: 'sleu-skel', style: { height: 18, marginBottom: 8 } })))
            : null,
          detailError && !detailLoading
            ? React.createElement('div', { className: 'sleu-kb-empty' },
              '词条本体读不到：' + detailError + '。索引行还在，点「← 返回列表」继续浏览。')
            : null,
          e ? React.createElement('div', null,
            React.createElement('div', { className: 'sleu-kb-item-head', style: { marginTop: 10 } },
              React.createElement('span', { className: 'sleu-kb-item-id', style: { fontSize: 'var(--t-md)' } }, e.id),
              React.createElement('div', { className: 'sleu-kb-badges', style: { marginTop: 0 } },
                React.createElement('button', { type: 'button', style: KB_BTN, onClick: copyId },
                  copied ? '已复制' : '复制 id'),
                React.createElement('button', { type: 'button', style: KB_BTN,
                  onClick: () => openInEditor(e.file) }, '打开文件')),
            ),
            e.title ? React.createElement('div', { className: 'sleu-kb-card-t', style: { marginTop: 6, lineHeight: 'var(--lh-base)' } }, e.title) : null,
            React.createElement('div', { className: 'sleu-kb-badges', style: { marginTop: 10 } },
              React.createElement('span', { className: 'sleu-kb-badge' }, e.type || '—'),
              e.status ? React.createElement('span', { className: 'sleu-kb-badge' }, e.status) : null,
              e.last_verified ? React.createElement('span', { className: 'sleu-kb-badge' }, '验证 ' + e.last_verified) : null,
              (e.platforms || []).map(p => React.createElement('span', { key: p, className: 'sleu-kb-badge' }, p))),
            e.summary ? React.createElement('div', { className: 'sleu-kb-sec' },
              React.createElement('div', { className: 'sleu-kb-sec-t' }, '摘要'),
              React.createElement('div', { style: { marginTop: 6, fontSize: 'var(--t-md)', lineHeight: 'var(--lh-prose)', color: 'var(--dsw-alias-label-primary)' } }, e.summary)) : null,
            React.createElement(KbRefContent, { content: e.content }),
            (e.frameworks || []).length ? React.createElement('div', { className: 'sleu-kb-sec' },
              React.createElement('div', { className: 'sleu-kb-sec-t' }, '关联框架 / 工具'),
              React.createElement('div', { className: 'sleu-kb-badges', style: { marginTop: 8 } },
                e.frameworks.map(f => React.createElement('span', { key: f, className: 'sleu-kb-badge' }, f)))) : null,
            (e.sources || []).length ? React.createElement('div', { className: 'sleu-kb-sec' },
              React.createElement('div', { className: 'sleu-kb-sec-t' }, '来源'),
              React.createElement('ul', { className: 'sleu-kb-diag' },
                e.sources.map((s, i) => React.createElement('li', { key: i },
                  (s.type || '来源') + (s.verification ? '（' + s.verification + '）' : '')
                  + (s.fetched_at ? ' · ' + s.fetched_at : '')
                  + (s.url ? '：' : '') + (s.url || '')))))
              : null,
            (e.related_references || []).length ? React.createElement('div', { className: 'sleu-kb-sec' },
              React.createElement('div', { className: 'sleu-kb-sec-t' }, '相关词条'),
              React.createElement('div', { className: 'sleu-kb-badges', style: { marginTop: 8 } },
                e.related_references.map(rr => React.createElement('button', {
                  key: rr, type: 'button', className: 'sleu-kb-chip sleu-mono',
                  onClick: () => { if (props.onJumpRef) props.onJumpRef(rr) },
                }, rr)))) : null,
            // 来源案例：methodology 等词条记着它是从哪些 case 提炼的，可点回案例详情。
            (e.sources || []).some(s => s.cases && s.cases.length) ? React.createElement('div', { className: 'sleu-kb-sec' },
              React.createElement('div', { className: 'sleu-kb-sec-t' }, '来源案例'),
              React.createElement('div', { className: 'sleu-kb-badges', style: { marginTop: 8 } },
                e.sources.filter(s => s.cases && s.cases.length)
                  .flatMap(s => s.cases)
                  .map((cid, i) => React.createElement('button', {
                    key: cid + '-' + i, type: 'button', className: 'sleu-kb-chip sleu-mono',
                    onClick: () => { if (props.onJumpCase) props.onJumpCase(cid) },
                  }, cid)))) : null,
            React.createElement('div', { className: 'sleu-kb-meta' },
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '类型'),
                React.createElement('div', { className: 'sleu-kb-meta-v' }, e.type || '—')),
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '状态'),
                React.createElement('div', { className: 'sleu-kb-meta-v' }, e.status || '—')),
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '最后验证'),
                React.createElement('div', { className: 'sleu-kb-meta-v' }, e.last_verified || '—')),
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '文件路径'),
                React.createElement('div', { className: 'sleu-kb-meta-v sleu-mono' }, e.file))))
            : null,
        )
      }

      return React.createElement('div', { className: 'sleu-kb-entries' },
        React.createElement('div', { className: 'sleu-kb-search' },
          React.createElement('span', { 'aria-hidden': 'true', style: { color: 'var(--dsw-alias-label-secondary)' } }, '⌕'),
          React.createElement('input', {
            type: 'search', placeholder: '搜索 id / 标题 / 摘要', value: searchInput,
            'aria-label': '搜索先验知识条目',
            onChange: (ev) => setSearchInput(ev.target.value),
          })),
        React.createElement('div', { className: 'sleu-kb-chips' },
          React.createElement('span', { className: 'sleu-kb-chips-label' }, '类型'),
          React.createElement('button', { type: 'button', className: 'sleu-kb-chip', 'data-on': type === '' ? '1' : '0',
            onClick: () => { setType(''); setPage(1) } }, '全部'),
          (data && Array.isArray(data.types) ? data.types : []).map(t =>
            React.createElement('button', { key: t.name, type: 'button', className: 'sleu-kb-chip', 'data-on': type === t.name ? '1' : '0',
              onClick: () => { setType(t.name); setPage(1) } },
              t.name, React.createElement('span', { className: 'sleu-kb-seg-count' }, t.count)))),
        React.createElement('div', { className: 'sleu-kb-chips' },
          React.createElement('span', { className: 'sleu-kb-chips-label' }, '平台'),
          React.createElement('button', { type: 'button', className: 'sleu-kb-chip', 'data-on': platform === '' ? '1' : '0',
            onClick: () => { setPlatform(''); setPage(1) } }, '全部平台'),
          (data && Array.isArray(data.platforms) ? data.platforms : []).map(p =>
            React.createElement('button', { key: p.name, type: 'button', className: 'sleu-kb-chip', 'data-on': platform === p.name ? '1' : '0',
              onClick: () => { setPlatform(p.name); setPage(1) } },
              p.name, React.createElement('span', { className: 'sleu-kb-seg-count' }, p.count)))),
        error && !loading
          ? React.createElement('div', { className: 'sleu-kb-banner is-err', role: 'status' },
            React.createElement('span', { className: 'sleu-kb-bdot', 'aria-hidden': 'true' }),
            React.createElement('div', { className: 'sleu-kb-bmain' },
              React.createElement('div', null, '先验知识读不到：' + error),
              React.createElement('div', { className: 'sleu-kb-bhint' }, '先跑 python3 scripts/build_ref_summary_index.py 生成索引，再刷新本页。')))
          : null,
        loading && !data
          ? React.createElement('div', { style: { marginTop: 16 } },
            [0, 1, 2].map(i => React.createElement('div', { key: i, className: 'sleu-skel', style: { height: 72, marginBottom: 10 } })))
          : null,
        data && data.ok === false
          ? React.createElement('div', { className: 'sleu-kb-empty' }, '先验知识读不到：' + String(data.message || '') + (data.hint ? '。' + data.hint + '。' : ''))
          : null,
        data && data.ok !== false
          ? React.createElement(React.Fragment, null,
            React.createElement('div', { className: 'sleu-kb-group' },
              React.createElement('span', { className: 'sleu-kb-group-t' }, '全部词条'),
              React.createElement('div', { className: 'sleu-kb-sortctl' },
                React.createElement('select', { className: 'sleu-kb-select', style: { minWidth: 0, appearance: 'auto' },
                  'aria-label': '排序方式', value: sort,
                  onChange: (ev) => {
                    const k = ev.target.value
                    setSort(k); setDir(k === 'verified' ? 'desc' : 'asc'); setPage(1)
                  } },
                  React.createElement('option', { value: 'id' }, 'id'),
                  React.createElement('option', { value: 'verified' }, '验证时间')),
                React.createElement('button', {
                  type: 'button', className: 'sleu-kb-chip', 'aria-label': '排序方向',
                  title: dir === 'desc' ? '倒序（点击切换为顺序）' : '顺序（点击切换为倒序）',
                  onClick: () => { setDir(dir === 'desc' ? 'asc' : 'desc'); setPage(1) },
                }, dir === 'desc' ? '↓ 倒序' : '↑ 顺序'),
                React.createElement('span', { className: 'sleu-kb-group-n' },
                  (data.total === data.count ? data.count + ' 条' : data.total + ' 条 / 全库 ' + data.count + ' 条')))),
            rows.map(e => React.createElement(KbRefEntryRow, { key: e.id, entry: e, dateKey: sort === 'verified' ? 'verified' : '',
              onOpen: () => openDetail(e.file || ('references/' + (e.type || '') + 's/' + e.id + '.yaml'), e.id.split('#')[0]) })),
            rows.length === 0
              ? React.createElement('div', { className: 'sleu-kb-empty' }, '没有命中的词条。换个搜索词，或清掉筛选 chips。')
              : null,
            React.createElement('div', { className: 'sleu-kb-pager' },
              React.createElement('button', { type: 'button', style: KB_BTN, disabled: page <= 1 || loading,
                onClick: () => setPage(page - 1) }, '上一页'),
              React.createElement('span', { className: 'sleu-kb-pager-n' }, page + ' / ' + totalPages),
              React.createElement('button', { type: 'button', style: KB_BTN, disabled: page >= totalPages || loading,
                onClick: () => setPage(page + 1) }, '下一页'),
              React.createElement('span', { className: 'sleu-kb-pager-n' }, (data.page_size || 50) + ' 条/页')))
          : null,
      )
    }

    function KbKnowledgeView(props) {
      const [seg, setSeg] = React.useState('sync')
      const [count, setCount] = React.useState(null)
      const [refCount, setRefCount] = React.useState(null)
      // 跨分段跳转栈：每一层记「从哪个分段跳的 + 当时打开的详情」。「← 返回上一层」
      // 逐层回退并恢复当时的详情；不持久化（切走即清）。
      const [navStack, setNavStack] = React.useState([])
      // 当前详情镜像：跳转时压栈要用（各视图经 onDetailChange 上报）。
      const [cur, setCur] = React.useState(null)
      // 跳转指令：n 变化让目标视图重新打开详情。
      const [jumpTarget, setJumpTarget] = React.useState(null)
      const jumpSeq = React.useState(() => ({ n: 0 }))[0]
      const pushAndJump = React.useCallback((kind, id, file) => {
        setNavStack(s => [...s, { seg: seg, cur: cur }])
        setJumpTarget({ kind: kind, id: id, file: file, n: ++jumpSeq.n })
        setSeg(kind === 'case' ? 'cases' : 'refs')
      }, [seg, cur, jumpSeq])
      const onJumpRef = React.useCallback((refId) => { pushAndJump('ref', refId, null) }, [pushAndJump])
      const onJumpCase = React.useCallback((caseId) => { pushAndJump('case', caseId, null) }, [pushAndJump])
      const onJumpBack = React.useCallback(() => {
        setNavStack(s => {
          if (!s.length) return s
          const prev = s[s.length - 1]
          setJumpTarget({ kind: prev.cur ? prev.cur.kind : (prev.seg === 'cases' ? 'case' : 'ref'),
            id: prev.cur ? prev.cur.id : null, file: prev.cur ? prev.cur.file : null, n: ++jumpSeq.n })
          setSeg(prev.seg)
          return s.slice(0, -1)
        })
      }, [jumpSeq])
      const onDetailChange = React.useCallback((d) => { setCur(d) }, [])
      // 分段计数懒取：第一次切到对应分段才问 host，切分段不连发两条 RPC。
      React.useEffect(() => {
        const sid = props && props.sessionId ? String(props.sessionId) : null
        if (seg === 'cases' && count === null) {
          host.call('ascend-kb-entries-list', { sessionId: sid, page: 1 })
            .then((payload) => { if (payload && payload.ok === true) setCount(payload.count) })
            .catch(() => { /* 总数拿不到就不显示，分段文字照常 */ })
        }
        if (seg === 'refs' && refCount === null) {
          host.call('ascend-ref-list', { sessionId: sid, page: 1 })
            .then((payload) => { if (payload && payload.ok === true) setRefCount(payload.count) })
            .catch(() => { /* 同上 */ })
        }
      }, [seg, count, refCount, props])
      return React.createElement('div', null,
        React.createElement('div', { className: 'sleu-kb-seg', role: 'tablist', 'aria-label': '知识库分段' },
          React.createElement('button', { type: 'button', role: 'tab', 'aria-selected': seg === 'sync' ? 'true' : 'false',
            'data-on': seg === 'sync' ? '1' : '0', onClick: () => setSeg('sync') }, '同步设置'),
          React.createElement('button', { type: 'button', role: 'tab', 'aria-selected': seg === 'cases' ? 'true' : 'false',
            'data-on': seg === 'cases' ? '1' : '0', onClick: () => setSeg('cases') },
            '案例', count !== null ? React.createElement('span', { className: 'sleu-kb-seg-count' }, count) : null),
          React.createElement('button', { type: 'button', role: 'tab', 'aria-selected': seg === 'refs' ? 'true' : 'false',
            'data-on': seg === 'refs' ? '1' : '0', onClick: () => setSeg('refs') },
            '先验知识', refCount !== null ? React.createElement('span', { className: 'sleu-kb-seg-count' }, refCount) : null)),
        seg === 'sync'
          ? React.createElement(KnowledgeView, props)
          : (seg === 'cases'
            ? React.createElement(KbEntriesView, Object.assign({}, props, {
              jumpTarget: jumpTarget && jumpTarget.kind === 'case' ? jumpTarget : null,
              jumpDepth: navStack.length, onJumpBack: onJumpBack,
              onJumpRef: onJumpRef, onDetailChange: onDetailChange,
            }))
            : React.createElement(KbRefEntriesView, Object.assign({}, props, {
              jumpTarget: jumpTarget && jumpTarget.kind === 'ref' ? jumpTarget : null,
              jumpDepth: navStack.length, onJumpBack: onJumpBack,
              onJumpRef: onJumpRef, onJumpCase: onJumpCase, onDetailChange: onDetailChange,
            }))))
    }

    SLEUTH_VIEWS.knowledge = (props) => React.createElement(KbKnowledgeView, props)

    function ConsolePage(props) {
      const requested = props && VIEWS.some(item => item.id === props.view) ? props.view : VIEWS[0].id
      const [active, setActive] = React.useState(requested)
      const view = SLEUTH_VIEWS[active]
      return React.createElement('div', { className: 'sleu-console' },
        React.createElement('div', { className: 'sleu-console-inner' },
          React.createElement('div', { className: 'sleu-console-head' },
            React.createElement('div', null,
              React.createElement('div', { className: 'sleu-console-title' }, PANEL_LABEL),
              React.createElement('div', { className: 'sleu-console-sub' }, '知识库同步 · 全库读数与判据判决 · 自演进 · 自动收尾'),
            ),
          ),
          React.createElement('div', { className: 'sleu-console-tabs', role: 'tablist' },
            VIEWS.map(item => React.createElement('button', {
              key: item.id,
              type: 'button',
              role: 'tab',
              'aria-selected': active === item.id ? 'true' : 'false',
              'data-on': active === item.id ? '1' : '0',
              className: 'sleu-console-tab',
              onClick: () => setActive(item.id),
            }, item.label)),
          ),
          React.createElement('div', { className: 'sleu-console-body' },
            view
              ? React.createElement(view, { sessionId: props && props.sessionId })
              : React.createElement('div', { className: 'sleu-console-empty' },
                '这个子页没接上：面板源码没登记视图（重装常驻包或重启 DSH Desktop）。'),
          ),
        ),
      )
    }

    const disposers = []
    disposers.push(slots.inject('main', () => slots.register({
      name: 'main',
      key: PANEL_ID,
    }, ConsolePage)))
    disposers.push(slots.inject('sidebar.panellist', () => slots.register({
      name: 'sidebar.panellist',
      id: PANEL_ID,
      order: 30,
      label: PANEL_LABEL,
    }, ConsoleIcon)))

    if (cssDisposer !== undefined && cssDisposer !== null) disposers.push(cssDisposer)

    return () => {
      for (const dispose of disposers) {
        try {
          if (typeof dispose === 'function') dispose()
        } catch (e) { /* 一个卸载失败不阻塞其余 */ }
      }
    }
  },
}
// ---- 原文结束 ----
        })()
      },
    },
    {
      id: 'sleuth-settings',
      build(host, styles) {
        return (function () {
// ---- dsh-plugins/sleuth-console/settings-client.js (sha256:086ca2c4a631) 原文开始 ----
// sleuth-console/settings-client.js —— 统一设置页「Ascend Sleuth」（client-only，拼进 dsh-sleuth-panels）
//
// 一屏能力列表，不再用页签：每个能力一行（名字、一句话作用、状态），点开原地展开
// 它的配置，一次只展开一项；收起只是隐藏，不卸载。能力内容由各自插件注册到本页
// 声明的子 slot。已知能力始终列出：插件未装或未加载时保留行，说明状态与补装办法，
// 但不渲染配置面板。子插件在聚合页缺失时仍会注册自己的 settings.section 兜底，
// 看到本页声明的子 slot 后再撤销兜底。
return {
  apply(ctx) {
    const slots = ctx.slots || (typeof ctx.get === 'function' ? ctx.get('slots') : undefined)
    if (slots === undefined || slots === null) return

    const h = React.createElement
    const styleHost = typeof styles !== 'undefined' && styles !== null ? styles : (typeof ctx.get === 'function' ? ctx.get('styles') : undefined)
    const hostCall = typeof host !== 'undefined' && host !== null && typeof host.call === 'function' ? host : null
    const SETTINGS_ID = 'ascend-sleuth-settings'
    const CHILD_VLLM = 'ascend-sleuth.settings.vllm-kb'
    const CHILD_ASYNC_TRACE = 'ascend-sleuth.settings.async-trace'
    const OPEN_STORAGE_KEY = 'ascend-sleuth.settings.open-capability'
    const KNOWLEDGE_GUIDE = '左侧栏「Ascend Sleuth」→「知识库」→「DSH 插件」'
    const MANUAL_CMD = 'python3 scripts/install.py --no-update --no-doctor'
    const CAPS = [
      {
        id: 'vllm-kb',
        key: CHILD_VLLM,
        pkg: 'dsh-sleuth-vllm-kb',
        label: 'vllm-kb',
        desc: '外部只读知识库：按版本查源码、修复链、手册原文、截图转文字',
      },
      {
        id: 'async-trace',
        key: CHILD_ASYNC_TRACE,
        pkg: 'dsh-sleuth-trace-offload',
        label: 'Async Trace',
        desc: '诊断报告异步生成：主代理只记当场判断，后台生成诊断 Trace 与报告',
      },
    ]

    const CSS = `
      .sse-root{max-width:920px;padding:8px 0 32px;color:var(--dsw-alias-label-primary,#1f2328);
        font-family:var(--dsw-font-family,var(--font-sans,-apple-system,BlinkMacSystemFont,"PingFang SC","Segoe UI",sans-serif))}
      .sse-title{font-size:18px;line-height:28px;font-weight:500;letter-spacing:.1px}
      .sse-sub{margin-top:2px;font-size:13px;line-height:22px;color:var(--dsw-alias-label-secondary,#57606a)}
      .sse-notice{display:flex;align-items:flex-start;justify-content:space-between;gap:14px;margin-top:14px;
        padding:12px 14px;border:1px solid var(--dsw-alias-border-l4,rgba(0,0,0,.16));border-radius:14px;
        background:var(--dsw-alias-bg-layer-2,#fff);font-size:12.5px;line-height:1.65}
      .sse-notice[data-tone="warn"]{border-color:color-mix(in srgb,#9a6700 32%,transparent);
        background:color-mix(in srgb,#9a6700 6%,var(--dsw-alias-bg-layer-2,#fff))}
      .sse-notice[data-tone="ok"]{border-color:color-mix(in srgb,#1a7f37 28%,transparent);
        background:color-mix(in srgb,#1a7f37 5%,var(--dsw-alias-bg-layer-2,#fff))}
      .sse-notice-main{min-width:0;flex:1}
      .sse-notice-title{font-size:13px;font-weight:600}
      .sse-notice-text{margin-top:2px;color:var(--dsw-alias-label-secondary,#57606a)}
      .sse-notice-note{margin-top:5px;color:var(--dsw-alias-label-secondary,#57606a)}
      .sse-notice-note[data-tone="ok"]{color:#1a7f37}
      .sse-notice-note[data-tone="warn"]{color:#9a6700}
      .sse-notice-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap;flex:none}
      .sse-btn{box-sizing:border-box;height:30px;padding:0 11px;border:1px solid var(--dsw-alias-border-l4,rgba(0,0,0,.16));
        border-radius:8px;background:transparent;color:inherit;font:inherit;font-size:12px;cursor:pointer}
      .sse-btn:hover:not(:disabled){background:var(--dsw-alias-interactive-bg-hover,rgba(38,49,72,.06))}
      .sse-btn:disabled{opacity:.55;cursor:default}
      .sse-btn-primary{border-color:transparent;background:var(--dsw-alias-brand-primary,#0969da);color:#fff}
      .sse-btn-primary:hover:not(:disabled){background:color-mix(in srgb,var(--dsw-alias-brand-primary,#0969da) 88%,#000)}
      .sse-list{display:flex;flex-direction:column;gap:10px;margin-top:18px}
      .sse-cap{border:0.5px solid var(--dsw-alias-border-l4,rgba(0,0,0,.16));
        border-radius:var(--dsw-radius-xl,20px);
        background:var(--dsw-alias-settings-card-fill,var(--dsw-alias-bg-layer-2,#fff));
        box-shadow:0 1px 2px rgba(15,17,21,.02);overflow:hidden;
        transition:border-color .16s ease,box-shadow .16s ease}
      .sse-cap[data-open="true"]{border-color:color-mix(in srgb,var(--dsw-alias-label-primary,#1f2328) 24%,transparent);
        box-shadow:0 2px 10px rgba(15,17,21,.05)}
      .sse-cap-head{display:flex;align-items:flex-start;gap:10px;width:100%;box-sizing:border-box;margin:0;
        padding:14px 12px 14px 18px;border:0;background:transparent;color:inherit;font:inherit;text-align:left;cursor:pointer}
      .sse-cap[data-missing="true"] .sse-cap-head{cursor:default}
      .sse-cap-head:focus-visible{outline:none;box-shadow:inset 0 0 0 3px color-mix(in srgb,var(--acc-blue,var(--dsw-alias-brand-primary,#0969da)) 22%,transparent)}
      .sse-cap-main{flex:1;min-width:0}
      .sse-cap-titleline{display:flex;align-items:center;flex-wrap:wrap;gap:8px;min-height:22px}
      .sse-cap-name{font-size:14px;line-height:22px;font-weight:600;letter-spacing:.1px}
      .sse-desc{display:block;margin-top:3px;font-size:12.5px;line-height:20px;color:var(--dsw-alias-label-secondary,#57606a)}
      .sse-chev{flex:none;display:inline-flex;align-items:center;justify-content:center;width:28px;height:28px;
        margin-top:-3px;border-radius:8px;color:var(--dsw-alias-label-tertiary,#7a828c);
        transition:background-color .16s ease,color .16s ease}
      .sse-cap-head:hover .sse-chev{background:var(--dsw-alias-interactive-bg-hover,rgba(38,49,72,.06));
        color:var(--dsw-alias-label-primary,#1f2328)}
      .sse-chev svg{display:block;transition:transform .18s ease}
      .sse-cap[data-open="true"] .sse-chev svg{transform:rotate(180deg)}
      .sse-badge{display:inline-flex;align-items:center;gap:6px;height:22px;padding:0 9px;box-sizing:border-box;
        border:1px solid transparent;border-radius:999px;font-size:11.5px;line-height:20px;font-weight:500;white-space:nowrap}
      .sse-dot{width:6px;height:6px;border-radius:50%;background:currentColor;flex:none}
      .sse-badge[data-tone="ok"]{color:#1a7f37;border-color:color-mix(in srgb,#1a7f37 28%,transparent);
        background:color-mix(in srgb,#1a7f37 8%,transparent)}
      .sse-badge[data-tone="off"]{color:var(--dsw-alias-label-secondary,#57606a);
        border-color:color-mix(in srgb,var(--dsw-alias-label-secondary,#57606a) 22%,transparent);
        background:color-mix(in srgb,var(--dsw-alias-label-secondary,#57606a) 6%,transparent)}
      .sse-badge[data-tone="off"] .sse-dot{background:var(--dsw-static-neutral-bluish-500,#979da6)}
      .sse-badge[data-tone="warn"]{color:#9a6700;border-color:color-mix(in srgb,#9a6700 28%,transparent);
        background:color-mix(in srgb,#9a6700 8%,transparent)}
      .sse-cap-body{padding:0 16px 2px}
      .sse-cap[data-open="false"] .sse-cap-body{display:none}
      .sse-cap-body .to-head,.sse-cap-body .vk-head{display:none}
      .sse-cap-body .to-root,.sse-cap-body .vk-root{max-width:none;padding-top:0}
      .sse-cap-body .to-root>.to-card:first-of-type{margin-top:0}
      .sse-missing{margin:0 0 14px;padding:11px 13px;border:1px dashed var(--dsw-alias-border-l4,rgba(0,0,0,.16));
        border-radius:10px;font-size:12.5px;line-height:1.7;color:var(--dsw-alias-label-secondary,#57606a)}
      .sse-missing strong{display:block;margin-bottom:2px;color:var(--dsw-alias-label-primary,#1f2328);font-weight:600}
      .sse-missing code{font-family:var(--dsw-font-family-mono,ui-monospace,SFMono-Regular,Consolas,monospace);font-size:12px}
      .sse-empty{margin-top:18px;padding:20px 22px;border:1px dashed var(--dsw-alias-border-l4,rgba(0,0,0,.16));
        border-radius:var(--dsw-radius-xl,20px);color:var(--dsw-alias-label-secondary,#57606a);font-size:13px;line-height:1.7}
      .sse-empty strong{display:block;margin-bottom:4px;color:var(--dsw-alias-label-primary,#1f2328);font-size:14px;font-weight:600}
    `

    let cssDisposer = null
    if (styleHost && typeof styleHost.insert === 'function') {
      try { cssDisposer = styleHost.insert(CSS) } catch (e) { cssDisposer = null }
    }

    const childEntries = (key) => {
      try { return slots.entries(key) } catch (e) { return [] }
    }
    const readAvailability = () => {
      const out = {}
      for (const cap of CAPS) out[cap.id] = childEntries(cap.key).length > 0
      return out
    }
    const availableIds = (available) => CAPS.filter((cap) => available[cap.id]).map((cap) => cap.id)
    const readSavedOpen = () => {
      try {
        if (typeof localStorage === 'undefined' || localStorage === null) return ''
        return localStorage.getItem(OPEN_STORAGE_KEY) || ''
      } catch (e) { return '' }
    }
    const writeSavedOpen = (id) => {
      try {
        if (typeof localStorage === 'undefined' || localStorage === null) return
        if (id) localStorage.setItem(OPEN_STORAGE_KEY, id)
        else localStorage.removeItem(OPEN_STORAGE_KEY)
      } catch (e) { /* 存不了展开记忆时仍可用，只是下次不恢复 */ }
    }

    function SettingsPage(props) {
      const renderSlot = props && props.renderSlot
      const [available, setAvailable] = React.useState(readAvailability)
      const [statuses, setStatuses] = React.useState({})
      const [active, setActive] = React.useState(() => {
        const a = readAvailability()
        const ids = availableIds(a)
        const saved = readSavedOpen()
        if (saved && a[saved]) return saved
        return ids.length === 1 ? ids[0] : null
      })
      const [pluginQuery, setPluginQuery] = React.useState(() => hostCall === null
        ? { phase: 'unknown', data: null, error: '插件状态端点不可用' }
        : { phase: 'loading', data: null, error: '' })
      const [pluginBusy, setPluginBusy] = React.useState(false)
      const [pluginNote, setPluginNote] = React.useState(null)
      const pluginSeq = React.useState(() => ({ n: 0 }))[0]

      const loadPlugins = () => {
        if (hostCall === null) return null
        const id = ++pluginSeq.n
        return hostCall.call('ascend-plugins-status', {})
          .then((r) => {
            if (id !== pluginSeq.n) return null
            if (r && r.ok === true && typeof r.state === 'string') {
              setPluginQuery({ phase: 'ok', data: r, error: '' })
            } else {
              setPluginQuery({
                phase: 'unknown', data: null,
                error: String((r && (r.message || r.error)) || '插件状态查询返回失败'),
              })
            }
            return r
          })
          .catch((e) => {
            if (id !== pluginSeq.n) return null
            setPluginQuery({ phase: 'unknown', data: null, error: String((e && e.message) || e) })
            return null
          })
      }

      React.useEffect(() => {
        loadPlugins()
        return () => { pluginSeq.n += 1 }
      }, [])

      React.useEffect(() => {
        let alive = true
        const refresh = () => {
          if (!alive) return
          const next = readAvailability()
          setAvailable((prev) => {
            const same = CAPS.every((cap) => Boolean(prev[cap.id]) === Boolean(next[cap.id]))
            return same ? prev : next
          })
        }
        const offs = []
        for (const cap of CAPS) {
          try {
            const off = slots.subscribe(cap.key, refresh)
            if (typeof off === 'function') offs.push(off)
          } catch (e) { /* 旧客户端没有 subscribe 时仍按首屏读取 */ }
        }
        refresh()
        return () => {
          alive = false
          for (const off of offs) { try { off() } catch (e) {} }
        }
      }, [])

      const availabilityKey = CAPS.map((cap) => (available[cap.id] ? '1' : '0')).join('')

      // 首屏、插件晚装或卸载时：当前展开项不可用就回到唯一可用项，否则全部收起。
      // 用户手动收起单项不改变 availabilityKey，不会被这里重新展开。
      React.useEffect(() => {
        const ids = availableIds(available)
        setActive((prev) => {
          if (prev !== null && ids.indexOf(prev) >= 0) return prev
          return ids.length === 1 ? ids[0] : null
        })
        setStatuses((prev) => {
          let changed = false
          const next = {}
          for (const cap of CAPS) {
            if (available[cap.id] && prev[cap.id]) next[cap.id] = prev[cap.id]
            else if (prev[cap.id]) changed = true
          }
          return changed ? next : prev
        })
      }, [availabilityKey])

      const reportStatus = (id, next) => {
        let normalized = null
        if (next && typeof next.label === 'string' && next.label !== '') {
          const tone = next.tone === 'ok' || next.tone === 'warn' ? next.tone : 'off'
          normalized = { tone, label: next.label }
        }
        setStatuses((prev) => {
          const cur = prev[id] || null
          if (cur === null && normalized === null) return prev
          if (cur !== null && normalized !== null && cur.tone === normalized.tone && cur.label === normalized.label) return prev
          const out = Object.assign({}, prev)
          if (normalized === null) delete out[id]
          else out[id] = normalized
          return out
        })
      }

      const toggle = (id) => {
        const willOpen = active !== id
        const next = willOpen ? id : null
        setActive(next)
        writeSavedOpen(next)
      }

      const applyPlugins = () => {
        if (hostCall === null || pluginBusy) return
        setPluginBusy(true)
        setPluginNote(null)
        hostCall.call('ascend-plugins-apply', {})
          .then((r) => {
            setPluginBusy(false)
            if (!r || r.ok !== true) {
              setPluginNote({
                tone: 'warn',
                text: '安装/更新失败：' + String((r && (r.message || r.error)) || '插件安装端点返回失败')
                  + '。也可以在终端执行 ' + MANUAL_CMD + '。',
              })
              return
            }
            if (r.status && typeof r.status === 'object' && typeof r.status.state === 'string') {
              setPluginQuery({ phase: 'ok', data: r.status, error: '' })
            } else {
              loadPlugins()
            }
            const restart = r.restart && typeof r.restart === 'object' ? r.restart : null
            let text = String(r.message || '')
            if (restart && restart.message) text += (text ? ' ' : '') + String(restart.message)
            if (!text) text = '插件状态已更新。'
            const needsAttention = r.state === 'partial' || r.state === 'no-channel'
              || r.state === 'no-node' || r.state === 'no-dsh' || r.state === 'status-failed'
              || !!(restart && Array.isArray(restart.need_restart) && restart.need_restart.length > 0)
            setPluginNote({ tone: needsAttention ? 'warn' : 'ok', text })
          })
          .catch((e) => {
            setPluginBusy(false)
            setPluginNote({
              tone: 'warn',
              text: '安装/更新失败：调用不到插件端点（' + String((e && e.message) || e) + '）。',
            })
          })
      }

      const unknownCap = (detail) => ({
        kind: 'unknown', label: '状态未知', tone: 'warn',
        hint: '读不到插件安装状态。请到' + KNOWLEDGE_GUIDE + '查看并安装/更新，或在终端执行 '
          + MANUAL_CMD + '。' + (detail ? '（' + detail + '）' : ''),
      })

      const classifyCap = (cap) => {
        if (available[cap.id]) return { kind: 'ready', label: '', tone: '', hint: '' }
        if (pluginQuery.phase === 'loading') {
          return { kind: 'checking', label: '正在检查', tone: 'off', hint: '正在检查插件安装状态……' }
        }
        if (pluginQuery.phase !== 'ok' || !pluginQuery.data || pluginQuery.data.state !== 'ok') {
          const detail = pluginQuery.error || (pluginQuery.data && pluginQuery.data.reason) || ''
          return unknownCap(detail)
        }
        const data = pluginQuery.data
        const pkg = (Array.isArray(data.packages) ? data.packages : []).filter((p) => p && p.name === cap.pkg)[0]
        if (!pkg) return unknownCap('')
        const pendingRestart = !!(data.restart_pending && data.restart_pending.active === true
          && Array.isArray(data.restart_pending.packages)
          && data.restart_pending.packages.indexOf(cap.pkg) >= 0)
        if (pkg.state === 'install') {
          return {
            kind: 'missing', label: '未安装', tone: 'warn',
            hint: '这个插件还没安装。请点本页上方的「安装/更新 DSH 插件」，或到' + KNOWLEDGE_GUIDE
              + '里补装。装好后刷新页面；必要时完全退出并重开 DSH Desktop。',
          }
        }
        if (pkg.state === 'sync') {
          return {
            kind: 'outdated', label: '版本落后', tone: 'warn',
            hint: '插件版本落后。请点本页上方的「安装/更新 DSH 插件」，或到' + KNOWLEDGE_GUIDE
              + '里更新；更新后可能需要重启 DSH Desktop。',
          }
        }
        if (pkg.state === 'enable') {
          return {
            kind: 'pending', label: '已安装 · 待启用', tone: 'warn',
            hint: '插件已登记但还没启用。请点本页上方的「安装/更新 DSH 插件」补齐登记，完成后刷新页面。',
          }
        }
        if (pkg.state === 'keep') {
          if (pendingRestart) {
            return {
              kind: 'restart', label: '已安装 · 待重启', tone: 'warn',
              hint: '插件已安装，等待重启后加载。完全退出并重开 DSH Desktop。',
            }
          }
          return {
            kind: 'not-loaded', label: '已安装 · 未加载', tone: 'warn',
            hint: '插件已安装，但当前设置页还没加载到它。先刷新页面；仍不出现就完全退出并重开 DSH Desktop。',
          }
        }
        if (pkg.state === 'blocked') {
          return {
            kind: 'unknown', label: '状态未知', tone: 'warn',
            hint: '无法自动确认安装状态' + (pkg.reason ? '：' + pkg.reason : '')
              + '。请到' + KNOWLEDGE_GUIDE + '查看并处理。',
          }
        }
        return unknownCap('')
      }

      const head = h('div', null,
        h('div', { className: 'sse-title' }, 'Ascend Sleuth'),
        h('div', { className: 'sse-sub' }, '统一管理外部知识服务与异步诊断记录'),
      )

      const capStates = {}
      for (const cap of CAPS) capStates[cap.id] = classifyCap(cap)
      const missingCaps = CAPS.filter((cap) => !available[cap.id])
      const pluginOk = pluginQuery.phase === 'ok' && !!pluginQuery.data && pluginQuery.data.state === 'ok'
      const pluginPendingCount = pluginOk ? Number(pluginQuery.data.pending_count || 0) : 0
      const pluginCanApply = pluginOk && pluginQuery.data.can_apply === true && hostCall !== null

      let notice = null
      if (pluginPendingCount > 0) {
        let text = String(pluginQuery.data.summary || ('还有 ' + pluginPendingCount + ' 个默认 DSH 插件待安装或更新'))
          + '。补装并刷新或重开后，对应能力才可配置。'
        if (!pluginCanApply && pluginQuery.data.apply_block_reason) {
          text += String(pluginQuery.data.apply_block_reason) + '。'
        }
        if (!pluginCanApply) text += ' 也可以在终端执行 ' + MANUAL_CMD + '。'
        notice = { tone: 'warn', title: '默认 DSH 插件未补齐', text }
      } else if (missingCaps.length > 0) {
        if (pluginQuery.phase === 'loading') {
          notice = {
            tone: 'off', title: '正在检查默认 DSH 插件',
            text: '请稍候，正在确认 Ascend Sleuth 的能力插件是否安装。',
          }
        } else if (pluginQuery.phase !== 'ok' || !pluginOk) {
          notice = {
            tone: 'warn', title: '无法确认默认 DSH 插件是否齐全',
            text: '请到' + KNOWLEDGE_GUIDE + '查看插件状态并安装/更新。',
          }
        } else {
          notice = {
            tone: 'warn', title: '部分能力插件已安装但尚未加载',
            text: '先刷新页面；仍不出现就完全退出并重开 DSH Desktop。',
          }
        }
      }

      let noticeNode = null
      if (notice !== null || pluginNote !== null) {
        const tone = notice !== null ? notice.tone : (pluginNote.tone === 'ok' ? 'ok' : 'warn')
        const showApply = pluginCanApply && pluginPendingCount > 0
        const showRecheck = hostCall !== null
        noticeNode = h('div', { className: 'sse-notice', 'data-tone': tone },
          h('div', { className: 'sse-notice-main' },
            notice !== null ? h('div', { className: 'sse-notice-title' }, notice.title) : null,
            notice !== null ? h('div', { className: 'sse-notice-text' }, notice.text) : null,
            pluginNote !== null
              ? h('div', { className: 'sse-notice-note', 'data-tone': pluginNote.tone }, pluginNote.text)
              : null,
          ),
          (showApply || showRecheck)
            ? h('div', { className: 'sse-notice-actions' },
                showApply
                  ? h('button', {
                      type: 'button', className: 'sse-btn sse-btn-primary', disabled: pluginBusy,
                      onClick: applyPlugins,
                    }, pluginBusy ? '安装中…' : '安装/更新 DSH 插件')
                  : null,
                showRecheck
                  ? h('button', {
                      type: 'button', className: 'sse-btn', disabled: pluginBusy,
                      onClick: loadPlugins,
                    }, '重新检查')
                  : null,
              )
            : null,
        )
      }

      const rows = CAPS.map((cap) => {
        const bodyId = 'sse-body-' + cap.id
        if (!available[cap.id]) {
          const st = capStates[cap.id]
          return h('section', {
            key: cap.id,
            className: 'sse-cap',
            'data-id': cap.id,
            'data-state': st.kind,
            'data-missing': 'true',
            'data-open': 'true',
          },
            h('div', { className: 'sse-cap-head' },
              h('span', { className: 'sse-cap-main' },
                h('span', { className: 'sse-cap-titleline' },
                  h('span', { className: 'sse-cap-name' }, cap.label),
                  h('span', { className: 'sse-badge', 'data-tone': st.tone, role: 'status' },
                    h('span', { className: 'sse-dot', 'aria-hidden': 'true' }), st.label),
                ),
                h('span', { className: 'sse-desc' }, cap.desc),
              ),
            ),
            h('div', { className: 'sse-cap-body', id: bodyId },
              h('div', { className: 'sse-missing' },
                h('strong', null, cap.label + ' 还没有可用的配置'),
                h('div', null, st.hint),
              ),
            ),
          )
        }
        const open = active === cap.id
        const status = statuses[cap.id] || null
        return h('section', {
          key: cap.id,
          className: 'sse-cap',
          'data-id': cap.id,
          'data-state': 'ready',
          'data-open': open ? 'true' : 'false',
        },
          h('button', {
            type: 'button',
            className: 'sse-cap-head',
            'aria-expanded': open ? 'true' : 'false',
            'aria-controls': bodyId,
            onClick: () => toggle(cap.id),
          },
            h('span', { className: 'sse-cap-main' },
              h('span', { className: 'sse-cap-titleline' },
                h('span', { className: 'sse-cap-name' }, cap.label),
                status !== null
                  ? h('span', { className: 'sse-badge', 'data-tone': status.tone, role: 'status' },
                      h('span', { className: 'sse-dot', 'aria-hidden': 'true' }), status.label)
                  : null,
              ),
              h('span', { className: 'sse-desc' }, cap.desc),
            ),
            h('span', { className: 'sse-chev', 'aria-hidden': 'true' },
              h('svg', { width: 14, height: 14, viewBox: '0 0 16 16', fill: 'none' },
                h('path', {
                  d: 'M4 6l4 4 4-4',
                  stroke: 'currentColor',
                  strokeWidth: 1.5,
                  strokeLinecap: 'round',
                  strokeLinejoin: 'round',
                }),
              ),
            ),
          ),
          h('div', { className: 'sse-cap-body', id: bodyId, hidden: !open },
            renderSlot(cap.key, {
              embedded: true,
              onStatus: (next) => reportStatus(cap.id, next),
            }, {
              fallback: h('div', { className: 'sse-empty' }, cap.label + ' 配置暂不可用。'),
            }),
          ),
        )
      })

      return h('div', { className: 'sse-root' }, head, noticeNode, h('div', { className: 'sse-list' }, rows))
    }

    const dispose = slots.inject('settings.section', () => slots.register({
      name: 'settings.section',
      id: SETTINGS_ID,
      order: 120,
      label: 'Ascend Sleuth',
      children: {
        [CHILD_VLLM]: { kind: 'single', scope: 'root' },
        [CHILD_ASYNC_TRACE]: { kind: 'single', scope: 'root' },
      },
    }, SettingsPage))

    return () => {
      try { if (typeof dispose === 'function') dispose() } catch (e) { /* 卸载失败不阻塞其余面板 */ }
      try { if (typeof cssDisposer === 'function') cssDisposer() } catch (e) {}
    }
  },
}
// ---- 原文结束 ----
        })()
      },
    },
    ]

    exports.name = 'dsh-sleuth-panels'
    exports.inject = ['slots', 'connection', 'sessions']
    exports.apply = function apply(ctx) {
      const host = makeHost(ctx)
      const styles = makeStyles()
      const disposers = []
      for (const panel of PANELS) {
        try {
          const plugin = panel.build(host, styles)
          const dispose = plugin.apply(ctx)
          if (typeof dispose === 'function') disposers.push(dispose)
        } catch (e) {
          console.error('[dsh-sleuth-panels] ' + panel.id + ' client 半挂载失败: ' + String((e && e.message) || e))
        }
      }
      return () => {
        for (const dispose of disposers) {
          try { dispose() } catch (e) { /* 一个面板卸载失败不阻塞其余 */ }
        }
        styles.dispose()
      }
    }

    return module.exports
  },
})

// sleuth-console/settings-client.js —— 统一设置页「Ascend Sleuth」（client-only，拼进 dsh-sleuth-panels）
//
// 一个顶层设置项，页内两个页签：vllm-kb 与 Async Trace。两个页签的内容由各自插件注册到
// 本页声明的子 slot；插件未装时对应页签不出现。子插件在聚合页缺失时仍会注册自己的
// settings.section 兜底，看到本页声明的子 slot 后再撤销兜底。

return {
  apply(ctx) {
    const slots = ctx.slots || (typeof ctx.get === 'function' ? ctx.get('slots') : undefined)
    if (slots === undefined || slots === null) return

    const h = React.createElement
    const styleHost = typeof styles !== 'undefined' && styles !== null ? styles : (typeof ctx.get === 'function' ? ctx.get('styles') : undefined)
    const SETTINGS_ID = 'ascend-sleuth-settings'
    const CHILD_VLLM = 'ascend-sleuth.settings.vllm-kb'
    const CHILD_ASYNC_TRACE = 'ascend-sleuth.settings.async-trace'

    const CSS = `
      .sse-root{max-width:920px;padding:6px 0 32px;color:var(--dsw-alias-label-primary);
        font-family:var(--font-sans,-apple-system,"PingFang SC","Segoe UI",sans-serif)}
      .sse-head{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap}
      .sse-title{font-size:22px;font-weight:650;letter-spacing:.2px;line-height:1.35}
      .sse-sub{margin-top:5px;font-size:13px;line-height:1.6;color:var(--dsw-alias-label-secondary)}
      .sse-tabs{display:flex;gap:24px;margin-top:18px;border-bottom:1px solid var(--hair,color-mix(in srgb,var(--dsw-alias-label-primary) 13%,transparent))}
      .sse-tab{appearance:none;border:0;border-bottom:2px solid transparent;background:none;margin-bottom:-1px;
        padding:8px 2px 11px;font:inherit;font-size:14px;font-weight:550;letter-spacing:.1px;
        color:var(--dsw-alias-label-secondary);cursor:pointer;transition:color .16s ease,border-color .16s ease}
      .sse-tab:hover{color:var(--dsw-alias-label-primary)}
      .sse-tab[aria-selected="true"]{color:var(--dsw-alias-label-primary);font-weight:650;border-bottom-color:var(--acc-blue,var(--acc-primary,#0969da))}
      .sse-tab:focus-visible{outline:none;border-radius:4px;box-shadow:0 0 0 3px color-mix(in srgb,var(--acc-blue,var(--acc-primary,#0969da)) 22%,transparent)}
      .sse-panel{padding-top:2px}
      .sse-panel[hidden]{display:none}
      .sse-empty{margin-top:18px;padding:20px 22px;border:1px dashed var(--hair,color-mix(in srgb,var(--dsw-alias-label-primary) 20%,transparent));
        border-radius:12px;color:var(--dsw-alias-label-secondary);font-size:13px;line-height:1.7}
      .sse-empty strong{display:block;margin-bottom:4px;color:var(--dsw-alias-label-primary);font-size:14px;font-weight:600}
    `

    let cssDisposer = null
    if (styleHost && typeof styleHost.insert === 'function') {
      try { cssDisposer = styleHost.insert(CSS) } catch (e) { cssDisposer = null }
    }

    const childEntries = (key) => {
      try { return slots.entries(key) } catch (e) { return [] }
    }
    const readAvailability = () => ({
      vllm: childEntries(CHILD_VLLM).length > 0,
      asyncTrace: childEntries(CHILD_ASYNC_TRACE).length > 0,
    })

    function SettingsPage(props) {
      const renderSlot = props && props.renderSlot
      const [available, setAvailable] = React.useState(readAvailability)
      const [active, setActive] = React.useState(() => {
        const a = readAvailability()
        return a.vllm ? 'vllm-kb' : 'async-trace'
      })

      React.useEffect(() => {
        let alive = true
        const refresh = () => { if (alive) setAvailable(readAvailability()) }
        const offs = []
        for (const key of [CHILD_VLLM, CHILD_ASYNC_TRACE]) {
          try {
            const off = slots.subscribe(key, refresh)
            if (typeof off === 'function') offs.push(off)
          } catch (e) { /* 旧客户端没有 subscribe 时仍按首屏读取 */ }
        }
        refresh()
        return () => {
          alive = false
          for (const off of offs) { try { off() } catch (e) {} }
        }
      }, [])

      const tabs = []
      if (available.vllm) tabs.push({ id: 'vllm-kb', label: 'vllm-kb', key: CHILD_VLLM })
      if (available.asyncTrace) tabs.push({ id: 'async-trace', label: 'Async Trace', key: CHILD_ASYNC_TRACE })

      React.useEffect(() => {
        if (tabs.length > 0 && !tabs.some((t) => t.id === active)) setActive(tabs[0].id)
      }, [available.vllm, available.asyncTrace, active])

      const onTabKeyDown = (event) => {
        const dir = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0
        if (dir === 0 || tabs.length < 2) return
        event.preventDefault()
        const idx = tabs.findIndex((t) => t.id === active)
        if (idx < 0) return
        const next = tabs[(idx + dir + tabs.length) % tabs.length]
        setActive(next.id)
        setTimeout(() => {
          const el = typeof document !== 'undefined' ? document.getElementById('sse-tab-' + next.id) : null
          if (el && typeof el.focus === 'function') el.focus()
        }, 0)
      }

      const head = h('div', { className: 'sse-head' },
        h('div', null,
          h('div', { className: 'sse-title' }, 'Ascend Sleuth'),
          h('div', { className: 'sse-sub' }, '统一管理外部知识服务与异步诊断记录'),
        ),
      )

      if (tabs.length === 0) {
        return h('div', { className: 'sse-root' }, head,
          h('div', { className: 'sse-empty' },
            h('strong', null, '还没有可用的 Ascend Sleuth 配置项'),
            '安装 vllm-kb 或 Async Trace 插件后，对应配置会出现在这里。',
          ),
        )
      }

      return h('div', { className: 'sse-root' },
        head,
        h('div', { className: 'sse-tabs', role: 'tablist', 'aria-label': 'Ascend Sleuth 设置分区' },
          tabs.map((tab) => h('button', {
            key: tab.id,
            id: 'sse-tab-' + tab.id,
            type: 'button',
            role: 'tab',
            className: 'sse-tab',
            'aria-selected': active === tab.id ? 'true' : 'false',
            'aria-controls': 'sse-panel-' + tab.id,
            tabIndex: active === tab.id ? 0 : -1,
            onClick: () => setActive(tab.id),
            onKeyDown: onTabKeyDown,
          }, tab.label)),
        ),
        available.vllm ? h('div', {
          className: 'sse-panel',
          role: 'tabpanel',
          id: 'sse-panel-vllm-kb',
          'aria-labelledby': 'sse-tab-vllm-kb',
          hidden: active !== 'vllm-kb',
        }, renderSlot(CHILD_VLLM, { embedded: true }, { fallback: h('div', { className: 'sse-empty' }, 'vllm-kb 配置暂不可用。') })) : null,
        available.asyncTrace ? h('div', {
          className: 'sse-panel',
          role: 'tabpanel',
          id: 'sse-panel-async-trace',
          'aria-labelledby': 'sse-tab-async-trace',
          hidden: active !== 'async-trace',
        }, renderSlot(CHILD_ASYNC_TRACE, { embedded: true }, { fallback: h('div', { className: 'sse-empty' }, 'Async Trace 配置暂不可用。') })) : null,
      )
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

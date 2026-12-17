// sleuth-console/settings-client.js —— 统一设置页「Ascend Sleuth」（client-only，拼进 dsh-sleuth-panels）
//
// 一屏能力列表，不再用页签：每个能力一行（名字、一句话作用、状态），点开原地展开
// 它的配置，一次只展开一项；收起只是隐藏，不卸载。能力内容由各自插件注册到本页
// 声明的子 slot；插件未装时对应行不出现。子插件在聚合页缺失时仍会注册自己的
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
    const OPEN_STORAGE_KEY = 'ascend-sleuth.settings.open-capability'
    const CAPS = [
      {
        id: 'vllm-kb',
        key: CHILD_VLLM,
        label: 'vllm-kb',
        desc: '外部只读知识库：按版本查源码、修复链、手册原文、截图转文字',
      },
      {
        id: 'async-trace',
        key: CHILD_ASYNC_TRACE,
        label: 'Async Trace',
        desc: '主代理只记当场判断，后台生成诊断 Trace 与报告',
      },
    ]

    const CSS = `
      .sse-root{max-width:920px;padding:8px 0 32px;color:var(--dsw-alias-label-primary,#1f2328);
        font-family:var(--dsw-font-family,var(--font-sans,-apple-system,BlinkMacSystemFont,"PingFang SC","Segoe UI",sans-serif))}
      .sse-title{font-size:18px;line-height:28px;font-weight:500;letter-spacing:.1px}
      .sse-sub{margin-top:2px;font-size:13px;line-height:22px;color:var(--dsw-alias-label-secondary,#57606a)}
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

      const head = h('div', null,
        h('div', { className: 'sse-title' }, 'Ascend Sleuth'),
        h('div', { className: 'sse-sub' }, '统一管理外部知识服务与异步诊断记录'),
      )

      const ids = availableIds(available)
      if (ids.length === 0) {
        return h('div', { className: 'sse-root' }, head,
          h('div', { className: 'sse-empty' },
            h('strong', null, '还没有可用的 Ascend Sleuth 配置项'),
            '安装 vllm-kb 或 Async Trace 插件后，对应配置会出现在这里。',
          ),
        )
      }

      const rows = CAPS.filter((cap) => available[cap.id]).map((cap) => {
        const open = active === cap.id
        const status = statuses[cap.id] || null
        const bodyId = 'sse-body-' + cap.id
        return h('section', {
          key: cap.id,
          className: 'sse-cap',
          'data-id': cap.id,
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

      return h('div', { className: 'sse-root' }, head, h('div', { className: 'sse-list' }, rows))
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

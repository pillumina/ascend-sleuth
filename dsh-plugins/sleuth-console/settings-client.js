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

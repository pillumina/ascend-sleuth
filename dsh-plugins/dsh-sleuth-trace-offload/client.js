// dsh-sleuth-trace-offload/client.js —— Ascend Sleuth 设置页的 Async Trace 页签配置与运行观测面板。

window.__ModuleLoader__.load({
  id: 'dsh-sleuth-trace-offload',
  factory: (require) => {
    const module = { exports: {} }
    const exports = module.exports
    const React = require('react')
    const h = React.createElement

    const API = '/trace-offload/api'
    const PKG = 'dsh-sleuth-trace-offload'
    const POLL_MS = 3000

    const CSS = `
      .to-root{--to-bg:var(--c-bg,#fff);--to-fg:var(--c-text,#1f2328);--to-mut:var(--c-text-2,#57606a);
        --to-line:color-mix(in srgb,var(--to-fg) 14%,transparent);--to-soft:color-mix(in srgb,var(--to-fg) 4%,transparent);
        --to-acc:var(--acc-primary,#0969da);--to-ok:#1a7f37;--to-bad:#cf222e;--to-warn:#9a6700;
        color:var(--to-fg);font-size:13px;line-height:1.6;max-width:760px;padding:4px 0 8px;
        font-family:var(--font-ui,-apple-system,"PingFang SC","Segoe UI",sans-serif)}
      .to-head{display:flex;align-items:baseline;gap:10px;margin:0 0 4px}
      .to-title{font-size:15px;font-weight:650}
      .to-sub{color:var(--to-mut);font-size:12px}
      .to-card{border:1px solid var(--to-line);border-radius:12px;background:var(--to-soft);padding:14px 16px;margin-top:12px}
      .to-card-hd{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px;font-weight:600}
      .to-switch-row{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 12px;
        border:1px solid var(--to-line);border-radius:10px;background:var(--to-bg)}
      .to-switch-row[data-on="1"]{border-color:color-mix(in srgb,var(--to-acc) 55%,transparent)}
      .to-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:12px}
      .to-field{display:flex;flex-direction:column;gap:4px;font-size:12px;color:var(--to-mut)}
      .to-in,.to-sel{width:100%;box-sizing:border-box;padding:6px 9px;border:1px solid var(--to-line);border-radius:7px;
        background:var(--to-bg);color:var(--to-fg);font:inherit;font-size:12.5px;outline:none}
      .to-in:focus,.to-sel:focus{border-color:var(--to-acc)}
      .to-btn{appearance:none;border:1px solid var(--to-line);background:var(--to-bg);color:var(--to-fg);
        font:inherit;font-size:12.5px;padding:6px 13px;border-radius:8px;cursor:pointer}
      .to-btn-sm{font-size:11.5px;padding:3px 9px;border-radius:6px}
      .to-btn-primary{background:var(--to-acc);border-color:var(--to-acc);color:#fff}
      .to-btn-danger{border-color:color-mix(in srgb,var(--to-bad) 45%,transparent);color:var(--to-bad)}
      .to-btn:disabled{opacity:.5;cursor:default}
      .to-foot{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:14px}
      .to-pill{display:inline-flex;align-items:center;gap:5px;padding:2px 8px;border-radius:999px;font-size:11.5px;
        border:1px solid var(--to-line);color:var(--to-mut);margin-right:6px;margin-top:4px}
      .to-pill[data-ok="1"]{color:var(--to-ok);border-color:color-mix(in srgb,var(--to-ok) 45%,transparent)}
      .to-pill[data-ok="0"]{color:var(--to-bad);border-color:color-mix(in srgb,var(--to-bad) 45%,transparent)}
      .to-badge{display:inline-flex;align-items:center;padding:1px 7px;border-radius:999px;font-size:11px;font-weight:500;
        border:1px solid var(--to-line);color:var(--to-mut);background:var(--to-bg)}
      .to-badge[data-st="running"]{color:var(--to-acc);border-color:color-mix(in srgb,var(--to-acc) 50%,transparent)}
      .to-badge[data-st="interrupted"]{color:var(--to-warn);border-color:color-mix(in srgb,var(--to-warn) 50%,transparent)}
      .to-badge[data-st="failed"]{color:var(--to-bad);border-color:color-mix(in srgb,var(--to-bad) 50%,transparent)}
      .to-badge[data-st="paused"]{color:var(--to-bad);border-color:color-mix(in srgb,var(--to-bad) 60%,transparent);
        background:color-mix(in srgb,var(--to-bad) 8%,transparent)}
      .to-badge[data-st="idle"]{color:var(--to-ok);border-color:color-mix(in srgb,var(--to-ok) 40%,transparent)}
      .to-hint{margin-top:8px;color:var(--to-mut);font-size:12px;line-height:1.65}
      .to-err{color:var(--to-bad);font-size:12px;margin-top:6px}
      .to-msg{color:var(--to-ok);font-size:12px}
      .to-meta{font-size:12px;color:var(--to-mut);margin-top:6px}
      .to-list{display:flex;flex-direction:column;gap:8px}
      .to-item{border:1px solid var(--to-line);border-radius:9px;background:var(--to-bg);padding:9px 11px}
      .to-item-top{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
      .to-item-left{display:flex;align-items:center;gap:6px;flex-wrap:wrap;min-width:0}
      .to-mono{font-family:var(--font-mono,ui-monospace,SFMono-Regular,Consolas,monospace);font-size:11.5px}
      .to-log{max-height:170px;overflow-y:auto;display:flex;flex-direction:column;gap:4px;font-size:11.5px}
      .to-log-row{display:flex;gap:8px;align-items:baseline;border-bottom:1px dashed var(--to-line);padding-bottom:3px}
      .to-log-row:last-child{border-bottom:none;padding-bottom:0}
      .to-log-lv[data-lv="error"]{color:var(--to-bad)}
      .to-log-lv[data-lv="warn"]{color:var(--to-warn)}
      .to-log-lv[data-lv="info"]{color:var(--to-mut)}
      .to-adv{margin-top:12px;border:1px solid var(--to-line);border-radius:12px;background:var(--to-soft);padding:0 14px}
      .to-adv>summary{cursor:pointer;list-style:none;display:flex;align-items:center;justify-content:space-between;gap:8px;
        padding:11px 0;font-size:12.5px;font-weight:600;color:var(--to-fg)}
      .to-adv>summary::-webkit-details-marker{display:none}
      .to-adv>summary::after{content:"›";color:var(--to-mut);font-size:15px;line-height:1;transition:transform .16s ease}
      .to-adv[open]>summary::after{transform:rotate(90deg)}
      .to-adv>.to-grid{margin-top:2px;padding-bottom:4px}
      .to-adv>.to-card{background:var(--to-bg)}
      .to-adv>.to-empty{color:var(--to-mut);font-size:12.5px;padding:0 0 12px}
    `

    const STATUS_LABELS = {
      idle: '空闲',
      running: '同步中',
      interrupted: '已中断',
      failed: '失败',
      paused: '已熔断暂停',
    }

    async function api(path, options) {
      const res = await fetch(API + path, {
        headers: { 'Content-Type': 'application/json' },
        ...(options || {}),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`)
      return data
    }

    function formatDuration(ms) {
      const n = Number(ms) || 0
      if (n < 1000) return `${n} ms`
      return `${(n / 1000).toFixed(1)} s`
    }

    function shortTime(iso) {
      if (!iso) return ''
      const idx = iso.indexOf('T')
      return idx >= 0 ? iso.slice(idx + 1, idx + 9) : iso
    }

    function Panel(props) {
      const embedded = Boolean(props && props.embedded)
      const [status, setStatus] = React.useState(null)
      const [draft, setDraft] = React.useState(null)
      const [busy, setBusy] = React.useState(false)
      const [saved, setSaved] = React.useState(false)
      const [notice, setNotice] = React.useState('')
      const [error, setError] = React.useState('')

      const load = React.useCallback(() => {
        api('/status')
          .then((data) => {
            setStatus(data)
            setDraft((prev) => (prev === null ? data.config : prev))
            setError('')
          })
          .catch((e) => setError(String((e && e.message) || e)))
      }, [])

      React.useEffect(() => {
        load()
        const timer = setInterval(load, POLL_MS)
        return () => clearInterval(timer)
      }, [load])

      const saveConfig = async (nextConfig) => {
        setBusy(true)
        setError('')
        try {
          const res = await api('/config', { method: 'POST', body: JSON.stringify(nextConfig) })
          setDraft(res.config)
          setSaved(true)
          setTimeout(() => setSaved(false), 1800)
          load()
        } catch (e) {
          setError(String((e && e.message) || e))
        } finally {
          setBusy(false)
        }
      }

      const triggerSync = async (sessionId) => {
        setBusy(true)
        setError('')
        setNotice('')
        try {
          const payload = sessionId ? { sessionId } : {}
          const res = await api('/sync', { method: 'POST', body: JSON.stringify(payload) })
          const queuedCount = Array.isArray(res.queued) ? res.queued.length : 0
          const upToDateCount = Array.isArray(res.alreadyUpToDate) ? res.alreadyUpToDate.length : 0
          setNotice(
            queuedCount > 0
              ? `已触发 ${queuedCount} 个会话补同步`
              : (upToDateCount > 0 ? '所有目标会话已同步到最新进度' : '当前没有需要补同步的活动会话'),
          )
          setTimeout(() => setNotice(''), 2500)
          load()
        } catch (e) {
          setError(String((e && e.message) || e))
        } finally {
          setBusy(false)
        }
      }

      const triggerAbort = async (opts) => {
        setBusy(true)
        setError('')
        setNotice('')
        try {
          const res = await api('/abort', { method: 'POST', body: JSON.stringify(opts || {}) })
          const abortedCount = Array.isArray(res.aborted) ? res.aborted.length : 0
          setNotice(abortedCount > 0 ? `已中止 ${abortedCount} 个 Trace 任务` : '当前无运行中的子代理任务')
          setTimeout(() => setNotice(''), 2500)
          load()
        } catch (e) {
          setError(String((e && e.message) || e))
        } finally {
          setBusy(false)
        }
      }

      if (!draft) {
        return h('div', { className: 'to-root' },
          h('style', null, CSS),
          h('div', { className: 'to-head' }, embedded ? null : h('div', { className: 'to-title' }, 'Async Trace')),
          error ? h('div', { className: 'to-err' }, '加载失败：' + error) : h('div', { className: 'to-sub' }, '正在读取 Async Trace 配置……'),
        )
      }

      const caps = (status && status.capabilities) || {}
      const stats = (status && status.stats) || {}
      const sessions = (status && Array.isArray(status.sessions)) ? status.sessions : []
      const activityLog = (status && Array.isArray(status.activityLog)) ? status.activityLog : []

      const tabs = [
        h('div', { className: 'to-head' },
          embedded ? null : h('div', { className: 'to-title' }, 'Async Trace'),
          h('div', { className: 'to-sub' }, '主代理即时记录关键判断，过程记录和报告在后台生成；默认关闭，不影响原手工流程。'),
        ),
        h('div', { className: 'to-card' },
          h('div', { className: 'to-switch-row', 'data-on': draft.enabled ? '1' : '0' },
            h('div', null,
              h('div', { style: { fontWeight: 600 } }, draft.enabled ? '已开启 Async Trace' : '未开启（默认沿用原手工记录流程）'),
              h('div', { className: 'to-sub' }, '切换后立即生效，无需重启；配置保存在仓库的 .local/settings.json'),
            ),
            h('button', {
              className: draft.enabled ? 'to-btn' : 'to-btn to-btn-primary',
              disabled: busy,
              onClick: () => saveConfig({ ...draft, enabled: !draft.enabled }),
            }, draft.enabled ? '关闭 Async Trace' : '一键开启'),
          ),
          h('div', { className: 'to-grid' },
            h('label', { className: 'to-field', style: { gridColumn: '1 / -1' } },
              h('span', null, '报告模式'),
              h('select', {
                className: 'to-sel',
                value: draft.report === 'off' ? 'off' : 'full',
                onChange: (e) => setDraft({ ...draft, report: e.target.value }),
              },
                h('option', { value: 'full' }, '完整报告（默认）'),
                h('option', { value: 'off' }, '不生成报告（轻量）'),
              ),
            ),
          ),
          h('div', { className: 'to-hint' }, '报告默认沿用主代理当前模型，一般不需要单独配置。只有希望报告使用其他模型时，才在高级设置里覆盖。'),
          h('details', { className: 'to-adv' },
            h('summary', null, '高级设置'),
            h('div', { className: 'to-grid' },
              h('label', { className: 'to-field' },
                h('span', null, '报告模型 Provider（可选覆盖，留空继承主代理）'),
                h('input', {
                  className: 'to-in',
                  value: draft.provider || '',
                  placeholder: '默认与主代理相同',
                  onChange: (e) => setDraft({ ...draft, provider: e.target.value }),
                }),
              ),
              h('label', { className: 'to-field' },
                h('span', null, '报告模型 Model（可选覆盖，留空继承主代理）'),
                h('input', {
                  className: 'to-in',
                  value: draft.model || '',
                  placeholder: '默认与主代理相同',
                  onChange: (e) => setDraft({ ...draft, model: e.target.value }),
                }),
              ),
            ),
          ),
          h('div', { className: 'to-foot' },
            h('button', {
              className: 'to-btn to-btn-primary',
              disabled: busy,
              onClick: () => saveConfig(draft),
            }, busy ? '处理中……' : '保存参数'),
            h('button', { className: 'to-btn', disabled: busy, onClick: load }, '刷新状态'),
            saved ? h('span', { className: 'to-msg' }, '已保存') : null,
            notice ? h('span', { className: 'to-msg' }, notice) : null,
          ),
          error ? h('div', { className: 'to-err' }, error) : null,
        ),
        h('details', { className: 'to-adv' },
          h('summary', null, '运行状态与活动日志'),
          h('div', { className: 'to-card' },
            h('div', { className: 'to-card-hd' },
              h('span', null, '宿主能力探测与运行统计'),
              h('span', { className: 'to-sub' }, '每 3 秒刷新'),
            ),
            h('div', null,
              ['sessions', 'agents', 'subagents', 'systemPrompt', 'webServer'].map((k) =>
                h('span', { key: k, className: 'to-pill', 'data-ok': caps[k] ? '1' : '0' },
                  k + ': ' + (caps[k] ? '就绪' : '缺失'),
                ),
              ),
            ),
            h('div', { className: 'to-meta' },
              '当前仓库：' + ((status && status.mainRoot) || '未识别') + ' ｜ 进行中：' + (stats.activeJobs || 0) + ' ｜ 已同步：' + (stats.totalSynced || 0) + ' ｜ 失败：' + (stats.totalFailed || 0),
            ),
            stats.lastResult ? h('div', { className: 'to-meta' }, '最近结果：' + stats.lastResult + '（' + stats.lastSyncAt + '）') : null,
            stats.lastError ? h('div', { className: 'to-err' }, '最近错误：' + stats.lastError) : null,
          ),
          sessions.length > 0 ? h('div', { className: 'to-card' },
            h('div', { className: 'to-card-hd' },
              h('span', null, '会话同步进度（' + sessions.length + '）'),
            ),
            h('div', { className: 'to-list' },
              sessions.map((s) =>
                h('div', { key: s.sessionId, className: 'to-item' },
                  h('div', { className: 'to-item-top' },
                    h('div', { className: 'to-item-left' },
                      h('span', { className: 'to-badge', 'data-st': s.status || 'idle' }, STATUS_LABELS[s.status] || s.status || '空闲'),
                      h('span', { className: 'to-mono', title: s.sessionId }, s.sessionId.replace(/^session-/, '').slice(0, 12)),
                      h('span', { className: 'to-sub' }, s.active ? '活动会话' : '历史会话'),
                    ),
                    s.active && s.status !== 'running' ? h('button', {
                      className: 'to-btn to-btn-sm',
                      disabled: busy || !draft.enabled,
                      onClick: () => triggerSync(s.sessionId),
                    }, s.status === 'paused' || s.status === 'failed' || s.status === 'interrupted' ? '重试' : '立即同步') : null,
                  ),
                  h('div', { className: 'to-meta' },
                    '进度：' + s.lastSyncedSeq + ' / ' + (s.currentSeq != null ? s.currentSeq : '冷会话'),
                    s.pendingEvents > 0 ? '（待同步 ' + s.pendingEvents + '）' : '',
                    s.consecutiveFailures > 0 ? ' ｜ 连续失败：' + s.consecutiveFailures : '',
                    s.traceFile ? ' ｜ 记录：' + s.traceFile : '',
                  ),
                  s.lastResult ? h('div', { className: 'to-meta' }, '最近同步：' + s.lastResult) : null,
                  s.lastSkipReason ? h('div', { className: 'to-meta' }, '最近跳过：' + s.lastSkipReason) : null,
                  s.lastError ? h('div', { className: 'to-err' }, '状态说明：' + s.lastError) : null,
                ),
              ),
            ),
          ) : null,
          activityLog.length > 0 ? h('div', { className: 'to-card' },
            h('div', { className: 'to-card-hd' },
              h('span', null, '近期活动日志（' + activityLog.length + '）'),
            ),
            h('div', { className: 'to-log' },
              activityLog.map((item, idx) =>
                h('div', { key: item.at + '-' + idx, className: 'to-log-row' },
                  h('span', { className: 'to-mono to-sub' }, shortTime(item.at)),
                  h('span', { className: 'to-log-lv', 'data-lv': item.level || 'info' }, '[' + (item.level || 'info') + ']'),
                  h('span', null, item.message),
                ),
              ),
            ),
          ) : null,
          sessions.length === 0 && activityLog.length === 0 ? h('div', { className: 'to-empty' }, '暂无运行记录。') : null,
        ),
      ]

      return h('div', { className: 'to-root' }, h('style', null, CSS), tabs)
    }

    exports.name = PKG
    exports.inject = ['slots']
    exports.apply = function apply(ctx) {
      const slots = ctx.slots || (typeof ctx.get === 'function' ? ctx.get('slots') : undefined)
      if (slots === undefined || slots === null) return
      let fallback = null
      let disposed = false
      const registerFallback = () => {
        if (fallback !== null) return
        fallback = slots.inject('settings.section', () => slots.register({
          name: 'settings.section',
          id: 'dsh-sleuth-trace-offload',
          order: 121,
          label: 'Async Trace',
        }, () => h(Panel, null)))
      }
      registerFallback()
      const aggregated = slots.inject('ascend-sleuth.settings.async-trace', () => {
        if (fallback !== null) {
          try { fallback() } catch (e) { /* 聚合页已接管，兜底项清理失败不阻塞 */ }
          fallback = null
        }
        const dispose = slots.register({ name: 'ascend-sleuth.settings.async-trace' }, (props) => h(Panel, props))
        return () => {
          try { dispose() } catch (e) { /* 聚合页卸载后恢复兜底 */ }
          if (!disposed) registerFallback()
        }
      })

      return () => {
        disposed = true
        try { if (typeof aggregated === 'function') aggregated() } catch (e) { /* 卸载失败不影响其余插件 */ }
        if (fallback !== null) {
          try { fallback() } catch (e) {}
          fallback = null
        }
      }
    }

    return module.exports
  },
})

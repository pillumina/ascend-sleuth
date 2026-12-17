// dsh-sleuth-trace-offload/client.js —— Ascend Sleuth 设置页的 Async Trace 能力项配置与运行观测面板。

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
      .to-sub{color:var(--to-mut);font-size:12px;text-wrap:pretty}
      .to-card{border:1px solid var(--to-line);border-radius:12px;background:var(--to-soft);padding:14px 16px;margin-top:12px}
      .to-switch-row{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:12px 14px;
        border:1px solid var(--to-line);border-radius:10px;background:var(--to-bg);
        transition:border-color .16s ease,background-color .16s ease}
      .to-switch-row[data-on="1"]{border-color:color-mix(in srgb,var(--to-acc) 42%,transparent);
        background:color-mix(in srgb,var(--to-acc) 5%,var(--to-bg));
        box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--to-acc) 12%,transparent)}
      .to-switch-main{min-width:0;flex:1}
      .to-switch-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
      .to-switch-name{font-weight:600}
      .to-state{display:inline-flex;align-items:center;gap:5px;padding:1px 8px;border-radius:999px;
        border:1px solid var(--to-line);color:var(--to-mut);font-size:11px;font-weight:600;line-height:1.55;
        white-space:nowrap;transition:color .16s ease,border-color .16s ease,background-color .16s ease}
      .to-state[data-on="1"]{color:var(--to-ok);border-color:color-mix(in srgb,var(--to-ok) 42%,transparent);
        background:color-mix(in srgb,var(--to-ok) 9%,transparent)}
      .to-state-dot{width:6px;height:6px;border-radius:50%;background:currentColor;flex:none}
      .to-switch-btn{flex:none;white-space:nowrap}
      .to-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:12px}
      .to-field{display:flex;flex-direction:column;gap:4px;font-size:12px;color:var(--to-mut)}
      .to-in,.to-sel{width:100%;box-sizing:border-box;padding:6px 9px;border:1px solid var(--to-line);border-radius:7px;
        background:var(--to-bg);color:var(--to-fg);font:inherit;font-size:12.5px;outline:none}
      .to-in:focus,.to-sel:focus{border-color:var(--to-acc)}
      .to-btn{appearance:none;display:inline-flex;align-items:center;justify-content:center;white-space:nowrap;
        border:1px solid var(--to-line);background:var(--to-bg);color:var(--to-fg);
        font:inherit;font-size:12.5px;padding:6px 13px;border-radius:8px;cursor:pointer;
        transition:border-color .16s ease,background-color .16s ease,color .16s ease}
      .to-btn:hover:not(:disabled){border-color:color-mix(in srgb,var(--to-fg) 30%,transparent)}
      .to-btn:focus-visible{outline:none;box-shadow:0 0 0 3px color-mix(in srgb,var(--to-acc) 22%,transparent)}
      .to-btn-sm{font-size:11.5px;padding:3px 9px;border-radius:6px}
      .to-btn-primary{background:var(--to-acc);border-color:var(--to-acc);color:#fff}
      .to-btn-primary:hover:not(:disabled){border-color:var(--to-acc);filter:brightness(1.05)}
      .to-btn-danger{border-color:color-mix(in srgb,var(--to-bad) 45%,transparent);color:var(--to-bad)}
      .to-btn:disabled{opacity:.5;cursor:default}
      .to-foot{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:14px}
      .to-feedback{font-size:12px;color:var(--to-mut);white-space:nowrap;transition:color .16s ease}
      .to-feedback[data-kind="dirty"]{color:var(--to-warn)}
      .to-feedback[data-kind="saved"]{color:var(--to-ok)}
      .to-pill-row{display:flex;flex-wrap:wrap;gap:6px}
      .to-pill{display:inline-flex;align-items:center;gap:5px;padding:2px 8px;border-radius:999px;font-size:11.5px;
        border:1px solid var(--to-line);color:var(--to-mut)}
      .to-pill[data-ok="1"]{color:var(--to-ok);border-color:color-mix(in srgb,var(--to-ok) 45%,transparent)}
      .to-pill[data-ok="0"]{color:var(--to-bad);border-color:color-mix(in srgb,var(--to-bad) 45%,transparent)}
      .to-badge{display:inline-flex;align-items:center;padding:1px 7px;border-radius:999px;font-size:11px;font-weight:500;
        border:1px solid var(--to-line);color:var(--to-mut);background:var(--to-bg)}
      .to-badge[data-st="running"]{color:var(--to-acc);border-color:color-mix(in srgb,var(--to-acc) 50%,transparent)}
      .to-badge[data-st="interrupted"]{color:var(--to-warn);border-color:color-mix(in srgb,var(--to-warn) 50%,transparent)}
      .to-badge[data-st="manual"]{color:var(--to-warn);border-color:color-mix(in srgb,var(--to-warn) 50%,transparent)}
      .to-badge[data-st="failed"]{color:var(--to-bad);border-color:color-mix(in srgb,var(--to-bad) 50%,transparent)}
      .to-badge[data-st="paused"]{color:var(--to-bad);border-color:color-mix(in srgb,var(--to-bad) 60%,transparent);
        background:color-mix(in srgb,var(--to-bad) 8%,transparent)}
      .to-badge[data-st="idle"]{color:var(--to-ok);border-color:color-mix(in srgb,var(--to-ok) 40%,transparent)}
      .to-hint{margin-top:8px;color:var(--to-mut);font-size:12px;line-height:1.65;text-wrap:pretty}
      .to-err{color:var(--to-bad);font-size:12px;margin-top:6px}
      .to-msg{color:var(--to-ok);font-size:12px}
      .to-list{display:flex;flex-direction:column;gap:8px}
      .to-item{border:1px solid var(--to-line);border-radius:10px;background:var(--to-bg);padding:10px 12px}
      .to-item-top{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
      .to-item-left{display:flex;align-items:center;gap:6px;flex-wrap:wrap;min-width:0}
      .to-mono{font-family:var(--font-mono,ui-monospace,SFMono-Regular,Consolas,monospace);font-size:11.5px}
      .to-log{max-height:170px;overflow-y:auto;display:flex;flex-direction:column;font-size:12px}
      .to-log-row{display:flex;gap:8px;align-items:baseline;padding:5px 0;line-height:1.55;
        border-bottom:1px solid color-mix(in srgb,var(--to-fg) 8%,transparent)}
      .to-log-row:first-child{padding-top:0}
      .to-log-row:last-child{border-bottom:none;padding-bottom:0}
      .to-log-time{flex:none;font-variant-numeric:tabular-nums}
      .to-log-msg{min-width:0;color:var(--to-fg);overflow-wrap:anywhere}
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
      .to-status-body{display:flex;flex-direction:column;gap:12px;padding-bottom:14px}
      .to-panel{border:1px solid var(--to-line);border-radius:10px;background:var(--to-bg);padding:12px 14px}
      .to-panel-hd{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px;
        font-size:12.5px;font-weight:600;line-height:1.45}
      .to-panel-hd>.to-sub{font-size:11.5px;font-weight:400;line-height:1.45}
      .to-facts{display:flex;flex-direction:column;gap:4px}
      .to-fact{display:grid;grid-template-columns:64px minmax(0,1fr);gap:8px;align-items:baseline;
        font-size:12px;line-height:1.55}
      .to-fact-k{color:var(--to-mut)}
      .to-fact-v{min-width:0;color:var(--to-fg);overflow-wrap:anywhere}
      .to-fact-v[data-bad="1"]{color:var(--to-bad)}
      .to-item-facts{margin-top:8px}
      .to-empty-title{font-size:12.5px;font-weight:600;line-height:1.45}
      .to-empty-desc{margin-top:4px;font-size:12px;line-height:1.55;color:var(--to-mut);text-wrap:pretty}
      .to-debug{margin-top:0;border-top:1px solid var(--to-line);padding-top:10px}
      .to-debug>summary{cursor:pointer;list-style:none;display:flex;align-items:center;justify-content:space-between;
        gap:8px;padding:0;font-size:12px;font-weight:500;line-height:1.45;color:var(--to-mut)}
      .to-debug>summary:hover{color:var(--to-fg)}
      .to-debug>summary::-webkit-details-marker{display:none}
      .to-debug>summary::after{content:"›";color:var(--to-mut);font-size:15px;line-height:1;transition:transform .16s ease}
      .to-debug[open]>summary::after{transform:rotate(90deg)}
      .to-debug-body{padding-top:10px}
      .to-debug-body>.to-hint{margin-top:0;margin-bottom:8px;line-height:1.55}
      .to-debug-stats{margin-top:8px;font-size:11.5px;line-height:1.55;color:var(--to-mut);text-wrap:pretty}
    `

    const SESSION_STATUS_LABELS = {
      running: '写入中',
      failed: '写入失败',
      manual: '已退回手工',
      paused: '已暂停',
      interrupted: '已中断',
    }

    const CAPABILITY_LABELS = {
      sessions: '会话服务',
      agents: 'Agent 服务',
      subagents: '子 Agent 服务',
      systemPrompt: '系统提示词',
      webServer: 'Web 服务',
    }

    const LEVEL_LABELS = {
      info: '信息',
      warn: '警告',
      error: '错误',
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

    function formatWhen(iso) {
      if (!iso) return ''
      const d = new Date(iso)
      if (Number.isNaN(d.getTime())) return String(iso)
      const pad = (n) => String(n).padStart(2, '0')
      return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
    }

    function sessionState(s) {
      if (s && s.status && SESSION_STATUS_LABELS[s.status]) {
        return { tone: s.status, label: SESSION_STATUS_LABELS[s.status] }
      }
      if (s && s.traceFile) return { tone: 'idle', label: '已写入' }
      return { tone: 'pending', label: '尚未写入' }
    }

    function Panel(props) {
      const embedded = Boolean(props && props.embedded)
      const [status, setStatus] = React.useState(null)
      const [draft, setDraft] = React.useState(null)
      const [baseline, setBaseline] = React.useState(null)
      const [busy, setBusy] = React.useState(false)
      const [saving, setSaving] = React.useState(false)
      const [saved, setSaved] = React.useState(false)
      const [notice, setNotice] = React.useState('')
      const [error, setError] = React.useState('')

      const load = React.useCallback(() => {
        api('/status')
          .then((data) => {
            setStatus(data)
            setDraft((prev) => (prev === null ? data.config : prev))
            setBaseline((prev) => (prev === null ? data.config : prev))
            setError('')
          })
          .catch((e) => setError(String((e && e.message) || e)))
      }, [])

      React.useEffect(() => {
        load()
        const timer = setInterval(load, POLL_MS)
        return () => clearInterval(timer)
      }, [load])

      const updateDraft = (patch) => {
        setDraft((prev) => (prev ? { ...prev, ...patch } : prev))
        setSaved(false)
        setError('')
      }

      const saveConfig = async (nextConfig) => {
        setBusy(true)
        setSaving(true)
        setError('')
        setSaved(false)
        try {
          const res = await api('/config', { method: 'POST', body: JSON.stringify(nextConfig) })
          setDraft(res.config)
          setBaseline(res.config)
          setSaved(true)
          setTimeout(() => setSaved(false), 1800)
          load()
        } catch (e) {
          setError(String((e && e.message) || e))
        } finally {
          setBusy(false)
          setSaving(false)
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
              ? `已触发 ${queuedCount} 个会话的 Trace 写入`
              : (upToDateCount > 0 ? '所有诊断会话的 Trace 均已是最新' : '当前没有需要写入 Trace 的诊断会话'),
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
          setNotice(abortedCount > 0 ? `已中止 ${abortedCount} 个 Trace 任务` : '当前无运行中的子 Agent 任务')
          setTimeout(() => setNotice(''), 2500)
          load()
        } catch (e) {
          setError(String((e && e.message) || e))
        } finally {
          setBusy(false)
        }
      }

      // 概览行上的状态只看宿主读回来的已保存配置；草稿里的开关还没生效，不算。
      const savedConfig = status && status.config ? status.config : null
      let overviewStatus = null
      if (savedConfig) {
        if (savedConfig.enabled) {
          overviewStatus = {
            tone: 'ok',
            label: '已启用 · ' + (savedConfig.report === 'off' ? '轻量档' : '完整报告'),
          }
        } else {
          overviewStatus = { tone: 'off', label: '未启用' }
        }
      } else if (error) {
        overviewStatus = { tone: 'warn', label: '状态读取失败' }
      }
      React.useEffect(() => {
        if (typeof props === 'object' && props !== null && typeof props.onStatus === 'function') props.onStatus(overviewStatus)
      }, [overviewStatus ? overviewStatus.tone + '|' + overviewStatus.label : ''])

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
      const diagnosisSessions = sessions.filter((s) => s && s.isDiagnose)
      const activityLog = (status && Array.isArray(status.activityLog)) ? status.activityLog : []
      const dirty = Boolean(baseline) && JSON.stringify(draft) !== JSON.stringify(baseline)

      const tabs = [
        h('div', { className: 'to-head' },
          embedded ? null : h('div', { className: 'to-title' }, 'Async Trace'),
          h('div', { className: 'to-sub' }, '开启后，主 Agent 通过 trace_note 记录关键判断，后台根据会话事件生成诊断 Trace 与报告。默认关闭。'),
        ),
        h('div', { className: 'to-card' },
          h('div', { className: 'to-switch-row', 'data-on': draft.enabled ? '1' : '0' },
            h('div', { className: 'to-switch-main' },
              h('div', { className: 'to-switch-head' },
                h('span', { className: 'to-switch-name' }, 'Async Trace'),
                h('span', { className: 'to-state', 'data-on': draft.enabled ? '1' : '0' },
                  h('span', { className: 'to-state-dot', 'aria-hidden': 'true' }),
                  draft.enabled ? '已开启' : '未开启',
                ),
              ),
              h('div', { className: 'to-sub' }, '点击「保存配置」后生效，无需重启。配置保存在仓库根目录的 .local/settings.json。'),
            ),
            h('button', {
              type: 'button',
              className: draft.enabled ? 'to-btn to-switch-btn' : 'to-btn to-btn-primary to-switch-btn',
              disabled: busy,
              onClick: () => updateDraft({ enabled: !draft.enabled }),
            }, draft.enabled ? '关闭 Async Trace' : '开启 Async Trace'),
          ),
          h('div', { className: 'to-grid' },
            h('label', { className: 'to-field', style: { gridColumn: '1 / -1' } },
              h('span', null, '报告模式'),
              h('select', {
                className: 'to-sel',
                value: draft.report === 'off' ? 'off' : 'full',
                onChange: (e) => updateDraft({ report: e.target.value }),
              },
                h('option', { value: 'full' }, '完整报告（默认）'),
                h('option', { value: 'off' }, '轻量模式（不生成报告）'),
              ),
            ),
          ),
          h('div', { className: 'to-hint' }, '完整报告在诊断收尾后由后台模型生成；轻量模式只记录关键判断和会话事件，不调用报告模型。'),
          h('div', { className: 'to-hint' }, '报告默认使用主 Agent 当前会话的模型。需要改用其他模型时，可在高级设置中覆盖 Provider 或 Model。'),
          h('details', { className: 'to-adv' },
            h('summary', null, '高级设置'),
            h('div', { className: 'to-grid' },
              h('label', { className: 'to-field' },
                h('span', null, '报告模型 Provider（留空则继承主 Agent）'),
                h('input', {
                  className: 'to-in',
                  value: draft.provider || '',
                  placeholder: '与主 Agent 相同',
                  onChange: (e) => updateDraft({ provider: e.target.value }),
                }),
              ),
              h('label', { className: 'to-field' },
                h('span', null, '报告模型 Model（留空则继承主 Agent）'),
                h('input', {
                  className: 'to-in',
                  value: draft.model || '',
                  placeholder: '与主 Agent 相同',
                  onChange: (e) => updateDraft({ model: e.target.value }),
                }),
              ),
            ),
          ),
          h('div', { className: 'to-foot' },
            h('button', {
              type: 'button',
              className: dirty ? 'to-btn to-btn-primary' : 'to-btn',
              disabled: busy || !dirty,
              onClick: () => saveConfig(draft),
            }, '保存配置'),
            h('button', { type: 'button', className: 'to-btn', disabled: busy, onClick: load }, '刷新状态'),
            h('span', {
              className: 'to-feedback',
              'data-kind': saving ? 'saving' : (dirty ? 'dirty' : (saved ? 'saved' : 'idle')),
              role: 'status',
              'aria-live': 'polite',
            }, saving ? '保存中……' : (dirty ? '有未保存的修改' : (saved ? '已保存' : ''))),
            notice ? h('span', { className: 'to-msg' }, notice) : null,
          ),
          error ? h('div', { className: 'to-err' }, error) : null,
        ),
        h('details', { className: 'to-adv to-status' },
          h('summary', null, '运行状态'),
          h('div', { className: 'to-status-body' },
            h('div', { className: 'to-panel' },
              h('div', { className: 'to-panel-hd' },
                h('span', null, '运行概况'),
                h('span', { className: 'to-sub' }, '每 3 秒刷新'),
              ),
              h('div', { className: 'to-facts' },
                h('div', { className: 'to-fact' },
                  h('span', { className: 'to-fact-k' }, '当前仓库'),
                  h('span', { className: 'to-fact-v' }, (status && status.mainRoot) || '未识别'),
                ),
                h('div', { className: 'to-fact' },
                  h('span', { className: 'to-fact-k' }, '最近结果'),
                  h('span', { className: 'to-fact-v' },
                    stats.lastSyncAt
                      ? (stats.lastResult || '已写入') + '（' + formatWhen(stats.lastSyncAt) + '）'
                      : '还没有写入过 Trace',
                  ),
                ),
                stats.lastError ? h('div', { className: 'to-fact' },
                  h('span', { className: 'to-fact-k' }, '最近错误'),
                  h('span', { className: 'to-fact-v', 'data-bad': '1' }, stats.lastError),
                ) : null,
              ),
            ),
            diagnosisSessions.length > 0 ? h('div', { className: 'to-panel' },
              h('div', { className: 'to-panel-hd' },
                h('span', null, '诊断会话（' + diagnosisSessions.length + '）'),
                h('span', { className: 'to-sub' }, '自动写入，也可手动写入'),
              ),
              h('div', { className: 'to-list' },
                diagnosisSessions.map((s) => {
                  const state = sessionState(s)
                  const retry = s.status === 'paused' || s.status === 'failed' || s.status === 'interrupted'
                  const hasFacts = Boolean(s.traceFile || s.lastError || (s.lastSkipReason && s.lastSkipReason !== s.lastError))
                  return h('div', { key: s.sessionId, className: 'to-item' },
                    h('div', { className: 'to-item-top' },
                      h('div', { className: 'to-item-left' },
                        h('span', { className: 'to-badge', 'data-st': state.tone }, state.label),
                        h('span', { className: 'to-sub' }, '会话'),
                        h('span', { className: 'to-mono', title: s.sessionId }, s.sessionId.replace(/^session-/, '').slice(0, 12)),
                      ),
                      s.active !== false && s.status !== 'running' && s.status !== 'manual' ? h('button', {
                        type: 'button',
                        className: 'to-btn to-btn-sm',
                        disabled: busy || !draft.enabled,
                        onClick: () => triggerSync(s.sessionId),
                      }, retry ? '重试写入' : '立即写入') : null,
                    ),
                    hasFacts ? h('div', { className: 'to-facts to-item-facts' },
                      s.traceFile ? h('div', { className: 'to-fact' },
                        h('span', { className: 'to-fact-k' }, 'Trace 文件'),
                        h('span', { className: 'to-fact-v' }, s.traceFile),
                      ) : null,
                      s.traceFile && s.currentStep != null ? h('div', { className: 'to-fact' },
                        h('span', { className: 'to-fact-k' }, '当前步骤'),
                        h('span', { className: 'to-fact-v' }, String(s.currentStep)),
                      ) : null,
                      s.traceFile && s.updatedAt ? h('div', { className: 'to-fact' },
                        h('span', { className: 'to-fact-k' }, '最近写入'),
                        h('span', { className: 'to-fact-v' }, formatWhen(s.updatedAt)),
                      ) : null,
                      s.lastSkipReason && s.lastSkipReason !== s.lastError ? h('div', { className: 'to-fact' },
                        h('span', { className: 'to-fact-k' }, '未写入原因'),
                        h('span', { className: 'to-fact-v' }, s.lastSkipReason),
                      ) : null,
                      s.lastError ? h('div', { className: 'to-fact' },
                        h('span', { className: 'to-fact-k' }, '失败原因'),
                        h('span', { className: 'to-fact-v', 'data-bad': '1' }, s.lastError),
                      ) : null,
                    ) : null,
                  )
                }),
              ),
            ) : h('div', { className: 'to-panel' },
              h('div', { className: 'to-empty-title' }, '还没有诊断会话记录'),
              h('div', { className: 'to-empty-desc' }, '开启 Async Trace 后开始诊断，这里会显示对应会话的 Trace 写入状态。'),
            ),
            activityLog.length > 0 ? h('div', { className: 'to-panel' },
              h('div', { className: 'to-panel-hd' },
                h('span', null, '最近活动（' + activityLog.length + '）'),
              ),
              h('div', { className: 'to-log' },
                activityLog.map((item, idx) =>
                  h('div', { key: item.at + '-' + idx, className: 'to-log-row' },
                    h('span', { className: 'to-mono to-sub to-log-time' }, shortTime(item.at)),
                    h('span', { className: 'to-log-lv to-log-time', 'data-lv': item.level || 'info' }, LEVEL_LABELS[item.level] || item.level || '信息'),
                    h('span', { className: 'to-log-msg' }, item.message),
                  ),
                ),
              ),
            ) : null,
            h('details', { className: 'to-debug' },
              h('summary', null, '排障信息'),
              h('div', { className: 'to-debug-body' },
                h('div', { className: 'to-hint' }, '以下是 Async Trace 依赖的 DSH 能力；全部显示「就绪」时无需处理。'),
                h('div', { className: 'to-pill-row' },
                  ['sessions', 'agents', 'subagents', 'systemPrompt', 'webServer'].map((k) =>
                    h('span', { key: k, className: 'to-pill', 'data-ok': caps[k] ? '1' : '0' },
                      (CAPABILITY_LABELS[k] || k) + '：' + (caps[k] ? '就绪' : '缺失'),
                    ),
                  ),
                ),
                h('div', { className: 'to-debug-stats' },
                  '已读取会话事件 ' + (stats.eventsSeen || 0) + ' 条，识别诊断会话 ' + (stats.diagnoseMatched || 0) + ' 个，报告生成中 ' + (stats.activeJobs || 0) + ' 个；' +
                  '累计写入成功 ' + (stats.totalSynced || 0) + ' 次，失败 ' + (stats.totalFailed || 0) + ' 次。',
                ),
              ),
            ),
          ),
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

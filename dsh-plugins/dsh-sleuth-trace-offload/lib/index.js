// dsh-sleuth-trace-offload v2 — issue #794 implementation.
// Host orchestration: dynamic trace_note tool, session-event collector, per-session
// deterministic writer calls, and a single-flight background report task.

import { createHash } from 'node:crypto'
import { mkdir, readFile, rename, rm, writeFile } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  DEFAULT_CONFIG, normalizeConfig, readOffloadConfig, readOffloadConfigSync, writeOffloadConfig,
} from './core.js'
import {
  createDshAdapter, isSubagentSession, isTurnEndEvent, sessionCwdOf, sessionModelOf,
} from './dsh-adapter.js'
import {
  buildMainBypassContext, buildManualFallbackContext, checkTraceWriteToolGuard, findSleuthRootSync, KNOWN_ACTIONS,
  looksLikeDiagnoseEvent,
} from './sleuth-contract.js'
import { buildPlan, buildReportSnapshotText, extractRawNotes, validateNote } from './collector.js'
import { runStore, runTraceTransition, runReportLint, resolvePython } from './store.js'
import { buildReportPrompt, extractJsonObject, validateReportPayload, reportTempName } from './report.js'

export const name = 'dsh-sleuth-trace-offload'
export const inject = []

const ROUTE_PREFIX = '/trace-offload/api'
const MAX_ACTIVITY = 50
const MAX_SNAPSHOT_CHARS = 140_000
const MAX_RECORD_CHARS = 60_000

function pushActivity(activity, level, sessionId, message) {
  activity.push({ at: new Date().toISOString(), level, sessionId: sessionId || '', message })
  if (activity.length > MAX_ACTIVITY) activity.splice(0, activity.length - MAX_ACTIVITY)
}

function clipChars(text, limit, marker = '\n… [已截断]') {
  const s = String(text || '')
  return s.length <= limit ? s : s.slice(0, limit) + marker
}

const NOTE_PROPERTIES = {
  step: { type: 'integer', minimum: 1, maximum: 6, description: '诊断流程步骤 1–6，按实际发生原样填写，不单调抬升' },
  action: { type: 'string', enum: [...KNOWN_ACTIONS], description: '沿用现有动作词表' },
  output: { type: 'string', description: '给用户的结论或动作' },
  reason: { type: 'string', description: '当时的判断依据；漏写会成为缺口变量，不会自动生成' },
  case: { type: 'string' },
  outcome: { type: 'string', enum: ['pending', 'resolved', 'not_resolved', 'partial', 'hit', 'miss', 'skipped'] },
  summary: { type: 'string', description: '收尾时给人读的摘要：全路第一句先写能单独读懂的问题与结论（状态条标题取这句），后面按现象（含读数）、排除链、根因、处置、状态五块写，合计不超过 600 字；快路一句话即可。同一条 note 同时写 summary 与 transition.summary 时以本条为准。' },
  last_action: { type: 'string', description: '还在等用户什么（面板等待提示）' },
  missing: { type: 'string', description: '还缺什么材料/证据' },
  scope: { type: 'string', enum: ['quick', 'full'], description: '第一次判断时声明本次诊断范围' },
  resume_from: { type: 'string', description: '新会话续接旧诊断时，旧 trace 的 session_id（或文件名）；只在续接会话第一次 trace_note 时写' },
  report: { type: 'boolean', description: '全路收尾时设为 true，请求生成/修订报告' },
  report_requested: { type: 'boolean' },
  routed: { type: 'array', items: { type: 'string' } },
  purpose: { type: 'string' },
  capability: { type: 'string' },
  symptom: { type: 'string' },
  keyword: { type: 'string' },
  ref_id: { type: 'string' },
  verdict: { type: 'string' },
  check: { type: 'string' },
  steps_executed: { type: 'array', items: { type: 'integer' } },
  branch_taken: { type: 'string' },
  gap: { type: 'string' },
  conflict: { type: 'string' },
  report_file: { type: 'string', description: '只填 traces/<单文件名>.report.md 形式的相对路径，不要求文件已存在；其他写法会被丢弃并记入 gaps' },
  considered_candidates: { type: 'array', items: { type: 'string' } },
  namespaces: { type: 'array', items: { type: 'string' } },
  n_cases: { type: 'integer' },
  files: { type: 'array', items: { type: 'string' } },
  tool_calls: { type: 'array', items: { type: 'string' } },
  primary: { type: 'string' },
  platform: { type: 'string' },
  repo: { type: 'string' },
  ref: { type: 'string' },
  domain: { type: 'string' },
  layer: { type: 'string' },
  category: { type: 'string' },
  branch: { type: 'string' },
  workload_type: { type: 'string' },
  workload_type_source: { type: 'string' },
  detected_framework: { type: 'string' },
  detected_platform: { type: 'string' },
  detected_category: { type: 'string' },
  evidence_refs: { type: 'array', items: { type: 'string' }, description: '工具调用 id、文件路径或命令行；不填会话事件序号' },
  excluded_cases: { type: 'array', items: { type: 'string' } },
  cases_used: {
    type: 'array',
    description: '本单最终用过的 case（含只当线索的）：每项 {id, compat_state, used_fields}；只过 quickly_check 被筛掉的不记。',
    items: {
      type: 'object',
      properties: {
        id: { type: 'string' },
        compat_state: { type: 'string', enum: ['match', 'mismatch', 'unknown'] },
        used_fields: { type: 'array', items: { type: 'string' }, minItems: 1 },
      },
      required: ['id', 'compat_state', 'used_fields'],
    },
  },
  sediment_candidates: { type: 'array', items: { type: 'object', additionalProperties: true } },
  transition: {
    type: 'object', additionalProperties: false,
    properties: {
      to: { type: 'string', enum: ['resolved', 'escalated', 'archived', 'in_progress'] },
      kind: { type: 'string' },
      severity: { type: 'string', enum: ['benign', 'service-affecting', 'data-loss-risk'] },
      fix_emitted: { type: 'boolean' },
      stop_reason: { type: 'string' },
      summary: { type: 'string', description: '旧入口的兜底：仅当本条 note 没写 summary 时才写入顶层 summary；新调用请用 note 级 summary。' },
      note: { type: 'string' },
      handed_to: { type: 'string' },
      duplicate_of: { type: 'string' },
    },
    required: ['to'],
  },
}

export const TRACE_NOTE_TOOL = Object.freeze({
  name: 'trace_note',
  description: '记录诊断中的关键判断、对用户反馈的理解和收尾确认。每完成一个关键判断就尽快调用，不要把整轮判断攒到最后一次调用。后台会从会话日志读取这些判断并生成 trace 与报告；调用只做参数校验，立即返回。一次调用可传多条 notes。不要用它重复写整段流程；只写只有此刻才能确认的判断。',
  parameters: {
    type: 'object',
    additionalProperties: false,
    properties: {
      notes: {
        type: 'array', minItems: 1,
        items: {
          type: 'object', additionalProperties: false,
          properties: NOTE_PROPERTIES,
          required: ['step', 'action', 'output', 'reason'],
        },
      },
    },
    required: ['notes'],
  },
  output: {
    schema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        ok: { type: 'boolean' },
        message: { type: 'string' },
        errors: { type: 'array', items: { type: 'string' } },
      },
      required: ['ok', 'message'],
    },
    render: (_args, value) => [{ type: 'text', text: value.message || (value.ok ? '已记录' : 'trace_note 被拒绝') }],
  },
  host: 'independent',
  async execute(args) {
    const notes = Array.isArray(args && args.notes) ? args.notes : []
    if (notes.length === 0) return { ok: false, message: 'trace_note 被拒绝：notes 不能为空', errors: ['notes 不能为空'] }
    const errors = []
    for (let i = 0; i < notes.length; i++) {
      const v = validateNote(notes[i])
      if (!v.ok) errors.push(`notes[${i}]: ${v.errors.join('；')}`)
    }
    if (errors.length) return { ok: false, message: `trace_note 被拒绝：${errors.join(' | ')}`, errors }
    return { ok: true, message: `已记录 ${notes.length} 条判断`, errors: [] }
  },
})

function readSessionEvents(session) {
  if (!session) return []
  if (typeof session.snapshotEvents === 'function') {
    try {
      const seq = Number.isFinite(session.seq) ? session.seq : undefined
      const out = seq !== undefined ? session.snapshotEvents(0, seq) : session.snapshotEvents()
      return Array.isArray(out) ? out : []
    } catch {}
  }
  if (Array.isArray(session.events)) return session.events
  return []
}

function makeInitialState(session) {
  return {
    session,
    id: session.id,
    root: '',
    // Restored sessions may arrive without replaying old events through onSessionEvent;
    // seed from the session history (which still carries the explicit diagnosis signal).
    isDiagnose: readSessionEvents(session).some((ev) => looksLikeDiagnoseEvent(ev)),
    pendingTurnEnd: false,
    lastSeq: 0,
    timer: null,
    running: false,
    queued: false,
    flushPromise: null,
    lastPlanInfo: null,
    lastSummary: null,
    traceFile: '',
    reportStatus: '',
    reportBasisSeq: null,
    resumeOffset: 0,
    reportRunning: false,
    reportQueued: false,
    reportForceQueued: false,
    lastReportAttemptSubstantive: null,
    lastError: '',
    lastSkipReason: '',
    updatedAt: new Date().toISOString(),
    consecutiveFailures: 0,
    status: 'idle',
    manualFallback: false,
    conflictFile: '',
  }
}

export function apply(ctx, pluginConfig = {}) {
  const dsh = createDshAdapter(ctx)
  const configuredRepo = String(pluginConfig && pluginConfig.repo || '').trim()
  const injectedReportModel = typeof pluginConfig?.reportModel === 'function' ? pluginConfig.reportModel : null
  const injectedReportLint = typeof pluginConfig?.reportLint === 'function' ? pluginConfig.reportLint : null
  const injectedRunStore = typeof pluginConfig?.runStore === 'function' ? pluginConfig.runStore : null
  const injectedRunTransition = typeof pluginConfig?.runTransition === 'function' ? pluginConfig.runTransition : null
  const callStore = (args) => (injectedRunStore ? injectedRunStore(args) : runStore(args))
  const callTransition = (args) => (injectedRunTransition ? injectedRunTransition(args) : runTraceTransition(args))
  const activity = []
  const sessions = new Map()
  const activeSubagentIds = new Set()
  const stats = {
    eventsSeen: 0, diagnoseMatched: 0, totalSynced: 0, totalFailed: 0, totalReports: 0,
    lastSyncAt: '', lastResult: '', lastError: '', activeJobs: 0,
  }

  let toolsService = null
  const toolDisposers = new Map()
  let disposed = false

  function sessionAwareNoteTool() {
    return {
      ...TRACE_NOTE_TOOL,
      async execute(args, exec) {
        const sess = exec && exec.agent && exec.agent.session
        const st = sess && sess.id ? sessions.get(sess.id) : null
        if (st && st.manualFallback) {
          return {
            ok: false,
            message: `本会话已退回手工 trace，trace_note 未记录；请按手工 trace 路径维护（${st.conflictFile ? `traces/${st.conflictFile}` : '已有 trace'}）。`,
            errors: ['本会话已退回手工 trace'],
          }
        }
        return TRACE_NOTE_TOOL.execute(args)
      },
    }
  }

  function sessionAwareSedimentTool() {
    return {
      name: 'trace_sediment_state',
      description: '在 Trace 外置模式下回写来源 trace 的沉淀状态。to-postmortem 产出草稿后传 session（来源 trace 的单号，traces/<session>.yaml 的文件名主干）与 state=submitted、inboxPath；knowledge-groom 转正后传 state=knowledge 或 archived 与 caseId。工具内部走 trace_transition 的词表、按会话写锁与 sediment_history 审计；只改沉淀这一条轴，不改 status、ending、报告或 trace 事件。',
      parameters: {
        type: 'object', additionalProperties: false,
        properties: {
          session: { type: 'string', description: '来源 trace 的单号：traces/<session>.yaml 的文件名主干（不是 DSH 会话号）' },
          state: { type: 'string', enum: ['none', 'submitted', 'knowledge', 'archived'], description: '沉淀状态；to-postmortem 只写 submitted，knowledge/archived 由 knowledge-groom 转正时写' },
          caseId: { type: 'string', description: '升格后的 case id；state=knowledge/archived 时由 knowledge-groom 传' },
          inboxPath: { type: 'string', description: '草稿相对仓库根的路径；state=submitted 时由 to-postmortem 传' },
        },
        required: ['session', 'state'],
      },
      output: {
        schema: {
          type: 'object', additionalProperties: false,
          properties: {
            ok: { type: 'boolean' },
            message: { type: 'string' },
            code: { type: 'string' },
          },
          required: ['ok', 'message'],
        },
        render: (_args, value) => [{ type: 'text', text: value.message || (value.ok ? '已记录沉淀状态' : '沉淀状态写入失败') }],
      },
      host: 'independent',
      async execute(args, exec) {
        const sess = exec && exec.agent && exec.agent.session
        if (!sess) return { ok: false, message: 'trace_sediment_state 只能在会话内调用' }
        const root = rootForSession(sess)
        if (!root) return { ok: false, message: '找不到 ascend-sleuth 检出，无法回写沉淀状态' }
        let cfg = {}
        try { cfg = readOffloadConfigSync(root) } catch {}
        if (!cfg || cfg.enabled !== true) {
          return { ok: false, message: 'Trace 外置模式未开启：请按对应 skill 用 trace_transition.py --field sedimented 回写' }
        }
        const st = sessions.get(sess.id)
        if (st && st.manualFallback) {
          return { ok: false, message: '本会话已退回手工 trace：请用 trace_transition.py --field sedimented 回写沉淀状态' }
        }
        const session = String(args && args.session || '').trim()
        if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,180}$/.test(session)) {
          return { ok: false, message: '来源 trace 单号不合法：填 traces/<单号>.yaml 的文件名主干' }
        }
        const state = String(args && args.state || '')
        if (!['none', 'submitted', 'knowledge', 'archived'].includes(state)) {
          return { ok: false, message: 'state 只能是 none、submitted、knowledge、archived' }
        }
        const caseId = args && args.caseId !== undefined ? String(args.caseId).trim() : ''
        if (caseId && !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,120}$/.test(caseId)) {
          return { ok: false, message: 'caseId 不合法' }
        }
        const inboxPath = args && args.inboxPath !== undefined ? String(args.inboxPath).trim() : ''
        const res = await callTransition({
          root, python: cfg.python || '', session, state, caseId, inboxPath,
        })
        if (res && res.ok) {
          return { ok: true, message: `已记录：${session} 的沉淀状态 → ${state}${caseId ? '（' + caseId + '）' : ''}` }
        }
        return {
          ok: false,
          code: String((res && res.code) || 'E_WRITE'),
          message: String((res && res.message) || '沉淀状态写入失败'),
        }
      },
    }
  }

  function ensureToolsRegistered(enabled) {
    if (!toolsService || disposed) return
    if (enabled) {
      for (const tool of [sessionAwareNoteTool(), sessionAwareSedimentTool()]) {
        if (toolDisposers.has(tool.name)) continue
        try {
          const ret = toolsService.register(tool)
          toolDisposers.set(tool.name, typeof ret === 'function' ? ret : () => {})
        } catch (err) {
          stats.lastError = `${tool.name} 工具注册失败：${String(err && err.message || err)}`
        }
      }
    } else if (toolDisposers.size) {
      for (const dispose of toolDisposers.values()) {
        try { dispose() } catch {}
      }
      toolDisposers.clear()
    }
  }

  function syncToolForConfig(root) {
    if (!root) return
    const cfg = readOffloadConfigSync(root)
    ensureToolsRegistered(cfg.enabled === true)
  }

  ctx.inject(['tools'], (toolsCtx) => {
    toolsService = (toolsCtx && toolsCtx.tools) || (toolsCtx && typeof toolsCtx.get === 'function' ? toolsCtx.get('tools') : null)
    if (configuredRepo) syncToolForConfig(configuredRepo)
    return () => {
      for (const dispose of toolDisposers.values()) {
        try { dispose() } catch {}
      }
      toolDisposers.clear()
      toolsService = null
    }
  })

  function rootForSession(session) {
    if (configuredRepo) return configuredRepo
    return findSleuthRootSync(sessionCwdOf(session))
  }

  function isDiagnosisSession(session) {
    if (!session) return false
    const st = sessions.get(session.id)
    if (st) return st.isDiagnose === true
    return readSessionEvents(session).some((ev) => looksLikeDiagnoseEvent(ev))
  }

  function promptTextFor(sess, cfg) {
    if (!cfg || cfg.enabled !== true) return ''
    const st = sess ? sessions.get(sess.id) : null
    if (st && st.manualFallback) {
      return buildManualFallbackContext({ filename: st.conflictFile || '' })
    }
    if (!isDiagnosisSession(sess)) return ''
    return buildMainBypassContext(cfg.report)
  }

  function buildRecordText(planInfo) {
    const record = {
      trace: planInfo.trace,
      gaps: planInfo.gaps,
      current_step: planInfo.plan.header.current_step,
    }
    return clipChars(JSON.stringify(record, null, 2), MAX_RECORD_CHARS)
  }

  async function callReportModel(st, prompt, basisSeq) {
    if (injectedReportModel) {
      return await injectedReportModel({ sessionId: st.id, prompt, basisSeq, session: st.session, root: st.root, config: st.config })
    }
    const parentAgent = typeof dsh.getLiveAgent === 'function' ? dsh.getLiveAgent(st.session.id) : null
    const target = dsh.resolveLlmTarget(st.session, parentAgent, st.config)
    if (!target || !dsh.hasDirectLlm()) throw new Error('没有可用的报告模型路由')
    const messages = [
      { role: 'system', content: [{ type: 'text', text: '你是昇腾 NPU 诊断报告作者。只输出一个严格 JSON 对象，不输出额外文字。' }] },
      { role: 'user', content: [{ type: 'text', text: prompt }] },
    ]
    const res = await dsh.streamDirectLlm({
      provider: target.provider,
      model: target.model,
      messages,
      sessionId: `trace-offload-report-${st.id}`,
    })
    return res.text
  }

  async function runReportJob(st) {
    if (disposed) return
    st.reportRunning = true
    stats.activeJobs = Math.max(0, stats.activeJobs + 1)
    const block = Number.isFinite(st.lastSeq) ? st.lastSeq : 0
    const events = readSessionEvents(st.session)
    const maxSeq = Math.max(0, ...events.map((e, i) => Number.isFinite(Number(e && e.seq)) ? Number(e.seq) : i + 1))
    const resumeOffset = Number(st.resumeOffset || (st.lastSummary && st.lastSummary.resume_offset) || 0)
    const basisSeq = resumeOffset + maxSeq
    const planInfo = st.lastPlanInfo
    const recordText = planInfo ? buildRecordText(planInfo) : '{}'
    const snapshotText = clipChars(buildReportSnapshotText(events, maxSeq), MAX_SNAPSHOT_CHARS)
    const previous = (st.lastSummary && st.lastSummary.panel_fields) || {}
    let previousReportText = ''
    try {
      previousReportText = await readFile(join(st.root, 'traces', st.traceFile.replace(/\.yaml$/, '.report.md')), 'utf8')
    } catch {}
    const prompt = buildReportPrompt({
      sessionId: st.id, basisSeq, recordText, snapshotText, previousPanelFields: previous,
      previousReportText: clipChars(previousReportText, 16000),
    })
    st.lastReportAttemptSubstantive = st.lastSummary ? st.lastSummary.substantive_seq : null
    const config = st.config || { ...DEFAULT_CONFIG }
    // report-start 落 running；失败立刻重试一次。仍失败就把失败写进 trace，但继续生成——
    // 报告若最终成功，apply-report 会把它写回 ok。
    let started = null
    let startFailure = ''
    for (let attempt = 0; attempt < 2 && !(started && started.ok); attempt++) {
      try {
        const res = await callStore({
          root: st.root,
          command: 'report-start',
          plan: { harness_session: st.id, filename: st.traceFile, basis_seq: basisSeq },
          python: config.python,
        })
        if (res && res.ok) {
          started = res
          break
        }
        startFailure = (res && (res.code || res.message)) || '未知错误'
      } catch (err) {
        startFailure = String((err && err.message) || err)
      }
    }
    if (started && started.ok) {
      st.reportStatus = started.report_status || 'running'
      st.lastSummary = { ...(st.lastSummary || {}), ...started }
    } else {
      const reason = String(startFailure || '未知错误').slice(0, 200)
      const reportStartError = `report-start: ${reason}`.slice(0, 800)
      pushActivity(activity, 'warn', st.id, `报告状态写入失败：${reason}`)
      st.reportStatus = 'failed'
      st.lastSummary = { ...(st.lastSummary || {}), report_status: 'failed', report_error: reportStartError }
      try {
        await callStore({
          root: st.root,
          command: 'report-fail',
          plan: { harness_session: st.id, filename: st.traceFile, basis_seq: basisSeq, error: reportStartError },
          python: config.python,
        })
      } catch {}
    }
    const maxAttempts = Math.max(1, Math.min(5, Number(config.maxReportAttempts) || 3))
    const backoffMs = Math.max(0, Number(config.reportBackoffMs) || 0)
    let lastError = ''
    let retryHint = ''
    let success = false
    for (let attempt = 1; attempt <= maxAttempts; attempt++) {
      const stem = st.traceFile.replace(/\.yaml$/, '')
      const finalName = `${stem}.report.md`
      const tempName = reportTempName(stem)
      const tmpPath = join(st.root, 'traces', tempName)
      let tempWritten = false
      try {
        const raw = await callReportModel(st, prompt + retryHint, basisSeq)
        const payload = typeof raw === 'string' ? extractJsonObject(raw) : raw
        const val = validateReportPayload(payload)
        if (!val.ok) throw new Error(`报告输出不合法：${val.errors.join('；')}`)
        await mkdir(join(st.root, 'traces'), { recursive: true })
        await writeFile(tmpPath, payload.report_md, 'utf8')
        tempWritten = true
        const tracePath = join(st.root, 'traces', st.traceFile)
        const lint = injectedReportLint
          ? await injectedReportLint({ root: st.root, reportPath: tmpPath, tracePath, text: payload.report_md })
          : await runReportLint({ root: st.root, reportPath: tmpPath, tracePath, python: config.python })
        if (!lint || !lint.ok) throw new Error(`报告结构校验失败：${(lint && lint.output) || '未知错误'}`)
        const finalPath = join(st.root, 'traces', finalName)
        await rm(finalPath, { force: true })
        await rename(tmpPath, finalPath)
        tempWritten = false
        const hash = createHash('sha256').update(payload.report_md).digest('hex').slice(0, 8)
        const res = await callStore({
          root: st.root,
          command: 'apply-report',
          plan: {
            harness_session: st.id,
            filename: st.traceFile,
            report_update: {
              report_file: finalName,
              panel_fields: payload.panel_fields || {},
              basis_seq: basisSeq,
              basis_version: `v${basisSeq}`,
              report_event_id: `report:${basisSeq}:${hash}`,
            },
          },
          python: config.python,
        })
        if (!res.ok) throw new Error(res.message || res.code || '报告写回失败')
        st.traceFile = res.filename || st.traceFile
        st.lastSummary = { ...(st.lastSummary || {}), ...res }
        st.reportStatus = res.report_status || 'ok'
        st.reportBasisSeq = res.report_basis_seq
        stats.totalReports += 1
        stats.lastResult = `报告已生成：${st.traceFile.replace(/\.yaml$/, '.report.md')}`
        stats.lastError = ''
        success = true
        break
      } catch (err) {
        lastError = String((err && err.message) || err)
        retryHint = `\n\n上一次输出未通过检查，请修正后重新输出完整 JSON：${lastError.slice(0, 1500)}`
        if (tempWritten) await rm(tmpPath, { force: true }).catch(() => {})
        if (attempt < maxAttempts && backoffMs > 0) await new Promise((r) => setTimeout(r, backoffMs * attempt))
      }
    }
    if (!success) {
      await callStore({
        root: st.root,
        command: 'report-fail',
        plan: { harness_session: st.id, filename: st.traceFile, basis_seq: basisSeq, error: lastError },
        python: config.python,
      }).catch(() => {})
      st.reportStatus = 'failed'
      st.lastSummary = { ...(st.lastSummary || {}), report_status: 'failed', report_error: lastError }
      stats.totalFailed += 1
      stats.lastError = lastError
      pushActivity(activity, 'warn', st.id, `报告失败（${lastError.slice(0, 120)}）`)
    } else {
      pushActivity(activity, 'info', st.id, `报告已写入 ${st.traceFile.replace(/\.yaml$/, '.report.md')}`)
    }
    if (success && st.reportStatus === 'stale') st.reportQueued = true
    st.reportRunning = false
    stats.activeJobs = Math.max(0, stats.activeJobs - 1)
    if (st.reportQueued && !disposed) {
      const force = st.reportForceQueued === true
      st.reportQueued = false
      st.reportForceQueued = false
      maybeStartReport(st, true, { force }).catch(() => {})
    }
  }

  function maybeStartReport(st, allow, opts = {}) {
    const force = opts.force === true
    if (disposed || !allow || st.reportRunning) {
      if (st.reportRunning) {
        st.reportQueued = true
        if (force) st.reportForceQueued = true
      }
      return Promise.resolve()
    }
    if (String((st.config || {}).report || 'full') === 'off') return Promise.resolve()
    const sum = st.lastSummary || {}
    if (String(sum.scope || '') !== 'full' || !sum.report_requested) return Promise.resolve()
    const status = String(sum.report_status || '')
    const substantive = Number(sum.substantive_seq || 0)
    const basis = sum.report_basis_seq
    const needs = status !== 'ok' || (basis !== null && basis !== undefined && substantive > Number(basis))
    if (!needs) return Promise.resolve()
    if (status === 'failed' && st.lastReportAttemptSubstantive === substantive && !force) return Promise.resolve()
    return runReportJob(st)
  }

  async function doFlush(st, { allowReport = false } = {}) {
    if (!st.session || disposed) return
    const root = rootForSession(st.session)
    if (!root) return
    st.root = root
    const config = readOffloadConfigSync(root)
    st.config = config
    if (!config.enabled) return
    if (st.manualFallback) return
    syncToolForConfig(root)
    const events = readSessionEvents(st.session)
    if (!events.length) return
    const planInfo = buildPlan({ sessionId: st.id, events, options: { model: sessionModelOf(st.session), reportMode: config.report } })
    st.lastPlanInfo = planInfo
    if (planInfo.deferredResume) return
    if (planInfo.notes.length === 0 && planInfo.facts.length === 0) return
    st.status = 'running'
    const res = await callStore({ root, plan: planInfo.plan, python: config.python })
    if (!res.ok) {
      if (res.code === 'E_MANUAL_TRACE') {
        const reason = res.message || '目标 Trace 已存在且不是由本插件生成，未覆盖'
        st.manualFallback = true
        st.status = 'manual'
        st.conflictFile = res.filename || ''
        st.lastError = ''
        st.lastSkipReason = res.filename ? `${reason}（traces/${res.filename}）` : reason
        pushActivity(activity, 'warn', st.id, `已退回手工 trace：${st.lastSkipReason}`)
        return
      }
      st.status = 'failed'
      st.lastError = res.message || res.code || '写入失败'
      st.lastSkipReason = st.lastError
      stats.totalFailed += 1
      stats.lastError = st.lastError
      pushActivity(activity, 'warn', st.id, `Trace 写入失败：${st.lastError}`)
      return
    }
    st.status = 'idle'
    st.traceFile = res.filename
    st.lastSummary = res
    st.reportStatus = res.report_status || ''
    st.reportBasisSeq = res.report_basis_seq
    st.resumeOffset = Number(res.resume_offset || 0)
    st.consecutiveFailures = 0
    st.lastError = ''
    st.updatedAt = new Date().toISOString()
    stats.totalSynced += 1
    stats.lastSyncAt = new Date().toISOString()
    stats.lastResult = `${res.created ? '新建' : '更新'} ${res.filename}（当前步骤 ${res.current_step ?? 0}）`
    stats.lastError = ''
    await maybeStartReport(st, allowReport)
  }

  async function flushNow(st, opts = {}) {
    if (st.flushPromise) {
      st.queued = true
      return st.flushPromise
    }
    st.flushPromise = (async () => {
      try {
        let first = true
        do {
          st.queued = false
          await doFlush(st, { allowReport: opts.allowReport === true && first })
          first = false
        } while (st.queued)
      } finally {
        st.flushPromise = null
      }
    })()
    return st.flushPromise
  }

  function scheduleFlush(st) {
    if (st.timer) return
    st.timer = setTimeout(() => {
      st.timer = null
      flushNow(st, { allowReport: st.pendingTurnEnd }).catch((err) => {
        st.lastError = String((err && err.message) || err)
        stats.lastError = st.lastError
      }).finally(() => { st.pendingTurnEnd = false })
    }, 30)
  }

  // Prompt bypass context (only when enabled for the session's repo).
  dsh.registerPromptContext({
    name: 'sleuth-trace-offload',
    order: 250,
    interpolate: false,
    text: (context) => {
      if (dsh.isSubagentAssembly(null, context, activeSubagentIds)) return ''
      const sess = dsh.resolveSessionFromAssembleContext(context)
      const root = rootForSession(sess)
      if (!root) return ''
      const cfg = readOffloadConfigSync(root)
      syncToolForConfig(root)
      return promptTextFor(sess, cfg)
    },
  })

  dsh.onPromptAssemble(async (assembly, context, next) => {
    const result = await next()
    if (dsh.isSubagentAssembly(result, context, activeSubagentIds)) return result
    const sess = dsh.resolveSessionFromAssembleContext(context)
    const root = rootForSession(sess)
    if (!root) return result
    const cfg = readOffloadConfigSync(root)
    if (!cfg.enabled) return result
    const existing = Array.isArray(result.contexts) ? result.contexts : []
    if (existing.some((c) => c && c.name === 'sleuth-trace-offload')) return result
    const text = promptTextFor(sess, cfg)
    if (!text) return result
    return { ...result, contexts: [...existing, { name: 'sleuth-trace-offload', text }] }
  })

  dsh.registerToolGuard((exec) => {
    if (!exec || !exec.agent) return undefined
    const sess = exec.agent.session
    if (!sess || isSubagentSession(sess)) return undefined
    const cwd = sessionCwdOf(sess)
    const { sleuthRoot, enabled } = (() => {
      const root = configuredRepo || findSleuthRootSync(cwd)
      if (!root) return { sleuthRoot: '', enabled: false }
      return { sleuthRoot: root, enabled: readOffloadConfigSync(root).enabled }
    })()
    if (!sleuthRoot || !enabled) return undefined
    const st = sessions.get(sess.id)
    if (st && st.manualFallback) return undefined
    // 外置写保护只约束进入诊断/外置 trace 的会话；同一个仓库里的普通维护会话
    // 不该因为仓库开了 trace_offload 就被禁写 traces/。
    if (!isDiagnosisSession(sess)) return undefined
    return checkTraceWriteToolGuard({ toolName: exec.name, args: exec.arguments, cwd, sleuthRoot })
  })

  dsh.onSessionEvent((session, event) => {
    if (!session || !event) return
    if (isSubagentSession(session)) return
    stats.eventsSeen += 1
    let st = sessions.get(session.id)
    if (!st) {
      st = makeInitialState(session)
      sessions.set(session.id, st)
    }
    st.session = session
    st.lastSeq = Math.max(st.lastSeq || 0, Number.isFinite(Number(event.seq)) ? Number(event.seq) : 0)
    const root = rootForSession(session)
    if (!root) return
    st.root = root
    const cfg = readOffloadConfigSync(root)
    st.config = cfg
    if (!cfg.enabled) return
    syncToolForConfig(root)
    if (st.manualFallback) return
    if (!st.isDiagnose && looksLikeDiagnoseEvent(event)) {
      st.isDiagnose = true
      stats.diagnoseMatched += 1
    }
    if (!st.isDiagnose) return
    if (isTurnEndEvent(event)) st.pendingTurnEnd = true
    scheduleFlush(st)
  })

  // Ensure the deterministic trace flush (and on headless CLI, the report job)
  // completes before the turn closes and the process exits. Desktop keeps the
  // report asynchronous so the user-facing reply is not held up by report writing.
  dsh.onTurnStopping(async (payload) => {
    const sess = payload && payload.agent ? payload.agent.session : null
    if (!sess) return
    const st = sessions.get(sess.id)
    if (!st || !st.isDiagnose) return
    if (st.timer) { clearTimeout(st.timer); st.timer = null }
    const task = (async () => {
      if (st.flushPromise) await st.flushPromise.catch(() => {})
      await flushNow(st, { allowReport: true })
    })()
    if (dsh.capabilities().webServer) {
      task.catch((err) => { st.lastError = String((err && err.message) || err) })
    } else {
      await task.catch((err) => { st.lastError = String((err && err.message) || err) })
    }
  })

  dsh.onSessionDisposed((session) => {
    if (!session) return
    const st = sessions.get(session.id)
    if (st && st.timer) clearTimeout(st.timer)
    sessions.delete(session.id)
  })

  // Minimal settings API compatible with the existing client fields.
  dsh.registerHttpPrefix(ROUTE_PREFIX, async (req, res) => {
    const send = (status, payload) => {
      res.setHeader('Cache-Control', 'no-store')
      res.setHeader('Content-Type', 'application/json; charset=utf-8')
      res.writeHead(status)
      res.end(JSON.stringify(payload))
    }
    try {
      const pathname = (req.url || '').slice(ROUTE_PREFIX.length).split('?')[0]
      const rootForStatus = configuredRepo
        || (dsh.listMainSessions ? dsh.listMainSessions().map((s) => findSleuthRootSync(sessionCwdOf(s))).find(Boolean) : '')
        || [...sessions.values()].map((s) => s.root).find(Boolean) || ''
      const cfg = rootForStatus ? readOffloadConfigSync(rootForStatus) : { ...DEFAULT_CONFIG }
      if (req.method === 'GET' && pathname === '/status') {
        const list = [...sessions.values()].map((st) => ({
          sessionId: st.id,
          lastSyncedSeq: st.lastSeq,
          currentSeq: st.lastSeq,
          pendingEvents: 0,
          traceFile: st.traceFile,
          currentStep: st.lastSummary ? st.lastSummary.current_step : null,
          isDiagnose: st.isDiagnose,
          status: st.status,
          manualFallback: st.manualFallback,
          conflictFile: st.conflictFile,
          consecutiveFailures: st.consecutiveFailures,
          updatedAt: st.updatedAt,
          lastError: st.lastError,
          lastResult: st.lastSummary ? `${st.lastSummary.filename}（当前步骤 ${st.lastSummary.current_step ?? 0}）` : '',
          lastSkipReason: st.lastSkipReason,
          active: true,
        }))
        send(200, {
          ok: true, mainRoot: rootForStatus, config: cfg,
          capabilities: dsh.capabilities(), debug: dsh.debugInfo ? dsh.debugInfo() : {},
          stats: { ...stats }, sessions: list, activeSubagents: [], activityLog: activity.slice(),
        })
        return
      }
      if (req.method === 'POST' && pathname === '/config') {
        let body = ''
        for await (const chunk of req) { body += chunk; if (body.length > 16384) { send(413, { error: '请求体过大' }); return } }
        let parsed = {}
        try { parsed = body ? JSON.parse(body) : {} } catch { send(400, { error: '请求体 JSON 格式错误' }); return }
        if (!rootForStatus) { send(400, { error: '未定位到 ascend-sleuth 仓库根目录' }); return }
        const saved = await writeOffloadConfig(rootForStatus, parsed)
        syncToolForConfig(rootForStatus)
        send(200, { ok: true, mainRoot: rootForStatus, config: saved })
        return
      }
      if (req.method === 'POST' && pathname === '/sync') {
        let body = ''
        for await (const chunk of req) { body += chunk }
        let parsed = {}
        try { parsed = body ? JSON.parse(body) : {} } catch {}
        const target = parsed && parsed.sessionId ? sessions.get(String(parsed.sessionId)) : null
        const list = target ? [target] : [...sessions.values()]
        const queued = []
        const skipped = []
        for (const st of list) {
          if (st && st.session) {
            if (st.manualFallback) {
              skipped.push({ sessionId: st.id, reason: '本会话已退回手工 trace，插件不接管' })
              continue
            }
            st.pendingTurnEnd = true
            await flushNow(st, { allowReport: true }).catch(() => {})
            if (st.manualFallback) skipped.push({ sessionId: st.id, reason: '本会话已退回手工 trace，插件不接管' })
            else queued.push(st.id)
          }
        }
        send(200, { ok: true, queued, skipped, alreadyUpToDate: [] })
        return
      }
      if (req.method === 'POST' && pathname === '/report-retry') {
        let body = ''
        for await (const chunk of req) { body += chunk; if (body.length > 16384) { send(413, { error: '请求体过大' }); return } }
        let parsed = {}
        try { parsed = body ? JSON.parse(body) : {} } catch { send(400, { error: '请求体 JSON 格式错误' }); return }
        const sessionId = parsed && parsed.sessionId ? String(parsed.sessionId) : ''
        const st = sessionId ? sessions.get(sessionId) : null
        const fail = (code, message) => send(200, { ok: false, code, message })
        if (!st || !st.session) { fail('E_NO_SESSION', '找不到这个会话的运行状态，无法重试报告'); return }
        if (st.manualFallback) { fail('E_MANUAL_TRACE', '本会话已退回手工 trace，插件不接管'); return }
        if (String((st.config || {}).report || 'full') === 'off') { fail('E_REPORT_OFF', '这一单的报告已关闭'); return }
        const sum = st.lastSummary || {}
        if (String(sum.scope || '') !== 'full' || !sum.report_requested) { fail('E_NO_REPORT_REQUEST', '这一单还没有请求过报告，无法重试'); return }
        if (st.reportRunning) {
          st.reportQueued = true
          st.reportForceQueued = true
          send(200, { ok: true, queued: true })
          return
        }
        // 不等报告跑完：只把强制重跑排进后台任务，客户端照常轮询 trace 状态。
        maybeStartReport(st, true, { force: true }).catch((err) => {
          st.lastError = String((err && err.message) || err)
          stats.lastError = st.lastError
        })
        send(200, { ok: true, queued: true })
        return
      }
      if (req.method === 'POST' && pathname === '/abort') {
        send(200, { ok: true, aborted: [] })
        return
      }
      send(404, { error: '未知端点' })
    } catch (err) {
      send(500, { error: String((err && err.message) || err) })
    }
  })

  dsh.onDispose(() => {
    disposed = true
    for (const st of sessions.values()) {
      if (st.timer) clearTimeout(st.timer)
    }
    sessions.clear()
    for (const dispose of toolDisposers.values()) {
      try { dispose() } catch {}
    }
    toolDisposers.clear()
  })
}

// Tests can exercise the pure interfaces directly.
export { buildPlan, buildReportSnapshotText, validateNote, extractRawNotes }

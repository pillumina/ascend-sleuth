// Deterministic collector for issue #794.
// No model calls: session events are the only journal; trace_note tool args are read
// straight from committed assistant/message tool-call blocks (or tool/call events).

import { existsSync } from 'node:fs'
import { homedir } from 'node:os'
import { KNOWN_ACTIONS } from './sleuth-contract.js'
import { isHostNoiseText } from './dsh-adapter.js'

export const FEEDBACK_OUTCOMES = Object.freeze(['pending', 'resolved', 'not_resolved', 'partial'])
export const TRANSITION_STATUSES = Object.freeze(['resolved', 'escalated', 'archived', 'in_progress'])
export const SEVERITIES = Object.freeze(['benign', 'service-affecting', 'data-loss-risk'])
export const OUTCOMES = Object.freeze(['hit', 'miss', 'skipped'])
export const SCOPES = Object.freeze(['quick', 'full'])
export const COMPAT_STATES = Object.freeze(['match', 'mismatch', 'unknown'])

const TEXT_LIMIT = 300
const USER_LIMIT = 1200

const STRING_FIELDS = [
  'case', 'output', 'reason', 'summary', 'last_action', 'missing', 'symptom', 'keyword',
  'purpose', 'capability', 'ref_id', 'check', 'verdict', 'domain', 'layer', 'category',
  'branch', 'workload_type', 'workload_type_source', 'detected_framework', 'detected_platform',
  'detected_category', 'platform', 'repo', 'ref', 'primary', 'expected', 'actual',
  'resume_from',
]

function evSeq(ev, fallback) {
  const n = Number(ev && ev.seq)
  return Number.isFinite(n) ? n : fallback
}

export function eventTime(ev) {
  const raw = ev && (ev.time ?? ev.ts)
  if (typeof raw === 'number' && Number.isFinite(raw)) return raw
  if (typeof raw === 'string' && raw.trim()) {
    const n = Number(raw)
    if (Number.isFinite(n)) return n
    const t = Date.parse(raw)
    if (Number.isFinite(t)) return t
  }
  return 0
}

export function parseArgs(raw) {
  if (raw && typeof raw === 'object' && !Array.isArray(raw)) return { ...raw }
  if (typeof raw === 'string') {
    try {
      const parsed = JSON.parse(raw)
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) return parsed
    } catch {
      return null
    }
  }
  return null
}

function clipText(text, limit, seq) {
  const s = String(text ?? '')
  if (s.length <= limit) return { text: s, truncated: false }
  const head = Math.floor(limit * 0.8)
  const tail = Math.max(0, limit - head)
  const omitted = s.length - limit
  return {
    text: `${s.slice(0, head)}\n… [已截断 ${omitted} 字符，原文见会话事件 #${seq}] …\n${tail ? s.slice(-tail) : ''}`,
    truncated: true,
  }
}

function contentText(content) {
  if (typeof content === 'string') return content
  if (!Array.isArray(content)) return ''
  return content
    .map((b) => {
      if (!b || typeof b !== 'object') return ''
      if (b.type === 'text' && typeof b.text === 'string') return b.text
      if ((b.type === 'tool_result' || b.type === 'tool-result') && typeof b.content === 'string') return b.content
      if ((b.type === 'tool_result' || b.type === 'tool-result') && Array.isArray(b.content)) return contentText(b.content)
      return ''
    })
    .filter(Boolean)
    .join('\n')
    .trim()
}

function messageOf(ev) {
  const data = ev && ev.data && typeof ev.data === 'object' ? ev.data : {}
  const msg = data.message && typeof data.message === 'object' ? data.message : data
  return { data, msg }
}

function roleOf(ev) {
  const { data, msg } = messageOf(ev)
  const role = msg.role || data.role || ''
  if (ev.type === 'user/message') return 'user'
  if (ev.type === 'assistant/message') return 'assistant'
  if (ev.type === 'tool/result') return 'tool'
  return role
}

function toolResultCallId(ev) {
  const { data, msg } = messageOf(ev)
  const source = msg.source && typeof msg.source === 'object' ? msg.source : {}
  return String(msg.toolCallId || msg.callId || data.toolCallId || data.callId || source.callId || '')
}

function noteResultRejected(ev) {
  const { data, msg } = messageOf(ev)
  if (msg.isError === true || data.isError === true) return true
  if (msg.ok === false || data.ok === false) return true
  const text = contentText(msg.content ?? data.content ?? msg.text ?? data.text ?? msg).trim()
  if (!text) return false
  if (text.startsWith('trace_note 被拒绝') || text.startsWith('本会话已退回手工 trace')) return true
  if (text.includes('trace_note 未记录')) return true
  if (text.startsWith('{')) {
    try {
      const parsed = JSON.parse(text)
      if (parsed && typeof parsed === 'object' && parsed.ok === false) return true
    } catch {}
  }
  return false
}

/**
 * Extract `trace_note` tool calls from committed session events, classified by receipt.
 * Assistant messages carry tool-call blocks; DSH also logs a matching tool/call event.
 * Deduplicated by call id, taking the earliest committed occurrence (the assistant message).
 * Calls whose result is not in the slice are pending while their turn is still open; rejected
 * calls are skipped. Once a later turn boundary (turn/end or turn/start) exists, a call without
 * a receipt is treated as judged-but-receipt-lost — the assistant message is in the committed
 * log, the process may have died before writing the tool/result. Such calls are accepted with
 * `receiptLost: true`. A receipt-lost resume call is dropped instead: its target cannot be
 * confirmed, so it must not set resume_from or keep the whole session deferred forever.
 */
export function extractRawNoteCalls(events) {
  const sorted = [...(events || [])].map((ev, i) => ({ ev, i, seq: evSeq(ev, i + 1) }))
    .sort((a, b) => a.seq - b.seq || a.i - b.i)
  const boundarySeqs = sorted
    .filter(({ ev }) => ev && (ev.type === 'turn/end' || ev.type === 'turn/start'))
    .map(({ seq }) => seq)
  const turnClosedAfter = (seq) => boundarySeqs.some((boundary) => boundary > seq)
  const resultsById = new Map()
  for (const { ev } of sorted) {
    if (ev.type !== 'tool/result') continue
    const callId = toolResultCallId(ev)
    if (!callId || resultsById.has(callId)) continue
    resultsById.set(callId, ev)
  }
  const byId = new Map()
  for (const { ev, seq } of sorted) {
    const { data, msg } = messageOf(ev)
    const ts = eventTime(ev)
    if (ev.type === 'assistant/message' || ev.type === 'message') {
      if (roleOf(ev) !== 'assistant') continue
      const content = msg.content ?? data.content
      if (!Array.isArray(content)) continue
      content.forEach((block, idx) => {
        if (!block || typeof block !== 'object') return
        if (block.type !== 'tool-call' && block.type !== 'tool_use' && block.type !== 'toolCall') return
        const name = String(block.name || block.toolName || '')
        if (name !== 'trace_note') return
        const raw = block.arguments ?? block.input ?? block.args
        const id = String(block.id || block.callId || `${seq}:${idx}`)
        if (!byId.has(id)) byId.set(id, { id, seq, ts, args: parseArgs(raw), rawArgs: raw })
      })
    } else if (ev.type === 'tool/call') {
      if (String(data.name || data.toolName || '') !== 'trace_note') continue
      const id = String(data.callId || data.id || `seq:${seq}`)
      if (!byId.has(id)) byId.set(id, { id, seq, ts, args: parseArgs(data.arguments ?? data.input), rawArgs: data.arguments ?? data.input })
    }
  }
  const accepted = []
  const pending = []
  const rejectedCalls = []
  const orphanedResumeCalls = []
  const hasResumeIntent = (item) => {
    const argsList = item.args && Array.isArray(item.args.notes) ? item.args.notes : [item.args]
    return argsList.some((a) => a && typeof a === 'object'
      && typeof a.resume_from === 'string' && a.resume_from.trim())
  }
  for (const item of byId.values()) {
    const result = resultsById.get(item.id)
    if (!result) {
      if (!turnClosedAfter(item.seq)) {
        pending.push(item)
        continue
      }
      if (hasResumeIntent(item)) {
        orphanedResumeCalls.push(item)
        continue
      }
      accepted.push({ ...item, receiptLost: true })
      continue
    }
    if (noteResultRejected(result)) {
      rejectedCalls.push(item)
      continue
    }
    accepted.push(item)
  }
  const byOrder = (a, b) => a.seq - b.seq || String(a.id).localeCompare(String(b.id))
  return {
    accepted: accepted.sort(byOrder),
    pending: pending.sort(byOrder),
    rejectedCalls: rejectedCalls.sort(byOrder),
    orphanedResumeCalls: orphanedResumeCalls.sort(byOrder),
  }
}

export function extractRawNotes(events) {
  return extractRawNoteCalls(events).accepted
}

function isStr(v) { return typeof v === 'string' && v.trim().length > 0 }

/**
 * Validate one note from trace_note. Invalid calls are rejected by the tool and never
 * become records; semantic omissions between valid calls become gaps instead.
 */
export function validateNote(raw) {
  const errors = []
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    return { ok: false, errors: ['note 必须是对象'], value: null }
  }
  const args = {}
  for (const k of Object.keys(raw)) {
    if (k === 'step' || k === 'action' || STRING_FIELDS.includes(k) || [
      'outcome', 'routed', 'excluded_cases', 'cases_used', 'sediment_candidates', 'evidence_refs',
      'scope', 'report', 'report_requested', 'transition', 'tool_calls', 'refs',
      'symptom', 'keyword', 'domain', 'layer', 'workload_type', 'workload_type_source',
      'detected_framework', 'detected_platform', 'detected_category', 'severity',
      'fix_emitted', 'stop_reason', 'ending_kind', 'handed_to', 'duplicate_of',
      'candidates', 'considered_candidates', 'steps_executed', 'branch_taken', 'gap',
      'conflict', 'report_file', 'platform', 'related_entries', 'parallel_group',
      'namespaces', 'n_cases', 'files',
    ].includes(k)) args[k] = raw[k]
  }
  if (!Number.isInteger(raw.step) || raw.step < 1 || raw.step > 6) errors.push('step 必须是 1–6 的整数')
  const action = typeof raw.action === 'string' ? raw.action.trim() : ''
  if (!KNOWN_ACTIONS.includes(action)) errors.push(`action 不在动作词表内：${action || '(空)'}`)
  const hasOutput = isStr(raw.output)
  const hasReason = isStr(raw.reason)
  const structuredWithoutNarrative =
    (action === 'procedure_follow' && (isStr(raw.ref_id) || Array.isArray(raw.steps_executed)))
    || (action === 'load_index' && Array.isArray(raw.considered_candidates))
    || (action === 'quickly_check' && isStr(raw.case))
    || (action === 'reference_lookup' && isStr(raw.purpose))
    || (action === 'source_analysis' && (Array.isArray(raw.tool_calls) || isStr(raw.repo)))
  if (!hasOutput && !hasReason && !structuredWithoutNarrative) errors.push('output 或 reason 至少需要一个')
  for (const k of STRING_FIELDS) {
    if (raw[k] !== undefined && raw[k] !== null && typeof raw[k] !== 'string') errors.push(`${k} 必须是字符串`)
  }
  if (raw.scope !== undefined && !SCOPES.includes(raw.scope)) errors.push('scope 只能是 quick 或 full')
  if (raw.report !== undefined && typeof raw.report !== 'boolean') errors.push('report 必须是布尔值')
  if (raw.report_requested !== undefined && typeof raw.report_requested !== 'boolean') errors.push('report_requested 必须是布尔值')
  if (raw.evidence_refs !== undefined) {
    if (!Array.isArray(raw.evidence_refs) || raw.evidence_refs.some((x) => typeof x !== 'string')) errors.push('evidence_refs 必须是字符串数组')
  }
  if (raw.excluded_cases !== undefined) {
    if (!Array.isArray(raw.excluded_cases) || raw.excluded_cases.some((x) => typeof x !== 'string' && (!x || typeof x !== 'object'))) errors.push('excluded_cases 必须是字符串或对象数组')
  }
  if (raw.cases_used !== undefined) {
    if (!Array.isArray(raw.cases_used) || raw.cases_used.some((x) => !x || typeof x !== 'object' || Array.isArray(x))) {
      errors.push('cases_used 必须是对象数组')
    } else {
      for (const x of raw.cases_used) {
        if (typeof x.id !== 'string' || !x.id.trim()) errors.push('cases_used[].id 必须是非空字符串')
        if (!COMPAT_STATES.includes(x.compat_state)) errors.push('cases_used[].compat_state 必须是 match / mismatch / unknown')
        if (!Array.isArray(x.used_fields) || x.used_fields.length === 0
          || x.used_fields.some((f) => typeof f !== 'string' || !f.trim())) {
          errors.push('cases_used[].used_fields 必须是非空字符串数组')
        }
      }
    }
  }
  if (raw.sediment_candidates !== undefined) {
    if (!Array.isArray(raw.sediment_candidates) || raw.sediment_candidates.some((x) => !x || typeof x !== 'object' || Array.isArray(x))) errors.push('sediment_candidates 必须是对象数组')
  }
  if (raw.routed !== undefined && (!Array.isArray(raw.routed) || raw.routed.some((x) => typeof x !== 'string'))) errors.push('routed 必须是字符串数组')
  for (const k of ['namespaces', 'files', 'considered_candidates', 'tool_calls']) {
    if (raw[k] !== undefined && (!Array.isArray(raw[k]) || raw[k].some((x) => typeof x !== 'string'))) errors.push(`${k} 必须是字符串数组`)
  }
  if (raw.n_cases !== undefined && (!Number.isFinite(Number(raw.n_cases)) || typeof raw.n_cases === 'boolean')) errors.push('n_cases 必须是数字')
  if (raw.transition !== undefined) {
    const tr = raw.transition
    if (!tr || typeof tr !== 'object' || Array.isArray(tr)) errors.push('transition 必须是对象')
    else {
      if (!TRANSITION_STATUSES.includes(tr.to)) errors.push('transition.to 不在状态词表内')
      if (tr.severity !== undefined && !SEVERITIES.includes(tr.severity)) errors.push('transition.severity 不在词表内')
      if (tr.fix_emitted !== undefined && typeof tr.fix_emitted !== 'boolean') errors.push('transition.fix_emitted 必须是布尔值')
      if (tr.kind !== undefined && !isStr(tr.kind)) errors.push('transition.kind 必须是非空字符串')
      if (tr.summary !== undefined && typeof tr.summary !== 'string') errors.push('transition.summary 必须是字符串')
    }
  }
  if (action === 'feedback') {
    if (!FEEDBACK_OUTCOMES.includes(raw.outcome)) errors.push('feedback.outcome 必须是 pending / resolved / not_resolved / partial')
  }
  if (action === 'hit' || action === 'quickly_check') {
    if (!isStr(raw.case)) errors.push(`${action} 必填 case`)
    else if (action === 'hit' && /[()\s]/.test(raw.case)) {
      errors.push('hit.case 必须是知识库 case id，不能写族名或先验词条（如 known-issue-family(...)）；族/先验命中请改用 reference_lookup')
    }
  }
  if (action === 'triage') {
    if (!Array.isArray(raw.routed)) errors.push('triage 必填 routed 数组')
  }
  if (action === 'reference_lookup') {
    if (!isStr(raw.purpose)) errors.push('reference_lookup 必填 purpose')
    if (!OUTCOMES.includes(raw.outcome)) errors.push('reference_lookup.outcome 必须是 hit / miss / skipped')
  }
  if (action === 'external_lookup') {
    if (!isStr(raw.capability)) errors.push('external_lookup 必填 capability')
    if (!OUTCOMES.includes(raw.outcome)) errors.push('external_lookup.outcome 必须是 hit / miss / skipped')
  }
  return { ok: errors.length === 0, errors, value: errors.length === 0 ? args : null }
}

export function isValidReportFile(value) {
  if (typeof value !== 'string') return false
  if (/[\x00-\x1f\x7f]/.test(value)) return false
  const m = /^traces\/([^/\\]+)\.report\.md$/.exec(value)
  if (!m) return false
  const base = m[1]
  return Boolean(base) && !base.startsWith('.') && !base.includes('..')
}

function factMatchesRef(fact, ref) {
  const r = String(ref ?? '').trim()
  if (!r) return false
  if (/^\d+$/.test(r) && Number(r) === fact.seq) return true
  if (fact.callId && String(fact.callId) === r) return true
  if (fact.name && String(fact.name) === r) return true
  const hay = JSON.stringify(fact)
  if (hay.includes(r)) return true
  // A real evidence file mentioned with an absolute path may not appear literally in
  // shell args (e.g. $W/log). Accept an existing path, or its basename if referenced in a fact.
  if (r.includes('/') || r.includes('\\')) {
    const expanded = r.startsWith('~/') ? `${homedir()}/${r.slice(2)}` : r
    const withoutLine = expanded.replace(/:\d+(?:-\d+)?$/, '')
    try { if (existsSync(expanded) || existsSync(withoutLine)) return true } catch {}
    const base = r.split(/[\\/]/).filter(Boolean).pop()
    if (base && hay.includes(base)) return true
  }
  return false
}

export function collectFacts(events) {
  const sorted = [...(events || [])].map((ev, i) => ({ ev, i, seq: evSeq(ev, i + 1) }))
    .sort((a, b) => a.seq - b.seq || a.i - b.i)
  const facts = []
  for (const { ev, seq } of sorted) {
    const ts = eventTime(ev)
    const { data, msg } = messageOf(ev)
    const role = roleOf(ev)
    if ((ev.type === 'user/message' || ev.type === 'message') && role === 'user') {
      const text = contentText(msg.content ?? data.content ?? msg.text ?? data.text)
      if (!text || isHostNoiseText(text)) continue
      const clipped = clipText(text, USER_LIMIT, seq)
      facts.push({ seq, ts, type: 'user_message', role: 'user', content: clipped.text, truncated: clipped.truncated })
    } else if (ev.type === 'tool/call') {
      const name = String(data.name || data.toolName || '')
      if (!name || name === 'trace_note') continue
      const rawArgs = data.arguments ?? data.input ?? {}
      const argText = typeof rawArgs === 'string' ? rawArgs : JSON.stringify(rawArgs)
      const clipped = clipText(argText, TEXT_LIMIT, seq)
      facts.push({
        seq, ts, type: 'tool_call', role: 'tool', name,
        callId: data.callId || data.id || '', arguments: clipped.text, truncated: clipped.truncated,
      })
    } else if (ev.type === 'tool/result') {
      const text = contentText(msg.content ?? data.content ?? msg.text ?? data.text ?? msg)
      const clipped = clipText(text, TEXT_LIMIT, seq)
      const callId = msg.callId || msg.toolCallId || data.callId || data.callId || ''
      facts.push({
        seq, ts, type: 'tool_result', role: 'tool', name: data.name || '',
        callId, content: clipped.text, truncated: clipped.truncated,
      })
    }
  }
  return facts
}

function iso(ts) {
  const n = Number(ts)
  if (!Number.isFinite(n) || n <= 0) return ''
  return new Date(n).toISOString()
}

function shortIdOf(sessionId) {
  return String(sessionId || '').replace(/^session-/, '').slice(0, 12) || 'local'
}

/**
 * Build the deterministic materialization plan from raw session events.
 * @param {{sessionId: string, events: any[], options?: any}} input
 */
export function buildPlan({ sessionId, events, options = {} }) {
  const sorted = [...(events || [])].map((ev, i) => ({ ev, i, seq: evSeq(ev, i + 1) }))
    .sort((a, b) => a.seq - b.seq || a.i - b.i)
  const times = sorted.map((x) => eventTime(x.ev)).filter((n) => n > 0)
  const firstTs = times.length ? Math.min(...times) : Date.now()
  const now = options.nowMs || (times.length ? Math.max(...times) : firstTs)
  const dateStr = options.date || new Date(firstTs).toISOString().slice(0, 10)
  const filename = options.filename || `${dateStr}-trace-${shortIdOf(sessionId)}.yaml`
  const sessionSlug = filename.replace(/\.yaml$/, '')
  const rawCalls = extractRawNoteCalls(events)
  const rawNotes = rawCalls.accepted
  const notes = []
  const rejected = []
  const missingReceiptGaps = []
  let noteOrder = 0
  for (const rn of rawNotes) {
    const rawArgs = rn.args
    const candidates = rawArgs && Array.isArray(rawArgs.notes)
      ? rawArgs.notes.map((note, idx) => ({ id: `${rn.id}:${idx}`, args: note }))
      : [{ id: rn.id, args: rawArgs }]
    for (const c of candidates) {
      const v = validateNote(c.args)
      if (!v.ok) {
        rejected.push({ id: c.id, seq: rn.seq, errors: v.errors })
        continue
      }
      notes.push({ id: c.id, seq: rn.seq, ts: rn.ts || firstTs, order: noteOrder++, args: v.value })
      if (rn.receiptLost) {
        missingReceiptGaps.push({ kind: 'missing_note_receipt', step: v.value.step, note_id: c.id, seq: rn.seq })
      }
    }
  }
  for (const oc of rawCalls.orphanedResumeCalls || []) {
    const candidates = oc.args && Array.isArray(oc.args.notes)
      ? oc.args.notes.map((note, idx) => ({ id: `${oc.id}:${idx}`, args: note }))
      : [{ id: oc.id, args: oc.args }]
    for (const c of candidates) {
      const step = c.args && Number.isInteger(c.args.step) ? c.args.step : undefined
      missingReceiptGaps.push({
        kind: 'missing_note_receipt', ...(step !== undefined ? { step } : {}), note_id: c.id, seq: oc.seq,
      })
    }
  }
  notes.sort((a, b) => a.seq - b.seq || a.order - b.order)
  // Facts are evidence for judgments: keep events up to the latest judgment note, plus
  // tool results that belong to a tool call already inside that span (late results).
  const allFacts = collectFacts(events)
  const lastNoteSeq = notes.length ? notes[notes.length - 1].seq : Infinity
  const allowedCallIds = new Set(allFacts.filter((f) => f.type === 'tool_call' && f.seq <= lastNoteSeq && f.callId).map((f) => f.callId))
  const factsRaw = allFacts.filter((f) => f.seq <= lastNoteSeq || (f.type === 'tool_result' && f.callId && allowedCallIds.has(f.callId)))

  // Step at each fact: latest note at or before that seq; defaults to 1 before any note.
  function stepAt(seq) {
    let step = 1
    for (const n of notes) {
      if (n.seq <= seq) step = n.args.step
      else break
    }
    return step
  }
  const facts = factsRaw.map((f) => ({ ...f, step: stepAt(f.seq) }))

  const trace = []
  for (const f of facts) {
    if (f.type === 'user_message') {
      trace.push({
        role: 'user',
        step: f.step,
        ts: f.ts,
        content: f.content,
        source_seq: f.seq,
        ...(f.truncated ? { truncated: true } : {}),
      })
    }
  }
  const timeline = trace.map((e) => ({ seq: e.source_seq, kind: 'event', e }))
  let prevNoteSeq = 0
  const gaps = []
  gaps.push(...missingReceiptGaps)
  let lastScope = ''
  let priorConclusion = null
  let resumeFrom = ''
  for (const n of notes) {
    const rf = typeof n.args.resume_from === 'string' ? n.args.resume_from.trim() : ''
    if (rf) { resumeFrom = rf; break }
  }
  // 会话第一条 trace_note 还没确认（回执未到或被拒）时，resume_from 可能还在 pending 里。
  // 这时先不写，等回执把 resume 目标确认后再落，避免先按新会话建出第二份空壳 trace。
  let deferredResume = false
  if (!resumeFrom) {
    const hasResumeIntent = (call) => {
      const argsList = call.args && Array.isArray(call.args.notes) ? call.args.notes : [call.args]
      return argsList.some((a) => a && typeof a === 'object'
        && typeof a.resume_from === 'string' && a.resume_from.trim())
    }
    const pendingResume = rawCalls.pending.some(hasResumeIntent)
    const rejectedResume = rawCalls.rejectedCalls.some(hasResumeIntent)
    // 仍有回执未到的 resume 调用时继续等；被拒的 resume 调用若之后已有普通成功判断，就视为改走新会话，解除等待。
    deferredResume = pendingResume || (rejectedResume && notes.length === 0)
  }
  for (const n of notes) {
    const a = n.args
    if (a.report_file !== undefined && !isValidReportFile(a.report_file)) {
      gaps.push({ kind: 'invalid_report_file', step: a.step, note_id: n.id, ref: String(a.report_file) })
      delete a.report_file
    }
    if (a.scope) lastScope = a.scope
    const rf = typeof a.resume_from === 'string' ? a.resume_from.trim() : ''
    if (rf && rf !== resumeFrom) gaps.push({ kind: 'conflicting_resume_from', step: a.step, note_id: n.id, ref: rf })
    const evSeqs = facts.filter((f) => f.seq > prevNoteSeq && f.seq <= n.seq).map((f) => f.seq)
    const refs = Array.isArray(a.evidence_refs) ? a.evidence_refs : []
    const unresolved = refs.filter((r) => !facts.some((f) => factMatchesRef(f, r)))
    for (const r of unresolved) gaps.push({ kind: 'unresolved_evidence_ref', step: a.step, note_id: n.id, ref: r })
    const conclusionActions = ['hit', 'miss', 'tier3', 'feedback', 'attribution']
    if (a.action === 'feedback' && !['hit', 'miss', 'tier3'].includes(priorConclusion || '')) {
      gaps.push({ kind: 'feedback_without_preceding_judgment', step: a.step, note_id: n.id })
    }
    const closing = Boolean(a.transition) || a.report_requested === true || a.report === true
    if (closing && !conclusionActions.includes(priorConclusion || '') && !conclusionActions.includes(a.action)) {
      gaps.push({ kind: 'closing_without_preceding_judgment', step: a.step, note_id: n.id })
    }
    if ((a.report_requested === true || a.report === true) && lastScope !== 'full') {
      gaps.push({ kind: 'report_requested_without_full_scope', step: a.step, note_id: n.id })
    }
    if (conclusionActions.includes(a.action)) priorConclusion = a.action

    const event = {
      role: 'agent',
      step: a.step,
      ts: n.ts || firstTs,
      action: a.action,
      output: a.output,
      reason: a.reason,
      ...Object.fromEntries(Object.entries(a).filter(([k]) => !['step', 'action', 'output', 'reason', 'scope', 'report_requested', 'report', 'resume_from'].includes(k))),
      ...(a.action === 'resume' && resumeFrom ? { harness_session: sessionId } : {}),
      note_id: n.id,
      source_seq: n.seq,
      source: 'trace_note',
    }
    if (evSeqs.length || refs.length) event.evidence = { event_seqs: evSeqs, refs }
    timeline.push({ seq: n.seq, kind: 'note', e: event })
    prevNoteSeq = n.seq
  }
  timeline.sort((a, b) => a.seq - b.seq)
  const traceOut = timeline.map((x) => x.e)

  const lastNote = notes[notes.length - 1]
  const currentStep = lastNote ? lastNote.args.step : 0
  const reportRequestedNote = notes.filter((n) => n.args.report_requested === true || n.args.report === true).pop()
  const substantiveSeq = Math.max(0, ...facts.map((f) => f.seq), ...notes.map((n) => n.seq))
  const sessionSeq = Math.max(0, ...sorted.map((x) => x.seq))
  const header = {
    session_id: sessionSlug,
    harness_session: sessionId,
    model: options.model || '',
    created_at: iso(firstTs),
    updated_at: iso(now),
    current_step: currentStep,
    trace: traceOut,
    facts,
    gaps,
    offload_session_seq: sessionSeq,
    offload_substantive_seq: substantiveSeq,
    offload_scope: lastScope,
    offload_report_requested: Boolean(reportRequestedNote),
    offload_report_requested_seq: reportRequestedNote ? reportRequestedNote.seq : null,
    report_mode: options.reportMode === 'off' ? 'off' : 'full',
  }
  const plan = {
    filename,
    header,
    ...(resumeFrom ? { resume_from: resumeFrom } : {}),
    ...(deferredResume ? { deferred_resume: true } : {}),
    notes: notes.map((n) => ({ id: n.id, seq: n.seq, ts: n.ts, args: n.args })),
  }
  return { plan, notes, rejected, facts, gaps, trace: traceOut, deferredResume }
}

/** Render a bounded, deterministic snapshot of raw session events for the report model. */
export function buildReportSnapshotText(events, basisSeq) {
  const sorted = [...(events || [])].map((ev, i) => ({ ev, i, seq: evSeq(ev, i + 1) }))
    .filter((x) => x.seq <= basisSeq)
    .sort((a, b) => a.seq - b.seq || a.i - b.i)
  const lines = []
  for (const { ev, seq } of sorted) {
    const ts = eventTime(ev)
    const { data, msg } = messageOf(ev)
    if (ev.type === 'user/message' || ev.type === 'message') {
      const role = roleOf(ev)
      const text = contentText(msg.content ?? data.content)
      if (text) {
        const c = clipText(text, 6000, seq)
        lines.push(`## [seq=${seq} ts=${ts}] ${role}\n${c.text}\n`)
      }
    } else if (ev.type === 'assistant/message') {
      const content = msg.content ?? data.content
      const text = contentText(content)
      if (text) {
        const c = clipText(text, 6000, seq)
        lines.push(`## [seq=${seq} ts=${ts}] assistant\n${c.text}\n`)
      }
    } else if (ev.type === 'tool/call') {
      const name = String(data.name || data.toolName || 'unknown')
      const raw = data.arguments ?? data.input ?? {}
      const argText = typeof raw === 'string' ? raw : JSON.stringify(raw)
      const c = clipText(argText, 2000, seq)
      lines.push(`## [seq=${seq} ts=${ts}] tool/call ${name}\n${c.text}\n`)
    } else if (ev.type === 'tool/result') {
      const text = contentText(msg.content ?? data.content ?? msg)
      const c = clipText(text, 3000, seq)
      lines.push(`## [seq=${seq} ts=${ts}] tool/result\n${c.text}\n`)
    }
  }
  return lines.join('\n')
}

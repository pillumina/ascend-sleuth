// dsh-sleuth-trace-offload/lib/core.js —— 纯逻辑层：配置读写、断点状态持久化、分段规划与事件切片格式化。
//
// DSH 宿主契约在 ./dsh-adapter.js，ascend-sleuth 读侧契约在 ./sleuth-contract.js，
// 写侧补丁与 helper 调用在 ./sleuth-writer.js；本模块保持平台与写入协议无关。

import { readFileSync } from 'node:fs'
import { access, mkdir, readdir, readFile, rename, unlink, writeFile } from 'node:fs/promises'
import { homedir } from 'node:os'
import { dirname, join } from 'node:path'
import {
  extractAssistantReasoningFromEvent,
  extractAssistantTextFromEvent,
  isHostNoiseText,
} from './dsh-adapter.js'
import {
  KNOWN_ACTIONS,
  OFFLOAD_STATE_REL,
  OFFLOAD_TMP_REL,
  SETTINGS_REL,
  buildMainBypassContext,
  looksLikeDiagnoseEvent,
} from './sleuth-contract.js'

export {
  KNOWN_ACTIONS,
  OFFLOAD_STATE_REL,
  OFFLOAD_TMP_REL,
  SETTINGS_REL,
  buildMainBypassContext,
  looksLikeDiagnoseEvent,
}

export const MAX_CONSECUTIVE_FAILURES = 3
export const SESSION_STATUSES = Object.freeze(['idle', 'running', 'interrupted', 'failed', 'paused'])

export const DEFAULT_CONFIG = Object.freeze({
  enabled: false,
  provider: '',
  model: '',
  triggerMode: 'auto',
  maxEventsPerBatch: 80,
  maxBatchBytes: 24_000,
  runTimeoutMs: 300_000,
  python: '',
})

/**
 * Strip the common `session-` prefix before taking a short display slice.
 * @param {unknown} sessionId
 * @param {number} [len]
 */
export function shortSessionId(sessionId, len = 8) {
  const raw = String(sessionId || '').trim()
  if (!raw) return ''
  return raw.replace(/^session-/, '').slice(0, len)
}

function uniqueTmpPath(filePath) {
  return `${filePath}.tmp.${process.pid}.${Date.now()}.${Math.random().toString(36).slice(2, 8)}`
}

async function atomicWriteFile(filePath, content) {
  await mkdir(dirname(filePath), { recursive: true })
  const tmpPath = uniqueTmpPath(filePath)
  await writeFile(tmpPath, content, 'utf8')
  const retryDelays = [15, 30, 60, 120, 200]
  try {
    for (let attempt = 0; ; attempt++) {
      try {
        await rename(tmpPath, filePath)
        return
      } catch (err) {
        const code = err && err.code
        const isTransientLock = code === 'EPERM' || code === 'EBUSY' || code === 'EACCES'
        if (isTransientLock && attempt < retryDelays.length) {
          await new Promise((r) => setTimeout(r, retryDelays[attempt]))
          continue
        }
        if (isTransientLock) {
          await writeFile(filePath, content, 'utf8')
          await unlink(tmpPath).catch(() => {})
          return
        }
        throw err
      }
    }
  } catch (err) {
    await unlink(tmpPath).catch(() => {})
    throw err
  }
}

function hasFiniteNum(val) {
  return val !== '' && val !== null && val !== undefined && Number.isFinite(Number(val))
}

/**
 * Normalize raw `trace_offload` settings with safe defaults.
 * @param {unknown} raw
 */
export function normalizeConfig(raw) {
  const obj = raw && typeof raw === 'object' ? raw : {}
  return {
    enabled: obj.enabled === true,
    provider: typeof obj.provider === 'string' ? obj.provider.trim() : '',
    model: typeof obj.model === 'string' ? obj.model.trim() : '',
    triggerMode: obj.triggerMode === 'all' ? 'all' : 'auto',
    maxEventsPerBatch: hasFiniteNum(obj.maxEventsPerBatch) ? Math.max(10, Math.min(500, Math.round(Number(obj.maxEventsPerBatch)))) : DEFAULT_CONFIG.maxEventsPerBatch,
    maxBatchBytes: hasFiniteNum(obj.maxBatchBytes) ? Math.max(4000, Math.min(200_000, Math.round(Number(obj.maxBatchBytes)))) : DEFAULT_CONFIG.maxBatchBytes,
    runTimeoutMs: hasFiniteNum(obj.runTimeoutMs) ? Math.max(50, Math.min(1_800_000, Math.round(Number(obj.runTimeoutMs)))) : DEFAULT_CONFIG.runTimeoutMs,
    python: typeof obj.python === 'string' ? obj.python.trim() : '',
  }
}

/**
 * Read `trace_offload` config from `<mainRoot>/.local/settings.json`.
 * Returns normalized defaults if the file is missing or malformed.
 * @param {string} mainRoot
 */
export async function readOffloadConfig(mainRoot) {
  if (!mainRoot) return { ...DEFAULT_CONFIG }
  try {
    const raw = JSON.parse(await readFile(join(mainRoot, SETTINGS_REL), 'utf8'))
    return normalizeConfig(raw && raw.trace_offload)
  } catch {
    return { ...DEFAULT_CONFIG }
  }
}

/**
 * Synchronous variant of `readOffloadConfig` for synchronous DSH hooks (`systemPrompt.context`, `tools.guard`).
 * @param {string} mainRoot
 */
export function readOffloadConfigSync(mainRoot) {
  if (!mainRoot) return { ...DEFAULT_CONFIG }
  try {
    const raw = JSON.parse(readFileSync(join(mainRoot, SETTINGS_REL), 'utf8'))
    return normalizeConfig(raw && raw.trace_offload)
  } catch {
    return { ...DEFAULT_CONFIG }
  }
}

/**
 * Merge and atomically persist `trace_offload` config into `<mainRoot>/.local/settings.json`,
 * preserving all unrelated keys (such as `sync`).
 * @param {string} mainRoot
 * @param {Partial<typeof DEFAULT_CONFIG>} patch
 */
export async function writeOffloadConfig(mainRoot, patch) {
  const filePath = join(mainRoot, SETTINGS_REL)
  let rootObj = {}
  try {
    const parsed = JSON.parse(await readFile(filePath, 'utf8'))
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) rootObj = parsed
  } catch {
    rootObj = {}
  }
  const current = normalizeConfig(rootObj.trace_offload)
  const next = normalizeConfig({ ...current, ...(patch || {}) })
  rootObj.trace_offload = next

  await atomicWriteFile(filePath, JSON.stringify(rootObj, null, 2) + '\n')
  return next
}

/**
 * Create a default per-session offload state entry.
 */
export function defaultSessionState() {
  return {
    lastSyncedSeq: 0,
    traceFile: '',
    isDiagnose: false,
    trackerChildId: '',
    currentStep: 0,
    externalEvidence: '',
    status: 'idle',
    consecutiveFailures: 0,
    updatedAt: '',
    lastError: '',
    lastResult: '',
    lastSkipReason: '',
  }
}

/**
 * Normalize a persisted session state entry.
 * @param {unknown} raw
 */
export function normalizeSessionState(raw) {
  const obj = raw && typeof raw === 'object' ? raw : {}
  const seqNum = Number(obj.lastSyncedSeq)
  const failNum = Number(obj.consecutiveFailures)
  const stepNum = Number(obj.currentStep)
  const status = SESSION_STATUSES.includes(obj.status) ? obj.status : 'idle'
  const lastSyncedSeq = Number.isFinite(seqNum) && seqNum >= 0 ? Math.floor(seqNum) : 0
  const currentStep = Number.isInteger(stepNum) && stepNum >= 0 && stepNum <= 6 ? stepNum : 0
  const traceFile = typeof obj.traceFile === 'string' ? obj.traceFile : ''
  const externalEvidence = obj.externalEvidence === 'on' || obj.externalEvidence === 'off'
    ? obj.externalEvidence
    : ''
  return {
    lastSyncedSeq,
    traceFile,
    isDiagnose: obj.isDiagnose === true || lastSyncedSeq > 0 || Boolean(traceFile),
    trackerChildId: typeof obj.trackerChildId === 'string' ? obj.trackerChildId.trim() : '',
    currentStep,
    externalEvidence,
    status,
    consecutiveFailures: Number.isFinite(failNum) && failNum >= 0 ? Math.floor(failNum) : 0,
    updatedAt: typeof obj.updatedAt === 'string' ? obj.updatedAt : '',
    lastError: typeof obj.lastError === 'string' ? obj.lastError : '',
    lastResult: typeof obj.lastResult === 'string' ? obj.lastResult : '',
    lastSkipReason: typeof obj.lastSkipReason === 'string' ? obj.lastSkipReason : '',
  }
}

/**
 * Read persisted checkpoint state from `<mainRoot>/traces/.offload-state.json`.
 * @param {string} mainRoot
 */
export async function readOffloadState(mainRoot) {
  const empty = { version: 1, sessions: {} }
  if (!mainRoot) return empty
  try {
    const raw = JSON.parse(await readFile(join(mainRoot, OFFLOAD_STATE_REL), 'utf8'))
    const rawSessions = raw && typeof raw === 'object' && raw.sessions && typeof raw.sessions === 'object'
      ? raw.sessions
      : {}
    const sessions = {}
    for (const [sid, entry] of Object.entries(rawSessions)) {
      if (!sid) continue
      sessions[sid] = normalizeSessionState(entry)
    }
    return { version: 1, sessions }
  } catch {
    return empty
  }
}

/**
 * Atomically persist `<mainRoot>/traces/.offload-state.json`.
 * @param {string} mainRoot
 * @param {{ version?: number, sessions?: Record<string, any> }} state
 */
export async function writeOffloadState(mainRoot, state) {
  const normalized = { version: 1, sessions: {} }
  const rawSessions = state && typeof state === 'object' && state.sessions && typeof state.sessions === 'object'
    ? state.sessions
    : {}
  for (const [sid, entry] of Object.entries(rawSessions)) {
    if (!sid) continue
    normalized.sessions[sid] = normalizeSessionState(entry)
  }
  const filePath = join(mainRoot, OFFLOAD_STATE_REL)
  await atomicWriteFile(filePath, JSON.stringify(normalized, null, 2) + '\n')
  return normalized
}

/**
 * Startup crash recovery:
 * - Any session left in `status: 'running'` from a previous unexpected exit is marked `interrupted`.
 * - Any orphaned `.offload-tmp/*.md` or `.offload-tmp/*.json` files are deleted.
 * @param {string} mainRoot
 */
export async function recoverOffloadState(mainRoot) {
  const state = await readOffloadState(mainRoot)
  const recoveredSessions = []
  let dirty = false
  const nowIso = new Date().toISOString()

  for (const [sid, entry] of Object.entries(state.sessions)) {
    if (entry.status === 'running') {
      state.sessions[sid] = {
        ...entry,
        status: 'interrupted',
        lastError: entry.lastError || '上次同步因宿主退出被中断，等待续跑',
        updatedAt: nowIso,
      }
      recoveredSessions.push(sid)
      dirty = true
    }
  }

  let cleanedTmpFiles = 0
  if (mainRoot) {
    const tmpDir = join(mainRoot, OFFLOAD_TMP_REL)
    try {
      const entries = await readdir(tmpDir, { withFileTypes: true })
      for (const entry of entries) {
        if (!entry.isFile() || (!entry.name.endsWith('.md') && !entry.name.endsWith('.json'))) continue
        try {
          await unlink(join(tmpDir, entry.name))
          cleanedTmpFiles += 1
        } catch {
          // 忽略单个孤儿临时文件清理失败。
        }
      }
    } catch {
      // .offload-tmp 目录不存在时忽略。
    }
  }

  if (dirty && mainRoot) {
    await writeOffloadState(mainRoot, state)
  }
  return { state, recoveredSessions, cleanedTmpFiles }
}

const MAX_TOOL_RESULT_CHARS = 2000
const MAX_REASONING_CHARS = 300
const MAX_USER_BODY_CHARS = 12000

function clipText(text, maxChars, marker) {
  if (typeof text !== 'string' || !Number.isFinite(maxChars) || text.length <= maxChars) return text
  const head = Math.floor(maxChars * 0.7)
  const tail = maxChars - head
  const mid = marker || `... [已省略 ${text.length - maxChars} 字符] ...`
  return `${text.slice(0, head)}\n${mid}\n${text.slice(-tail)}`
}

function renderContentBlocks(content, { isToolResult = false, fullText = false } = {}) {
  const toolCap = fullText ? Infinity : MAX_TOOL_RESULT_CHARS
  if (typeof content === 'string') return isToolResult ? clipText(content, toolCap) : content
  if (!Array.isArray(content)) return content ? JSON.stringify(content) : ''
  const parts = []
  for (const block of content) {
    if (!block || typeof block !== 'object') continue
    if (block.type === 'text' && typeof block.text === 'string') {
      parts.push(isToolResult ? clipText(block.text, toolCap) : block.text)
    } else if ((block.type === 'thinking' || block.type === 'reasoning') && typeof (block.thinking ?? block.reasoning ?? block.text) === 'string') {
      const rawThinking = String(block.thinking ?? block.reasoning ?? block.text)
      parts.push(`[thinking] ${fullText ? rawThinking : rawThinking.slice(0, MAX_REASONING_CHARS)}`)
    } else if (block.type === 'tool_use' || block.type === 'toolCall') {
      const name = block.name || block.toolName || 'unknown'
      const input = block.input ?? block.arguments ?? {}
      parts.push(`[tool_use:${name}] ${clipText(JSON.stringify(input), toolCap)}`)
    } else if (block.type === 'tool_result' || block.type === 'toolResult') {
      const text = typeof block.content === 'string'
        ? clipText(block.content, toolCap)
        : renderContentBlocks(block.content, { isToolResult: true, fullText })
      parts.push(`[tool_result] ${text}`)
    } else {
      parts.push(clipText(JSON.stringify(block), toolCap))
    }
  }
  return parts.join('\n')
}

/**
 * Render a single `SessionEvent` into delta text.
 * Set `fullText: true` to recover full untruncated content (used for `evidence_files` resolution).
 * @param {any} ev
 * @param {{ fullText?: boolean }} [opts]
 */
export function renderEventForDelta(ev, { fullText = false } = {}) {
  if (!ev || typeof ev !== 'object') return ''
  const type = ev.type || 'unknown'
  const seq = ev.seq ?? '?'
  const time = ev.time ?? ev.ts ?? ''
  const data = ev.data && typeof ev.data === 'object' ? ev.data : {}

  if (type === 'tool/call') {
    return [
      `## [seq=${seq}] tool/call:${data.name || 'unknown'} (ts=${time})`,
      JSON.stringify(data.arguments ?? data.input ?? {}),
      '',
    ].join('\n')
  }
  if (type === 'message' || type === 'user/message' || type === 'assistant/message' || type === 'tool/result') {
    const msg = data.message && typeof data.message === 'object' ? data.message : data
    const role = msg.role || type
    const isToolResult = type === 'tool/result' || role === 'tool'
    const isUserRole = !isToolResult && (role === 'user' || type === 'user/message')
    let body = renderContentBlocks(msg.content ?? data.content ?? msg.text ?? data.text ?? data, { isToolResult, fullText })
    if (!body || isHostNoiseText(body)) return ''
    if (!fullText && isUserRole && body.length > MAX_USER_BODY_CHARS) {
      body = clipText(
        body,
        MAX_USER_BODY_CHARS,
        `[原文过长已截断：可用 evidence_files 的 from_seq=${seq} 引用全文]`,
      )
    }
    return [
      `## [seq=${seq}] ${role} (ts=${time})`,
      body,
      '',
    ].join('\n')
  }
  if (type === 'turn/start' || type === 'turn/end') {
    return `- [${type}] seq=${seq} ts=${time}`
  }
  return ''
}

/**
 * Format an incremental slice of `SessionEvent`s into a markdown delta for the trace subagent.
 * User messages over 12k chars are safely head/tail clipped with a `from_seq` reference hint;
 * host noise (`<system-reminder>`, `Time sampled...`) is filtered out.
 * @param {readonly any[]} events
 * @param {{ sessionId: string, cwd: string, model?: string, fromSeq: number, toSeq: number }} meta
 */
export function formatEventsDelta(events, meta) {
  const lines = [
    '# 主会话增量事件切片',
    `- harness_session: \`${meta.sessionId}\``,
    `- cwd: \`${meta.cwd || ''}\``,
    `- model: \`${meta.model || ''}\``,
    `- seq_range: \`[${meta.fromSeq}, ${meta.toSeq})\``,
    '',
  ]

  for (const ev of events) {
    const rendered = renderEventForDelta(ev)
    if (rendered) lines.push(rendered)
  }
  return lines.join('\n')
}

/**
 * Advance `fromSeq` past events already persisted in trace (`time <= maxTs`).
 * Returns the seq of the first event with `time > maxTs` (or missing timestamp),
 * or `toSeq` if every event has `time <= maxTs`.
 * @param {readonly any[]} events
 * @param {number | null | undefined} maxTs
 * @param {number} [toSeq]
 */
export function alignFromSeqByTs(events, maxTs, toSeq) {
  if (!Array.isArray(events) || events.length === 0) return toSeq
  if (maxTs === null || maxTs === undefined || !Number.isFinite(Number(maxTs))) {
    return typeof events[0]?.seq === 'number' ? events[0].seq : toSeq
  }
  const limit = Number(maxTs)
  for (const ev of events) {
    const t = ev && (ev.time ?? ev.ts)
    if (typeof t !== 'number' || !Number.isFinite(t) || t > limit) {
      if (ev && typeof ev.seq === 'number') return ev.seq
    }
  }
  if (typeof toSeq === 'number') return toSeq
  const last = events[events.length - 1]
  return typeof last?.seq === 'number' ? last.seq + 1 : 0
}

/**
 * Extract the last valid hidden step marker (1..6) from assistant text.
 * Supports CommonMark link-reference comments (`[//]: # (step:N)`, `[//]: <> (step:N)`, `[step]: # (N)`)
 * as well as legacy HTML comments (`<!-- step:N -->`).
 * @param {unknown} text
 * @returns {number | null}
 */
export function extractStepMarker(text) {
  if (typeof text !== 'string' || !text) return null
  const re =
    /(?:\[\s*\/\/\s*\]\s*:\s*(?:#|<>)\s*[\("']\s*step\s*:\s*([1-6])\s*[\)"']|\[\s*(?:sleuth-)?step\s*\]\s*:\s*(?:#|<>)\s*[\("']\s*([1-6])\s*[\)"']|<!--\s*step\s*:\s*([1-6])\s*-->)/gi
  let found = null
  let m
  while ((m = re.exec(text)) !== null) {
    const n = Number(m[1] || m[2] || m[3])
    if (Number.isInteger(n) && n >= 1 && n <= 6) found = n
  }
  return found
}

/**
 * Enforce non-decreasing step progression against main-agent compaction drift.
 * @param {number} prevStep
 * @param {number | null} candidateStep
 * @returns {{ step: number, regressed: boolean, rawStep?: number }}
 */
export function resolveMonotonicStep(prevStep, candidateStep) {
  const base = Number.isInteger(prevStep) && prevStep >= 0 ? prevStep : 0
  if (!Number.isInteger(candidateStep) || candidateStep < 1 || candidateStep > 6) {
    return { step: base, regressed: false }
  }
  if (base > 0 && candidateStep < base) {
    return { step: base, regressed: true, rawStep: candidateStep }
  }
  return { step: candidateStep, regressed: false }
}

/**
 * Scan a batch of events for the latest assistant hidden step marker (text first, then reasoning fallback).
 * @param {readonly any[]} events
 * @returns {number | null}
 */
export function extractStepFromEvents(events) {
  if (!Array.isArray(events) || events.length === 0) return null
  let found = null
  for (const ev of events) {
    const txt = extractAssistantTextFromEvent(ev)
    let marker = txt ? extractStepMarker(txt) : null
    if (marker === null) {
      const reasoning = extractAssistantReasoningFromEvent(ev)
      if (reasoning) marker = extractStepMarker(reasoning)
    }
    if (marker !== null) found = marker
  }
  return found
}

/**
 * Determine whether external KB evidence (`vllm_kb_*`) is active for this session.
 * Checks live tool calls first, then falls back to `~/.dsh/sleuth-kb.json`.
 * @param {readonly any[]} events
 * @param {string} [homeDir]
 * @returns {Promise<'on' | 'off'>}
 */
export async function detectExternalEvidence(events, homeDir) {
  if (Array.isArray(events)) {
    for (const ev of events) {
      if (!ev || typeof ev !== 'object') continue
      const d = ev.data && typeof ev.data === 'object' ? ev.data : {}
      if (ev.type === 'tool/call' && /^vllm_kb_/i.test(String(d.name || d.toolName || ''))) {
        return 'on'
      }
      if (ev.type === 'assistant/message' || ev.type === 'message') {
        const msg = d.message && typeof d.message === 'object' ? d.message : d
        const content = msg && msg.content
        if (Array.isArray(content)) {
          for (const b of content) {
            if (b && (b.type === 'tool_use' || b.type === 'toolCall') && /^vllm_kb_/i.test(String(b.name || b.toolName || ''))) {
              return 'on'
            }
          }
        }
      }
    }
  }
  try {
    await access(join(homeDir || homedir(), '.dsh', 'sleuth-kb.json'))
    return 'on'
  } catch {
    return 'off'
  }
}

/**
 * Clamp `patch.events[].step` deterministically so steps remain monotonically non-decreasing
 * and never exceed `declaredStep` (or `5` when not closing / reporting).
 * @param {any} patch
 * @param {{ prevTraceStep?: number, declaredStep?: number }} [opts]
 */
export function clampPatchEventSteps(patch, { prevTraceStep = 0, declaredStep = 0 } = {}) {
  if (!patch || patch.noop === true || !Array.isArray(patch.events) || patch.events.length === 0) {
    return patch
  }
  const hasClosingTransition = Boolean(
    patch.transition
    && typeof patch.transition.to === 'string'
    && patch.transition.to.trim()
    && patch.transition.to.trim() !== 'in_progress',
  )
  const hasSedimented = Boolean(
    patch.sedimented
    && typeof patch.sedimented.state === 'string'
    && patch.sedimented.state.trim()
    && patch.sedimented.state.trim() !== 'none',
  )
  const hasClosing = hasClosingTransition || hasSedimented
  const prevFloor = Math.max(1, Math.min(6, Number(prevTraceStep) || 1))
  const rawMax = Number.isInteger(declaredStep) && declaredStep > 0
    ? declaredStep
    : (hasClosing ? 6 : 5)
  const maxStep = Math.max(prevFloor, Math.min(6, rawMax))
  let floor = prevFloor

  const clampedEvents = patch.events.map((ev) => {
    if (!ev || typeof ev !== 'object') return ev
    const rawStep = Number(ev.step)
    const normalized = Number.isFinite(rawStep) ? Math.round(rawStep) : floor
    const nextStep = Math.max(floor, Math.min(maxStep, normalized))
    floor = Math.max(floor, nextStep)
    return { ...ev, step: nextStep }
  })

  return { ...patch, events: clampedEvents }
}

/**
 * Check whether an event slice contains any substantive diagnostic/conversation events
 * beyond pure `turn/start` / `turn/end` framing or filtered host noise.
 * Pure-noise slices can safely skip invoking the LLM.
 * @param {readonly any[]} events
 * @returns {boolean}
 */
export function hasSubstantiveDeltaContent(events) {
  if (!Array.isArray(events) || events.length === 0) return false
  for (const ev of events) {
    if (!ev || typeof ev !== 'object') continue
    if (ev.type === 'turn/start' || ev.type === 'turn/end') continue
    if (renderEventForDelta(ev)) return true
  }
  return false
}

/**
 * Split a range of events `[fromSeq, toSeq)` into sequential catch-up batches,
 * bounded by both event count (`maxEvents`) and rendered byte size (`maxBytes`),
 * preferring `turn/end` boundaries when splitting.
 * Supports legacy numeric 4th argument for backwards compatibility.
 * @param {readonly any[]} events
 * @param {number} fromSeq
 * @param {number} toSeq
 * @param {number | { maxEvents?: number, maxBytes?: number }} [limitOrOpts]
 */
export function planSyncBatches(events, fromSeq, toSeq, limitOrOpts) {
  let maxEvents = DEFAULT_CONFIG.maxEventsPerBatch
  let maxBytes = DEFAULT_CONFIG.maxBatchBytes
  if (typeof limitOrOpts === 'number') {
    maxEvents = Math.max(1, Number(limitOrOpts) || DEFAULT_CONFIG.maxEventsPerBatch)
  } else if (limitOrOpts && typeof limitOrOpts === 'object') {
    if (Number(limitOrOpts.maxEvents) > 0) maxEvents = Math.max(1, Math.round(Number(limitOrOpts.maxEvents)))
    if (Number(limitOrOpts.maxBytes) > 0) maxBytes = Math.max(1, Math.round(Number(limitOrOpts.maxBytes)))
  }

  if (!Array.isArray(events) || events.length === 0 || toSeq <= fromSeq) return []

  const byteLengths = events.map((ev) => {
    const rendered = renderEventForDelta(ev)
    return rendered ? Buffer.byteLength(rendered, 'utf8') + 1 : 0
  })

  const batches = []
  let idx = 0
  let curFrom = fromSeq

  while (idx < events.length) {
    let count = 0
    let bytes = 0
    let maxEnd = idx
    while (maxEnd < events.length) {
      const nextBytes = byteLengths[maxEnd]
      if (count > 0 && (count + 1 > maxEvents || bytes + nextBytes > maxBytes)) {
        break
      }
      count += 1
      bytes += nextBytes
      maxEnd += 1
      if (count >= maxEvents || bytes >= maxBytes) break
    }
    if (maxEnd <= idx) maxEnd = idx + 1

    if (maxEnd >= events.length) {
      batches.push({
        fromSeq: curFrom,
        toSeq,
        events: events.slice(idx),
      })
      break
    }

    let cutIndex = -1
    for (let j = maxEnd - 1; j >= idx; j--) {
      if (events[j] && events[j].type === 'turn/end') {
        cutIndex = j + 1
        break
      }
    }
    if (cutIndex === -1) cutIndex = maxEnd

    const slice = events.slice(idx, cutIndex)
    const lastEv = slice[slice.length - 1]
    const nextEv = cutIndex < events.length ? events[cutIndex] : null
    let batchTo
    if (nextEv && typeof nextEv.seq === 'number') {
      batchTo = nextEv.seq
    } else if (lastEv && typeof lastEv.seq === 'number') {
      batchTo = lastEv.seq + 1
    } else {
      batchTo = curFrom + slice.length
    }
    if (batchTo <= curFrom) batchTo = Math.min(toSeq, curFrom + slice.length)

    batches.push({
      fromSeq: curFrom,
      toSeq: Math.min(toSeq, batchTo),
      events: slice,
    })
    curFrom = Math.min(toSeq, batchTo)
    idx = cutIndex
  }

  return batches
}

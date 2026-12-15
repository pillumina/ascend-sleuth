// dsh-sleuth-trace-offload/lib/index.js —— Host 调度编排层。
//
// 职责边界：
//   - DSH 宿主交互封装在 ./dsh-adapter.js
//   - ascend-sleuth 读侧/旁路契约封装在 ./sleuth-contract.js
//   - ascend-sleuth 写侧补丁协议与 Python helper 调用封装在 ./sleuth-writer.js
//   - 配置/状态持久化与分段规划封装在 ./core.js
//   - 本文件负责编排调度、单仓串行锁、修复轮、超时熔断与 HTTP 设置接口。

import { execFile } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { mkdir } from 'node:fs/promises'
import { basename, dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import {
  DEFAULT_CONFIG,
  MAX_CONSECUTIVE_FAILURES,
  OFFLOAD_TMP_REL,
  alignFromSeqByTs,
  buildMainBypassContext,
  clampPatchEventSteps,
  defaultSessionState,
  detectExternalEvidence,
  extractStepFromEvents,
  formatEventsDelta,
  hasSubstantiveDeltaContent,
  looksLikeDiagnoseEvent,
  planSyncBatches,
  readOffloadConfig,
  readOffloadConfigSync,
  recoverOffloadState,
  resolveMonotonicStep,
  shortSessionId,
  writeOffloadConfig,
  writeOffloadState,
} from './core.js'
import {
  DISPOSE_TIMEOUT_MS,
  createDshAdapter,
  disposeRunWithTimeout,
  extractSubagentResultText,
  isSubagentCompleted,
  isSubagentSession,
  isTurnEndEvent,
  parseSubagentProgressEvent,
  raceWithAbort,
  sessionCwdOf,
  sessionModelOf,
} from './dsh-adapter.js'
import {
  checkTraceWriteToolGuard,
  findSleuthRootSync,
  looksLikeSleuthRoot,
} from './sleuth-contract.js'
import {
  TRACE_PATCH_PERSONA,
  buildPatchPrompt,
  createSleuthWriter,
  extractPatchJson,
  normalizePatchEnums,
  resolveEvidenceRefs,
  synthesizeClosingTransition,
  synthesizeMissingFeedbackEvent,
  synthesizeMissingJudgmentEvents,
  validatePatchShape,
} from './sleuth-writer.js'

const execFileAsync = promisify(execFile)
const ROUTE_PREFIX = '/trace-offload/api'
const CONFIG_CACHE_TTL_MS = 2000
const MAX_ACTIVITY_LOG = 30
const MAX_TRACKER_MESSAGES = 26
const MAX_TRACKER_CHARS = 120_000

export const name = 'dsh-sleuth-trace-offload'
// 所有宿主服务均按可选注入处理，确保在旧版或精简版 DSH 中也能安全加载并降级提示。
export const inject = []

async function gitCommonRoot(dir) {
  const normDir = resolve(String(dir))
  try {
    const res = await execFileAsync('git', ['-C', normDir, 'rev-parse', '--git-common-dir'], {
      timeout: 5000,
      windowsHide: true,
    })
    const common = String(res.stdout || '').trim()
    if (!common) return normDir
    const abs = resolve(normDir, common)
    return basename(abs) === '.git' ? dirname(abs) : normDir
  } catch {
    return normDir
  }
}

export function apply(ctx, pluginConfig = {}) {
  const dsh = createDshAdapter(ctx)
  const writer = typeof pluginConfig?.writerFactory === 'function'
    ? pluginConfig.writerFactory({ pythonOverride: '' })
    : createSleuthWriter()
  const configuredRepoRaw = String((pluginConfig && pluginConfig.repo) || '').trim()
  const configuredRepo = configuredRepoRaw ? resolve(configuredRepoRaw) : ''
  const disposeTimeoutMs = Number(pluginConfig && pluginConfig.disposeTimeoutMs) > 0
    ? Number(pluginConfig.disposeTimeoutMs)
    : DISPOSE_TIMEOUT_MS

  let cachedMainRoot = ''
  let configCache = { at: 0, value: { ...DEFAULT_CONFIG } }

  const activeSubagentIds = new Set()
  const activeSubagentProgress = new Map()
  const activeRunsBySession = new Map()
  const activeRunControllers = new Set()
  const sessionQueues = new Map()
  const rerunPending = new Map()
  const sleuthRootByCwd = new Map()
  const sleuthRootPromises = new Map()
  const eventQueues = new Map()
  const skipReasonBySession = new Map()

  const recoveryPromises = new Map()
  const stateByRoot = new Map()
  const stateWriteQueues = new Map()
  const syncConfigCache = new Map()
  const rootRunQueues = new Map()
  const trackerMessagesBySession = new Map()
  const singleTurnTargets = new Set()
  const activityLog = []

  const stats = {
    activeJobs: 0,
    totalSynced: 0,
    totalFailed: 0,
    eventsSeen: 0,
    diagnoseMatched: 0,
    turnEndSeen: 0,
    lastSkipReason: '',
    lastSyncAt: '',
    lastResult: '',
    lastError: '',
  }

  function recordSkip(sessionId, reason) {
    stats.lastSkipReason = reason
    if (sessionId) skipReasonBySession.set(sessionId, reason)
  }

  function pushActivity(level, sessionId, message) {
    activityLog.unshift({
      at: new Date().toISOString(),
      level: level || 'info',
      sessionId: sessionId || '',
      message: String(message || ''),
    })
    if (activityLog.length > MAX_ACTIVITY_LOG) activityLog.length = MAX_ACTIVITY_LOG
  }

  // 按仓库主检出串行化子代理执行，杜绝多个子代理并发编辑同一份 traces/*.yaml 或争抢写锁，同时限制后台开销。
  function withRepoRunLock(mainRoot, fn) {
    const key = resolve(String(mainRoot || '.'))
    const prev = rootRunQueues.get(key) || Promise.resolve()
    let release
    const gate = new Promise((r) => { release = r })
    const chained = prev.catch(() => {}).then(() => gate)
    rootRunQueues.set(key, chained)
    return prev
      .catch(() => {})
      .then(() => fn())
      .finally(() => {
        release()
        if (rootRunQueues.get(key) === chained) rootRunQueues.delete(key)
      })
  }

  function invalidateConfigCache() {
    configCache.at = 0
    syncConfigCache.clear()
  }

  function resolveSleuthRootForCwdSync(cwd) {
    if (!cwd) return ''
    const key = resolve(String(cwd))
    if (sleuthRootByCwd.has(key)) return sleuthRootByCwd.get(key)
    const found = findSleuthRootSync(key)
    sleuthRootByCwd.set(key, found)
    return found
  }

  function getOffloadStatusForCwdSync(cwd) {
    const sleuthRoot = resolveSleuthRootForCwdSync(cwd)
    if (!sleuthRoot) return { sleuthRoot: '', enabled: false }
    const now = Date.now()
    const cached = syncConfigCache.get(sleuthRoot)
    if (cached && now - cached.at < CONFIG_CACHE_TTL_MS) {
      return { sleuthRoot, enabled: Boolean(cached.config && cached.config.enabled) }
    }
    const config = readOffloadConfigSync(sleuthRoot)
    syncConfigCache.set(sleuthRoot, { at: now, config })
    return { sleuthRoot, enabled: Boolean(config.enabled) }
  }

  async function resolveSleuthRootForCwd(cwd) {
    if (!cwd) return ''
    const key = resolve(String(cwd))
    if (sleuthRootByCwd.has(key)) return sleuthRootByCwd.get(key)
    if (!sleuthRootPromises.has(key)) {
      const p = (async () => {
        let found = ''
        if (await looksLikeSleuthRoot(key)) {
          found = await gitCommonRoot(key)
          if (!(await looksLikeSleuthRoot(found))) found = key
        } else {
          const common = await gitCommonRoot(key)
          if (await looksLikeSleuthRoot(common)) found = common
        }
        sleuthRootByCwd.set(key, found)
        sleuthRootPromises.delete(key)
        return found
      })()
      sleuthRootPromises.set(key, p)
    }
    return sleuthRootPromises.get(key)
  }

  async function resolveMainRoot(hintCwd) {
    if (configuredRepo) {
      const found = await resolveSleuthRootForCwd(configuredRepo)
      if (found) {
        cachedMainRoot = found
        return found
      }
    }
    if (cachedMainRoot && !hintCwd) return cachedMainRoot

    const candidates = []
    if (hintCwd) candidates.push(String(hintCwd))
    for (const s of dsh.listMainSessions()) {
      const cwd = sessionCwdOf(s)
      if (cwd) candidates.push(cwd)
    }
    try {
      candidates.push(resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..'))
    } catch {
      // 忽略路径解析异常。
    }
    for (const dir of candidates) {
      const found = await resolveSleuthRootForCwd(dir)
      if (found) {
        cachedMainRoot = found
        return found
      }
    }
    return cachedMainRoot
  }

  async function ensureWorkspaceRecovered(mainRoot) {
    if (!mainRoot) return { version: 1, sessions: {} }
    if (!recoveryPromises.has(mainRoot)) {
      const p = recoverOffloadState(mainRoot)
        .then((res) => {
          stateByRoot.set(mainRoot, res.state)
          if (res.recoveredSessions.length > 0 || res.cleanedTmpFiles > 0) {
            pushActivity(
              'warn',
              '',
              `启动恢复：标记中断会话 ${res.recoveredSessions.length} 个，清理孤儿临时文件 ${res.cleanedTmpFiles} 个`,
            )
          }
          return res.state
        })
        .catch(() => {
          const fallback = { version: 1, sessions: {} }
          stateByRoot.set(mainRoot, fallback)
          return fallback
        })
      recoveryPromises.set(mainRoot, p)
    }
    return recoveryPromises.get(mainRoot)
  }

  function getSessionState(mainRoot, sessionId) {
    const store = stateByRoot.get(mainRoot)
    const entry = store && store.sessions && store.sessions[sessionId]
    return entry ? { ...entry } : defaultSessionState()
  }

  function updateSessionState(mainRoot, sessionId, updater) {
    const prev = stateWriteQueues.get(mainRoot) || Promise.resolve()
    const next = prev
      .catch(() => {})
      .then(async () => {
        const store = await ensureWorkspaceRecovered(mainRoot)
        const current = store.sessions[sessionId] ? { ...store.sessions[sessionId] } : defaultSessionState()
        const updated = updater(current)
        store.sessions[sessionId] = updated
        const saved = await writeOffloadState(mainRoot, store)
        stateByRoot.set(mainRoot, saved)
        return saved.sessions[sessionId]
      })
    stateWriteQueues.set(mainRoot, next)
    return next
  }

  async function getConfig(hintCwd) {
    const now = Date.now()
    if (cachedMainRoot && now - configCache.at < CONFIG_CACHE_TTL_MS) {
      await ensureWorkspaceRecovered(cachedMainRoot)
      return { mainRoot: cachedMainRoot, config: configCache.value }
    }
    const mainRoot = await resolveMainRoot(hintCwd)
    await ensureWorkspaceRecovered(mainRoot)
    const config = await readOffloadConfig(mainRoot)
    configCache = { at: now, value: config }
    return { mainRoot, config }
  }

  const startupPromise = resolveMainRoot()
    .then((root) => (root ? ensureWorkspaceRecovered(root) : null))
    .catch(() => null)

  function observeSubagentEvent(session, event) {
    const cid = String(session.id)
    if (!activeSubagentIds.has(cid)) return false
    const prog = activeSubagentProgress.get(cid)
    if (prog) {
      const parsed = parseSubagentProgressEvent(event, prog.step)
      prog.lastEventAt = new Date().toISOString()
      prog.lastEventType = parsed.type
      prog.step = parsed.nextStep
      if (parsed.isToolCall) prog.toolCallCount += 1
      if (parsed.toolName) prog.latestTool = parsed.toolName
    }
    return true
  }

  async function runOneSync(session, { force = false } = {}) {
    await startupPromise
    const subagentMode = dsh.subagentMode()
    const hasDirectLlm = typeof dsh.hasDirectLlm === 'function' && dsh.hasDirectLlm()
    if (subagentMode === 'unavailable' && !hasDirectLlm) {
      const dbg = dsh.debugInfo()
      recordSkip(session.id, `missing: agents=${dbg.agentsGet !== 'undefined'} subagents=${dbg.liveSubagents} startActivation=${dbg.subagentsStartActivation} start=${dbg.subagentsStart}`)
      return 'skipped'
    }

    const cwd = sessionCwdOf(session)
    let mainRoot = ''
    let config = null
    if (cwd && !configuredRepo) {
      mainRoot = await resolveSleuthRootForCwd(cwd)
      if (!mainRoot) {
        recordSkip(session.id, `non-sleuth cwd: ${cwd}`)
        return 'skipped'
      }
      await ensureWorkspaceRecovered(mainRoot)
      config = await readOffloadConfig(mainRoot)
    } else {
      const resolved = await getConfig(cwd)
      mainRoot = resolved.mainRoot
      config = resolved.config
      if (cwd && mainRoot) {
        const sessionRoot = await resolveSleuthRootForCwd(cwd)
        if (sessionRoot !== mainRoot) {
          recordSkip(session.id, `cwd mismatch: ${cwd}`)
          return 'skipped'
        }
      }
    }
    if (!config.enabled || !mainRoot) {
      recordSkip(session.id, !config.enabled ? 'disabled' : 'no mainRoot')
      if (force && mainRoot) {
        await updateSessionState(mainRoot, session.id, (s) => (
          s.status === 'running' ? { ...s, status: 'idle', updatedAt: new Date().toISOString() } : s
        )).catch(() => {})
      }
      return 'skipped'
    }

    await ensureWorkspaceRecovered(mainRoot)
    return withRepoRunLock(mainRoot, async () => {
      const initialState = getSessionState(mainRoot, session.id)
      if (!force && initialState.status === 'paused') {
        recordSkip(session.id, `circuit breaker paused (${shortSessionId(session.id)})`)
        return 'skipped'
      }

      const fromSeq = initialState.lastSyncedSeq || 0
      const toSeq = session.seq
      if (toSeq <= fromSeq) {
        recordSkip(session.id, `no new events (${fromSeq}>=${toSeq})`)
        if (force && initialState.status === 'running') {
          await updateSessionState(mainRoot, session.id, (s) => ({
            ...s,
            status: 'idle',
            updatedAt: new Date().toISOString(),
          }))
        }
        return 'skipped'
      }

      const parentAgent = dsh.getLiveAgent(session.id)
      const directTarget = hasDirectLlm && typeof dsh.resolveLlmTarget === 'function'
        ? dsh.resolveLlmTarget(session, parentAgent, config)
        : null
      if (!parentAgent && !directTarget) {
        recordSkip(session.id, `no live parentAgent for ${shortSessionId(session.id)}`)
        if (force) {
          pushActivity('warn', session.id, `跳过同步 ${shortSessionId(session.id)}：未找到活动主代理`)
          if (initialState.status === 'running') {
            await updateSessionState(mainRoot, session.id, (s) => ({
              ...s,
              status: 'idle',
              updatedAt: new Date().toISOString(),
            }))
          }
        }
        return 'skipped'
      }

      const failSessionEarly = async (errMsg, hintTraceFile = '') => {
        const nowIso = new Date().toISOString()
        stats.totalFailed += 1
        stats.lastSyncAt = nowIso
        stats.lastError = errMsg
        const updated = await updateSessionState(mainRoot, session.id, (s) => {
          const nextFailures = (s.consecutiveFailures || 0) + 1
          const tripped = nextFailures >= MAX_CONSECUTIVE_FAILURES
          const displayErr = tripped
            ? `连续失败 ${nextFailures} 次已熔断暂停：${errMsg}`
            : errMsg
          return {
            ...s,
            traceFile: hintTraceFile || s.traceFile || '',
            consecutiveFailures: nextFailures,
            status: tripped ? 'paused' : 'failed',
            lastError: displayErr,
            updatedAt: nowIso,
          }
        })
        pushActivity(
          'error',
          session.id,
          updated.status === 'paused'
            ? `熔断暂停 ${shortSessionId(session.id)}（连续失败 ${updated.consecutiveFailures} 次）：${errMsg}`
            : `同步失败 ${shortSessionId(session.id)}（第 ${updated.consecutiveFailures} 次）：${errMsg}`,
        )
        return 'failed'
      }

      const pyInfo = await writer.resolvePython(config.python)
      if (!pyInfo) {
        return failSessionEarly('未找到带 PyYAML 的 Python（可在设置 trace_offload.python 指定）')
      }

      let digest = await writer.digest({ mainRoot, sessionId: session.id })
      if (!digest || digest.exitCode === 3 || digest.exitCode === 4 || digest.ok === false) {
        return failSessionEarly((digest && digest.error) || `helper 读取 digest 失败（exit=${digest && digest.exitCode}）`)
      }

      let knownTraceHint = (digest.found && digest.traceFile) ? digest.traceFile : (initialState.traceFile || '')
      let effectiveFromSeq = fromSeq
      let allEvents = session.snapshotEvents(effectiveFromSeq, toSeq)

      if (digest.found && digest.maxTs !== null && digest.maxTs !== undefined && allEvents.length > 0) {
        const alignedSeq = alignFromSeqByTs(allEvents, digest.maxTs, toSeq)
        if (typeof alignedSeq === 'number' && alignedSeq > effectiveFromSeq) {
          const skippedCount = allEvents.filter((ev) => typeof ev?.seq !== 'number' || ev.seq < alignedSeq).length
          const nowIso = new Date().toISOString()
          effectiveFromSeq = Math.min(toSeq, alignedSeq)
          await updateSessionState(mainRoot, session.id, (s) => ({
            ...s,
            isDiagnose: true,
            lastSyncedSeq: effectiveFromSeq,
            traceFile: knownTraceHint || s.traceFile || '',
            updatedAt: nowIso,
          }))
          pushActivity('info', session.id, `按 ts 对齐跳过 ${skippedCount} 个已落盘事件 (${fromSeq}→${effectiveFromSeq})`)
          if (effectiveFromSeq >= toSeq) {
            const msg = `按 ts 对齐已追平 ${shortSessionId(session.id)} (${fromSeq}→${toSeq})`
            await updateSessionState(mainRoot, session.id, (s) => ({
              ...s,
              status: 'idle',
              consecutiveFailures: 0,
              lastError: '',
              lastResult: msg,
              lastSkipReason: '',
              updatedAt: nowIso,
            }))
            skipReasonBySession.delete(session.id)
            stats.lastSyncAt = nowIso
            stats.lastResult = msg
            stats.lastError = ''
            return 'ok'
          }
          allEvents = session.snapshotEvents(effectiveFromSeq, toSeq)
        }
      }

      const batches = planSyncBatches(allEvents, effectiveFromSeq, toSeq, {
        maxEvents: config.maxEventsPerBatch,
        maxBytes: config.maxBatchBytes,
      })
      if (batches.length === 0) {
        recordSkip(session.id, `no batches for (${effectiveFromSeq}->${toSeq})`)
        if (force && initialState.status === 'running') {
          await updateSessionState(mainRoot, session.id, (s) => ({
            ...s,
            status: 'idle',
            updatedAt: new Date().toISOString(),
          }))
        }
        return 'skipped'
      }

      const modelName = sessionModelOf(session)
      const tmpDir = join(mainRoot, OFFLOAD_TMP_REL)
      await mkdir(tmpDir, { recursive: true })

      let externalEvidence = initialState.externalEvidence || ''
      if (!externalEvidence) {
        externalEvidence = await detectExternalEvidence(allEvents)
      }
      let curSessionStep = initialState.currentStep || 0

      if (batches.length > 1) {
        pushActivity('info', session.id, `开始分段追赶 ${shortSessionId(session.id)}：${effectiveFromSeq}→${toSeq}（共 ${batches.length} 批）`)
      }

      await updateSessionState(mainRoot, session.id, (s) => ({
        ...s,
        isDiagnose: true,
        externalEvidence: externalEvidence || s.externalEvidence || '',
        traceFile: knownTraceHint || s.traceFile || '',
        status: 'running',
        lastError: force ? '' : s.lastError,
        consecutiveFailures: force ? 0 : s.consecutiveFailures,
        updatedAt: new Date().toISOString(),
      }))

      let outcome = 'ok'
      const agentOptions = {}
      if (config.provider) agentOptions.provider = config.provider
      if (config.model) agentOptions.model = config.model
      const timeoutMs = config.runTimeoutMs || DEFAULT_CONFIG.runTimeoutMs

      for (let i = 0; i < batches.length; i++) {
        const batch = batches[i]
        const batchFrom = batch.fromSeq
        const batchTo = batch.toSeq
        const batchEvents = batch.events
        const isLastBatch = i === batches.length - 1

        if (!batchEvents || batchEvents.length === 0 || !hasSubstantiveDeltaContent(batchEvents)) {
          const skipMsg = `纯噪声切片，静默跳过 (${batchFrom}→${batchTo})`
          recordSkip(session.id, skipMsg)
          await updateSessionState(mainRoot, session.id, (s) => ({
            ...s,
            lastSyncedSeq: batchTo,
            status: isLastBatch ? 'idle' : 'running',
            lastSkipReason: skipMsg,
            updatedAt: new Date().toISOString(),
          }))
          continue
        }

        const rawMarkerStep = extractStepFromEvents(batchEvents)
        curSessionStep = Math.max(curSessionStep, Number(digest && digest.current_step) || 0)
        const stepRes = resolveMonotonicStep(curSessionStep, rawMarkerStep)
        if (stepRes.regressed) {
          pushActivity('warn', session.id, `步骤标记回退（${stepRes.rawStep} < ${curSessionStep}），已按单调兜底保持 step=${stepRes.step}`)
        }
        if (stepRes.step > 0 && stepRes.step !== curSessionStep) {
          curSessionStep = stepRes.step
          await updateSessionState(mainRoot, session.id, (s) => ({
            ...s,
            currentStep: curSessionStep,
            updatedAt: new Date().toISOString(),
          }))
        }

        const deltaText = formatEventsDelta(batchEvents, {
          sessionId: session.id,
          cwd,
          model: modelName,
          fromSeq: batchFrom,
          toSeq: batchTo,
        })
        const eventsBySeq = new Map()
        for (const ev of batchEvents) {
          if (ev && typeof ev.seq === 'number') eventsBySeq.set(ev.seq, ev)
        }

        let lastRunFlags = { disposeAborted: false, manualAborted: false }

        const runTrackedOperation = async (initialChildId, fn) => {
          const controller = new AbortController()
          const runEntry = {
            mainRoot,
            sessionId: session.id,
            childId: initialChildId,
            controller,
            manualAborted: false,
            timeoutAborted: false,
            disposeAborted: false,
          }
          lastRunFlags = runEntry
          const startedAtMs = Date.now()
          const progress = {
            sessionId: session.id,
            childId: initialChildId || `pending-${shortSessionId(session.id)}`,
            step: 0,
            toolCallCount: 0,
            latestTool: '',
            lastEventType: '',
            lastEventAt: '',
            startedAt: new Date(startedAtMs).toISOString(),
            startedAtMs,
            seqRange: { fromSeq: batchFrom, toSeq: batchTo },
            batchIndex: i + 1,
            totalBatches: batches.length,
          }

          activeRunControllers.add(controller)
          activeRunsBySession.set(session.id, runEntry)
          if (initialChildId) {
            activeSubagentIds.add(initialChildId)
            activeSubagentProgress.set(initialChildId, progress)
          }
          stats.activeJobs += 1

          let timeoutHandle = null
          timeoutHandle = setTimeout(() => {
            runEntry.timeoutAborted = true
            controller.abort(new Error(`Trace 子代理运行超时（>${timeoutMs} ms）`))
          }, timeoutMs)
          if (typeof timeoutHandle.unref === 'function') timeoutHandle.unref()

          try {
            return await fn({ controller, runEntry, progress })
          } finally {
            if (timeoutHandle) clearTimeout(timeoutHandle)
            stats.activeJobs = Math.max(0, stats.activeJobs - 1)
            activeRunControllers.delete(controller)
            if (activeRunsBySession.get(session.id) === runEntry) {
              activeRunsBySession.delete(session.id)
            }
            if (initialChildId) {
              activeSubagentIds.delete(initialChildId)
              activeSubagentProgress.delete(initialChildId)
            }
            if (runEntry.childId && runEntry.childId !== initialChildId) {
              activeSubagentIds.delete(runEntry.childId)
              activeSubagentProgress.delete(runEntry.childId)
            }
          }
        }

        const runPatchSubagent = async (repairNote) => {
          const targetNow = hasDirectLlm && typeof dsh.resolveLlmTarget === 'function'
            ? dsh.resolveLlmTarget(session, parentAgent, config)
            : null

          if (hasDirectLlm && targetNow) {
            const targetKey = `${targetNow.provider}::${targetNow.model}`
            const forceSingleTurn = singleTurnTargets.has(targetKey)
            let mem = forceSingleTurn ? null : trackerMessagesBySession.get(session.id)
            const overLimit = Boolean(
              !forceSingleTurn && mem && (mem.messages.length >= MAX_TRACKER_MESSAGES || mem.charCount >= MAX_TRACKER_CHARS),
            )
            if (overLimit) {
              pushActivity('info', session.id, `内存跟踪器触上限（${mem.messages.length} 条 / ${mem.charCount} 字符），已按当前 digest 滚动重建`)
            }
            if (!forceSingleTurn && (!mem || mem.targetKey !== targetKey || overLimit)) {
              mem = {
                targetKey,
                charCount: TRACE_PATCH_PERSONA.length,
                messages: [{ role: 'system', content: [{ type: 'text', text: TRACE_PATCH_PERSONA }] }],
              }
              trackerMessagesBySession.set(session.id, mem)
            }
            const baseMessages = forceSingleTurn
              ? [{ role: 'system', content: [{ type: 'text', text: TRACE_PATCH_PERSONA }] }]
              : mem.messages
            const isCont = !forceSingleTurn && mem.messages.length > 1
            const llmPrompt = buildPatchPrompt({
              sessionId: session.id,
              model: modelName || targetNow.model,
              fromSeq: batchFrom,
              toSeq: batchTo,
              deltaText,
              digest,
              currentStepHint: curSessionStep,
              repairNote,
              isContinuation: isCont,
            })
            const invokeDirectLlm = async (target, historyMessages, userPromptText) => {
              const userMsg = { role: 'user', content: [{ type: 'text', text: userPromptText }] }
              const streamId = `trace-offload-llm-${shortSessionId(session.id)}`
              const llmRes = await runTrackedOperation(streamId, async ({ controller }) => (
                dsh.streamDirectLlm({
                  provider: target.provider,
                  model: target.model,
                  messages: [...historyMessages, userMsg],
                  sessionId: `trace-offload-llm-${session.id}`,
                  signal: controller.signal,
                })
              ))
              const assistantContent = Array.isArray(llmRes.assistantBlocks) && llmRes.assistantBlocks.length > 0
                ? llmRes.assistantBlocks
                : [{ type: 'text', text: llmRes.text }]
              const assistantSource = {
                provider: target.provider,
                model: target.model,
                ...(llmRes.replayState !== undefined ? { replayState: llmRes.replayState } : {}),
              }
              return {
                llmRes,
                userMsg,
                assistantMsg: { role: 'assistant', content: assistantContent, source: assistantSource },
              }
            }

            try {
              const { llmRes, userMsg, assistantMsg } = await invokeDirectLlm(targetNow, baseMessages, llmPrompt)
              if (mem) {
                mem.messages.push(userMsg, assistantMsg)
                mem.charCount += llmPrompt.length + llmRes.text.length
              }
              return llmRes.text
            } catch (llmErr) {
              if (lastRunFlags.disposeAborted || lastRunFlags.manualAborted || lastRunFlags.timeoutAborted) {
                throw llmErr
              }
              trackerMessagesBySession.delete(session.id)
              if (isCont) {
                singleTurnTargets.add(targetKey)
                pushActivity('info', session.id, `多轮直连上下文异常（${String((llmErr && llmErr.message) || llmErr)}），本模型切换为单轮直连重试 (${batchFrom}→${batchTo})`)
                const freshSystemMsg = { role: 'system', content: [{ type: 'text', text: TRACE_PATCH_PERSONA }] }
                const freshPrompt = buildPatchPrompt({
                  sessionId: session.id,
                  model: modelName || targetNow.model,
                  fromSeq: batchFrom,
                  toSeq: batchTo,
                  deltaText,
                  digest,
                  currentStepHint: curSessionStep,
                  repairNote,
                  isContinuation: false,
                })
                try {
                  const { llmRes } = await invokeDirectLlm(targetNow, [freshSystemMsg], freshPrompt)
                  return llmRes.text
                } catch (retryErr) {
                  if (lastRunFlags.disposeAborted || lastRunFlags.manualAborted || lastRunFlags.timeoutAborted) {
                    throw retryErr
                  }
                  llmErr = retryErr
                }
              }
              if (subagentMode === 'unavailable' || !parentAgent) {
                throw llmErr
              }
              pushActivity('warn', session.id, `直连 LLM 跟踪失败，降级 one-shot 子代理：${String((llmErr && llmErr.message) || llmErr)}`)
            }
          } else if (hasDirectLlm && !targetNow) {
            pushActivity('warn', session.id, '未解析到完整 provider/model，已降级 one-shot 子代理 (delivery=caller)')
          }

          if (subagentMode === 'unavailable' || !parentAgent) {
            throw new Error('直连 LLM 与 one-shot 子代理均不可用')
          }

          const freshPrompt = buildPatchPrompt({
            sessionId: session.id,
            model: modelName,
            fromSeq: batchFrom,
            toSeq: batchTo,
            deltaText,
            digest,
            currentStepHint: curSessionStep,
            repairNote,
            isContinuation: false,
          })
          const reservedChildId = subagentMode === 'activation' ? `trace-offload-${randomUUID()}` : ''
          return runTrackedOperation(reservedChildId, async ({ controller, runEntry, progress }) => {
            let run = null
            try {
              run = await dsh.startIsolatedSubagent({
                parentAgent,
                childId: reservedChildId,
                label: 'trace-offload',
                persona: TRACE_PATCH_PERSONA,
                promptText: freshPrompt,
                agentOptions,
                maxDepth: 1,
                signal: controller.signal,
              })

              const runChildId = String((run && (run.childId || run.id)) || reservedChildId || '')
              if (runChildId) {
                runEntry.childId = runChildId
                progress.childId = runChildId
                activeSubagentIds.add(runChildId)
                activeSubagentProgress.set(runChildId, progress)
              }
              if (run && run.id && String(run.id) !== runChildId) {
                const altId = String(run.id)
                activeSubagentIds.add(altId)
                activeSubagentProgress.set(altId, progress)
              }

              const subResult = await raceWithAbort(run.result, controller.signal)
              if (!isSubagentCompleted(subResult)) {
                throw new Error(`Trace 子代理异常终止（stopReason=${String(subResult && subResult.stopReason)}）`)
              }
              return extractSubagentResultText(subResult)
            } finally {
              if (run) {
                if (run.childId) {
                  activeSubagentIds.delete(String(run.childId))
                  activeSubagentProgress.delete(String(run.childId))
                }
                if (run.id) {
                  activeSubagentIds.delete(String(run.id))
                  activeSubagentProgress.delete(String(run.id))
                }
                await disposeRunWithTimeout(run, disposeTimeoutMs)
              }
            }
          })
        }

        try {
          let repairNote = ''
          let appliedRes = null
          let isNoop = false

          for (let attempt = 0; attempt < 2; attempt++) {
            const resultText = await runPatchSubagent(repairNote)
            const extracted = extractPatchJson(resultText)
            if (extracted.error) {
              if (attempt === 0) {
                repairNote = `JSON 提取失败：${extracted.error}\n\n上次输出：\n${String(resultText || '').slice(0, 1200)}`
                pushActivity('warn', session.id, `补丁 JSON 解析失败，启动修复轮 (${batchFrom}→${batchTo})`)
                continue
              }
              throw new Error(`补丁修复后仍无法解析 JSON：${extracted.error}`)
            }

            const normRes = normalizePatchEnums(extracted.patch)
            let patch = normRes.patch
            if (normRes.notes.length > 0) {
              pushActivity('info', session.id, `已归一枚举字段：${normRes.notes.join('；')}`)
            }
            const fbRes = synthesizeMissingFeedbackEvent(patch, digest)
            if (fbRes.notes.length > 0) {
              patch = fbRes.patch
              pushActivity('info', session.id, `已补齐 feedback 事件：${fbRes.notes.join('；')}`)
            }
            if (attempt === 1) {
              const synthRes = synthesizeClosingTransition(patch, digest)
              if (synthRes.synthesized) {
                patch = synthRes.patch
                pushActivity('info', session.id, `修复轮仍缺 transition，宿主已自动补全收尾转移（${synthRes.summary}）`)
              }
              const judgRes = synthesizeMissingJudgmentEvents(patch, digest)
              if (judgRes.notes.length > 0) {
                patch = judgRes.patch
                pushActivity('info', session.id, `修复轮仍缺判定事件/字段，宿主已自动补全（${judgRes.notes.join('；')}）`)
              }
            }
            const shapeErrors = validatePatchShape(patch, {
              sessionId: session.id,
              fromSeq: batchFrom,
              toSeq: batchTo,
              digest,
              attempt,
            })
            if (shapeErrors.length > 0) {
              if (attempt === 0) {
                repairNote = `Schema 预校验失败：\n- ${shapeErrors.join('\n- ')}\n\n上次提交：\n${JSON.stringify(patch, null, 2).slice(0, 1600)}`
                pushActivity('warn', session.id, `补丁预校验失败，启动修复轮 (${batchFrom}→${batchTo})`)
                continue
              }
              throw new Error(`补丁校验失败：${shapeErrors.join('；')}`)
            }

            const rawPrepared = patch.noop === true
              ? { ...patch, model: modelName || patch.model || '' }
              : {
                  ...resolveEvidenceRefs(patch, eventsBySeq),
                  model: modelName || patch.model || '',
                  external_evidence: patch.external_evidence || externalEvidence,
                }
            const preparedPatch = rawPrepared.noop === true
              ? rawPrepared
              : clampPatchEventSteps(rawPrepared, {
                  prevTraceStep: Math.max((digest && digest.current_step) || 0, curSessionStep || 0),
                  declaredStep: curSessionStep,
                })

            const applyRes = await writer.apply({
              mainRoot,
              patch: preparedPatch,
              tmpDir,
            })

            if (applyRes.exitCode === 2) {
              const errs = Array.isArray(applyRes.errors) && applyRes.errors.length > 0
                ? applyRes.errors
                : [applyRes.error || 'helper 校验未通过（exit=2）']
              if (attempt === 0) {
                repairNote = `Helper 校验失败（exit=2）：\n- ${errs.join('\n- ')}\n\n上次提交：\n${JSON.stringify(patch, null, 2).slice(0, 1600)}`
                pushActivity('warn', session.id, `helper 拒收补丁，启动修复轮 (${batchFrom}→${batchTo})`)
                continue
              }
              throw new Error(`helper 校验失败：${errs.join('；')}`)
            }

            if (applyRes.exitCode === 3 || applyRes.exitCode === 4 || !applyRes.ok) {
              throw new Error(applyRes.error || (Array.isArray(applyRes.errors) ? applyRes.errors.join('；') : '') || `helper 写入失败（exit=${applyRes.exitCode}）`)
            }

            appliedRes = applyRes
            isNoop = patch.noop === true
            break
          }

          if (appliedRes.traceFile) knownTraceHint = appliedRes.traceFile
          if (Array.isArray(appliedRes.warnings) && appliedRes.warnings.length > 0) {
            for (const w of appliedRes.warnings) pushActivity('warn', session.id, w)
          }

          const resMsg = isNoop
            ? `跳过无增量 ${shortSessionId(session.id)} (${batchFrom}→${batchTo})`
            : `已同步 ${shortSessionId(session.id)} (${batchFrom}→${batchTo})`
          const nowIso = new Date().toISOString()

          await updateSessionState(mainRoot, session.id, (s) => ({
            ...s,
            lastSyncedSeq: batchTo,
            traceFile: knownTraceHint || s.traceFile || '',
            status: isLastBatch ? 'idle' : 'running',
            consecutiveFailures: 0,
            lastError: '',
            lastResult: resMsg,
            lastSkipReason: '',
            updatedAt: nowIso,
          }))

          skipReasonBySession.delete(session.id)
          stats.totalSynced += 1
          stats.lastSyncAt = nowIso
          stats.lastResult = resMsg
          stats.lastError = ''
          stats.lastSkipReason = ''
          pushActivity('info', session.id, resMsg)

          if (!isLastBatch) {
            const refreshedDigest = await writer.digest({ mainRoot, sessionId: session.id }).catch(() => null)
            if (refreshedDigest && refreshedDigest.ok) digest = refreshedDigest
          }
        } catch (err) {
          const nowIso = new Date().toISOString()
          const fallbackDigest = await writer.digest({ mainRoot, sessionId: session.id }).catch(() => null)
          if (fallbackDigest && fallbackDigest.found && fallbackDigest.traceFile) {
            knownTraceHint = fallbackDigest.traceFile
          }

          if (lastRunFlags.disposeAborted) {
            outcome = 'disposed'
            await updateSessionState(mainRoot, session.id, (s) => ({
              ...s,
              traceFile: knownTraceHint || s.traceFile || '',
              status: 'interrupted',
              updatedAt: nowIso,
            })).catch(() => {})
            break
          }
          if (lastRunFlags.manualAborted) {
            outcome = 'aborted'
            const msg = '用户手动中止'
            await updateSessionState(mainRoot, session.id, (s) => ({
              ...s,
              traceFile: knownTraceHint || s.traceFile || '',
              status: 'interrupted',
              lastError: msg,
              updatedAt: nowIso,
            }))
            stats.lastSyncAt = nowIso
            stats.lastError = msg
            pushActivity('warn', session.id, `已中止 ${shortSessionId(session.id)} (${batchFrom}→${batchTo})`)
            break
          }
          outcome = 'failed'

          const errMsg = String((err && err.message) || err)
          stats.totalFailed += 1
          stats.lastSyncAt = nowIso
          stats.lastError = errMsg

          const updated = await updateSessionState(mainRoot, session.id, (s) => {
            const nextFailures = (s.consecutiveFailures || 0) + 1
            const tripped = nextFailures >= MAX_CONSECUTIVE_FAILURES
            const displayErr = tripped
              ? `连续失败 ${nextFailures} 次已熔断暂停：${errMsg}`
              : errMsg
            return {
              ...s,
              traceFile: knownTraceHint || s.traceFile || '',
              consecutiveFailures: nextFailures,
              status: tripped ? 'paused' : 'failed',
              lastError: displayErr,
              updatedAt: nowIso,
            }
          })
          pushActivity(
            'error',
            session.id,
            updated.status === 'paused'
              ? `熔断暂停 ${shortSessionId(session.id)}（连续失败 ${updated.consecutiveFailures} 次）：${errMsg}`
              : `同步失败 ${shortSessionId(session.id)}（第 ${updated.consecutiveFailures} 次）：${errMsg}`,
          )
          break
        }
      }
      return outcome
    })
  }

  function enqueueSync(session, options = {}) {
    if (sessionQueues.has(session.id)) {
      const prevPending = rerunPending.get(session.id)
      rerunPending.set(session.id, {
        session,
        force: Boolean((prevPending && prevPending.force) || options.force),
      })
      return sessionQueues.get(session.id)
    }

    const loop = (async () => {
      let curSession = session
      let curOptions = options
      while (curSession) {
        let outcome = 'failed'
        try {
          outcome = await runOneSync(curSession, curOptions)
        } catch (err) {
          const msg = String((err && err.message) || err)
          stats.lastError = msg
          recordSkip(curSession.id, `sync error: ${msg}`)
          pushActivity('error', curSession.id, `同步异常 ${shortSessionId(curSession.id)}：${msg}`)
        }
        const pending = rerunPending.get(curSession.id)
        rerunPending.delete(curSession.id)
        if (!pending) break
        if (outcome === 'disposed' || outcome === 'aborted') break
        if (outcome === 'failed' && !pending.force) break
        curSession = pending.session
        curOptions = { force: pending.force }
      }
    })().finally(() => {
      if (sessionQueues.get(session.id) === loop) {
        sessionQueues.delete(session.id)
      }
    })

    sessionQueues.set(session.id, loop)
    return loop
  }

  // 1. 提示词旁路：优先通过官方 systemPrompt.context 动态注入（DSH 0.2.2+），并保留 system-prompt/assemble 兼容兜底；仅针对 ascend-sleuth 主代理。
  dsh.registerPromptContext({
    name: 'sleuth-trace-offload',
    order: 250,
    interpolate: false,
    text: (context) => {
      if (dsh.isSubagentAssembly(null, context, activeSubagentIds)) return ''
      const sess = dsh.resolveSessionFromAssembleContext(context)
      const { sleuthRoot, enabled } = getOffloadStatusForCwdSync(sessionCwdOf(sess))
      if (!sleuthRoot || !enabled) return ''
      return buildMainBypassContext()
    },
  })

  dsh.onPromptAssemble(async (assembly, context, next) => {
    const result = await next()
    if (dsh.isSubagentAssembly(result, context, activeSubagentIds)) return result

    const existing = Array.isArray(result.contexts) ? result.contexts : []
    if (existing.some((c) => c && c.name === 'sleuth-trace-offload')) return result

    const sess = dsh.resolveSessionFromAssembleContext(context)
    const sessionCwd = sessionCwdOf(sess)
    const sleuthRoot = await resolveSleuthRootForCwd(sessionCwd)
    if (!sleuthRoot) return result

    const config = await readOffloadConfig(sleuthRoot)
    if (!config.enabled) return result
    const contexts = existing.slice()
    contexts.push({ name: 'sleuth-trace-offload', text: buildMainBypassContext() })
    return { ...result, contexts }
  })

  // 1.5 机制级写保护：仅拦截开启外置的 ascend-sleuth 主代理对 traces/ 的写入与记账脚本执行（放行只读、--field sedimented 及知识库流程）。
  dsh.registerToolGuard((exec) => {
    if (!exec || !exec.agent) return undefined
    const sess = exec.agent.session
    if (!sess || isSubagentSession(sess)) return undefined
    if (activeSubagentIds.has(String(exec.agent.id || sess.id || ''))) return undefined

    const cwd = sessionCwdOf(sess)
    const { sleuthRoot, enabled } = getOffloadStatusForCwdSync(cwd)
    if (!sleuthRoot || !enabled) return undefined

    const denial = checkTraceWriteToolGuard({
      toolName: exec.name,
      args: exec.arguments,
      cwd,
      sleuthRoot,
    })
    if (denial) {
      pushActivity('info', sess.id, `已拦截主代理写 traces/ 操作（${String(exec.name || '')}）`)
    }
    return denial
  })

  // 2. 会话事件监听：优先只读观测子代理进度，再按会话串行处理 ascend-sleuth 仓内主会话事件。
  dsh.onSessionEvent((session, event) => {
    if (!session || !event) return
    if (observeSubagentEvent(session, event)) return
    if (isSubagentSession(session)) return

    stats.eventsSeen += 1
    if (isTurnEndEvent(event)) stats.turnEndSeen += 1

    const cwd = sessionCwdOf(session)
    const prev = eventQueues.get(session.id) || Promise.resolve()
    const next = prev
      .catch(() => {})
      .then(async () => {
        const sleuthRoot = await resolveSleuthRootForCwd(cwd)
        if (!sleuthRoot) {
          recordSkip(session.id, `non-sleuth cwd: ${cwd}`)
          return
        }
        await ensureWorkspaceRecovered(sleuthRoot)
        let sessState = getSessionState(sleuthRoot, session.id)

        if (looksLikeDiagnoseEvent(event) && !sessState.isDiagnose) {
          stats.diagnoseMatched += 1
          sessState = await updateSessionState(sleuthRoot, session.id, (s) => ({
            ...s,
            isDiagnose: true,
            updatedAt: new Date().toISOString(),
          }))
        }

        const config = await readOffloadConfig(sleuthRoot)
        if (!config.enabled) {
          recordSkip(session.id, 'config.enabled=false')
          return
        }
        if (sessState.status === 'paused') {
          recordSkip(session.id, `circuit breaker paused (${shortSessionId(session.id)})`)
          return
        }
        if (config.triggerMode === 'auto' && !sessState.isDiagnose) {
          recordSkip(session.id, `auto mode waiting diagnose signal (${shortSessionId(session.id)})`)
          return
        }

        const pendingEvents = session.seq - (sessState.lastSyncedSeq || 0)
        if (pendingEvents <= 0) return

        // 仅在每轮完整结束（turn/end）时自动触发同步，避免主代理首轮思考中途被提前拉起。
        if (isTurnEndEvent(event)) {
          enqueueSync(session)
        }
      })
      .catch((err) => {
        recordSkip(session.id, `event error: ${String((err && err.message) || err)}`)
      })
    eventQueues.set(session.id, next)
  })

  dsh.onSessionDisposed((session) => {
    if (!session) return
    rerunPending.delete(session.id)
    sessionQueues.delete(session.id)
    eventQueues.delete(session.id)
    skipReasonBySession.delete(session.id)
    trackerMessagesBySession.delete(session.id)
  })

  async function readJsonBody(req, send) {
    let body = ''
    for await (const chunk of req) {
      body += chunk
      if (body.length > 16384) {
        send(413, { error: '请求体过大' })
        return null
      }
    }
    if (!body) return {}
    try {
      const parsed = JSON.parse(body)
      return parsed && typeof parsed === 'object' ? parsed : {}
    } catch {
      send(400, { error: '请求体 JSON 格式错误' })
      return null
    }
  }

  async function buildSessionsStatus(mainRoot) {
    const persisted = (mainRoot && stateByRoot.get(mainRoot)?.sessions) || {}
    const liveMap = new Map()
    for (const s of dsh.listMainSessions()) {
      const root = await resolveSleuthRootForCwd(sessionCwdOf(s))
      if (!root) continue
      if (!mainRoot || root === mainRoot) liveMap.set(s.id, s)
    }

    const allIds = new Set([...Object.keys(persisted), ...liveMap.keys()])
    const list = []
    for (const sid of allIds) {
      const st = persisted[sid] ? { ...persisted[sid] } : defaultSessionState()
      const live = liveMap.get(sid)
      const currentSeq = live && typeof live.seq === 'number' ? live.seq : null
      const pendingEvents = currentSeq != null ? Math.max(0, currentSeq - st.lastSyncedSeq) : 0
      list.push({
        sessionId: sid,
        lastSyncedSeq: st.lastSyncedSeq,
        currentSeq,
        pendingEvents,
        traceFile: st.traceFile,
        isDiagnose: st.isDiagnose,
        status: st.status,
        consecutiveFailures: st.consecutiveFailures,
        updatedAt: st.updatedAt,
        lastError: st.lastError,
        lastResult: st.lastResult,
        lastSkipReason: skipReasonBySession.get(sid) || st.lastSkipReason || '',
        active: Boolean(live),
      })
    }
    list.sort((a, b) => {
      if (a.active !== b.active) return a.active ? -1 : 1
      return String(b.updatedAt || '').localeCompare(String(a.updatedAt || ''))
    })
    return list
  }

  function buildActiveSubagentsStatus() {
    const now = Date.now()
    const seen = new Set()
    const list = []
    for (const prog of activeSubagentProgress.values()) {
      if (seen.has(prog)) continue
      seen.add(prog)
      list.push({
        sessionId: prog.sessionId,
        childId: prog.childId,
        step: prog.step,
        toolCallCount: prog.toolCallCount,
        latestTool: prog.latestTool,
        lastEventType: prog.lastEventType,
        lastEventAt: prog.lastEventAt,
        startedAt: prog.startedAt,
        elapsedMs: Math.max(0, now - prog.startedAtMs),
        seqRange: { ...prog.seqRange },
        batchIndex: prog.batchIndex,
        totalBatches: prog.totalBatches,
      })
    }
    return list
  }

  // 3. 设置页 HTTP 接口：读取状态/配置、手动补同步/重试、按仓中止及参数保存。
  dsh.registerHttpPrefix(ROUTE_PREFIX, async (req, res) => {
    const send = (status, payload) => {
      res.setHeader('Cache-Control', 'no-store')
      res.setHeader('Content-Type', 'application/json; charset=utf-8')
      res.writeHead(status)
      res.end(JSON.stringify(payload))
    }
    try {
      const pathname = (req.url || '').slice(ROUTE_PREFIX.length).split('?')[0]
      if (req.method === 'GET' && pathname === '/status') {
        const { mainRoot, config } = await getConfig()
        const sessionsList = await buildSessionsStatus(mainRoot)
        const activeSubagents = buildActiveSubagentsStatus()
        send(200, {
          ok: true,
          mainRoot,
          config,
          capabilities: dsh.capabilities(),
          debug: dsh.debugInfo(),
          stats: { ...stats },
          sessions: sessionsList,
          activeSubagents,
          activityLog: activityLog.slice(),
        })
        return
      }

      if (req.method === 'POST' && pathname === '/config') {
        const parsed = await readJsonBody(req, send)
        if (parsed === null) return
        const mainRoot = await resolveMainRoot()
        if (!mainRoot) {
          send(400, { error: '未定位到 ascend-sleuth 主检出目录' })
          return
        }
        const saved = await writeOffloadConfig(mainRoot, parsed)
        invalidateConfigCache()
        send(200, { ok: true, mainRoot, config: saved })
        return
      }

      if (req.method === 'POST' && pathname === '/sync') {
        const parsed = await readJsonBody(req, send)
        if (parsed === null) return
        const { mainRoot, config } = await getConfig()
        if (!mainRoot) {
          send(400, { error: '未定位到 ascend-sleuth 主检出目录' })
          return
        }
        if (!config.enabled) {
          send(400, { error: '请先开启 Trace 外置模式' })
          return
        }
        await ensureWorkspaceRecovered(mainRoot)
        const targetId = typeof parsed.sessionId === 'string' ? parsed.sessionId.trim() : ''
        const targets = []

        const explicitTarget = Boolean(targetId)
        if (targetId) {
          const s = dsh.getSession(targetId)
          if (!s) {
            send(404, { error: `未找到活动会话 ${targetId}` })
            return
          }
          if (isSubagentSession(s)) {
            send(400, { error: '不能直接同步子代理会话' })
            return
          }
          const sRoot = await resolveSleuthRootForCwd(sessionCwdOf(s))
          if (!sRoot || sRoot !== mainRoot) {
            send(400, { error: `会话 ${targetId} 不属于当前 ascend-sleuth 仓库` })
            return
          }
          targets.push(s)
        } else {
          for (const s of dsh.listMainSessions()) {
            const sRoot = await resolveSleuthRootForCwd(sessionCwdOf(s))
            if (!sRoot || sRoot !== mainRoot) continue
            const cur = getSessionState(mainRoot, s.id)
            if (cur.isDiagnose || cur.traceFile || (cur.lastSyncedSeq || 0) > 0) {
              targets.push(s)
            }
          }
        }

        const queued = []
        const alreadyUpToDate = []
        for (const s of targets) {
          const updated = await updateSessionState(mainRoot, s.id, (st) => {
            const needSync = s.seq > (st.lastSyncedSeq || 0)
            return {
              ...st,
              isDiagnose: explicitTarget ? true : st.isDiagnose,
              consecutiveFailures: 0,
              lastError: '',
              status: needSync ? 'running' : (st.status === 'running' ? 'running' : 'idle'),
              updatedAt: new Date().toISOString(),
            }
          })
          if (s.seq > (updated.lastSyncedSeq || 0)) {
            queued.push(s.id)
            pushActivity('info', s.id, `手动触发同步 ${shortSessionId(s.id)} (${updated.lastSyncedSeq}→${s.seq})`)
            enqueueSync(s, { force: true })
          } else {
            alreadyUpToDate.push(s.id)
          }
        }

        send(200, { ok: true, queued, alreadyUpToDate })
        return
      }

      if (req.method === 'POST' && pathname === '/abort') {
        const parsed = await readJsonBody(req, send)
        if (parsed === null) return
        const { mainRoot } = await getConfig()
        const targetSessionId = typeof parsed.sessionId === 'string' ? parsed.sessionId.trim() : ''
        const targetChildId = typeof parsed.childId === 'string' ? parsed.childId.trim() : ''

        const aborted = []
        for (const entry of activeRunsBySession.values()) {
          if (!targetSessionId && !targetChildId && mainRoot && entry.mainRoot !== mainRoot) {
            continue
          }
          const match =
            (!targetSessionId || entry.sessionId === targetSessionId) &&
            (!targetChildId || entry.childId === targetChildId)
          if (!match) continue
          entry.manualAborted = true
          rerunPending.delete(entry.sessionId)
          entry.controller.abort(new Error('用户手动中止'))
          aborted.push({ sessionId: entry.sessionId, childId: entry.childId })
        }

        if (targetSessionId) {
          rerunPending.delete(targetSessionId)
        } else if (!targetChildId) {
          for (const [sid, pending] of rerunPending.entries()) {
            const sRoot = await resolveSleuthRootForCwd(sessionCwdOf(pending && pending.session))
            if (!mainRoot || sRoot === mainRoot) rerunPending.delete(sid)
          }
        }

        send(200, { ok: true, aborted })
        return
      }

      send(404, { error: '未知端点' })
    } catch (err) {
      send(500, { error: String((err && err.message) || err) })
    }
  }, 'dsh-sleuth-trace-offload: 设置路由')

  // 卸载清理：取消所有进行中的子代理并释放内存跟踪器。
  dsh.onDispose(() => {
    rerunPending.clear()
    trackerMessagesBySession.clear()
    singleTurnTargets.clear()
    for (const entry of activeRunsBySession.values()) entry.disposeAborted = true
    for (const ctrl of activeRunControllers) ctrl.abort(new Error('插件卸载'))
    activeRunControllers.clear()
  }, 'dsh-sleuth-trace-offload: 生命周期清理')
}

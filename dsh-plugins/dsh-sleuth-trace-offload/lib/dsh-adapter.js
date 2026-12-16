// dsh-sleuth-trace-offload/lib/dsh-adapter.js —— DSH 宿主适配层（唯一与 DSH 运行时接口耦合的边界）。
//
// 当 DSH 升级事件名、子代理 API（如 0.1.5 start → 0.2.2 startActivation）、或直连 llm.stream 接口时，
// 只需修改本文件，上层调度逻辑与 ascend-sleuth 协议层无需变动。

export const DISPOSE_TIMEOUT_MS = 5000

// 宿主自动注入、非用户输入的系统消息特征（不进入增量切片，也不参与诊断意图判定）。
const HOST_NOISE_PATTERNS = [
  /<system-reminder>/i,
  /^\s*Time sampled while preparing turn\b/i,
  /^\s*<subagent[_-]?result\b[^>]*trace-offload-/i,
  /subagent\s+"trace-offload-/i,
  /^\s*<skill_content\b/i,
  /^\s*Current runtime context\b/i,
  /^\s*background job\b.*\bfinished\b/i,
  /^\s*Agent\s+[0-9a-f-]{8,}\s+sent a message:/i,
  /^\s*Background subagent\s+[0-9a-f-]{8,}\s+finished\b/i,
]

export function isHostNoiseText(text) {
  if (typeof text !== 'string' || !text.trim()) return true
  return HOST_NOISE_PATTERNS.some((re) => re.test(text))
}

export function raceWithAbort(promise, signal) {
  if (!signal) return Promise.resolve(promise)
  if (signal.aborted) {
    return Promise.reject(signal.reason instanceof Error ? signal.reason : new Error(String(signal.reason || 'Aborted')))
  }
  return new Promise((resolvePromise, rejectPromise) => {
    const onAbort = () => {
      rejectPromise(signal.reason instanceof Error ? signal.reason : new Error(String(signal.reason || 'Aborted')))
    }
    signal.addEventListener('abort', onAbort, { once: true })
    Promise.resolve(promise).then(
      (val) => {
        signal.removeEventListener('abort', onAbort)
        resolvePromise(val)
      },
      (err) => {
        signal.removeEventListener('abort', onAbort)
        rejectPromise(err)
      },
    )
  })
}

export async function disposeRunWithTimeout(run, timeoutMs = DISPOSE_TIMEOUT_MS) {
  if (!run || typeof run.dispose !== 'function') return
  let timer = null
  try {
    await Promise.race([
      Promise.resolve(run.dispose()),
      new Promise((resolveTimeout) => {
        timer = setTimeout(resolveTimeout, timeoutMs)
        if (typeof timer.unref === 'function') timer.unref()
      }),
    ])
  } catch {
    // 忽略子代理释放异常。
  } finally {
    if (timer) clearTimeout(timer)
  }
}

export function isSubagentSession(session) {
  return Boolean(session && session.header && session.header.origin === 'subagent')
}

export function sessionCwdOf(session) {
  return String((session && session.header && session.header.cwd) || '')
}

export function sessionModelOf(session) {
  const reqCtx = session && typeof session.requestContext === 'function' ? session.requestContext() : undefined
  const reqHdr = session && typeof session.requestHeader === 'function' ? session.requestHeader() : undefined
  return String((reqCtx && reqCtx.model) || (reqHdr && reqHdr.model) || '')
}

export function isTurnEndEvent(event) {
  return Boolean(event && event.type === 'turn/end')
}

export function extractToolNameFromEvent(event) {
  if (!event || typeof event !== 'object') return ''
  if (event.type === 'tool/call') {
    const data = event.data && typeof event.data === 'object' ? event.data : {}
    return String(data.name || data.toolName || '')
  }
  if (event.type === 'assistant/message' || event.type === 'message') {
    const data = event.data && typeof event.data === 'object' ? event.data : {}
    const msg = data.message && typeof data.message === 'object' ? data.message : data
    const content = msg && msg.content
    if (Array.isArray(content)) {
      for (let i = content.length - 1; i >= 0; i--) {
        const block = content[i]
        if (block && (block.type === 'tool_use' || block.type === 'toolCall')) {
          return String(block.name || block.toolName || '')
        }
      }
    }
  }
  return ''
}

/**
 * Extract plain text from a DSH `SubagentResult.output` ContentBlock array.
 * @param {any} result
 */
export function extractSubagentResultText(result) {
  if (!result || typeof result !== 'object') return ''
  if (typeof result.output === 'string') return result.output
  if (!Array.isArray(result.output)) return ''
  const parts = []
  for (const block of result.output) {
    if (block && block.type === 'text' && typeof block.text === 'string') {
      parts.push(block.text)
    }
  }
  return parts.join('\n').trim()
}

/**
 * Extract assistant plain text from a DSH `session/event` (`assistant/message` or `message`).
 * Returns empty string for non-assistant messages or empty blocks.
 * @param {any} event
 */
export function extractAssistantTextFromEvent(event) {
  if (!event || typeof event !== 'object') return ''
  if (event.type !== 'assistant/message' && event.type !== 'message') return ''
  const data = event.data
  if (!data || typeof data !== 'object') return ''
  const msg = data.message && typeof data.message === 'object' ? data.message : data
  const role = msg.role || data.role
  if (role && role !== 'assistant') return ''
  const content = msg.content ?? data.content ?? msg.text ?? data.text
  if (typeof content === 'string') return content.trim()
  if (Array.isArray(content)) {
    return content
      .map((b) => (b && typeof b === 'object' && b.type === 'text' ? String(b.text || '') : ''))
      .join('\n')
      .trim()
  }
  return ''
}

/**
 * Extract assistant reasoning/thinking plain text from a DSH `session/event`.
 * @param {any} event
 */
export function extractAssistantReasoningFromEvent(event) {
  if (!event || typeof event !== 'object') return ''
  if (event.type !== 'assistant/message' && event.type !== 'message') return ''
  const data = event.data
  if (!data || typeof data !== 'object') return ''
  const msg = data.message && typeof data.message === 'object' ? data.message : data
  const role = msg.role || data.role
  if (role && role !== 'assistant') return ''
  const content = msg.content ?? data.content
  if (!Array.isArray(content)) return ''
  return content
    .map((b) => (
      b && typeof b === 'object' && (b.type === 'reasoning' || b.type === 'thinking')
        ? String(b.text || b.thinking || b.reasoning || '')
        : ''
    ))
    .filter(Boolean)
    .join('\n')
    .trim()
}

/**
 * Extract token usage object (e.g. `cacheReadTokens`, `inputTokens`, `totalTokens`) from a DSH `session/event`.
 * @param {any} event
 */
export function extractUsageFromEvent(event) {
  if (!event || typeof event !== 'object' || !event.data || typeof event.data !== 'object') return null
  const d = event.data
  const candidate = d.usage || (d.message && d.message.usage) || d.tokenUsage || null
  return candidate && typeof candidate === 'object' ? candidate : null
}

/**
 * Determine whether a `SubagentResult` terminated cleanly (not error/aborted/refusal).
 * Supports both DSH 0.2.2 (`completed`) and legacy `end_turn`.
 * @param {any} result
 */
export function isSubagentCompleted(result) {
  if (!result || typeof result !== 'object') return true
  const reason = result.stopReason
  if (!reason) return true
  return reason === 'completed' || reason === 'end_turn'
}

/**
 * Extract a step/tool update delta from a DSH subagent `session/event`.
 * @param {any} event
 * @param {number} currentStep
 */
export function parseSubagentProgressEvent(event, currentStep) {
  const type = String((event && event.type) || '')
  let nextStep = currentStep
  if (type === 'step/start') {
    const reported = Number(event.data && event.data.step)
    nextStep = Number.isFinite(reported) && reported > 0 ? reported : (currentStep + 1)
  } else if (type === 'turn/start' && currentStep === 0) {
    nextStep = 1
  } else if (currentStep === 0 && (type === 'tool/call' || type === 'assistant/message' || type === 'message')) {
    nextStep = 1
  }
  return {
    type,
    nextStep,
    isToolCall: type === 'tool/call',
    toolName: extractToolNameFromEvent(event),
  }
}

/**
 * Create a thin DSH runtime adapter wrapping Cordis `ctx`.
 * All DSH service lookups, subagent invocation dialect switches, and event hooks stay inside this boundary.
 * @param {any} ctx
 */
export function createDshAdapter(ctx) {
  let liveAgents = null
  let liveSubagents = null
  let liveLlm = null
  let liveSystemPrompt = null
  let liveTools = null

  ctx.inject(['agents'], (aCtx) => {
    liveAgents = aCtx.agents || aCtx.get('agents')
    return () => { liveAgents = null }
  })
  ctx.inject(['subagents'], (sCtx) => {
    liveSubagents = sCtx.subagents || sCtx.get('subagents')
    return () => { liveSubagents = null }
  })
  ctx.inject(['llm'], (lCtx) => {
    liveLlm = lCtx.llm || lCtx.get('llm')
    return () => { liveLlm = null }
  })
  ctx.inject(['systemPrompt'], (spCtx) => {
    liveSystemPrompt = spCtx.systemPrompt || spCtx.get('systemPrompt')
    return () => { liveSystemPrompt = null }
  })
  ctx.inject(['tools'], (tCtx) => {
    liveTools = tCtx.tools || tCtx.get('tools')
    return () => { liveTools = null }
  })

  function getSessionsService() {
    return ctx.get('sessions')
  }

  function getAgentsService() {
    return liveAgents || ctx.get('agents')
  }

  function getSubagentsService() {
    return liveSubagents || ctx.get('subagents')
  }

  function getLlmService() {
    return liveLlm || ctx.get('llm')
  }

  function getSystemPromptService() {
    return liveSystemPrompt || ctx.get('systemPrompt')
  }

  function getToolsService() {
    return liveTools || ctx.get('tools')
  }

  return {
    capabilities() {
      const llm = getLlmService()
      const sp = getSystemPromptService()
      const tools = getToolsService()
      return {
        sessions: Boolean(ctx.get('sessions')),
        agents: Boolean(getAgentsService()),
        subagents: Boolean(getSubagentsService()),
        llm: Boolean(llm && typeof llm.stream === 'function'),
        systemPrompt: Boolean(sp),
        promptContext: Boolean(sp && typeof sp.context === 'function'),
        toolsGuard: Boolean(tools && typeof tools.guard === 'function'),
        webServer: Boolean(ctx.get('webServer')),
      }
    },

    debugInfo() {
      const ag = getAgentsService()
      const sub = getSubagentsService()
      return {
        liveAgents: Boolean(liveAgents),
        liveSubagents: Boolean(liveSubagents),
        agentsGet: typeof (ag && ag.get),
        subagentsStartActivation: typeof (sub && sub.startActivation),
        subagentsStart: typeof (sub && sub.start),
        subagentProviders: sub && typeof sub.list === 'function' ? sub.list() : [],
      }
    },

    subagentMode() {
      const ag = getAgentsService()
      const sub = getSubagentsService()
      if (!ag || !sub) return 'unavailable'
      if (typeof sub.startActivation === 'function') return 'activation'
      if (typeof sub.start === 'function') return 'legacy'
      return 'unavailable'
    },

    hasDirectLlm() {
      const llm = getLlmService()
      return Boolean(llm && typeof llm.stream === 'function')
    },

    resolveLlmTarget(session, parentAgent, config) {
      const cfgProvider = config && typeof config.provider === 'string' ? config.provider.trim() : ''
      const cfgModel = config && typeof config.model === 'string' ? config.model.trim() : ''
      if (cfgProvider && cfgModel) {
        return { provider: cfgProvider, model: cfgModel }
      }

      const hdrCfg = session && typeof session.requestHeader === 'function'
        ? session.requestHeader()?.config
        : undefined
      const agOpts = parentAgent && parentAgent.options && typeof parentAgent.options === 'object'
        ? parentAgent.options
        : undefined
      const reqCtx = session && typeof session.requestContext === 'function'
        ? session.requestContext()
        : undefined

      const sources = [hdrCfg, agOpts, reqCtx]
      let baseProvider = ''
      let baseModel = ''
      for (const src of sources) {
        if (!src || typeof src !== 'object') continue
        const p = typeof src.provider === 'string' ? src.provider.trim() : ''
        const m = typeof src.model === 'string' ? src.model.trim() : ''
        if (p && m) {
          baseProvider = p
          baseModel = m
          break
        }
        if (!baseProvider && p) baseProvider = p
        if (!baseModel && m) baseModel = m
      }

      const provider = cfgProvider || baseProvider
      const model = cfgModel || baseModel
      return provider && model ? { provider, model } : null
    },

    async streamDirectLlm({ provider, model, messages, sessionId, signal }) {
      const llm = getLlmService()
      if (!llm || typeof llm.stream !== 'function') {
        throw new Error('direct llm service unavailable')
      }
      const req = { provider, model, messages }
      if (sessionId) req.sessionId = sessionId
      if (signal) req.signal = signal

      const textPartials = new Map()
      const textOrder = []
      const reasoningPartials = new Map()
      const reasoningOrder = []
      const assistantBlocks = []
      const seenTypes = new Set()
      let finishDetail = ''
      let usage = null
      let replayState
      const ensurePart = (map, order, idx, blockType) => {
        const key = idx ?? 0
        if (!map.has(key)) {
          order.push(key)
          map.set(key, { blockType, text: '', finalText: null })
        }
        return map.get(key)
      }
      const collectParts = (map, order) => {
        const parts = []
        for (const idx of order) {
          const p = map.get(idx)
          if (!p) continue
          const txt = p.finalText !== null ? p.finalText : p.text
          if (txt) parts.push(txt)
        }
        return parts.join('\n').trim()
      }

      const streamIterable = await Promise.resolve(llm.stream(req))
      for await (const chunk of streamIterable) {
        if (signal && signal.aborted) {
          throw (signal.reason instanceof Error ? signal.reason : new Error(String(signal.reason || 'Aborted')))
        }
        if (!chunk || typeof chunk !== 'object') continue
        seenTypes.add(String(chunk.type || 'unknown'))
        if (chunk.type === 'block-start') {
          const bType = chunk.blockType || 'text'
          if (bType === 'reasoning' || bType === 'thinking') {
            ensurePart(reasoningPartials, reasoningOrder, chunk.index, bType)
          } else {
            ensurePart(textPartials, textOrder, chunk.index, bType)
          }
        } else if (chunk.type === 'text-delta') {
          const entry = ensurePart(textPartials, textOrder, chunk.index, 'text')
          const delta = typeof chunk.text === 'string'
            ? chunk.text
            : (typeof chunk.delta === 'string' ? chunk.delta : '')
          if (entry.finalText === null && delta) {
            entry.text += delta
          }
        } else if (chunk.type === 'reasoning-delta') {
          const entry = ensurePart(reasoningPartials, reasoningOrder, chunk.index, 'reasoning')
          const delta = typeof chunk.text === 'string'
            ? chunk.text
            : (typeof chunk.delta === 'string' ? chunk.delta : '')
          if (entry.finalText === null && delta) {
            entry.text += delta
          }
        } else if (chunk.type === 'block-end') {
          const b = chunk.block
          if (b && typeof b === 'object') {
            assistantBlocks.push(b)
          }
          if (b && b.type === 'text' && typeof b.text === 'string') {
            const entry = ensurePart(textPartials, textOrder, chunk.index, 'text')
            entry.finalText = b.text
          } else if (b && (b.type === 'reasoning' || b.type === 'thinking')) {
            const finalReasoning = typeof b.text === 'string'
              ? b.text
              : (typeof b.thinking === 'string'
                  ? b.thinking
                  : (typeof b.reasoning === 'string' ? b.reasoning : null))
            if (finalReasoning !== null) {
              const entry = ensurePart(reasoningPartials, reasoningOrder, chunk.index, b.type)
              entry.finalText = finalReasoning
            }
          }
        } else if (chunk.type === 'usage') {
          if (chunk.usage && typeof chunk.usage === 'object') usage = chunk.usage
        } else if (chunk.type === 'finish') {
          if (chunk.error) {
            throw (chunk.error instanceof Error ? chunk.error : new Error(String(chunk.error.message || chunk.error)))
          }
          if (chunk.reason === 'error') {
            throw new Error('direct llm finished with reason=error')
          }
          if (chunk.reason && typeof chunk.reason === 'object' && chunk.reason.kind === 'error') {
            const failure = chunk.reason.failure
            const msg = (failure && typeof failure.message === 'string' && failure.message)
              || (() => { try { return JSON.stringify(chunk.reason).slice(0, 240) } catch { return 'error' } })()
            throw new Error(`direct llm finished with error: ${msg}`)
          }
          if (chunk.replayState !== undefined) {
            replayState = chunk.replayState
          }
          const rawFinish = chunk.reason ?? chunk.finishReason ?? chunk.stopReason ?? chunk.message
          const formatDiag = (val) => {
            if (typeof val === 'string') return val.trim()
            if (val && typeof val === 'object') {
              try {
                return JSON.stringify(val).slice(0, 240)
              } catch {
                return Object.prototype.toString.call(val)
              }
            }
            return val === undefined || val === null ? '' : String(val).trim()
          }
          finishDetail = formatDiag(rawFinish) || formatDiag(chunk)
        }
      }

      let text = collectParts(textPartials, textOrder)
      if (!text) {
        const reasoningText = collectParts(reasoningPartials, reasoningOrder)
        if (reasoningText && /\{[\s\S]*\}/.test(reasoningText)) {
          text = reasoningText
        }
      }
      if (!text) {
        throw new Error(`direct llm returned empty text (chunks=${[...seenTypes].join(',') || 'none'}${finishDetail ? `, finish=${finishDetail}` : ''})`)
      }
      return {
        text,
        usage,
        assistantBlocks: assistantBlocks.length > 0 ? assistantBlocks : [{ type: 'text', text }],
        replayState,
      }
    },

    listMainSessions() {
      const svc = getSessionsService()
      if (!svc || typeof svc.list !== 'function') return []
      try {
        return (svc.list() || []).filter((s) => s && s.id && !isSubagentSession(s))
      } catch {
        return []
      }
    },

    getSession(id) {
      const svc = getSessionsService()
      if (!svc || typeof svc.get !== 'function' || !id) return null
      try {
        return svc.get(id) || null
      } catch {
        return null
      }
    },

    getLiveAgent(sessionId) {
      const ag = getAgentsService()
      if (!ag || typeof ag.get !== 'function' || !sessionId) return null
      try {
        return ag.get(sessionId) || null
      } catch {
        return null
      }
    },

    resolveSessionFromAssembleContext(context) {
      if (!context || typeof context !== 'object') return null
      if (context.agent && context.agent.session) return context.agent.session
      if (context.session) return context.session
      if (typeof context.scope === 'string') return this.getSession(context.scope)
      if (context.scope && typeof context.scope === 'object') {
        if (context.scope.session) return context.scope.session
        if (typeof context.scope.id === 'string') return this.getSession(context.scope.id)
      }
      return null
    },

    isSubagentAssembly(assembly, context, activeSubagentIds) {
      const scope = context && context.scope
      if (typeof scope === 'string' && activeSubagentIds.has(scope)) return true
      if (context && context.agent && context.agent.id !== undefined && activeSubagentIds.has(String(context.agent.id))) {
        return true
      }
      if (assembly && Array.isArray(assembly.contexts)) {
        for (const c of assembly.contexts) {
          if (c && /subagent|delegat/i.test(String(c.name || ''))) return true
        }
      }
      const sess = this.resolveSessionFromAssembleContext(context)
      if (sess && (activeSubagentIds.has(String(sess.id || '')) || isSubagentSession(sess))) {
        return true
      }
      return false
    },

    async startIsolatedSubagent({
      parentAgent,
      childId,
      label,
      persona,
      promptText,
      agentOptions,
      maxDepth = 1,
      signal,
    }) {
      const sub = getSubagentsService()
      const mode = this.subagentMode()
      if (mode === 'unavailable') {
        throw new Error(`DSH subagents 不可用 (agents=${Boolean(getAgentsService())}, subagents=${Boolean(sub)})`)
      }
      const hasAgentOpts = agentOptions && Object.keys(agentOptions).length > 0
      if (mode === 'activation') {
        const spec = {
          provider: 'spawn',
          delivery: 'caller',
          childId,
          label,
          parent: parentAgent,
          maxDepth,
          prompt: [{ type: 'text', text: `${persona}\n\n${promptText}` }],
          signal,
        }
        if (hasAgentOpts) spec.agentOptions = agentOptions
        return raceWithAbort(sub.startActivation(spec), signal)
      }
      const req = {
        label,
        parent: parentAgent,
        persona,
        maxDepth,
        prompt: [{ type: 'text', text: promptText }],
        signal,
      }
      if (hasAgentOpts) req.agentOptions = agentOptions
      return raceWithAbort(sub.start('spawn', req), signal)
    },

    onPromptAssemble(handler) {
      return ctx.on('system-prompt/assemble', handler)
    },

    registerPromptContext(entry) {
      if (!ctx || typeof ctx.inject !== 'function') return
      ctx.inject(['systemPrompt'], (spCtx) => {
        const sp = (spCtx && spCtx.systemPrompt) || (spCtx && typeof spCtx.get === 'function' ? spCtx.get('systemPrompt') : null)
        if (!sp || typeof sp.context !== 'function') return
        if (typeof spCtx.effect === 'function') {
          spCtx.effect(() => sp.context(entry), 'dsh-sleuth-trace-offload: 旁路上下文')
        } else {
          return sp.context(entry)
        }
      })
    },

    registerToolGuard(guardFn) {
      if (!ctx || typeof ctx.inject !== 'function') return
      ctx.inject(['tools'], (toolsCtx) => {
        const svc = (toolsCtx && toolsCtx.tools) || (toolsCtx && typeof toolsCtx.get === 'function' ? toolsCtx.get('tools') : null)
        if (!svc || typeof svc.guard !== 'function') return
        if (typeof toolsCtx.effect === 'function') {
          toolsCtx.effect(() => svc.guard(guardFn), 'dsh-sleuth-trace-offload: traces 写保护守卫')
        } else {
          return svc.guard(guardFn)
        }
      })
    },

    onSessionEvent(handler) {
      return ctx.on('session/event', handler)
    },

    onSessionDisposed(handler) {
      return ctx.on('session/disposed', handler)
    },

    onTurnStopping(handler) {
      return ctx.on('agent/turn-stopping', handler)
    },

    registerHttpPrefix(routePrefix, handler, description) {
      ctx.inject(['webServer'], (webCtx) => {
        const route = { kind: 'prefix', path: routePrefix, handler }
        webCtx.effect(() => webCtx.webServer.register(route), description)
      })
    },

    onDispose(cleanupFn, description) {
      ctx.effect(() => cleanupFn, description)
    },
  }
}

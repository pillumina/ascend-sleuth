#!/usr/bin/env node
// dsh-sleuth-trace-offload/test/host-smoke.mjs —— 宿主半核心逻辑、补丁协议、修复轮、ts 对齐、切批、契约一致性与集成测试。

import assert from 'node:assert/strict'
import { execFile } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { mkdtemp, mkdir, readdir, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { Readable } from 'node:stream'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import {
  DEFAULT_CONFIG,
  KNOWN_ACTIONS,
  OFFLOAD_STATE_REL,
  OFFLOAD_TMP_REL,
  alignFromSeqByTs,
  buildMainBypassContext,
  clampPatchEventSteps,
  detectExternalEvidence,
  extractStepFromEvents,
  extractStepMarker,
  formatEventsDelta,
  hasSubstantiveDeltaContent,
  looksLikeDiagnoseEvent,
  normalizeConfig,
  planSyncBatches,
  readOffloadConfig,
  readOffloadState,
  renderEventForDelta,
  resolveMonotonicStep,
  shortSessionId,
  writeOffloadConfig,
  writeOffloadState,
} from '../lib/core.js'
import { createDshAdapter } from '../lib/dsh-adapter.js'
import { apply } from '../lib/index.js'
import {
  ENDING_KINDS,
  EXTERNAL_LOOKUP_ENUMS,
  FAILURE_AXES,
  FEEDBACK_OUTCOMES,
  INCIDENT_SOURCES,
  PATCH_VERSION,
  REVISION_KINDS,
  SEDIMENTED_STATES,
  SEVERITIES,
  SOURCE_ANALYSIS_VERIFY_ENUMS,
  STOP_REASONS,
  TRACE_PATCH_PERSONA,
  TRANSITION_STATUSES,
  UPSTREAM_SOURCES,
  WRITABLE_FIELDS,
  buildPatchPrompt,
  createSleuthWriter,
  extractPatchJson,
  normalizePatchEnums,
  resolveEvidenceRefs,
  synthesizeClosingTransition,
  synthesizeMissingFeedbackEvent,
  synthesizeMissingJudgmentEvents,
  validatePatchShape,
} from '../lib/sleuth-writer.js'

const execFileAsync = promisify(execFile)
const REPO_ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..')

async function writeMockTrace(repoRoot, sessionId, note = 'ok') {
  const tracesDir = join(repoRoot, 'traces')
  await mkdir(tracesDir, { recursive: true })
  const filePath = join(tracesDir, `2026-12-09-${sessionId}.yaml`)
  await writeFile(
    filePath,
    `session_id: "2026-12-09-${sessionId}"\nharness_session: "${sessionId}"\nupdated_at: "${new Date().toISOString()}"\nnote: "${note}-${Math.random()}"\n`,
    'utf8',
  )
  return filePath
}

function makePatchText(sessionId, { noop = false, seqRange = [0, 1], ts = 1796780186437, beginSlug = '2026-12-09-mock-case', withBegin = true } = {}) {
  const patch = noop
    ? {
        version: PATCH_VERSION,
        harness_session: sessionId,
        seq_range: seqRange,
        noop: true,
      }
    : {
        version: PATCH_VERSION,
        harness_session: sessionId,
        seq_range: seqRange,
        noop: false,
        begin: withBegin
          ? {
              slug: beginSlug,
              framework: 'vllm-ascend',
              platform: 'A2-910B',
              category: 'interrupt',
              summary: 'mock summary',
            }
          : null,
        events: [
          {
            role: 'user',
            step: 1,
            ts,
            content: 'mock user event',
            evidence: { inline: 'mock inline' },
          },
          {
            role: 'agent',
            step: 2,
            ts: ts + 100,
            action: 'triage',
            routed: ['interrupt/hccl'],
            workload_type: 'inference',
            workload_type_source: 'user',
            category: 'interrupt',
            output: 'routed ok',
            reason: 'mock reason',
          },
        ],
        evidence_files: [],
        last_action: 'mock last_action',
        content: null,
        transition: null,
      }
  return `\`\`\`json\n${JSON.stringify(patch, null, 2)}\n\`\`\``
}

function makeMockWriter({
  onResolvePython,
  onDigest,
  onApply,
} = {}) {
  const applied = []
  const digests = []
  return {
    applied,
    digests,
    async resolvePython(override) {
      if (onResolvePython) return onResolvePython(override)
      return { cmd: 'mock-python', args: [] }
    },
    async digest({ mainRoot, sessionId }) {
      digests.push({ mainRoot, sessionId })
      if (onDigest) return onDigest({ mainRoot, sessionId })
      const tracesDir = join(mainRoot, 'traces')
      try {
        const files = await readdir(tracesDir)
        const pattern = new RegExp(`^harness_session:\\s*['"]?${sessionId.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}['"]?\\s*$`, 'm')
        for (const f of files) {
          if (!f.endsWith('.yaml')) continue
          const full = join(tracesDir, f)
          const txt = await readFile(full, 'utf8')
          if (pattern.test(txt)) {
            return {
              exitCode: 0,
              ok: true,
              found: true,
              traceFile: full,
              slug: f.replace(/\.yaml$/, ''),
              status: 'in_progress',
              current_step: 1,
              summary: 'mock summary',
              eventCount: 1,
              maxTs: null,
              lastEvents: [],
              content: {},
            }
          }
        }
      } catch {
        // traces/ not yet present
      }
      return { exitCode: 0, ok: true, found: false }
    },
    async apply({ mainRoot, patch, tmpDir }) {
      applied.push({ mainRoot, patch, tmpDir })
      if (onApply) return onApply({ mainRoot, patch, tmpDir })
      if (patch.noop === true) {
        return {
          exitCode: 0,
          ok: true,
          traceFile: '',
          slug: '',
          created: false,
          appended: 0,
          skippedDuplicates: 0,
          contentApplied: false,
          transitionApplied: false,
          warnings: [],
          errors: [],
        }
      }
      const traceFile = await writeMockTrace(mainRoot, patch.harness_session)
      return {
        exitCode: 0,
        ok: true,
        traceFile,
        slug: `2026-12-09-${patch.harness_session}`,
        created: Boolean(patch.begin),
        appended: Array.isArray(patch.events) ? patch.events.length : 0,
        skippedDuplicates: 0,
        contentApplied: Boolean(patch.content),
        transitionApplied: Boolean(patch.transition),
        warnings: [],
        errors: [],
      }
    },
  }
}

function delay(ms) {
  return new Promise((r) => setTimeout(r, ms))
}

async function waitFor(predicate, timeoutMs = 2500, stepMs = 15) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (await predicate()) return
    await delay(stepMs)
  }
  throw new Error(`waitFor timed out after ${timeoutMs}ms`)
}

async function invokeRoute(handler, method, path, bodyObj) {
  const payload = bodyObj !== undefined ? JSON.stringify(bodyObj) : ''
  const req = Readable.from(payload ? [payload] : [])
  req.method = method
  req.url = `/trace-offload/api${path}`

  let statusCode = 0
  const headers = {}
  const chunks = []
  let endedResolve
  const ended = new Promise((r) => { endedResolve = r })

  const res = {
    setHeader(k, v) { headers[k.toLowerCase()] = v },
    writeHead(code) { statusCode = code },
    end(chunk) {
      if (chunk) chunks.push(String(chunk))
      endedResolve()
    },
  }

  await handler(req, res)
  await ended
  const text = chunks.join('')
  return { status: statusCode, headers, body: text ? JSON.parse(text) : {} }
}

function makeMockCtx(services) {
  const listeners = new Map()
  const cleanups = []
  const promptContexts = []
  const toolGuards = []
  let registeredRoute = null

  const userSp = (services && services.systemPrompt) || {}
  const userTools = (services && services.tools) || {}

  const wrappedServices = {
    ...services,
    systemPrompt: {
      ...userSp,
      context(entry) {
        promptContexts.push(entry)
        return () => {
          const idx = promptContexts.indexOf(entry)
          if (idx >= 0) promptContexts.splice(idx, 1)
        }
      },
    },
    tools: {
      ...userTools,
      guard(fn) {
        toolGuards.push(fn)
        return () => {
          const idx = toolGuards.indexOf(fn)
          if (idx >= 0) toolGuards.splice(idx, 1)
        }
      },
    },
    webServer: {
      register(route) {
        registeredRoute = route
        return () => { registeredRoute = null }
      },
    },
  }

  const ctx = {
    get: (k) => wrappedServices[k],
    inject: (_deps, fn) => {
      const cleanup = fn({ ...ctx, ...wrappedServices })
      if (typeof cleanup === 'function') cleanups.push(cleanup)
    },
    on(ev, fn) {
      if (!listeners.has(ev)) listeners.set(ev, [])
      listeners.get(ev).push(fn)
      return () => {}
    },
    effect(fn) {
      const cleanup = fn()
      if (typeof cleanup === 'function') cleanups.push(cleanup)
    },
  }

  return {
    ctx,
    listeners,
    promptContexts,
    toolGuards,
    getRoute: () => registeredRoute,
    cleanupAll() {
      for (const c of cleanups) {
        if (typeof c === 'function') c()
      }
    },
  }
}

async function testCoreAndContractParity(repo) {
  // 1. 默认配置、maxBatchBytes/python 字段归一化与原子写入保留已有字段
  const initial = await readOffloadConfig(repo)
  assert.equal(initial.enabled, false)
  assert.equal(initial.provider, '')
  assert.equal(initial.model, '')
  assert.equal(initial.maxBatchBytes, 24_000)
  assert.equal(initial.runTimeoutMs, 300_000)
  assert.equal(initial.python, '')
  assert.equal(shortSessionId('session-dba22f60-0877-4198'), 'dba22f60')
  assert.equal(shortSessionId('custom-123456789'), 'custom-1')

  const saved = await writeOffloadConfig(repo, {
    enabled: true,
    provider: 'huawei-huoshan',
    model: 'glm-5.3-flash',
    runTimeoutMs: 120_000,
    maxEventsPerBatch: 20,
    maxBatchBytes: 18_000,
    python: 'py -3',
  })
  assert.equal(saved.enabled, true)
  assert.equal(saved.maxBatchBytes, 18_000)
  assert.equal(saved.python, 'py -3')

  const rawAfter = JSON.parse(await readFile(join(repo, '.local', 'settings.json'), 'utf8'))
  assert.equal(rawAfter.sync.check_enabled, true, 'should preserve unrelated settings keys')

  const blankNorm = normalizeConfig({ maxEventsPerBatch: '', maxBatchBytes: '', runTimeoutMs: '' })
  assert.equal(blankNorm.maxEventsPerBatch, DEFAULT_CONFIG.maxEventsPerBatch)
  assert.equal(blankNorm.maxBatchBytes, DEFAULT_CONFIG.maxBatchBytes)
  assert.equal(blankNorm.runTimeoutMs, DEFAULT_CONFIG.runTimeoutMs)

  // 1.5 契约一致性测试：KNOWN_ACTIONS 与 scripts/trace_metrics.py、REVISION_KINDS/WRITABLE_FIELDS 与 scripts/_trace_content.py
  const metricsPy = readFileSync(join(REPO_ROOT, 'scripts', 'trace_metrics.py'), 'utf8')
  const kaMatch = metricsPy.match(/KNOWN_ACTIONS\s*=\s*\{([\s\S]*?)\}/)
  assert.ok(kaMatch, 'should find KNOWN_ACTIONS in scripts/trace_metrics.py')
  const pyActions = [...kaMatch[1].matchAll(/"([a-z0-9_]+)"/g)].map((m) => m[1]).sort()
  assert.deepEqual([...KNOWN_ACTIONS].sort(), pyActions, 'KNOWN_ACTIONS must match scripts/trace_metrics.py verbatim')

  const contentPy = readFileSync(join(REPO_ROOT, 'scripts', '_trace_content.py'), 'utf8')
  const wfMatch = contentPy.match(/WRITABLE_FIELDS\s*=\s*\(([\s\S]*?)\)/)
  assert.ok(wfMatch, 'should find WRITABLE_FIELDS in scripts/_trace_content.py')
  const pyWritable = [...wfMatch[1].matchAll(/"([a-z_]+)"/g)].map((m) => m[1])
  assert.deepEqual([...WRITABLE_FIELDS], pyWritable, 'WRITABLE_FIELDS must match scripts/_trace_content.py')

  const rkMatch = contentPy.match(/REVISION_KINDS\s*=\s*\(([\s\S]*?)\)/)
  assert.ok(rkMatch, 'should find REVISION_KINDS in scripts/_trace_content.py')
  const pyRevKinds = [...rkMatch[1].matchAll(/"([a-z_]+)"/g)].map((m) => m[1])
  assert.deepEqual([...REVISION_KINDS], pyRevKinds, 'REVISION_KINDS must match scripts/_trace_content.py')

  const isMatch = contentPy.match(/INCIDENT_SOURCES\s*=\s*\(([\s\S]*?)\)/)
  assert.ok(isMatch, 'should find INCIDENT_SOURCES in scripts/_trace_content.py')
  const pyIncSources = [...isMatch[1].matchAll(/"([a-z_]+)"/g)].map((m) => m[1])
  assert.deepEqual([...INCIDENT_SOURCES], pyIncSources, 'INCIDENT_SOURCES must match scripts/_trace_content.py')

  const usMatch = contentPy.match(/UPSTREAM_SOURCES\s*=\s*\(([\s\S]*?)\)/)
  assert.ok(usMatch, 'should find UPSTREAM_SOURCES in scripts/_trace_content.py')
  const pyUpSources = [...usMatch[1].matchAll(/"([a-z_]+)"/g)].map((m) => m[1])
  assert.deepEqual([...UPSTREAM_SOURCES], pyUpSources, 'UPSTREAM_SOURCES must match scripts/_trace_content.py')

  const faMatch = contentPy.match(/FAILURE_AXES\s*=\s*\(([\s\S]*?)\)/)
  assert.ok(faMatch, 'should find FAILURE_AXES in scripts/_trace_content.py')
  const pyFailAxes = [...faMatch[1].matchAll(/"([a-z_]+)"/g)].map((m) => m[1])
  assert.deepEqual([...FAILURE_AXES], pyFailAxes, 'FAILURE_AXES must match scripts/_trace_content.py')

  for (const act of pyActions) {
    assert.ok(TRACE_PATCH_PERSONA.includes(act), `TRACE_PATCH_PERSONA must include action: ${act}`)
  }
  const traceStatusText = readFileSync(join(REPO_ROOT, 'trace-status.yaml'), 'utf8')
  const typesYamlText = readFileSync(join(REPO_ROOT, 'references', '_types.yaml'), 'utf8')
  const ksMatch = metricsPy.match(/KNOWN_STOP_REASONS\s*=\s*\{([\s\S]*?)\}/)
  assert.ok(ksMatch)
  const pyStopReasons = [...ksMatch[1].matchAll(/"([a-z0-9_]+)"/g)].map((m) => m[1]).sort()
  assert.deepEqual([...STOP_REASONS].sort(), pyStopReasons, 'STOP_REASONS must match trace_metrics.py KNOWN_STOP_REASONS')
  for (const v of SEVERITIES) assert.ok(traceStatusText.includes(`value: ${v}`), `SEVERITIES ${v} must exist in trace-status.yaml`)
  for (const v of ENDING_KINDS) assert.ok(traceStatusText.includes(`value: ${v}`), `ENDING_KINDS ${v} must exist in trace-status.yaml`)
  for (const v of SEDIMENTED_STATES) assert.ok(traceStatusText.includes(`value: ${v}`), `SEDIMENTED_STATES ${v} must exist in trace-status.yaml`)
  for (const v of FEEDBACK_OUTCOMES) assert.ok(traceStatusText.includes(`value: ${v}`), `FEEDBACK_OUTCOMES ${v} must exist in trace-status.yaml`)
  for (const v of EXTERNAL_LOOKUP_ENUMS.capability) assert.ok(typesYamlText.includes(`- ${v}`), `capability ${v} must exist in _types.yaml`)
  for (const v of TRANSITION_STATUSES) assert.ok(traceStatusText.includes(`value: ${v}`))
  assert.match(TRACE_PATCH_PERSONA, /禁止调用任何工具/)
  assert.match(TRACE_PATCH_PERSONA, /事实来源铁律/)
  assert.match(TRACE_PATCH_PERSONA, /动作真实性约束/)
  assert.match(TRACE_PATCH_PERSONA, /last_action` 边界/)
  assert.match(TRACE_PATCH_PERSONA, /at_note/)
  assert.match(TRACE_PATCH_PERSONA, /failure_process/)

  // 1.6 校验收窄后的旁路提示词、隐藏 step 标记、单调兜底与 external_evidence 检测
  const bypass = buildMainBypassContext()
  assert.match(bypass, /允许只读/)
  assert.match(bypass, /严禁承接旧单的 `last_action`/)
  assert.match(bypass, /严禁把「继续 \/ 好的」等泛化短句解读为沉淀或改库指令/)
  assert.match(bypass, /resume-diagnosis/)
  assert.match(bypass, /to-postmortem/)
  assert.match(bypass, /\[\/\/\]: # \(step:N\)/)
  assert.equal(looksLikeDiagnoseEvent({ type: 'user/message', data: { content: '改插件时有个报错，顺便提一下 npu' } }), false)
  assert.equal(looksLikeDiagnoseEvent({ type: 'user/message', data: { content: 'Time sampled while preparing turn 1, step 1: /skill:diagnose' } }), false)
  assert.equal(looksLikeDiagnoseEvent({ type: 'user/message', data: { content: '/skill:diagnose HCCL timeout' } }), true)
  assert.equal(looksLikeDiagnoseEvent({ type: 'user/message', data: { content: '/diagnose HCCL timeout' } }), true)
  assert.equal(looksLikeDiagnoseEvent({ type: 'user/message', data: { content: '请执行 /resume-diagnosis' } }), true)
  assert.equal(looksLikeDiagnoseEvent({ type: 'tool/call', data: { name: 'vllm_kb_code', arguments: { query: 'mm_limit' } } }), true)

  assert.equal(extractStepMarker('排查结论如下\n\n[//]: # (step:3)'), 3)
  assert.equal(extractStepMarker('[//]: # "step:4"'), 4)
  assert.equal(extractStepMarker('[//]: <> (step:2)'), 2)
  assert.equal(extractStepMarker('[step]: # (5)'), 5)
  assert.equal(extractStepMarker('[//]: # (step:9)'), null)
  assert.equal(extractStepMarker('排查结论如下\n<!-- step:3 -->'), 3)
  assert.equal(extractStepMarker('<!-- step:1 --> 后面更新 <!-- STEP : 4 -->'), 4)
  assert.equal(extractStepMarker('<!-- step:9 -->'), null)
  assert.deepEqual(resolveMonotonicStep(3, 4), { step: 4, regressed: false })
  assert.deepEqual(resolveMonotonicStep(3, 2), { step: 3, regressed: true, rawStep: 2 })
  assert.equal(extractStepFromEvents([
    { type: 'assistant/message', data: { content: 'step2\n\n[//]: # (step:2)' } },
    { type: 'assistant/message', data: { content: 'step3 <!-- step:5 -->' } },
  ]), 5)
  assert.equal(extractStepFromEvents([
    { type: 'assistant/message', data: { content: [{ type: 'reasoning', text: '内部判断 [//]: # (step:4)' }, { type: 'text', text: '正文不含标记' }] } },
  ]), 4)

  const fakeHomeWithKb = await mkdtemp(join(tmpdir(), 'sleuth-home-kb-'))
  try {
    assert.equal(await detectExternalEvidence([{ type: 'tool/call', data: { name: 'vllm_kb_search' } }], fakeHomeWithKb), 'on')
    assert.equal(await detectExternalEvidence([{ type: 'tool/call', data: { name: 'Bash' } }], fakeHomeWithKb), 'off')
    await mkdir(join(fakeHomeWithKb, '.dsh'), { recursive: true })
    await writeFile(join(fakeHomeWithKb, '.dsh', 'sleuth-kb.json'), '{}', 'utf8')
    assert.equal(await detectExternalEvidence([{ type: 'tool/call', data: { name: 'Bash' } }], fakeHomeWithKb), 'on')
  } finally {
    await rm(fakeHomeWithKb, { recursive: true, force: true })
  }

  // 2. 切片格式化：保留用户消息（>12000 截断并提示 from_seq）、过滤宿主杂项、resolveEvidenceRefs 展开全文
  const longUserBody = 'USER_HEAD_' + 'A'.repeat(13000) + '_USER_TAIL'
  const longToolOut = 'X'.repeat(3500)
  const sampleEvents = [
    {
      seq: 0,
      type: 'user/message',
      time: 1733560000000,
      data: { content: [{ type: 'text', text: longUserBody }] },
    },
    {
      seq: 1,
      type: 'user/message',
      time: 1733560000100,
      data: { content: [{ type: 'text', text: 'Time sampled while preparing turn 1, step 1: 2026-12-09 10:00:00' }] },
    },
    {
      seq: 2,
      type: 'tool/result',
      time: 1733560002000,
      data: { content: longToolOut },
    },
    { seq: 3, type: 'turn/end', time: 1733560005000, data: {} },
  ]
  const delta = formatEventsDelta(sampleEvents, { sessionId: 'sess-main-1', cwd: repo, model: 'glm-5.3-flash', fromSeq: 0, toSeq: 4 })
  assert.match(delta, /USER_HEAD_/)
  assert.match(delta, /原文过长已截断：可用 evidence_files 的 from_seq=0 引用全文/)
  assert.doesNotMatch(delta, /Time sampled while preparing turn/)
  assert.match(delta, /已省略/)

  const eventsBySeq = new Map(sampleEvents.map((e) => [e.seq, e]))
  const resolved = resolveEvidenceRefs({
    version: 1,
    harness_session: 'sess-main-1',
    evidence_files: [{ name: 'full-user.md', from_seq: 0 }],
  }, eventsBySeq)
  assert.equal(resolved.evidence_files[0].from_seq, undefined)
  assert.ok(resolved.evidence_files[0].text.includes(longUserBody), 'resolveEvidenceRefs must restore untruncated user text')

  // 2.5 extractPatchJson / validatePatchShape / buildPatchPrompt
  const ext = extractPatchJson('some prose\n' + makePatchText('sess-main-1'))
  assert.ok(ext.patch && ext.patch.version === 1)
  assert.deepEqual(validatePatchShape(ext.patch, { sessionId: 'sess-main-1' }), [])
  const badShape = validatePatchShape({
    version: 1,
    harness_session: 'sess-main-1',
    events: [{ role: 'agent', step: 2, ts: 1796780186437, action: 'collect', output: 'o', reason: 'r' }],
    content: {
      set: {
        incident_timeline: [
          { id: 'bad', time: '10:00', event: '自造字段', source: 'invented' },
          { id: 'inc-1', at: null, what: '把 case 当作本单事实', source: 'field_test', evidence: { file: 'knowledge/cases/hccl.yaml' } },
        ],
        failure_process: {
          axis: 'step',
          nodes: [
            { id: 'fp-1', at: null, what: '异地 case', quote: 'foo', evidence: { files: ['references/net.yaml'] } },
          ],
        },
      },
      kind: 'fact_corrected',
      reason: 'test',
    },
  }, { sessionId: 'sess-main-1' })
  assert.ok(badShape.some((s) => s.includes('KNOWN_ACTIONS')))
  assert.ok(badShape.some((s) => s.includes('未知键 "time"')))
  assert.ok(badShape.some((s) => s.includes('inc-<n>')))
  assert.ok(badShape.some((s) => s.includes('incident_timeline[1].evidence') && s.includes('knowledge/')))
  assert.ok(badShape.some((s) => s.includes('failure_process.nodes[0].evidence') && s.includes('references/')))

  // 2.6 clampPatchEventSteps 确定性单调钳制与 hasSubstantiveDeltaContent 纯噪声判别
  const clampedDefault = clampPatchEventSteps({
    version: 1,
    noop: false,
    events: [
      { role: 'agent', step: 5, ts: 1, action: 'triage', output: 'a', reason: 'r' },
      { role: 'agent', step: 6, ts: 2, action: 'hit', output: 'b', reason: 'r' },
      { role: 'agent', step: 2, ts: 3, action: 'miss', output: 'c', reason: 'r' },
      { role: 'agent', step: 3, ts: 4, action: 'reference_lookup', output: 'd', reason: 'r' },
    ],
  }, { prevTraceStep: 0, declaredStep: 0 })
  assert.deepEqual(clampedDefault.events.map((e) => e.step), [5, 5, 5, 5], 'non-closing patch must clamp step <= 5 monotonically')

  const clampedDeclared = clampPatchEventSteps({
    version: 1,
    noop: false,
    events: [
      { role: 'user', step: 6, ts: 1, content: 'x' },
      { role: 'agent', step: 6, ts: 2, action: 'triage', output: 'a', reason: 'r' },
    ],
  }, { prevTraceStep: 1, declaredStep: 3 })
  assert.deepEqual(clampedDeclared.events.map((e) => e.step), [3, 3], 'declaredStep=3 must clamp steps to <= 3')

  const clampedReportNoTransition = clampPatchEventSteps({
    version: 1,
    noop: false,
    events: [
      { role: 'agent', step: 5, ts: 1, action: 'verify_candidate', output: 'a', reason: 'r' },
      { role: 'agent', step: 6, ts: 2, action: 'report', output: 'b', reason: 'r' },
    ],
    transition: null,
  }, { prevTraceStep: 3, declaredStep: 0 })
  assert.deepEqual(clampedReportNoTransition.events.map((e) => e.step), [5, 5], 'report without closing transition must clamp step <= 5')

  const clampedClosing = clampPatchEventSteps({
    version: 1,
    noop: false,
    events: [
      { role: 'agent', step: 5, ts: 1, action: 'verify_candidate', output: 'a', reason: 'r' },
      { role: 'agent', step: 6, ts: 2, action: 'report', output: 'b', reason: 'r' },
    ],
    transition: { to: 'resolved', note: 'done' },
  }, { prevTraceStep: 3, declaredStep: 0 })
  assert.deepEqual(clampedClosing.events.map((e) => e.step), [5, 6], 'closing transition must allow step = 6')

  const clampedPostClose = clampPatchEventSteps({
    version: 1,
    noop: false,
    events: [
      { role: 'user', step: 5, ts: 1, content: 'continue' },
      { role: 'agent', step: 5, ts: 2, action: 'run_check', output: 'done', reason: 'r' },
    ],
    transition: null,
  }, { prevTraceStep: 6, declaredStep: 0 })
  assert.deepEqual(clampedPostClose.events.map((e) => e.step), [6, 6], 'prevTraceStep=6 must prevent regressing back to step=5')

  const clampedSedimented = clampPatchEventSteps({
    version: 1,
    noop: false,
    events: [
      { role: 'agent', step: 6, ts: 1, action: 'feedback', output: 'sedimented', reason: 'r' },
    ],
    sedimented: { state: 'knowledge', case_id: 'CASE-1' },
    transition: null,
  }, { prevTraceStep: 5, declaredStep: 0 })
  assert.deepEqual(clampedSedimented.events.map((e) => e.step), [6], 'sedimented patch must allow step = 6')

  const badEnumErrs = validatePatchShape({
    version: 1,
    harness_session: 'sess-enum-1',
    noop: false,
    events: [
      { role: 'agent', step: 4, ts: 1796780186437, action: 'external_lookup', capability: 'versioned-code', output: 'x', reason: 'y' },
      { role: 'agent', step: 5, ts: 1796780186438, action: 'feedback', output: 'ok', reason: 'y' },
    ],
    transition: { to: 'resolved', stop_reason: 'free text reason' },
  }, { sessionId: 'sess-enum-1' })
  assert.ok(badEnumErrs.some((e) => e.includes('external_lookup') || e.includes('outcome')))
  assert.ok(badEnumErrs.some((e) => e.includes('feedback')))
  assert.ok(badEnumErrs.some((e) => e.includes('stop_reason')))

  const { patch: normPatch, notes: normNotes } = normalizePatchEnums({
    version: 1,
    harness_session: 'sess-norm-1',
    noop: false,
    events: [
      {
        role: 'agent',
        step: 4,
        ts: 1796780186437,
        action: 'external_lookup',
        capability: 'versioned-code',
        outcome: 'skipped',
        output: '尝试拉取上游仓库源码',
        reason: 'HTTP 403 限流导致外部查询失败',
      },
      {
        role: 'agent',
        step: 4,
        ts: 1796780186438,
        action: 'external_lookup',
        capability: 'manual-doc',
        outcome: 'skipped',
        output: '跳过文档库查询',
        reason: '本机未配置 vllm-kb 端点',
      },
    ],
    transition: {
      to: 'resolved',
      severity: 'service_affecting',
      stop_reason: '用户确认升级后未复现',
    },
  })
  assert.equal(normPatch.events[0].reason, 'probe-failed')
  assert.ok(normPatch.events[0].output.includes('HTTP 403 限流导致外部查询失败'))
  assert.equal(normPatch.events[1].reason, 'not-configured')
  assert.equal(normPatch.transition.severity, 'service-affecting')
  assert.equal(normPatch.transition.stop_reason, 'resolved_confirmed')
  assert.ok(normNotes.length >= 4)
  assert.deepEqual(validatePatchShape(normPatch, { sessionId: 'sess-norm-1' }), [])

  const { patch: normUnknownSr } = normalizePatchEnums({
    version: 1,
    harness_session: 'sess-norm-2',
    noop: false,
    events: [],
    transition: { to: 'resolved', stop_reason: '一些无法归类的补充说明' },
  })
  assert.equal(normUnknownSr.transition.stop_reason, 'unknown')
  assert.deepEqual(validatePatchShape(normUnknownSr, { sessionId: 'sess-norm-2' }), [])

  const closingMissingTransition = {
    version: 1,
    harness_session: 'sess-close-1',
    noop: false,
    events: [],
    active_case: 'VLLM-ASC-HCCL-BIND-IP-PORT',
    feedback: { case: 'VLLM-ASC-HCCL-BIND-IP-PORT', outcome: 'resolved', confirmed_at: '2026-12-11' },
    sedimented: { state: 'submitted', case_id: 'VLLM-ASC-HCCL-BIND-IP-PORT' },
    last_action: '问题已确认升级正式版解决，已完成案例沉淀',
    transition: null,
  }
  const closeDigest = { found: true, status: 'in_progress', summary: '两份候选暂不锁定' }
  const closeErrs0 = validatePatchShape(closingMissingTransition, { sessionId: 'sess-close-1', digest: closeDigest, attempt: 0 })
  assert.ok(closeErrs0.some((e) => e.includes('缺少 transition')))
  assert.ok(closeErrs0.some((e) => e.includes('五段式摘要')))
  assert.ok(closeErrs0.some((e) => e.includes('hit')))

  const staleSummaryErrs = validatePatchShape({
    ...closingMissingTransition,
    events: [{ role: 'agent', step: 5, ts: 1796780186500, action: 'hit', case: 'VLLM-ASC-HCCL-BIND-IP-PORT', output: 'ok', reason: 'r' }],
    content: {
      set: { summary: '两份候选暂不锁定，仍待现场佐证' },
      kind: 'conclusion_overturned',
      reason: 'test',
    },
    transition: { to: 'resolved', kind: 'root_cause', stop_reason: 'resolved_confirmed' },
  }, { sessionId: 'sess-close-1', digest: closeDigest, attempt: 0 })
  assert.ok(staleSummaryErrs.some((e) => e.includes('中间态措辞')))

  const synth = synthesizeClosingTransition(closingMissingTransition, closeDigest)
  assert.equal(synth.synthesized, true)
  assert.equal(synth.patch.transition.to, 'resolved')
  assert.equal(synth.patch.transition.kind, 'root_cause')
  assert.equal(synth.patch.transition.fix_emitted, true)
  assert.equal(synth.patch.transition.stop_reason, 'resolved_confirmed')
  assert.ok(synth.patch.transition.summary.includes('已完成案例沉淀'))
  const synthJudg = synthesizeMissingJudgmentEvents(synth.patch, closeDigest)
  assert.ok(synthJudg.notes.some((n) => n.includes('synthesized hit event')))
  assert.equal(synthJudg.patch.events.length, 1)
  assert.equal(synthJudg.patch.events[0].action, 'hit')
  assert.equal(synthJudg.patch.events[0].case, 'VLLM-ASC-HCCL-BIND-IP-PORT')
  assert.deepEqual(validatePatchShape(synthJudg.patch, { sessionId: 'sess-close-1', digest: closeDigest, attempt: 1 }), [])

  const judgErrs = validatePatchShape({
    version: 1,
    harness_session: 'sess-judg-1',
    noop: false,
    events: [
      { role: 'agent', step: 4, ts: 1796780186400, action: 'load_full', output: 'loaded', reason: 'r' },
      { role: 'agent', step: 5, ts: 1796780186401, action: 'hit', output: 'hit without case', reason: 'r' },
      { role: 'agent', step: 5, ts: 1796780186402, action: 'miss', output: 'miss without symptom', reason: 'r' },
      { role: 'agent', step: 5, ts: 1796780186403, action: 'tier3', output: 'tier3 without keyword', reason: 'r' },
      { role: 'agent', step: 5, ts: 1796780186500, action: 'report', output: 'done', reason: 'r' },
    ],
  }, { sessionId: 'sess-judg-1', digest: { found: true, status: 'in_progress' }, attempt: 0 })
  assert.ok(judgErrs.some((e) => e.includes('(hit) 必须带非空 case')))
  assert.ok(judgErrs.some((e) => e.includes('(miss) 必须带非空 symptom 或 keyword')))
  assert.ok(judgErrs.some((e) => e.includes('(tier3) 必须带非空 symptom 或 keyword')))

  const loadFullNoJudgErrs = validatePatchShape({
    version: 1,
    harness_session: 'sess-judg-2',
    noop: false,
    events: [
      { role: 'agent', step: 4, ts: 1796780186400, action: 'load_full', output: 'loaded', reason: 'r' },
      { role: 'agent', step: 5, ts: 1796780186500, action: 'report', output: 'done', reason: 'r' },
    ],
  }, { sessionId: 'sess-judg-2', digest: { found: true, status: 'in_progress' }, attempt: 0 })
  assert.ok(loadFullNoJudgErrs.some((e) => e.includes('quickly_check / hit / miss')))

  const repairedJudg = synthesizeMissingJudgmentEvents({
    version: 1,
    harness_session: 'sess-judg-3',
    noop: false,
    active_case: 'VLLM-ASC-HCCL-BIND-IP-PORT',
    feedback: { case: 'VLLM-ASC-HCCL-BIND-IP-PORT', outcome: 'resolved', confirmed_at: '2026-12-11' },
    events: [
      { role: 'agent', step: 4, ts: 1796780186400, action: 'miss', output: 'Communication_Error_Bind_IP_Port', reason: 'r' },
      { role: 'agent', step: 5, ts: 1796780186500, action: 'report', output: 'done', reason: 'r' },
    ],
    transition: { to: 'resolved', kind: 'root_cause', stop_reason: 'resolved_confirmed' },
  }, { found: true, status: 'in_progress', maxTs: 1796780186300, current_step: 5, hasHitEvent: false })
  assert.equal(repairedJudg.patch.events[0].symptom, 'Communication_Error_Bind_IP_Port')
  assert.equal(repairedJudg.patch.events[1].action, 'hit')
  assert.equal(repairedJudg.patch.events[1].case, 'VLLM-ASC-HCCL-BIND-IP-PORT')
  assert.ok(repairedJudg.patch.events[1].ts > 1796780186400 && repairedJudg.patch.events[1].ts < 1796780186500)
  assert.equal(repairedJudg.patch.events[2].action, 'report')
  assert.deepEqual(validatePatchShape(repairedJudg.patch, { sessionId: 'sess-judg-3', digest: { found: true, status: 'in_progress' }, attempt: 1 }), [])

  const adjacentTsJudg = synthesizeMissingJudgmentEvents({
    version: 1,
    harness_session: 'sess-judg-adj',
    noop: false,
    active_case: 'VLLM-ASC-HCCL-BIND-IP-PORT',
    feedback: { case: 'VLLM-ASC-HCCL-BIND-IP-PORT', outcome: 'resolved', confirmed_at: '2026-12-14' },
    events: [
      { role: 'agent', step: 5, ts: 1796780186499, action: 'load_full', output: 'loaded', reason: 'r' },
      { role: 'agent', step: 5, ts: 1796780186500, action: 'report', output: 'done', reason: 'r' },
    ],
    transition: { to: 'resolved', kind: 'root_cause', stop_reason: 'resolved_confirmed' },
  }, { found: true, status: 'in_progress', maxTs: 1796780186400, current_step: 5, hasHitEvent: false })
  const adjHitTs = adjacentTsJudg.patch.events[1].ts
  assert.notEqual(adjHitTs, 1796780186499, 'synthesized hit ts must not collide with load_full')
  assert.notEqual(adjHitTs, 1796780186500, 'synthesized hit ts must not collide with report')

  // 1.9 验证 feedback 事件回填、宿主自动合成与 engines.dsh 区间声明
  const fbBackfill = synthesizeMissingFeedbackEvent({
    version: 1,
    harness_session: 'sess-fb-1',
    noop: false,
    feedback: { case: 'VLLM-ASC-HCCL-BIND-IP-PORT', outcome: 'resolved', confirmed_at: '2026-12-15' },
    events: [
      { role: 'agent', step: 6, ts: 1796780186600, action: 'feedback', output: 'confirmed', reason: 'r' },
    ],
  }, { found: true, status: 'in_progress', maxTs: 1796780186500, hasFeedbackEvent: false })
  assert.equal(fbBackfill.patch.events.length, 1)
  assert.equal(fbBackfill.patch.events[0].case, 'VLLM-ASC-HCCL-BIND-IP-PORT')
  assert.equal(fbBackfill.patch.events[0].outcome, 'resolved')

  const fbSynth = synthesizeMissingFeedbackEvent({
    version: 1,
    harness_session: 'sess-fb-2',
    noop: false,
    active_case: 'VLLM-ASC-HCCL-BIND-IP-PORT',
    feedback: { case: 'VLLM-ASC-HCCL-BIND-IP-PORT', outcome: 'resolved', confirmed_at: '2026-12-15' },
    events: [
      { role: 'agent', step: 6, ts: 1796780186700, action: 'hit', case: 'VLLM-ASC-HCCL-BIND-IP-PORT', output: 'hit', reason: 'r' },
    ],
  }, { found: true, status: 'in_progress', maxTs: 1796780186600, current_step: 6, hasFeedbackEvent: false })
  assert.equal(fbSynth.patch.events.length, 2)
  assert.equal(fbSynth.patch.events[1].action, 'feedback')
  assert.equal(fbSynth.patch.events[1].case, 'VLLM-ASC-HCCL-BIND-IP-PORT')
  assert.equal(fbSynth.patch.events[1].outcome, 'resolved')
  assert.ok(fbSynth.patch.events[1].ts > 1796780186700, 'synthesized feedback ts must strictly advance beyond event maxTs')

  const fbAlreadyHas = synthesizeMissingFeedbackEvent({
    version: 1,
    harness_session: 'sess-fb-3',
    noop: false,
    feedback: { case: 'VLLM-ASC-HCCL-BIND-IP-PORT', outcome: 'resolved', confirmed_at: '2026-12-15' },
    events: [],
  }, { found: true, status: 'in_progress', maxTs: 1796780186600, hasFeedbackEvent: true })
  assert.equal(fbAlreadyHas.notes.length, 0)

  const fbPending = synthesizeMissingFeedbackEvent({
    version: 1,
    harness_session: 'sess-fb-4',
    noop: false,
    feedback: { case: 'VLLM-ASC-HCCL-BIND-IP-PORT', outcome: 'pending' },
    events: [],
  }, { found: true, status: 'in_progress', maxTs: 1796780186600, hasFeedbackEvent: false })
  assert.equal(fbPending.notes.length, 0)

  const pkgJson = JSON.parse(readFileSync(join(REPO_ROOT, 'dsh-plugins', 'dsh-sleuth-trace-offload', 'package.json'), 'utf8'))
  assert.equal(pkgJson.engines && pkgJson.engines.dsh, '>=0.2.2-0 <0.4.0')

  // 1.10 验证 source_analysis.verify 枚举导出、自动归一（含 fetch_exit=0）与校验拦截
  assert.deepEqual([...SOURCE_ANALYSIS_VERIFY_ENUMS], ['hit', 'miss', 'skipped'])
  const saMissingNorm = normalizePatchEnums({
    version: 1,
    harness_session: 'sess-sa-1',
    noop: false,
    events: [
      { role: 'agent', step: 4, ts: 1796780186800, action: 'source_analysis', output: 'no src', reason: 'not cloned' },
    ],
  })
  assert.equal(saMissingNorm.patch.events[0].verify, 'skipped')

  const saDowngradeNorm = normalizePatchEnums({
    version: 1,
    harness_session: 'sess-sa-2',
    noop: false,
    events: [
      { role: 'agent', step: 4, ts: 1796780186801, action: 'source_analysis', verify: 'hit', output: 'claimed hit without meta', reason: 'r' },
    ],
  })
  assert.equal(saDowngradeNorm.patch.events[0].verify, 'skipped')

  const saUpperHitNorm = normalizePatchEnums({
    version: 1,
    harness_session: 'sess-sa-3',
    noop: false,
    events: [
      { role: 'agent', step: 4, ts: 1796780186802, action: 'source_analysis', verify: 'HIT', repo: 'vllm-ascend', ref: 'v0.22.1', fetch_exit: 0, output: 'checked', reason: 'r' },
    ],
  })
  assert.equal(saUpperHitNorm.patch.events[0].verify, 'hit')
  assert.deepEqual(validatePatchShape(saUpperHitNorm.patch, { sessionId: 'sess-sa-3', digest: { found: true, status: 'in_progress' }, attempt: 0 }), [])
  assert.deepEqual(validatePatchShape(saMissingNorm.patch, { sessionId: 'sess-sa-1', digest: { found: true, status: 'in_progress' }, attempt: 0 }), [])

  const saBadMissingErrs = validatePatchShape({
    version: 1,
    harness_session: 'sess-sa-4',
    noop: false,
    events: [
      { role: 'agent', step: 4, ts: 1796780186803, action: 'source_analysis', output: 'no verify', reason: 'r' },
      { role: 'agent', step: 4, ts: 1796780186804, action: 'source_analysis', verify: 'hit', repo: 'vllm-ascend', output: 'missing ref/fetch_exit', reason: 'r' },
    ],
  }, { sessionId: 'sess-sa-4', digest: { found: true, status: 'in_progress' }, attempt: 0 })
  assert.ok(saBadMissingErrs.some((e) => e.includes('source_analysis).verify')))
  assert.ok(saBadMissingErrs.some((e) => e.includes('缺少 ref、fetch_exit')))

  const { patch: normRoutedAndEv, notes: normEvNotes } = normalizePatchEnums({
    version: 1,
    harness_session: 'sess-routed-ev',
    noop: false,
    events: [
      {
        role: 'agent',
        step: 2,
        ts: 1796780186400,
        action: 'triage',
        routed: ['inference/vllm-ascend/interrupt', 'knowledge/common/', 'inference/vllm-ascend'],
        workload_type: 'inference',
        workload_type_source: 'user',
        category: 'interrupt',
        output: 'routed',
        reason: 'r',
      },
    ],
    content: {
      set: { summary: 'test summary' },
      kind: 'fact_corrected',
      reason: 'test',
      evidence: 'err.log',
    },
  })
  assert.deepEqual(normRoutedAndEv.events[0].routed, ['inference/vllm-ascend', 'common'])
  assert.deepEqual(normRoutedAndEv.content.evidence, { files: ['err.log'] })
  assert.ok(normEvNotes.some((n) => n.includes('routed')))
  assert.ok(normEvNotes.some((n) => n.includes('content.evidence')))
  assert.deepEqual(validatePatchShape(normRoutedAndEv, { sessionId: 'sess-routed-ev' }), [])

  const { patch: normEvArr } = normalizePatchEnums({
    version: 1,
    harness_session: 'sess-routed-arr',
    noop: false,
    events: [],
    content: {
      set: { summary: 'test summary' },
      kind: 'fact_corrected',
      reason: 'test',
      evidence: ['a.log', 'b.log'],
    },
  })
  assert.deepEqual(normEvArr.content.evidence, { files: ['a.log', 'b.log'] })
  assert.deepEqual(validatePatchShape(normEvArr, { sessionId: 'sess-routed-arr' }), [])

  const badContentEvErrs = validatePatchShape({
    version: 1,
    harness_session: 'sess-bad-ev',
    noop: false,
    events: [],
    content: {
      set: { summary: 'test' },
      kind: 'fact_corrected',
      reason: 'test',
      evidence: 'raw-string',
    },
  }, { sessionId: 'sess-bad-ev' })
  assert.ok(badContentEvErrs.some((e) => e.includes('content.evidence 必须是对象')))

  const badLineEvErrs = validatePatchShape({
    version: 1,
    harness_session: 'sess-bad-line',
    noop: false,
    events: [],
    content: {
      set: { summary: 'test' },
      kind: 'fact_corrected',
      reason: 'test',
      evidence: { file: 'err.log', line: 'not-int' },
    },
  }, { sessionId: 'sess-bad-line' })
  assert.ok(badLineEvErrs.some((e) => e.includes('content.evidence.line 必须是整数')))

  assert.equal(hasSubstantiveDeltaContent([
    { seq: 0, type: 'turn/start', data: {} },
    { seq: 1, type: 'user/message', data: { content: 'Time sampled while preparing turn 1' } },
    { seq: 2, type: 'user/message', data: { content: '<subagent_result id="trace-offload-1">ok</subagent_result>' } },
    { seq: 3, type: 'turn/end', data: {} },
  ]), false)
  assert.equal(hasSubstantiveDeltaContent([
    { seq: 0, type: 'user/message', data: { content: '实际日志如下' } },
    { seq: 1, type: 'turn/end', data: {} },
  ]), true)
  assert.equal(hasSubstantiveDeltaContent([
    { seq: 0, type: 'turn/start', data: {} },
    { seq: 1, type: 'user/message', data: { content: '<subagent_result id="research-1">found root cause in hccl.cc</subagent_result>' } },
    { seq: 2, type: 'turn/end', data: {} },
  ]), true, 'business collaboration subagent result must pass into delta')

  const promptExisting = buildPatchPrompt({
    sessionId: 'sess-main-1',
    model: 'glm-5.3-flash',
    fromSeq: 0,
    toSeq: 4,
    deltaText: delta,
    digest: { found: true, traceFile: 'traces/a.yaml', slug: 'a', status: 'in_progress', eventCount: 1, maxTs: 1733560000000, content: {} },
  })
  assert.match(promptExisting, /禁止再填 `begin`/)
  assert.match(promptExisting, /traces\/a\.yaml/)

  // 3. planSyncBatches 按 turn/end 对齐 + 按字节上限切批 + 单条超限成独立一批 + alignFromSeqByTs
  const turnEvents = []
  for (let i = 0; i < 25; i++) {
    turnEvents.push({
      seq: i,
      type: (i === 7 || i === 15 || i === 24) ? 'turn/end' : 'message',
      time: 1000 + i * 100,
      data: { message: { role: 'user', content: `ev-${i}` } },
    })
  }
  const aligned = planSyncBatches(turnEvents, 0, 25, { maxEvents: 10, maxBytes: 100_000 })
  assert.deepEqual(
    aligned.map((b) => [b.fromSeq, b.toSeq, b.events.length]),
    [[0, 8, 8], [8, 16, 8], [16, 25, 9]],
  )

  const byteHeavyEvents = [
    { seq: 0, type: 'user/message', time: 1000, data: { content: 'A'.repeat(120) } },
    { seq: 1, type: 'turn/end', time: 1100, data: {} },
    { seq: 2, type: 'user/message', time: 1200, data: { content: 'B'.repeat(900) } },
    { seq: 3, type: 'user/message', time: 1300, data: { content: 'C'.repeat(120) } },
    { seq: 4, type: 'turn/end', time: 1400, data: {} },
  ]
  const byteBatches = planSyncBatches(byteHeavyEvents, 0, 5, { maxEvents: 80, maxBytes: 400 })
  assert.equal(byteBatches.length, 3, 'oversized single event must become its own batch')
  assert.deepEqual(byteBatches.map((b) => [b.fromSeq, b.toSeq]), [[0, 2], [2, 3], [3, 5]])

  assert.equal(alignFromSeqByTs(turnEvents, 1200, 25), 3)
  assert.equal(alignFromSeqByTs(turnEvents, 9999, 25), 25)
  assert.equal(renderEventForDelta({ type: 'turn/end', seq: 9, time: 1234 }).includes('turn/end'), true)
}

async function testRecoveryIsolationAndEndpoints(repo, otherRepo) {
  await writeOffloadState(repo, {
    version: 1,
    sessions: {
      'sess-crashed': {
        lastSyncedSeq: 12,
        traceFile: join(repo, 'traces', '2026-12-09-crashed.yaml'),
        status: 'running',
        consecutiveFailures: 0,
        updatedAt: '2026-12-09T00:00:00.000Z',
        lastError: '',
        lastResult: '已同步 sess-cra (0→12)',
      },
      'sess-idle': {
        lastSyncedSeq: 5,
        traceFile: '',
        status: 'idle',
        consecutiveFailures: 0,
        updatedAt: '2026-12-09T00:00:00.000Z',
        lastError: '',
        lastResult: '',
      },
    },
  })
  await mkdir(join(repo, 'traces'), { recursive: true })
  await writeFile(join(repo, 'traces', '2026-12-09-crashed.yaml'), 'harness_session: sess-crashed\n', 'utf8')
  await mkdir(join(repo, OFFLOAD_TMP_REL), { recursive: true })
  await writeFile(join(repo, OFFLOAD_TMP_REL, 'orphan-123.md'), '# orphan\n', 'utf8')
  await writeFile(join(repo, OFFLOAD_TMP_REL, 'orphan-456.patch.json'), '{}', 'utf8')

  await writeOffloadConfig(repo, {
    enabled: true,
    provider: 'huawei-huoshan',
    model: 'glm-5.3-flash',
    maxEventsPerBatch: 10,
    maxBatchBytes: 24_000,
    runTimeoutMs: 5000,
  })

  const spawned = []
  let disposedCount = 0
  let subagentMode = 'ok' // 'ok' | 'hang' | 'fail' | 'deferred' | 'fail-second-batch'
  let deferredRun = null
  const writer = makeMockWriter()

  const mainEvents = Array.from({ length: 25 }, (_, i) => ({
    seq: i,
    type: (i === 7 || i === 15 || i === 24) ? 'turn/end' : 'message',
    time: 1000 + i * 100,
    data: { message: { role: 'user', content: [{ type: 'text', text: i === 0 ? '/skill:diagnose HCCL timeout' : `step-${i}` }] } },
  }))

  const mainSession = {
    id: 'sess-main-1',
    seq: 25,
    header: { cwd: repo, origin: undefined },
    requestContext: () => ({ model: 'glm-5.3-flash' }),
    snapshotEvents: (from, to) => mainEvents.slice(from, to),
  }

  const crashedEvents = Array.from({ length: 15 }, (_, i) => ({
    seq: i,
    type: i === 14 ? 'turn/end' : 'message',
    time: 2000 + i * 100,
    data: { message: { role: 'user', content: [{ type: 'text', text: `continue-${i}` }] } },
  }))
  const crashedSession = {
    id: 'sess-crashed',
    seq: 15,
    header: { cwd: repo, origin: undefined },
    snapshotEvents: (from, to) => crashedEvents.slice(from, to),
  }

  const subSession = {
    id: 'sess-sub-1',
    seq: 1,
    header: { cwd: repo, origin: 'subagent', parentSession: 'sess-main-1' },
    snapshotEvents: () => [],
  }

  const otherSession = {
    id: 'sess-other-1',
    seq: 2,
    header: { cwd: otherRepo, origin: undefined },
    snapshotEvents: () => [],
  }

  const mock = makeMockCtx({
    sessions: {
      list: () => [mainSession, otherSession],
      get: (id) => (
        id === 'sess-main-1' ? mainSession
          : id === 'sess-crashed' ? crashedSession
            : id === 'sess-sub-1' ? subSession
              : id === 'sess-other-1' ? otherSession
                : undefined
      ),
    },
    agents: {
      get: (id) => (id === 'sess-main-1' || id === 'sess-crashed' || id === 'sess-other-1' ? { id } : undefined),
    },
    subagents: {
      async startActivation(spec) {
        const idx = spawned.length
        spawned.push({ mode: 'activation', provider: spec.provider, req: spec })
        if (subagentMode === 'hang') {
          return {
            childId: spec.childId,
            result: new Promise(() => {}),
            async dispose() { disposedCount += 1 },
          }
        }
        if (subagentMode === 'fail') {
          return {
            childId: spec.childId,
            result: Promise.reject(new Error('mock subagent error')),
            async dispose() { disposedCount += 1 },
          }
        }
        if (subagentMode === 'fail-second-batch' && idx > 0) {
          return {
            childId: spec.childId,
            result: Promise.reject(new Error('batch 2 exploded')),
            async dispose() { disposedCount += 1 },
          }
        }
        if (subagentMode === 'deferred') {
          let resFn
          let rejFn
          const result = new Promise((r, j) => { resFn = r; rejFn = j })
          if (spec.signal) {
            spec.signal.addEventListener('abort', () => rejFn(spec.signal.reason || new Error('Aborted')), { once: true })
          }
          deferredRun = { childId: spec.childId, resolve: resFn, reject: rejFn }
          return {
            childId: spec.childId,
            result,
            async dispose() { disposedCount += 1 },
          }
        }
        return {
          childId: spec.childId,
          result: Promise.resolve({
            stopReason: 'completed',
            output: [{ type: 'text', text: makePatchText(spec.parent.id) }],
          }),
          async dispose() { disposedCount += 1 },
        }
      },
    },
    systemPrompt: {},
  })

  apply(mock.ctx, { repo, disposeTimeoutMs: 50, writerFactory: () => writer })

  // A. 验证启动崩溃恢复：running -> interrupted，清理孤儿临时文件，不强制拉起冷会话
  const route = mock.getRoute()
  const st1 = await invokeRoute(route.handler, 'GET', '/status')
  assert.equal(st1.status, 200)
  const crashedEntry = st1.body.sessions.find((s) => s.sessionId === 'sess-crashed')
  assert.equal(crashedEntry.status, 'interrupted')
  assert.equal(crashedEntry.lastSyncedSeq, 12)
  const tmpLeft = await readdir(join(repo, OFFLOAD_TMP_REL))
  assert.equal(tmpLeft.length, 0, 'orphaned .offload-tmp files should be cleaned on startup')
  assert.equal(spawned.length, 0)

  // B. 验证 system-prompt/assemble 与非 sleuth 隔离
  const assembleHandlers = mock.listeners.get('system-prompt/assemble') || []
  const mainOut = await assembleHandlers[0]({ contexts: [] }, { scope: 'sess-main-1' }, async () => ({ contexts: [] }))
  assert.equal(mainOut.contexts.some((c) => c.name === 'sleuth-trace-offload'), true)
  const subOut = await assembleHandlers[0]({ contexts: [] }, { scope: 'sess-sub-1' }, async () => ({ contexts: [] }))
  assert.equal(subOut.contexts.some((c) => c.name === 'sleuth-trace-offload'), false)
  const otherOut = await assembleHandlers[0]({ contexts: [] }, { scope: 'sess-other-1' }, async () => ({ contexts: [] }))
  assert.equal(otherOut.contexts.some((c) => c.name === 'sleuth-trace-offload'), false)

  const sessionEventHandlers = mock.listeners.get('session/event') || []
  sessionEventHandlers[0](otherSession, { seq: 0, type: 'message', data: { text: '/skill:diagnose' } })
  sessionEventHandlers[0](otherSession, { seq: 1, type: 'turn/end', data: {} })
  sessionEventHandlers[0](subSession, { seq: 0, type: 'turn/end', data: {} })
  await delay(40)
  assert.equal(spawned.length, 0)

  // C. 验证激活崩溃恢复会话时从断点 seq=12 继续，且 digest 中包含已有 traceFile
  sessionEventHandlers[0](crashedSession, { seq: 14, type: 'turn/end', data: {} })
  await waitFor(() => spawned.length === 1 && disposedCount === 1)
  const crashedPrompt = spawned[0].req.prompt[0].text
  assert.match(crashedPrompt, /\[12, 15\)/)
  assert.match(crashedPrompt, /2026-12-09-crashed\.yaml/)
  const afterCrashResume = await readOffloadState(repo)
  assert.equal(afterCrashResume.sessions['sess-crashed'].lastSyncedSeq, 15)
  assert.equal(afterCrashResume.sessions['sess-crashed'].status, 'idle')

  // D. 验证分段追赶：第 2 批失败时第 1 批进度已持久化，再恢复补齐
  spawned.length = 0
  disposedCount = 0
  subagentMode = 'fail-second-batch'
  sessionEventHandlers[0](mainSession, { seq: 0, type: 'message', data: { text: '/skill:diagnose' } })
  sessionEventHandlers[0](mainSession, { seq: 24, type: 'turn/end', data: {} })
  await waitFor(() => spawned.length === 2 && disposedCount === 2)
  await delay(30)
  const midFailState = await readOffloadState(repo)
  assert.equal(midFailState.sessions['sess-main-1'].lastSyncedSeq, 8)
  assert.equal(midFailState.sessions['sess-main-1'].status, 'failed')
  assert.equal(midFailState.sessions['sess-main-1'].consecutiveFailures, 1)

  spawned.length = 0
  disposedCount = 0
  subagentMode = 'ok'
  mainSession.seq = 25
  sessionEventHandlers[0](mainSession, { seq: 24, type: 'turn/end', data: {} })
  await waitFor(() => spawned.length === 2 && disposedCount === 2)
  await waitFor(async () => (await readOffloadState(repo)).sessions['sess-main-1'].status === 'idle')
  const catchupState = await readOffloadState(repo)
  assert.equal(catchupState.sessions['sess-main-1'].lastSyncedSeq, 25)
  assert.equal(catchupState.sessions['sess-main-1'].consecutiveFailures, 0)

  // E. 验证超时熔断与手动 POST /sync 解除熔断
  await writeOffloadConfig(repo, { runTimeoutMs: 60 })
  await invokeRoute(route.handler, 'POST', '/config', { runTimeoutMs: 60 })
  spawned.length = 0
  disposedCount = 0
  subagentMode = 'hang'
  mainEvents.push(
    { seq: 25, type: 'user/message', time: 4900, data: { content: 'check 1' } },
    { seq: 26, type: 'turn/end', time: 5000, data: {} },
  )
  mainSession.seq = 27

  sessionEventHandlers[0](mainSession, { seq: 26, type: 'turn/end', data: {} })
  await waitFor(async () => (await readOffloadState(repo)).sessions['sess-main-1'].consecutiveFailures === 1)

  subagentMode = 'fail'
  sessionEventHandlers[0](mainSession, { seq: 26, type: 'turn/end', data: {} })
  await waitFor(async () => (await readOffloadState(repo)).sessions['sess-main-1'].consecutiveFailures === 2)

  sessionEventHandlers[0](mainSession, { seq: 26, type: 'turn/end', data: {} })
  await waitFor(async () => (await readOffloadState(repo)).sessions['sess-main-1'].status === 'paused')

  const countBeforePaused = spawned.length
  sessionEventHandlers[0](mainSession, { seq: 26, type: 'turn/end', data: {} })
  await delay(50)
  assert.equal(spawned.length, countBeforePaused)

  subagentMode = 'ok'
  await invokeRoute(route.handler, 'POST', '/config', { runTimeoutMs: 5000 })
  const syncRes = await invokeRoute(route.handler, 'POST', '/sync', { sessionId: 'sess-main-1' })
  assert.equal(syncRes.status, 200)
  assert.deepEqual(syncRes.body.queued, ['sess-main-1'])
  await waitFor(async () => {
    const st = (await readOffloadState(repo)).sessions['sess-main-1']
    return st && st.lastSyncedSeq === 27 && st.status === 'idle'
  })

  // F. 验证实时观测与 POST /abort
  subagentMode = 'deferred'
  deferredRun = null
  const countBeforeDeferred = spawned.length
  mainEvents.push(
    { seq: 27, type: 'user/message', time: 5900, data: { content: 'check 2' } },
    { seq: 28, type: 'turn/end', time: 6000, data: {} },
  )
  mainSession.seq = 29
  sessionEventHandlers[0](mainSession, { seq: 28, type: 'turn/end', data: {} })
  await waitFor(() => deferredRun !== null)

  const liveSubSession = {
    id: deferredRun.childId,
    seq: 2,
    header: { cwd: repo, origin: 'subagent', parentSession: 'sess-main-1' },
  }
  sessionEventHandlers[0](liveSubSession, { seq: 0, type: 'step/start', data: { step: 1 } })
  sessionEventHandlers[0](liveSubSession, { seq: 1, type: 'tool/call', data: { name: 'Bash', arguments: {} } })
  await delay(30)
  assert.equal(spawned.length, countBeforeDeferred + 1)

  const stLive = await invokeRoute(route.handler, 'GET', '/status')
  assert.equal(stLive.body.activeSubagents.length, 1)
  assert.equal(stLive.body.activeSubagents[0].step, 1)
  assert.equal(stLive.body.activeSubagents[0].latestTool, 'Bash')

  const abortRes = await invokeRoute(route.handler, 'POST', '/abort', { sessionId: 'sess-main-1' })
  assert.equal(abortRes.status, 200)
  assert.equal(abortRes.body.aborted.length, 1)
  await waitFor(async () => (await readOffloadState(repo)).sessions['sess-main-1'].status === 'interrupted')

  // G. 验证全局 POST /sync（只重同步已标记诊断会话）与错误校验
  subagentMode = 'ok'
  const syncAllRes = await invokeRoute(route.handler, 'POST', '/sync', {})
  assert.equal(syncAllRes.status, 200)
  assert.deepEqual(syncAllRes.body.queued, ['sess-main-1'])
  await waitFor(async () => {
    const st = (await readOffloadState(repo)).sessions['sess-main-1']
    return st && st.lastSyncedSeq === 29 && st.status === 'idle'
  })

  assert.equal((await invokeRoute(route.handler, 'POST', '/sync', { sessionId: 'not-exist' })).status, 404)
  assert.equal((await invokeRoute(route.handler, 'POST', '/sync', { sessionId: 'sess-sub-1' })).status, 400)

  // H. 验证 rerunPending + childId 精确中止
  subagentMode = 'deferred'
  deferredRun = null
  mainEvents.push(
    { seq: 29, type: 'user/message', time: 6900, data: { content: 'check 3' } },
    { seq: 30, type: 'turn/end', time: 7000, data: {} },
  )
  mainSession.seq = 31
  sessionEventHandlers[0](mainSession, { seq: 30, type: 'turn/end', data: {} })
  await waitFor(() => deferredRun !== null)

  const countDuringDeferred = spawned.length
  await invokeRoute(route.handler, 'POST', '/sync', { sessionId: 'sess-main-1' })
  const wrongChildAbort = await invokeRoute(route.handler, 'POST', '/abort', {
    sessionId: 'sess-main-1',
    childId: 'wrong-child-id',
  })
  assert.equal(wrongChildAbort.body.aborted.length, 0)

  const exactAbort = await invokeRoute(route.handler, 'POST', '/abort', {
    sessionId: 'sess-main-1',
    childId: deferredRun.childId,
  })
  assert.equal(exactAbort.body.aborted.length, 1)
  await waitFor(async () => (await readOffloadState(repo)).sessions['sess-main-1'].status === 'interrupted')
  await delay(40)
  assert.equal(spawned.length, countDuringDeferred)

  mock.cleanupAll()
}

async function testHangingDisposeAndTraceHint() {
  const repo = await mkdtemp(join(tmpdir(), 'sleuth-dispose-hint-'))
  try {
    await mkdir(join(repo, 'scripts'), { recursive: true })
    await mkdir(join(repo, '.local'), { recursive: true })
    await mkdir(join(repo, 'traces'), { recursive: true })
    await writeFile(join(repo, 'scripts', 'trace_begin.py'), '# stub\n', 'utf8')
    await writeFile(join(repo, 'traces', '2026-12-09-sess-10.yaml'), 'harness_session: "sess-10"\n', 'utf8')
    await writeFile(join(repo, 'traces', '2026-12-09-actual.yaml'), 'harness_session: "sess-1"\n', 'utf8')
    await writeOffloadConfig(repo, { enabled: true, runTimeoutMs: 60 })

    const spawned = []
    let mode = 'hang-dispose'
    const events = [
      { seq: 0, type: 'message', time: 1000, data: { message: { role: 'user', content: '/skill:diagnose' } } },
      { seq: 1, type: 'turn/end', time: 2000, data: {} },
    ]
    const s = {
      id: 'sess-1',
      seq: 2,
      header: { cwd: repo, origin: undefined },
      snapshotEvents: (from, to) => events.slice(from, to),
    }

    const writer = makeMockWriter()
    const mock = makeMockCtx({
      sessions: { list: () => [s], get: (id) => (id === 'sess-1' ? s : undefined) },
      agents: { get: (id) => (id === 'sess-1' ? { id } : undefined) },
      subagents: {
        async startActivation(spec) {
          spawned.push(spec)
          if (mode === 'hang-dispose') {
            return {
              childId: spec.childId,
              result: new Promise(() => {}),
              dispose: () => new Promise(() => {}),
            }
          }
          return {
            childId: spec.childId,
            result: Promise.resolve({ stopReason: 'completed', output: [{ type: 'text', text: makePatchText('sess-1') }] }),
            async dispose() {},
          }
        },
      },
    })

    apply(mock.ctx, { repo, disposeTimeoutMs: 40, writerFactory: () => writer })
    const route = mock.getRoute()
    await invokeRoute(route.handler, 'GET', '/status')

    const handlers = mock.listeners.get('session/event') || []
    handlers[0](s, events[0])
    handlers[0](s, events[1])

    await waitFor(async () => (await readOffloadState(repo)).sessions['sess-1']?.status === 'failed', 1500)
    assert.match(spawned[0].prompt[0].text, /2026-12-09-actual\.yaml/)
    assert.doesNotMatch(spawned[0].prompt[0].text, /2026-12-09-sess-10\.yaml/)

    mode = 'ok'
    const retryRes = await invokeRoute(route.handler, 'POST', '/sync', { sessionId: 'sess-1' })
    assert.equal(retryRes.status, 200)
    await waitFor(async () => (await readOffloadState(repo)).sessions['sess-1']?.status === 'idle', 1500)
    assert.equal((await readOffloadState(repo)).sessions['sess-1'].lastSyncedSeq, 2)

    mock.cleanupAll()
  } finally {
    await rm(repo, { recursive: true, force: true })
  }
}

async function testGitWorktreeIsolation() {
  const base = await mkdtemp(join(tmpdir(), 'sleuth-wt-'))
  const mainRepo = join(base, 'main')
  const wtRepo = join(base, 'wt-1')
  try {
    await mkdir(join(mainRepo, 'scripts'), { recursive: true })
    await mkdir(join(mainRepo, '.local'), { recursive: true })
    await writeFile(join(mainRepo, 'scripts', 'trace_begin.py'), '# stub\n', 'utf8')
    await writeOffloadConfig(mainRepo, { enabled: true, runTimeoutMs: 5000 })

    await execFileAsync('git', ['init', mainRepo], { windowsHide: true })
    await execFileAsync('git', ['-C', mainRepo, 'config', 'user.email', 'test@example.com'], { windowsHide: true })
    await execFileAsync('git', ['-C', mainRepo, 'config', 'user.name', 'Test'], { windowsHide: true })
    await execFileAsync('git', ['-C', mainRepo, 'add', 'scripts/trace_begin.py'], { windowsHide: true })
    await execFileAsync('git', ['-C', mainRepo, 'commit', '-m', 'init'], { windowsHide: true })
    await execFileAsync('git', ['-C', mainRepo, 'worktree', 'add', wtRepo, '-b', 'wt-branch'], { windowsHide: true })

    const spawned = []
    const writer = makeMockWriter()
    const events = [
      { seq: 0, type: 'message', time: 1000, data: { message: { role: 'user', content: '/skill:diagnose worktree' } } },
      { seq: 1, type: 'turn/end', time: 2000, data: {} },
    ]
    const wtSession = {
      id: 'sess-wt-1',
      seq: 2,
      header: { cwd: wtRepo, origin: undefined },
      snapshotEvents: (from, to) => events.slice(from, to),
    }

    const mock = makeMockCtx({
      sessions: { list: () => [wtSession], get: (id) => (id === 'sess-wt-1' ? wtSession : undefined) },
      agents: { get: (id) => (id === 'sess-wt-1' ? { id } : undefined) },
      subagents: {
        async startActivation(spec) {
          spawned.push(spec)
          return {
            id: 'alt-run-id-1',
            childId: spec.childId,
            result: Promise.resolve({ stopReason: 'completed', output: [{ type: 'text', text: makePatchText('sess-wt-1') }] }),
            async dispose() {},
          }
        },
      },
    })

    apply(mock.ctx, { writerFactory: () => writer })
    const handlers = mock.listeners.get('session/event') || []
    handlers[0](wtSession, events[0])
    handlers[0](wtSession, events[1])
    await waitFor(async () => (await readOffloadState(mainRepo)).sessions['sess-wt-1']?.lastSyncedSeq === 2)
    assert.equal(spawned.length, 1)
    assert.equal(writer.applied[0].mainRoot, mainRepo)

    mock.cleanupAll()
  } finally {
    await execFileAsync('git', ['-C', mainRepo, 'worktree', 'remove', '--force', wtRepo], { windowsHide: true }).catch(() => {})
    await rm(base, { recursive: true, force: true })
  }
}

async function testLegacyStartFallback(repo) {
  await writeOffloadConfig(repo, { enabled: true, provider: '', model: '', runTimeoutMs: 5000 })
  await writeOffloadState(repo, { version: 1, sessions: {} })

  const legacySpawned = []
  let legacyDisposed = 0
  const writer = makeMockWriter()
  const events = [
    { seq: 0, type: 'message', time: 1000, data: { message: { role: 'user', content: '/skill:diagnose npu error' } } },
    { seq: 1, type: 'turn/end', time: 2000, data: {} },
  ]
  const s = {
    id: 'sess-legacy-1',
    seq: 2,
    header: { cwd: repo, origin: undefined },
    snapshotEvents: (from, to) => events.slice(from, to),
  }

  const mock = makeMockCtx({
    sessions: { list: () => [s], get: (id) => (id === 'sess-legacy-1' ? s : undefined) },
    agents: { get: (id) => (id === 'sess-legacy-1' ? { id } : undefined) },
    subagents: {
      async start(provider, req) {
        legacySpawned.push({ provider, req })
        return {
          childId: 'legacy-child-1',
          result: Promise.resolve({ stopReason: 'completed', output: [{ type: 'text', text: makePatchText('sess-legacy-1') }] }),
          async dispose() { legacyDisposed += 1 },
        }
      },
    },
    systemPrompt: {},
  })

  apply(mock.ctx, { repo, disposeTimeoutMs: 50, writerFactory: () => writer })
  const route = mock.getRoute()
  await invokeRoute(route.handler, 'GET', '/status')

  const sessionEventHandlers = mock.listeners.get('session/event') || []
  sessionEventHandlers[0](s, events[0])
  sessionEventHandlers[0](s, events[1])
  await waitFor(() => legacySpawned.length === 1 && legacyDisposed === 1)
  assert.equal(legacySpawned[0].provider, 'spawn')
  assert.equal(legacySpawned[0].req.persona, TRACE_PATCH_PERSONA)
  assert.equal(legacySpawned[0].req.agentOptions, undefined)

  mock.cleanupAll()
}

async function testRepairTurnTsAlignmentAndAutoSyncBoundary() {
  const repoA = await mkdtemp(join(tmpdir(), 'sleuth-repair-a-'))
  const repoB = await mkdtemp(join(tmpdir(), 'sleuth-repair-b-'))
  try {
    for (const r of [repoA, repoB]) {
      await mkdir(join(r, 'scripts'), { recursive: true })
      await mkdir(join(r, 'traces'), { recursive: true })
      await writeFile(join(r, 'scripts', 'trace_begin.py'), '# stub\n', 'utf8')
      await writeOffloadConfig(r, { enabled: true, triggerMode: 'auto', runTimeoutMs: 5000 })
    }

    const sessA = {
      id: 'session-repair01-aaaa',
      seq: 2,
      header: { cwd: repoA, origin: undefined },
      snapshotEvents: (from, to) => eventsA.slice(from, to),
    }
    const eventsA = [
      { seq: 0, type: 'user/message', time: 1796780186000, data: { content: [{ type: 'text', text: '/skill:diagnose hccl' }] } },
      { seq: 1, type: 'turn/end', time: 1796780187000, data: {} },
    ]
    const chatSess = {
      id: 'session-plain02-cccc',
      seq: 2,
      header: { cwd: repoA, origin: undefined },
      snapshotEvents: () => [
        { seq: 0, type: 'user/message', time: 1796780188000, data: { content: [{ type: 'text', text: '今天天气不错' }] } },
        { seq: 1, type: 'turn/end', time: 1796780189000, data: {} },
      ],
    }

    const promptsSeen = []
    let scenario = 'bad-json-then-ok' // 'bad-json-then-ok' | 'both-fail' | 'helper-exit2-then-ok' | 'aligned-ok'
    let attemptCount = 0
    let helperAttempts = 0
    let fakeMaxTs = null

    const writer = makeMockWriter({
      onDigest: async ({ mainRoot }) => {
        if (fakeMaxTs !== null) {
          return {
            exitCode: 0,
            ok: true,
            found: true,
            traceFile: join(mainRoot, 'traces', '2026-12-09-aligned.yaml'),
            slug: '2026-12-09-aligned',
            status: 'in_progress',
            current_step: 2,
            summary: 'aligned',
            eventCount: 2,
            maxTs: fakeMaxTs,
            lastEvents: [],
            content: {},
          }
        }
        return { exitCode: 0, ok: true, found: false }
      },
      onApply: async ({ mainRoot, patch }) => {
        helperAttempts += 1
        if (scenario === 'helper-exit2-then-ok' && helperAttempts === 1) {
          return {
            exitCode: 2,
            ok: false,
            errors: ['events[0].action="collect" 不在 KNOWN_ACTIONS 词表内'],
          }
        }
        const traceFile = await writeMockTrace(mainRoot, patch.harness_session)
        return {
          exitCode: 0,
          ok: true,
          traceFile,
          slug: `2026-12-09-${patch.harness_session}`,
          created: true,
          appended: patch.events ? patch.events.length : 0,
          skippedDuplicates: 0,
          contentApplied: false,
          transitionApplied: false,
          warnings: [],
          errors: [],
        }
      },
    })

    const mock = makeMockCtx({
      sessions: {
        list: () => [sessA, chatSess],
        get: (id) => (id === sessA.id ? sessA : id === chatSess.id ? chatSess : undefined),
      },
      agents: { get: (id) => ({ id }) },
      subagents: {
        async startActivation(spec) {
          attemptCount += 1
          promptsSeen.push(spec.prompt[0].text)
          if (scenario === 'bad-json-then-ok') {
            const text = attemptCount === 1 ? 'not valid json at all' : makePatchText(sessA.id)
            return { childId: spec.childId, result: Promise.resolve({ stopReason: 'completed', output: [{ type: 'text', text }] }), async dispose() {} }
          }
          if (scenario === 'both-fail') {
            return { childId: spec.childId, result: Promise.resolve({ stopReason: 'completed', output: [{ type: 'text', text: '{broken json' }] }), async dispose() {} }
          }
          return {
            childId: spec.childId,
            result: Promise.resolve({ stopReason: 'completed', output: [{ type: 'text', text: makePatchText(sessA.id) }] }),
            async dispose() {},
          }
        },
      },
      systemPrompt: {},
    })

    apply(mock.ctx, { repo: repoA, disposeTimeoutMs: 50, writerFactory: () => writer })
    const route = mock.getRoute()
    const onEv = mock.listeners.get('session/event')[0]

    // 1. 无效 JSON 触发修复轮，第二次输出合法 JSON 后成功
    onEv(sessA, eventsA[0])
    onEv(sessA, eventsA[1])
    await waitFor(async () => {
      const st = (await readOffloadState(repoA)).sessions[sessA.id]
      return st && st.status === 'idle' && st.lastSyncedSeq === 2
    })
    assert.equal(attemptCount, 2, 'invalid JSON must trigger exactly 1 repair turn')
    assert.match(promptsSeen[1], /JSON 提取失败/)

    // 2. 修复轮也失败 -> failed，lastSyncedSeq 不推进
    scenario = 'both-fail'
    attemptCount = 0
    eventsA.push(
      { seq: 2, type: 'user/message', time: 1796780190000, data: { content: [{ type: 'text', text: '继续' }] } },
      { seq: 3, type: 'turn/end', time: 1796780191000, data: {} },
    )
    sessA.seq = 4
    onEv(sessA, eventsA[2])
    onEv(sessA, eventsA[3])
    await waitFor(async () => {
      const st = (await readOffloadState(repoA)).sessions[sessA.id]
      return st && st.status === 'failed' && st.consecutiveFailures === 1
    })
    assert.equal(attemptCount, 2)
    assert.equal((await readOffloadState(repoA)).sessions[sessA.id].lastSyncedSeq, 2, 'failed repair must not advance lastSyncedSeq')

    // 3. helper 返回 exitCode=2 触发修复轮，重试成功
    scenario = 'helper-exit2-then-ok'
    attemptCount = 0
    helperAttempts = 0
    const syncFix = await invokeRoute(route.handler, 'POST', '/sync', { sessionId: sessA.id })
    assert.equal(syncFix.status, 200)
    await waitFor(async () => {
      const st = (await readOffloadState(repoA)).sessions[sessA.id]
      return st && st.status === 'idle' && st.lastSyncedSeq === 4
    })
    assert.equal(attemptCount, 2, 'helper exit=2 must trigger repair turn')
    assert.match(promptsSeen[promptsSeen.length - 1], /Helper 校验失败（exit=2）/)

    // 4. 按 ts 对齐跳批：maxTs 覆盖 seq=4,5，仅同步 [6, 8)
    scenario = 'aligned-ok'
    attemptCount = 0
    fakeMaxTs = 1796780201000
    eventsA.push(
      { seq: 4, type: 'user/message', time: 1796780200000, data: { content: [{ type: 'text', text: 'old-1' }] } },
      { seq: 5, type: 'turn/end', time: 1796780201000, data: {} },
      { seq: 6, type: 'user/message', time: 1796780205000, data: { content: [{ type: 'text', text: 'new-msg' }] } },
      { seq: 7, type: 'turn/end', time: 1796780206000, data: {} },
    )
    sessA.seq = 8
    onEv(sessA, eventsA[6])
    onEv(sessA, eventsA[7])
    await waitFor(async () => {
      const st = (await readOffloadState(repoA)).sessions[sessA.id]
      return st && st.status === 'idle' && st.lastSyncedSeq === 8
    })
    assert.match(promptsSeen[promptsSeen.length - 1], /\[6, 8\)/, 'must skip events with ts <= digest.maxTs')

    // 5. POST /sync {} 不会把非诊断会话 chatSess 入队，也不会给它标 isDiagnose
    const bulkRes = await invokeRoute(route.handler, 'POST', '/sync', {})
    assert.equal(bulkRes.status, 200)
    assert.equal(bulkRes.body.queued.includes(chatSess.id), false)
    const stateAfterBulk = await readOffloadState(repoA)
    assert.equal(Boolean(stateAfterBulk.sessions[chatSess.id]), false, 'POST /sync {} must not mark non-diagnose session')

    mock.cleanupAll()
  } finally {
    await rm(repoA, { recursive: true, force: true })
    await rm(repoB, { recursive: true, force: true })
  }
}

function flattenText(node) {
  if (node === null || node === undefined || typeof node === 'boolean') return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(flattenText).join('')
  if (typeof node === 'object' && node.props && node.props.children !== undefined) {
    return flattenText(node.props.children)
  }
  return ''
}

function findElements(node, predicate, out = []) {
  if (!node || typeof node !== 'object') return out
  if (Array.isArray(node)) {
    for (const item of node) findElements(item, predicate, out)
    return out
  }
  if (predicate(node)) out.push(node)
  if (node.props && node.props.children !== undefined) {
    findElements(node.props.children, predicate, out)
  }
  return out
}

async function testClientBundleRegistrationAndInteractions() {
  const clientPath = join(dirname(fileURLToPath(import.meta.url)), '..', 'client.js')
  const code = readFileSync(clientPath, 'utf8')
  let loadedSpec = null
  const registeredSlots = []

  const fetchCalls = []
  let pollTick = 0
  const statusPayloads = [
    {
      ok: true,
      mainRoot: 'd:/dsh/ascend-sleuth',
      config: { enabled: true, provider: '', model: '', triggerMode: 'auto', maxEventsPerBatch: 80, maxBatchBytes: 24000, runTimeoutMs: 300000 },
      capabilities: { sessions: true, agents: true, subagents: true, systemPrompt: true, webServer: true },
      stats: { activeJobs: 1, totalSynced: 3, totalFailed: 1, lastResult: 'ok', lastSyncAt: '2026-12-09T01:00:00Z', lastError: '' },
      sessions: [
        { sessionId: 'sess-run-1', lastSyncedSeq: 12, currentSeq: 25, pendingEvents: 13, status: 'running', consecutiveFailures: 0, active: true, traceFile: 'traces/a.yaml' },
        { sessionId: 'sess-paused-2', lastSyncedSeq: 4, currentSeq: 10, pendingEvents: 6, status: 'paused', consecutiveFailures: 3, active: true, lastError: '连续失败 3 次已熔断暂停' },
        { sessionId: 'sess-int-3', lastSyncedSeq: 8, currentSeq: null, pendingEvents: 0, status: 'interrupted', consecutiveFailures: 0, active: false, lastSkipReason: 'auto 模式未检测到诊断特征' },
      ],
      activeSubagents: [
        { sessionId: 'sess-run-1', childId: 'trace-offload-child-9', step: 2, latestTool: 'Bash', elapsedMs: 1400, seqRange: { fromSeq: 12, toSeq: 25 }, batchIndex: 1, totalBatches: 1 },
      ],
      activityLog: [{ at: '2026-12-09T01:00:00Z', level: 'info', sessionId: 'sess-run-1', message: '同步中' }],
    },
    {
      ok: true,
      mainRoot: 'd:/dsh/ascend-sleuth',
      config: { enabled: true, provider: '', model: '', triggerMode: 'auto', maxEventsPerBatch: 80, maxBatchBytes: 24000, runTimeoutMs: 300000 },
      capabilities: { sessions: true, agents: true, subagents: true, systemPrompt: true, webServer: true },
      stats: { activeJobs: 0, totalSynced: 4, totalFailed: 1, lastResult: 'ok', lastSyncAt: '2026-12-09T01:00:03Z', lastError: '' },
      sessions: [
        { sessionId: 'sess-run-1', lastSyncedSeq: 25, currentSeq: 25, pendingEvents: 0, status: 'idle', consecutiveFailures: 0, active: true, traceFile: 'traces/a.yaml' },
      ],
      activeSubagents: [],
      activityLog: [],
    },
  ]

  const fakeFetch = async (url, opts = {}) => {
    const method = opts.method || 'GET'
    const body = opts.body ? JSON.parse(opts.body) : undefined
    fetchCalls.push({ url, method, body })
    if (url.endsWith('/status')) {
      const payload = statusPayloads[Math.min(pollTick, statusPayloads.length - 1)]
      return { ok: true, status: 200, json: async () => payload }
    }
    if (url.endsWith('/config')) {
      return { ok: true, status: 200, json: async () => ({ ok: true, config: body }) }
    }
    if (url.endsWith('/sync')) {
      return { ok: true, status: 200, json: async () => ({ ok: true, queued: ['sess-paused-2'], alreadyUpToDate: [] }) }
    }
    if (url.endsWith('/abort')) {
      return { ok: true, status: 200, json: async () => ({ ok: true, aborted: [{ sessionId: 'sess-run-1' }] }) }
    }
    return { ok: false, status: 404, json: async () => ({ error: 'not found' }) }
  }

  const intervals = []
  let clearedCount = 0
  const fakeSetInterval = (fn, ms) => {
    const entry = { fn, ms, id: intervals.length + 1 }
    intervals.push(entry)
    return entry.id
  }
  const fakeClearInterval = () => { clearedCount += 1 }

  const hookState = []
  let hookCursor = 0
  let currentComponent = null
  let currentVdom = null
  let pendingEffects = []
  const cleanups = []

  const fakeReact = {
    createElement: (type, props, ...children) => {
      if (typeof type === 'function') {
        currentComponent = () => type(props || {})
        hookCursor = 0
        pendingEffects = []
        currentVdom = currentComponent()
        return currentVdom
      }
      return {
        type,
        props: { ...(props || {}), children: children.length === 1 ? children[0] : children },
      }
    },
    useState: (init) => {
      const idx = hookCursor++
      if (!(idx in hookState)) hookState[idx] = typeof init === 'function' ? init() : init
      const setState = (updater) => {
        hookState[idx] = typeof updater === 'function' ? updater(hookState[idx]) : updater
      }
      return [hookState[idx], setState]
    },
    useCallback: (fn) => fn,
    useEffect: (fn) => { pendingEffects.push(fn) },
  }

  const renderNow = () => {
    hookCursor = 0
    pendingEffects = []
    currentVdom = currentComponent()
    return currentVdom
  }

  const fakeWindow = {
    __ModuleLoader__: {
      load(spec) { loadedSpec = spec },
    },
  }
  const fn = new Function('window', 'fetch', 'setInterval', 'clearInterval', code)
  fn(fakeWindow, fakeFetch, fakeSetInterval, fakeClearInterval)
  assert.ok(loadedSpec && loadedSpec.id === 'dsh-sleuth-trace-offload')
  const exportsObj = loadedSpec.factory((id) => {
    if (id === 'react') return fakeReact
    throw new Error(`unexpected require: ${id}`)
  })
  const dispose = exportsObj.apply({
    slots: {
      inject: (_name, cb) => cb(),
      register: (meta, render) => {
        registeredSlots.push({ meta, render })
        return () => {}
      },
    },
  })

  registeredSlots[0].render()
  for (const eff of pendingEffects) {
    const c = eff()
    if (typeof c === 'function') cleanups.push(c)
  }
  assert.equal(intervals.length, 1)
  assert.equal(intervals[0].ms, 3000)
  await delay(10)

  let vdom = renderNow()
  let text = flattenText(vdom)
  assert.match(text, /单批最大字节/)
  assert.match(text, /单次运行超时（ms）/)
  assert.match(text, /已熔断暂停/)
  assert.match(text, /auto 模式未检测到诊断特征/)

  // 3 个数字输入框：maxEventsPerBatch / maxBatchBytes / runTimeoutMs
  const numberInputs = findElements(vdom, (n) => n.type === 'input' && n.props?.type === 'number')
  assert.equal(numberInputs.length, 3)
  numberInputs[2].props.onChange({ target: { value: '90000' } })
  vdom = renderNow()
  const saveBtn = findElements(vdom, (n) => n.type === 'button' && flattenText(n) === '保存参数')[0]
  await saveBtn.props.onClick()
  assert.ok(fetchCalls.some((c) => c.url.endsWith('/config') && c.body.runTimeoutMs === 90000))

  const syncBtn = findElements(vdom, (n) => n.type === 'button' && flattenText(n) === '立即补同步 / 重试')[0]
  await syncBtn.props.onClick()
  assert.ok(fetchCalls.some((c) => c.url.endsWith('/sync')))

  const abortBtn = findElements(vdom, (n) => n.type === 'button' && flattenText(n) === '中止')[0]
  await abortBtn.props.onClick()
  assert.ok(fetchCalls.some((c) => c.url.endsWith('/abort')))

  pollTick = 1
  intervals[0].fn()
  await delay(10)
  vdom = renderNow()
  text = flattenText(vdom)
  assert.match(text, /进度：25 \/ 25/)

  for (const c of cleanups) c()
  assert.equal(clearedCount, 1)
  if (typeof dispose === 'function') dispose()
}

async function testGlobalRepoSerializationAndStepTracking() {
  const repo = await mkdtemp(join(tmpdir(), 'sleuth-serial-lock-'))
  try {
    await mkdir(join(repo, 'scripts'), { recursive: true })
    await writeFile(join(repo, 'scripts', 'trace_begin.py'), '# stub\n', 'utf8')
    await writeOffloadConfig(repo, { enabled: true, triggerMode: 'auto', runTimeoutMs: 10_000 })

    const makeSess = (id) => ({
      id,
      seq: 2,
      header: { cwd: repo, origin: undefined },
      snapshotEvents: (from, to) => [
        { seq: 0, type: 'user/message', time: 1796780186000, data: { content: [{ type: 'text', text: '/skill:diagnose vllm-ascend issue' }] } },
        { seq: 1, type: 'turn/end', time: 1796780187000, data: {} },
      ].slice(from, to),
    })

    const sessA = makeSess('session-aaaa1111-0000')
    const sessB = makeSess('session-bbbb2222-0000')

    let currentConcurrent = 0
    let maxConcurrent = 0
    let observedSteps = []
    const writer = makeMockWriter()

    const services = {
      sessions: {
        list: () => [sessA, sessB],
        get: (id) => (id === sessA.id ? sessA : id === sessB.id ? sessB : undefined),
      },
      agents: { get: (id) => ({ id }) },
      subagents: {
        async startActivation(spec) {
          currentConcurrent += 1
          if (currentConcurrent > maxConcurrent) maxConcurrent = currentConcurrent
          const childId = spec.childId
          return {
            childId,
            result: (async () => {
              await delay(25)
              const evHandler = harness.listeners.get('session/event')[0]
              evHandler({ id: childId, header: { origin: 'subagent' } }, { type: 'step/start', data: { step: 1 } })
              evHandler({ id: childId, header: { origin: 'subagent' } }, { type: 'step/start', data: { step: 2 } })
              evHandler({ id: childId, header: { origin: 'subagent' } }, { type: 'step/start', data: { step: 3 } })
              const st = await invokeRoute(harness.getRoute().handler, 'GET', '/status')
              const found = st.body.activeSubagents.find((x) => x.childId === childId)
              if (found) observedSteps.push(found.step)
              await delay(25)
              return { stopReason: 'completed', output: [{ type: 'text', text: makePatchText(spec.parent.id) }] }
            })(),
            async dispose() {
              currentConcurrent -= 1
            },
          }
        },
      },
      systemPrompt: {},
      webServer: {},
    }

    const harness = makeMockCtx(services)
    apply(harness.ctx, { repo, writerFactory: () => writer })
    await delay(20)

    const onEvent = harness.listeners.get('session/event')[0]
    onEvent(sessA, { seq: 0, type: 'user/message', data: { content: [{ type: 'text', text: '/skill:diagnose vllm-ascend' }] } })
    await delay(60)
    assert.equal(maxConcurrent, 0, 'mid-turn user/message must not auto-trigger subagent')

    onEvent(sessB, { seq: 0, type: 'user/message', data: { content: [{ type: 'text', text: '/skill:diagnose hccl' }] } })
    onEvent(sessA, { seq: 1, type: 'turn/end', data: {} })
    onEvent(sessB, { seq: 1, type: 'turn/end', data: {} })

    await waitFor(async () => {
      const st = await invokeRoute(harness.getRoute().handler, 'GET', '/status')
      return st.body.stats.totalSynced === 2 && st.body.stats.activeJobs === 0
    }, 3000)

    assert.equal(maxConcurrent, 1)
    assert.deepEqual(observedSteps, [3, 3])

    const finalStatus = await invokeRoute(harness.getRoute().handler, 'GET', '/status')
    assert.ok(finalStatus.body.activityLog.some((e) => e.message.includes('aaaa1111')))
    assert.ok(finalStatus.body.activityLog.some((e) => e.message.includes('bbbb2222')))

    harness.cleanupAll()
  } finally {
    await rm(repo, { recursive: true, force: true })
  }
}

async function testRealWriterIntegration() {
  const pyBin = process.env.SLEUTH_TEST_PYTHON
  if (!pyBin) return

  const tmpRoot = await mkdtemp(join(tmpdir(), 'sleuth-real-writer-'))
  try {
    const { cp } = await import('node:fs/promises')
    await cp(join(REPO_ROOT, 'scripts'), join(tmpRoot, 'scripts'), { recursive: true })
    await cp(join(REPO_ROOT, 'trace-status.yaml'), join(tmpRoot, 'trace-status.yaml'))
    await mkdir(join(tmpRoot, 'traces'), { recursive: true })
    await writeOffloadConfig(tmpRoot, { enabled: true, triggerMode: 'auto', runTimeoutMs: 15_000, python: pyBin })

    const sid = 'session-realint01-abcd'
    const hugeMarker = 'REAL_FULL_EVIDENCE_END'
    const longPrompt = `/skill:diagnose HCCL timeout\n${'LOG_LINE\n'.repeat(1800)}${hugeMarker}`
    const events = [
      { seq: 0, type: 'user/message', time: 1796780186437, data: { content: [{ type: 'text', text: longPrompt }] } },
      { seq: 1, type: 'turn/end', time: 1796780189999, data: {} },
    ]
    const sess = {
      id: sid,
      seq: 2,
      header: { cwd: tmpRoot, origin: undefined },
      requestContext: () => ({ model: 'glm-5.3-flash' }),
      snapshotEvents: (from, to) => events.slice(from, to),
    }

    const patchPayload = {
      version: 1,
      harness_session: sid,
      seq_range: [0, 2],
      noop: false,
      begin: {
        slug: '2026-12-09-real-integration',
        framework: 'vllm-ascend',
        platform: 'A2-910B',
        category: 'interrupt',
        summary: '真实 writer 集成测试摘要',
      },
      events: [
        {
          role: 'user',
          step: 1,
          ts: 1796780186437,
          content: 'HCCL 超时集成验证',
          evidence: { inline: '见完整附件', files: ['full-user.md'] },
        },
        {
          role: 'agent',
          step: 2,
          ts: 1796780189500,
          action: 'triage',
          routed: ['interrupt/hccl'],
          workload_type: 'inference',
          workload_type_source: 'user',
          category: 'interrupt',
          output: '路由到 interrupt/hccl',
          reason: '报错含 HCCL timeout',
        },
      ],
      evidence_files: [{ name: 'full-user.md', from_seq: 0 }],
      last_action: '完成建单与分型',
      content: {
        set: { incident_env: 'A2 集成测试环境' },
        kind: 'fact_corrected',
        reason: '补全环境信息',
      },
      transition: null,
    }

    const mock = makeMockCtx({
      sessions: { list: () => [sess], get: (id) => (id === sid ? sess : undefined) },
      agents: { get: (id) => (id === sid ? { id } : undefined) },
      subagents: {
        async startActivation(spec) {
          return {
            childId: spec.childId,
            result: Promise.resolve({
              stopReason: 'completed',
              output: [{ type: 'text', text: `\`\`\`json\n${JSON.stringify(patchPayload, null, 2)}\n\`\`\`` }],
            }),
            async dispose() {},
          }
        },
      },
      systemPrompt: {},
    })

    // 使用默认真实 createSleuthWriter()
    apply(mock.ctx, { repo: tmpRoot })
    const onEv = mock.listeners.get('session/event')[0]
    onEv(sess, events[0])
    onEv(sess, events[1])

    await waitFor(async () => {
      const st = (await readOffloadState(tmpRoot)).sessions[sid]
      return st && st.status === 'idle' && st.lastSyncedSeq === 2
    }, 15_000)

    const evidenceText = await readFile(join(tmpRoot, 'traces', 'evidence', '2026-12-09-real-integration-realint0', 'full-user.md'), 'utf8')
    assert.ok(evidenceText.includes(hugeMarker), 'evidence file must contain full untruncated user prompt')

    const realWriter = createSleuthWriter({ pythonOverride: pyBin })
    const dig = await realWriter.digest({ mainRoot: tmpRoot, sessionId: sid })
    assert.equal(dig.found, true)
    assert.equal(dig.slug, '2026-12-09-real-integration-realint0')
    assert.equal(dig.maxTs, 1796780189500)
    assert.equal(dig.content.incident_env, 'A2 集成测试环境')

    mock.cleanupAll()
  } finally {
    await rm(tmpRoot, { recursive: true, force: true })
  }
}

async function testDirectLlmTrackerAndOneShotFallback() {
  const repo = await mkdtemp(join(tmpdir(), 'sleuth-direct-llm-'))
  try {
    await mkdir(join(repo, 'scripts'), { recursive: true })
    await mkdir(join(repo, 'traces'), { recursive: true })
    await writeFile(join(repo, 'scripts', 'trace_begin.py'), '# stub\n', 'utf8')
    await writeOffloadConfig(repo, { enabled: true, triggerMode: 'auto', runTimeoutMs: 5000 })

    const sid = 'session-direct01-aaaa'
    const events = [
      { seq: 0, type: 'user/message', time: 1796780186000, data: { content: [{ type: 'text', text: '/skill:diagnose hccl init' }] } },
      { seq: 1, type: 'tool/call', time: 1796780186100, data: { name: 'vllm_kb_search', arguments: { query: 'hccl' } } },
      { seq: 2, type: 'assistant/message', time: 1796780186500, data: { content: [{ type: 'text', text: '正在定位\n<!-- step:3 -->' }] } },
      { seq: 3, type: 'turn/end', time: 1796780187000, data: {} },
    ]
    const sess = {
      id: sid,
      seq: 4,
      header: { cwd: repo, origin: undefined },
      requestHeader: () => ({ config: { provider: 'deepseek-official', model: 'deepseek-chat' } }),
      snapshotEvents: (from, to) => events.slice(from, to),
    }

    const writer = makeMockWriter()
    let startCount = 0
    let promptCalled = false
    let llmMode = 'step6-clamp' // 'step6-clamp' | 'bad-json-then-ok' | 'reasoning-only-json' | 'finish-empty-cont-then-ok' | 'throw-fallback'
    const llmRequests = []

    const makePatchWithStep6 = (withBegin) => JSON.stringify({
      version: PATCH_VERSION,
      harness_session: sid,
      seq_range: [0, 4],
      noop: false,
      begin: withBegin
        ? { slug: '2026-12-10-direct-llm', framework: 'vllm-ascend', platform: '', category: 'interrupt', summary: 'test' }
        : null,
      events: [
        { role: 'user', step: 6, ts: 1796780186000, content: 'hccl init', evidence: { inline: 'init' } },
        { role: 'agent', step: 6, ts: 1796780186500, action: 'triage', routed: [], workload_type: 'inference', workload_type_source: 'user', category: 'interrupt', output: 'ok', reason: 'test' },
      ],
      evidence_files: [],
      last_action: 'test',
      content: null,
      transition: null,
    })

    const mock = makeMockCtx({
      sessions: { list: () => [sess], get: (id) => (id === sid ? sess : undefined) },
      agents: { get: (id) => (id === sid ? { id, options: { provider: 'deepseek-official', model: 'deepseek-chat' } } : undefined) },
      llm: {
        async *stream(req) {
          llmRequests.push(req)
          if (llmMode === 'throw-fallback') {
            throw new Error('mock direct llm stream failure')
          }
          if (llmMode === 'finish-empty-cont-then-ok') {
            if (req.messages.length > 2) {
              yield { type: 'finish', reason: { unified: 'other', raw: 'empty_turn' } }
              return
            }
            const outText = `\`\`\`json\n${makePatchWithStep6(false)}\n\`\`\``
            yield { type: 'block-start', index: 0, blockType: 'text' }
            yield { type: 'text-delta', index: 0, text: outText }
            yield { type: 'block-end', index: 0, block: { type: 'text', text: outText } }
            yield { type: 'finish', reason: 'stop' }
            return
          }
          if (llmMode === 'reasoning-only-json') {
            const outText = `\`\`\`json\n${makePatchWithStep6(false)}\n\`\`\``
            yield { type: 'block-start', index: 0, blockType: 'reasoning' }
            yield { type: 'reasoning-delta', index: 0, delta: outText.slice(0, 24) }
            yield { type: 'reasoning-delta', index: 0, delta: outText.slice(24) }
            yield { type: 'block-end', index: 0, block: { type: 'reasoning', text: outText } }
            yield { type: 'usage', usage: { inputTokens: 40, outputTokens: 80, cacheReadTokens: 15000 } }
            yield { type: 'finish', reason: 'stop' }
            return
          }
          let outText
          if (llmMode === 'step6-clamp') {
            outText = `\`\`\`json\n${makePatchWithStep6(true)}\n\`\`\``
          } else {
            outText = llmRequests.length === 2 ? 'broken {json' : `\`\`\`json\n${makePatchWithStep6(false)}\n\`\`\``
          }
          yield { type: 'block-start', index: 0, blockType: 'reasoning' }
          yield { type: 'reasoning-delta', index: 0, text: 'thinking should be ignored' }
          yield { type: 'block-start', index: 1, blockType: 'text' }
          yield { type: 'text-delta', index: 1, text: outText.slice(0, 20) }
          yield { type: 'text-delta', index: 1, text: outText.slice(20) }
          yield { type: 'block-end', index: 1, block: { type: 'text', text: outText } }
          yield { type: 'usage', usage: { inputTokens: 80, outputTokens: 120, cacheReadTokens: 15000 } }
          yield {
            type: 'finish',
            reason: { kind: 'stop' },
            replayState: {
              response: { kind: 'pi-ai', version: 2, provider: req.provider, model: req.model },
              blocks: [{ type: 'text' }],
            },
          }
        },
      },
      subagents: {
        async startActivation(spec) {
          startCount += 1
          assert.equal(spec.delivery, 'caller')
          return {
            childId: spec.childId,
            result: Promise.resolve({
              stopReason: 'completed',
              output: [{ type: 'text', text: makePatchText(sid, { withBegin: false }) }],
            }),
            async dispose() {},
          }
        },
        async prompt() {
          promptCalled = true
          throw new Error('subagents.prompt must never be called')
        },
      },
      systemPrompt: {},
    })

    // 确认 adapter 自身不再暴露 continueSubagent，且正确处理结构化 finish error
    const adapterCheck = createDshAdapter(mock.ctx)
    assert.equal(adapterCheck.continueSubagent, undefined, 'dsh-adapter must remove continueSubagent')
    assert.equal(adapterCheck.hasDirectLlm(), true)
    const errAdapter = createDshAdapter(makeMockCtx({
      llm: {
        async *stream() {
          yield { type: 'finish', reason: { kind: 'error', failure: { message: 'mock finish failure' } } }
        },
      },
    }).ctx)
    await assert.rejects(
      () => errAdapter.streamDirectLlm({
        provider: 'deepseek-official',
        model: 'deepseek-chat',
        messages: [{ role: 'user', content: [{ type: 'text', text: 'hi' }] }],
      }),
      /mock finish failure/,
    )

    apply(mock.ctx, { repo, disposeTimeoutMs: 50, writerFactory: () => writer })
    const onEv = mock.listeners.get('session/event')[0]

    // 1. 批次 1：走 ctx.llm.stream（0 startActivation，0 subagents.prompt），补丁内虚高的 step=6 被钳制为 3，且填上 external_evidence='on'
    onEv(sess, events[0])
    onEv(sess, events[3])
    await waitFor(async () => {
      const st = (await readOffloadState(repo)).sessions[sid]
      return st && st.status === 'idle' && st.lastSyncedSeq === 4
    })
    assert.equal(startCount, 0)
    assert.equal(promptCalled, false)
    assert.equal(llmRequests.length, 1)
    assert.equal(llmRequests[0].messages[0].role, 'system')
    assert.match(llmRequests[0].messages[0].content[0].text, /事实来源铁律/)
    assert.deepEqual(writer.applied[0].patch.events.map((e) => e.step), [3, 3])
    assert.equal(writer.applied[0].patch.external_evidence, 'on')

    // 2. 批次 2：同上下文内存多轮（含 1 次修复轮），且验证前缀复用与 isContinuation 精简提示
    llmMode = 'bad-json-then-ok'
    events.push(
      { seq: 4, type: 'user/message', time: 1796780190000, data: { content: [{ type: 'text', text: '继续查下配置' }] } },
      { seq: 5, type: 'assistant/message', time: 1796780190500, data: { content: [{ type: 'text', text: '分析中\n<!-- step:4 -->' }] } },
      { seq: 6, type: 'turn/end', time: 1796780191000, data: {} },
    )
    sess.seq = 7
    onEv(sess, events[6])
    await waitFor(async () => {
      const st = (await readOffloadState(repo)).sessions[sid]
      return st && st.status === 'idle' && st.lastSyncedSeq === 7
    })
    assert.equal(startCount, 0)
    assert.equal(llmRequests.length, 3)
    assert.equal(llmRequests[1].messages.length, 4, 'turn 2 should carry system + turn1 user/assistant + turn2 user')
    assert.equal(llmRequests[1].messages[2].role, 'assistant')
    assert.equal(llmRequests[1].messages[2].source.provider, 'deepseek-official')
    assert.equal(llmRequests[1].messages[2].source.model, 'deepseek-chat')
    assert.equal(llmRequests[1].messages[2].source.replayState.response.kind, 'pi-ai')
    assert.equal(llmRequests[1].messages[2].source.replayState.response.version, 2)
    assert.equal(llmRequests[2].messages.length, 6, 'repair turn should include bad assistant JSON in context')
    assert.match(llmRequests[1].messages[3].content[0].text, /继续增量更新/)
    assert.match(llmRequests[2].messages[5].content[0].text, /JSON 提取失败/)

    // 3. 批次 3：纯噪声/空帧批次（仅 turn/start + <subagent_result> + turn/end）零 LLM 调用直接跳过
    const llmCountBeforeNoise = llmRequests.length
    events.push(
      { seq: 7, type: 'turn/start', time: 1796780192000, data: {} },
      { seq: 8, type: 'user/message', time: 1796780192100, data: { content: [{ type: 'text', text: '<subagent_result id="trace-offload-1">ok</subagent_result>' }] } },
      { seq: 9, type: 'turn/end', time: 1796780192200, data: {} },
    )
    sess.seq = 10
    onEv(sess, events[9])
    await waitFor(async () => {
      const st = (await readOffloadState(repo)).sessions[sid]
      return st && st.lastSyncedSeq === 10
    })
    assert.equal(llmRequests.length, llmCountBeforeNoise, 'pure noise slice must skip LLM invocation completely')

    // 4. 批次 4：模型只把 JSON 写进 reasoning chunk（无 text-delta）时仍可直接从 reasoning 兜底解析，不降级
    llmMode = 'reasoning-only-json'
    events.push(
      { seq: 10, type: 'user/message', time: 1796780193000, data: { content: [{ type: 'text', text: '再核对一下端口' }] } },
      { seq: 11, type: 'assistant/message', time: 1796780193500, data: { content: [{ type: 'text', text: '核对完成\n<!-- step:5 -->' }] } },
      { seq: 12, type: 'turn/end', time: 1796780194000, data: {} },
    )
    sess.seq = 13
    onEv(sess, events[12])
    await waitFor(async () => {
      const st = (await readOffloadState(repo)).sessions[sid]
      return st && st.status === 'idle' && st.lastSyncedSeq === 13
    })
    assert.equal(startCount, 0, 'reasoning-only JSON must succeed via direct llm without fallback')

    // 4.5. 批次 4.5：多轮续聊返回空 finish（chunks=finish）时自动重置为单轮直连重试，不降级 one-shot
    llmMode = 'finish-empty-cont-then-ok'
    events.push(
      { seq: 13, type: 'user/message', time: 1796780194200, data: { content: [{ type: 'text', text: '再看一轮' }] } },
      { seq: 14, type: 'assistant/message', time: 1796780194400, data: { content: [{ type: 'text', text: '继续验证\n<!-- step:5 -->' }] } },
      { seq: 15, type: 'turn/end', time: 1796780194600, data: {} },
    )
    sess.seq = 16
    onEv(sess, events[15])
    await waitFor(async () => {
      const st = (await readOffloadState(repo)).sessions[sid]
      return st && st.status === 'idle' && st.lastSyncedSeq === 16
    })
    assert.equal(startCount, 0, 'chunks=finish on continuation must reset to single-turn direct llm without subagent fallback')
    const statusAfterFinish = await invokeRoute(mock.getRoute().handler, 'GET', '/status')
    const switchLogs = statusAfterFinish.body.activityLog.map((e) => String(e.message || '')).join('\n')
    assert.match(switchLogs, /empty_turn/, 'diagnostic finish reason object must serialize as JSON')
    assert.doesNotMatch(switchLogs, /\[object Object\]/, 'diagnostic finish detail must never stringify object blindly')

    // 4.6. 批次 4.6：同一模型后续批次已记住 singleTurnTargets，直接走 1 次单轮直连（messages.length===2），不再浪费多轮试错
    const reqCountBeforeSticky = llmRequests.length
    events.push(
      { seq: 16, type: 'user/message', time: 1796780194700, data: { content: [{ type: 'text', text: '再确认一次' }] } },
      { seq: 17, type: 'assistant/message', time: 1796780194800, data: { content: [{ type: 'text', text: '确认\n<!-- step:5 -->' }] } },
      { seq: 18, type: 'turn/end', time: 1796780194900, data: {} },
    )
    sess.seq = 19
    onEv(sess, events[18])
    await waitFor(async () => {
      const st = (await readOffloadState(repo)).sessions[sid]
      return st && st.status === 'idle' && st.lastSyncedSeq === 19
    })
    assert.equal(startCount, 0)
    assert.equal(llmRequests.length, reqCountBeforeSticky + 1, 'sticky singleTurnTargets must avoid multi-turn retry probe')
    assert.equal(llmRequests[reqCountBeforeSticky].messages.length, 2, 'sticky single-turn request must carry only [system, user]')

    // 5. 批次 5：ctx.llm.stream 抛错时自动降级到 startActivation({ delivery: 'caller' }) one-shot
    llmMode = 'throw-fallback'
    events.push(
      { seq: 19, type: 'user/message', time: 1796780195000, data: { content: [{ type: 'text', text: '最终结论如下' }] } },
      { seq: 20, type: 'assistant/message', time: 1796780195500, data: { content: [{ type: 'text', text: '收尾\n<!-- step:6 -->' }] } },
      { seq: 21, type: 'turn/end', time: 1796780196000, data: {} },
    )
    sess.seq = 22
    onEv(sess, events[21])
    await waitFor(async () => {
      const st = (await readOffloadState(repo)).sessions[sid]
      return st && st.status === 'idle' && st.lastSyncedSeq === 22
    })
    assert.equal(startCount, 1, 'direct llm failure must auto-fallback to one-shot startActivation')
    assert.equal(promptCalled, false)
    const stFinal = (await readOffloadState(repo)).sessions[sid]
    assert.equal(stFinal.consecutiveFailures, 0)
    assert.equal(stFinal.currentStep, 6)

    mock.cleanupAll()
  } finally {
    await rm(repo, { recursive: true, force: true })
  }
}

async function testPromptContextAndTracesToolGuard() {
  const repo = await mkdtemp(join(tmpdir(), 'sleuth-guard-prompt-'))
  const otherRepo = await mkdtemp(join(tmpdir(), 'other-guard-repo-'))
  try {
    await mkdir(join(repo, 'scripts'), { recursive: true })
    await mkdir(join(repo, '.local'), { recursive: true })
    await writeFile(join(repo, 'scripts', 'trace_begin.py'), '# stub\n', 'utf8')
    await writeOffloadConfig(repo, { enabled: true })

    const mainSession = {
      id: 'session-guard01-main',
      seq: 1,
      header: { cwd: repo, origin: undefined },
      snapshotEvents: () => [],
    }
    const subSession = {
      id: 'session-guard02-sub',
      seq: 1,
      header: { cwd: repo, origin: 'subagent', parentSession: mainSession.id },
      snapshotEvents: () => [],
    }
    const otherSession = {
      id: 'session-guard03-other',
      seq: 1,
      header: { cwd: otherRepo, origin: undefined },
      snapshotEvents: () => [],
    }

    const mock = makeMockCtx({
      sessions: {
        list: () => [mainSession, otherSession],
        get: (id) => (id === mainSession.id ? mainSession : id === subSession.id ? subSession : id === otherSession.id ? otherSession : undefined),
      },
      agents: { get: (id) => ({ id }) },
      subagents: {},
    })

    const writer = makeMockWriter()
    apply(mock.ctx, { repo, writerFactory: () => writer })

    // 1. 验证 systemPrompt.context() 已注册，且面对 DSH 真实的 ScopeKey 对象（{ scope: {}, agent: { id, session } }）可注入主会话、隔离 subagent 与非 sleuth 仓
    assert.equal(mock.promptContexts.length, 1)
    const entry = mock.promptContexts[0]
    assert.equal(entry.name, 'sleuth-trace-offload')
    assert.equal(entry.interpolate, false)

    const dshMainCtx = { scope: { tag: 'scope-key' }, agent: { id: mainSession.id, session: mainSession } }
    const dshSubCtx = { scope: { tag: 'scope-key' }, agent: { id: subSession.id, session: subSession } }
    const dshOtherCtx = { scope: { tag: 'scope-key' }, agent: { id: otherSession.id, session: otherSession } }

    const mainText = entry.text(dshMainCtx)
    assert.match(mainText, /Trace 外置模式已开启/)
    assert.match(mainText, /\[\/\/\]: # \(step:N\)/)
    assert.equal(entry.text(dshSubCtx), '')
    assert.equal(entry.text(dshOtherCtx), '')

    // 验证 system-prompt/assemble 兜底也能识别 ScopeKey + agent.session，同时如果 contexts 已含条目不重复追加
    const assembleHandler = mock.listeners.get('system-prompt/assemble')[0]
    const fallbackOut = await assembleHandler({ contexts: [] }, dshMainCtx, async () => ({ contexts: [] }))
    assert.equal(fallbackOut.contexts.filter((c) => c.name === 'sleuth-trace-offload').length, 1)
    const noDupOut = await assembleHandler(
      { contexts: [] },
      dshMainCtx,
      async () => ({ contexts: [{ name: 'sleuth-trace-offload', text: mainText }] }),
    )
    assert.equal(noDupOut.contexts.filter((c) => c.name === 'sleuth-trace-offload').length, 1)

    // 2. 验证 tools.guard() 仅拦截主会话对 traces/ 的写入与记账脚本
    assert.equal(mock.toolGuards.length, 1)
    const guard = mock.toolGuards[0]
    const runGuard = (session, name, args) => guard({
      name,
      arguments: args,
      agent: { id: session.id, session },
    })

    // 拦截：write/edit traces/
    assert.ok(runGuard(mainSession, 'write', { file_path: 'traces/2026-12-15-foo.yaml', content: 'x' }))
    assert.ok(runGuard(mainSession, 'edit', { file_path: join(repo, 'traces', 'evidence', 'slug', 'a.md'), old_string: 'a', new_string: 'b' }))
    assert.ok(runGuard(mainSession, 'write', { file_path: 'traces/2026-12-15-foo.report.md', content: '# r' }))
    assert.ok(runGuard(mainSession, 'apply_patch', { patch: '*** Begin Patch\n*** Update File: traces/a.yaml\n@@\n-a\n+b\n' }))

    // 拦截：pwsh/bash 运行记账脚本或写 traces/
    assert.ok(runGuard(mainSession, 'pwsh', { command: 'python3 scripts/trace_begin.py --slug 2026-12-15-test --framework vllm-ascend --platform A2 --category interrupt' }))
    assert.ok(runGuard(mainSession, 'bash', { command: 'python scripts/trace_content.py slug --field incident_timeline --file a.json' }))
    assert.ok(runGuard(mainSession, 'pwsh', { command: 'python scripts/trace_transition.py slug --to resolved' }))
    assert.ok(runGuard(mainSession, 'pwsh', { command: 'python scripts/verify_evidence.py traces/a.yaml' }))
    assert.ok(runGuard(mainSession, 'pwsh', { command: 'Set-Content traces/a.yaml "abc"' }))
    assert.ok(runGuard(mainSession, 'bash', { command: 'echo hi > traces/a.yaml' }))

    // 放行：只读 traces/、查询脚本、sedimented 状态回写、KB/postmortems/worktree 原始工作流
    assert.equal(runGuard(mainSession, 'read', { file_path: 'traces/2026-12-15-foo.yaml' }), undefined)
    assert.equal(runGuard(mainSession, 'grep', { pattern: 'foo', path: 'traces' }), undefined)
    assert.equal(runGuard(mainSession, 'pwsh', { command: 'python3 scripts/shared_dir.py traces' }), undefined)
    assert.equal(runGuard(mainSession, 'pwsh', { command: 'python3 scripts/trace_metrics.py --json' }), undefined)
    assert.equal(runGuard(mainSession, 'pwsh', { command: 'python3 scripts/trace_transition.py slug --field sedimented --state submitted' }), undefined)
    assert.equal(runGuard(mainSession, 'pwsh', { command: 'git diff scripts/trace_begin.py' }), undefined)
    assert.equal(runGuard(mainSession, 'write', { file_path: 'knowledge/inference/vllm-ascend/case.yaml', content: 'id: x' }), undefined)
    assert.equal(runGuard(mainSession, 'edit', { file_path: 'postmortems/draft.md', old_string: 'a', new_string: 'b' }), undefined)
    assert.equal(runGuard(mainSession, 'pwsh', { command: 'git worktree add ../wt/kb-fix -b kb/fix origin/main' }), undefined)

    // 放行：子代理 & 非 sleuth 仓
    assert.equal(runGuard(subSession, 'write', { file_path: 'traces/2026-12-15-foo.yaml', content: 'x' }), undefined)
    assert.equal(runGuard(otherSession, 'write', { file_path: 'traces/2026-12-15-foo.yaml', content: 'x' }), undefined)

    // 3. 通过 POST /config 关闭外置后，同步配置缓存立即失效，旁路注入与 tool guard 即刻关闭
    const route = mock.getRoute()
    const disableRes = await invokeRoute(route.handler, 'POST', '/config', { enabled: false })
    assert.equal(disableRes.status, 200)
    assert.equal(entry.text(dshMainCtx), '')
    assert.equal(runGuard(mainSession, 'write', { file_path: 'traces/2026-12-15-foo.yaml', content: 'x' }), undefined)
    assert.equal(runGuard(mainSession, 'pwsh', { command: 'python3 scripts/trace_begin.py --slug s' }), undefined)

    mock.cleanupAll()
    assert.equal(mock.promptContexts.length, 0)
    assert.equal(mock.toolGuards.length, 0)
  } finally {
    await rm(repo, { recursive: true, force: true })
    await rm(otherRepo, { recursive: true, force: true })
  }
}

async function main() {
  const repo = await mkdtemp(join(tmpdir(), 'sleuth-trace-offload-'))
  let otherRepo = ''
  try {
    await mkdir(join(repo, 'scripts'), { recursive: true })
    await mkdir(join(repo, '.local'), { recursive: true })
    await writeFile(join(repo, 'scripts', 'trace_begin.py'), '# stub\n', 'utf8')
    await writeFile(join(repo, '.local', 'settings.json'), JSON.stringify({ sync: { check_enabled: true } }), 'utf8')

    otherRepo = await mkdtemp(join(tmpdir(), 'other-workspace-'))

    await testCoreAndContractParity(repo)
    await testRecoveryIsolationAndEndpoints(repo, otherRepo)
    await testPromptContextAndTracesToolGuard()
    await testHangingDisposeAndTraceHint()
    await testGitWorktreeIsolation()
    await testLegacyStartFallback(repo)
    await testGlobalRepoSerializationAndStepTracking()
    await testRepairTurnTsAlignmentAndAutoSyncBoundary()
    await testDirectLlmTrackerAndOneShotFallback()
    await testClientBundleRegistrationAndInteractions()
    await testRealWriterIntegration()

    assert.equal(DEFAULT_CONFIG.enabled, false)
    assert.ok(OFFLOAD_STATE_REL.endsWith('.offload-state.json'))
    process.stdout.write('ok   dsh-sleuth-trace-offload host-smoke\n')
  } finally {
    await rm(repo, { recursive: true, force: true })
    if (otherRepo) await rm(otherRepo, { recursive: true, force: true })
  }
}

main().catch((err) => {
  console.error(err)
  process.exit(1)
})

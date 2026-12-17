#!/usr/bin/env node
// Real-case replay experiment for issue #794.
// Baseline: an existing high-quality manual trace + report + the real DSH session log.
// Candidate: deterministic collector/writer fed the same real session events plus
// trace_note calls reconstructed from the baseline agent judgments at the original timestamps.
import assert from 'node:assert/strict'
import { execFile } from 'node:child_process'
import { access, cp, mkdir, mkdtemp, readdir, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { basename, dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import { buildPlan, buildReportSnapshotText } from '../lib/collector.js'
import { buildReportPrompt } from '../lib/report.js'
import { runStore, runPython } from '../lib/store.js'
import { TRACE_NOTE_TOOL } from '../lib/index.js'
const execFileAsync = promisify(execFile)
const REPO = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..')

const DEFAULT_TRACE = join(REPO, 'traces/2026-11-19-run3-np-eager.yaml')
const DEFAULT_REPORT = join(REPO, 'traces/2026-11-19-run3-np-eager.report.md')
const SAMPLE_SESSION_ID = 'session-f7fbbd5c-1cc9-42ef-a382-80ebbeaf0575'

async function findDefaultSessionLog() {
  if (!process.env.HOME) return ''
  const root = join(process.env.HOME, '.dsh', 'sessions')
  try {
    for (const dir of await readdir(root)) {
      const candidate = join(root, dir, SAMPLE_SESSION_ID, 'session.v4.jsonl.zstd')
      try { await access(candidate); return candidate } catch {}
    }
  } catch {}
  return ''
}

function arg(name, fallback) {
  const i = process.argv.indexOf(`--${name}`)
  return i >= 0 && process.argv[i + 1] ? process.argv[i + 1] : fallback
}
const TRACE = arg('trace', DEFAULT_TRACE)
const REPORT = arg('report', DEFAULT_REPORT)
const SESSION_LOG = arg('session-log', process.env.SLEUTH_SESSION_LOG || await findDefaultSessionLog())
const OUT = arg('out', '')
if (!SESSION_LOG) throw new Error('找不到样例会话日志；请用 --session-log <file> 或 SLEUTH_SESSION_LOG 指定')
if (!OUT) throw new Error('请用 --out <dir> 指定输出目录')

async function readYaml(path) {
  const code = 'import yaml,json,sys,datetime\ndef d(o):\n if isinstance(o,(datetime.date,datetime.datetime)): return o.isoformat()\n raise TypeError(type(o))\nprint(json.dumps(yaml.safe_load(open(sys.argv[1],encoding="utf-8")),ensure_ascii=False,default=d))'
  const { stdout } = await runPython(['-c', code, path], { maxBuffer: 32 * 1024 * 1024 })
  return JSON.parse(stdout)
}

function allowedNoteFieldsForBaseline(e) {
  const keys = new Set([
    'step', 'action', 'output', 'reason', 'case', 'outcome', 'summary', 'last_action', 'missing',
    'scope', 'report', 'report_requested', 'routed', 'purpose', 'capability', 'symptom', 'keyword',
    'ref_id', 'verdict', 'check', 'steps_executed', 'branch_taken', 'branch', 'gap', 'conflict', 'report_file',
    'considered_candidates', 'candidates', 'tool_calls', 'domain', 'layer', 'category', 'workload_type',
    'workload_type_source', 'detected_framework', 'detected_platform', 'detected_category',
    'excluded_cases', 'sediment_candidates', 'evidence_refs', 'transition', 'primary', 'namespaces', 'n_cases', 'files', 'repo', 'ref', 'tool_calls', 'platform',
  ])
  const out = {}
  for (const [k, v] of Object.entries(e)) {
    if (keys.has(k) && v !== undefined && v !== null) out[k] = v
  }
  return out
}

async function copilotProjection(root, tracesDir, sessionId, timelineFile) {
  const base = [join(REPO, 'dsh-plugins/dsh-sleuth-copilot/lib/copilot_state.py'), '--root', REPO, '--traces', tracesDir]
  if (timelineFile) base.push('--timeline', timelineFile)
  else base.push('--session', sessionId)
  const { stdout } = await runPython(base, { maxBuffer: 8 * 1024 * 1024 })
  return JSON.parse(stdout)
}

function baselineTraceOverhead(records, traceBase) {
  let calls = 0, argChars = 0, resultChars = 0
  const callIds = new Set()
  for (const r of records) {
    if (r.type !== 'tool/call') continue
    const d = r.data || {}
    const raw = typeof d.arguments === 'string' ? d.arguments : JSON.stringify(d.arguments || {})
    const isTraceWrite = raw.includes(traceBase) || /trace_(begin|transition|content|usage)\.py|report_lint\.py/.test(raw) && raw.includes(traceBase)
    if (!isTraceWrite) continue
    calls += 1
    argChars += raw.length
    if (d.callId) callIds.add(d.callId)
  }
  for (const r of records) {
    if (r.type !== 'tool/result') continue
    const m = (r.data && r.data.message) || {}
    if (m.callId && callIds.has(m.callId)) {
      const c = m.content
      resultChars += JSON.stringify(c || '').length
    }
  }
  return { traceToolCalls: calls, traceToolArgChars: argChars, traceToolResultChars: resultChars }
}

async function main() {
  const baseline = await readYaml(TRACE)
  const baselineReportText = await readFile(REPORT, 'utf8')
  const zstd = await execFileAsync('zstd', ['-dc', SESSION_LOG], { maxBuffer: 128 * 1024 * 1024 })
  const records = []
  let sessionId = ''
  for (const line of zstd.stdout.split(/\r?\n/)) {
    if (!line.trim()) continue
    let o
    try { o = JSON.parse(line) } catch { continue }
    if (o.type === 'session') { sessionId = o.id || ''; continue }
    if (typeof o.seq !== 'number') continue
    records.push(o)
  }
  assert.ok(sessionId, 'session header id missing')
  const traceBase = basename(TRACE, '.yaml')

  // Reconstruct trace_note calls from baseline agent judgments (real judgments of this case).
  const baselineAgents = (baseline.trace || []).filter((e) => e.role === 'agent' && e.action !== 'report')
  const notes = baselineAgents.map((e) => allowedNoteFieldsForBaseline(e))
  assert.equal(notes.length, baselineAgents.length)
  if (notes.length > 0) {
    notes[0].scope = 'full'
    const triageIdx = baselineAgents.findIndex((e) => e.action === 'triage')
    if (triageIdx >= 0) {
      for (const k of ['detected_framework', 'detected_platform', 'detected_category', 'workload_type', 'workload_type_source']) {
        if (baseline[k] && notes[triageIdx][k] === undefined) notes[triageIdx][k] = baseline[k]
      }
    }
    const last = notes[notes.length - 1]
    last.summary = baseline.summary || last.summary || ''
    last.last_action = baseline.last_action || ''
    last.report = true
    last.transition = {
      to: baseline.status || 'resolved',
      kind: (baseline.ending && baseline.ending.kind) || 'root_cause',
      severity: baseline.severity || 'benign',
      fix_emitted: baseline.fix_emitted === true,
      stop_reason: baseline.stop_reason || '',
      summary: baseline.summary || '',
    }
    if (Array.isArray(baseline.excluded_cases) && baseline.excluded_cases.length) last.excluded_cases = baseline.excluded_cases
    if (Array.isArray(baseline.sediment_candidates) && baseline.sediment_candidates.length) last.sediment_candidates = baseline.sediment_candidates
  }

  // For cases whose final step was only recorded by a report event, reconstruct the
  // main agent's closing judgment as a step-N note (new mode always has one).
  let extraClosing = null
  const lastAgentStep = baselineAgents.length ? Number(baselineAgents[baselineAgents.length - 1].step || 0) : 0
  if (Number(baseline.current_step || 0) > lastAgentStep) {
    const baselineReports = (baseline.trace || []).filter((e) => e.role === 'agent' && e.action === 'report')
    const lastReport = baselineReports[baselineReports.length - 1] || {}
    const closing = {
      step: Number(baseline.current_step),
      action: 'report',
      output: lastReport.output || '收尾确认：给出结论与修复建议，请求生成完整报告。',
      reason: lastReport.reason || '根因已定位并形成修复建议；本轮进入收尾。',
      summary: baseline.summary || '',
      last_action: baseline.last_action || '',
      report: true,
      transition: {
        to: baseline.status || 'resolved',
        kind: (baseline.ending && baseline.ending.kind) || 'root_cause',
        severity: baseline.severity || 'benign',
        fix_emitted: baseline.fix_emitted === true,
        stop_reason: baseline.stop_reason || '',
        summary: baseline.summary || '',
      },
    }
    if (Array.isArray(baseline.excluded_cases) && baseline.excluded_cases.length) closing.excluded_cases = baseline.excluded_cases
    if (Array.isArray(baseline.sediment_candidates) && baseline.sediment_candidates.length) closing.sediment_candidates = baseline.sediment_candidates
    // Remove summary/last_action/report/transition from last non-report note if attached above.
    if (notes.length) {
      for (const k of ['summary', 'last_action', 'report', 'transition', 'report_requested']) delete notes[notes.length - 1][k]
      if (baseline.excluded_cases) delete notes[notes.length - 1].excluded_cases
      if (baseline.sediment_candidates) delete notes[notes.length - 1].sediment_candidates
    }
    extraClosing = { ts: Math.max(...baselineAgents.map((e) => Number(e.ts) || 0)) + 1, note: closing }
  }
  // Synthetic tool calls grouped by original trace timestamp, as a real agent would batch notes.
  const groups = new Map()
  for (let i = 0; i < notes.length; i++) {
    const ts = baselineAgents[i].ts || baselineAgents[i].ts_ms || 0
    if (!groups.has(ts)) groups.set(ts, [])
    groups.get(ts).push(notes[i])
  }
  if (extraClosing) groups.set(extraClosing.ts, [extraClosing.note])
  const synthetic = []
  let gi = 0
  for (const [ts, groupNotes] of groups.entries()) {
    gi += 1
    const callId = `replay-note-${gi}`
    synthetic.push({
      time: Number(ts) || 0, order: 1, idx: gi,
      ev: {
        type: 'assistant/message', time: Number(ts) || 0,
        data: { message: { role: 'assistant', content: [{ type: 'tool-call', id: callId, name: 'trace_note', arguments: JSON.stringify({ notes: groupNotes }) }] } },
      },
    })
    // Collector 只采回执到达且未被拒绝的 trace_note 调用；为还原的调用补一条成功回执。
    synthetic.push({
      time: Number(ts) || 0, order: 2, idx: gi,
      ev: {
        type: 'tool/result', time: Number(ts) || 0,
        data: { message: { role: 'tool', source: { kind: 'tool', callId }, toolCallId: callId, content: [{ type: 'text', text: `已记录 ${groupNotes.length} 条判断` }], isError: false } },
      },
    })
  }
  const merged = records.map((r) => ({ time: Number(r.time) || 0, order: 0, seq: r.seq, ev: r })).concat(synthetic)
  merged.sort((a, b) => a.time - b.time || a.order - b.order || (a.seq ?? 0) - (b.seq ?? 0) || (a.idx ?? 0) - (b.idx ?? 0))
  const events = merged.map((x, i) => ({ ...x.ev, seq: i + 1 }))

  const tmp = await mkdtemp(join(tmpdir(), 'realcase-offload-'))
  const newRoot = join(tmp, 'new'); const baseRoot = join(tmp, 'baseline')
  await mkdir(join(newRoot, 'traces'), { recursive: true }); await mkdir(join(baseRoot, 'traces'), { recursive: true })
  try {
    const planInfo = buildPlan({ sessionId, events, options: { filename: basename(TRACE), nowMs: Math.max(...events.map((e) => Number(e.time) || 0)) } })
    const applied = await runStore({ root: newRoot, plan: planInfo.plan })
    assert.ok(applied.ok, applied.message)
    const newTracePath = applied.path
    const panelFields = {}
    for (const k of ['incident_env', 'incident_timeline', 'failure_process', 'upstream_timeline']) {
      if (baseline[k] !== undefined) panelFields[k] = baseline[k]
    }
    // Use the existing report as the panel fields/report artifact for the UI projection comparison.
    await cp(REPORT, join(newRoot, 'traces', basename(REPORT)))
    const rep = await runStore({ root: newRoot, command: 'apply-report', plan: {
      harness_session: sessionId, filename: applied.filename,
      report_update: { report_file: basename(REPORT), panel_fields: panelFields, basis_seq: planInfo.plan.header.offload_session_seq, basis_version: `v${planInfo.plan.header.offload_session_seq}`, report_event_id: 'realcase-report-1' },
    } })
    assert.ok(rep.ok, rep.message)
    await cp(TRACE, join(baseRoot, 'traces', basename(TRACE)))
    await cp(REPORT, join(baseRoot, 'traces', basename(REPORT)))

    const newTraceText = await readFile(newTracePath, 'utf8')
    const newTrace = await readYaml(newTracePath)
    const newAgents = (newTrace.trace || []).filter((e) => e.role === 'agent' && e.action !== 'report')
    // Compare each baseline judgment's semantic fields with the new note-derived event.
    const fieldMismatches = []
    for (let i = 0; i < baselineAgents.length; i++) {
      const a = baselineAgents[i], b = newAgents[i]
      if (!b) { fieldMismatches.push({ index: i, field: 'missing-event' }); continue }
      for (const k of Object.keys(a)) {
        if (k === 'ts' || a[k] === null || a[k] === undefined) continue
        if (JSON.stringify(a[k]) !== JSON.stringify(b[k])) fieldMismatches.push({ index: i, step: a.step, action: a.action, field: k, baseline: a[k], candidate: b[k] })
      }
    }
    const projBase = await copilotProjection(REPO, join(baseRoot, 'traces'), sessionId)
    const projNew = await copilotProjection(REPO, join(newRoot, 'traces'), sessionId)
    const tlBase = await copilotProjection(REPO, join(baseRoot, 'traces'), sessionId, basename(TRACE))
    const tlNew = await copilotProjection(REPO, join(newRoot, 'traces'), sessionId, basename(TRACE))
    const projectionCompare = {
      summary: [projBase.bound?.summary, projNew.bound?.summary],
      status: [projBase.bound?.status, projNew.bound?.status],
      currentStep: [projBase.bound?.extra?.currentStep, projNew.bound?.extra?.currentStep],
      reportFile: [projBase.bound?.extra?.reportFile, projNew.bound?.extra?.reportFile],
      candidateCount: [projBase.bound?.extra?.sedimentCandidates, projNew.bound?.extra?.sedimentCandidates],
      reportStatus: [projBase.bound?.extra?.reportStatus, projNew.bound?.extra?.reportStatus],
      incidentEnvEqual: tlBase.incidentEnv === tlNew.incidentEnv,
      incidentCount: [tlBase.incidentTotal, tlNew.incidentTotal],
      failureNodes: [tlBase.failureProcess?.nodes?.length ?? null, tlNew.failureProcess?.nodes?.length ?? null],
      upstreamCount: [tlBase.upstreamTotal, tlNew.upstreamTotal],
      revisionsCount: [tlBase.revisionsTotal, tlNew.revisionsTotal],
    }
    const uniqueTimes = [...new Set(baselineAgents.map((e) => e.ts || 0))]
    const noteCallArgsChars = [...groups.values()].reduce((n, group) => n + JSON.stringify({ notes: group }).length, 0)
    const overhead = baselineTraceOverhead(records, traceBase)
    const result = {
      case: traceBase,
      sessionId,
      sessionLogRecords: records.length,
      baseline: {
        traceEvents: (baseline.trace || []).length,
        agentEvents: baselineAgents.length + (baseline.trace || []).filter((e) => e.role === 'agent' && e.action === 'report').length,
        traceBytes: Buffer.byteLength(await readFile(TRACE, 'utf8')),
        reportChars: baselineReportText.length,
        reportSections: (baselineReportText.match(/^## /gm) || []).length,
        ...overhead,
      },
      candidate: {
        traceEvents: (newTrace.trace || []).length,
        agentEvents: newAgents.length + (newTrace.trace || []).filter((e) => e.role === 'agent' && e.action === 'report').length,
        traceBytes: Buffer.byteLength(newTraceText),
        facts: applied.facts_count || 0,
        factsSidecarBytes: Buffer.byteLength(await readFile(join(newRoot, 'traces', applied.facts_file || '.offload/missing')).catch(() => '')),
        gaps: (newTrace.gaps || []).length,
        rejectedNotes: planInfo.rejected.length,
        noteBatches: uniqueTimes.length,
        traceNoteToolCalls: uniqueTimes.length,
        noteArgsChars: noteCallArgsChars,
        traceNoteSchemaChars: JSON.stringify(TRACE_NOTE_TOOL.parameters).length,
        reportStatus: newTrace.report_status,
      },
      semanticFieldMismatches: fieldMismatches.slice(0, 20),
      semanticFieldMismatchCount: fieldMismatches.length,
      panelProjection: projectionCompare,
      notesPerCall: [...groups.values()].map((g) => g.length),
    }
    if (OUT) {
      await mkdir(OUT, { recursive: true })
      await writeFile(join(OUT, 'comparison.json'), JSON.stringify(result, null, 2) + '\n', 'utf8')
      await cp(newTracePath, join(OUT, 'candidate-trace.yaml'))
      if (applied.facts_file) await cp(join(newRoot, 'traces', applied.facts_file), join(OUT, 'candidate-facts.jsonl'))
      await cp(TRACE, join(OUT, 'baseline-trace.yaml'))
      await cp(REPORT, join(OUT, 'baseline-report.md'))
      await writeFile(join(OUT, 'reconstructed-notes.json'), JSON.stringify([...groups.entries()].map(([ts, ns]) => ({ ts, notes: ns })), null, 2) + '\n', 'utf8')
      const basisSeq = planInfo.plan.header.offload_session_seq
      const recordText = JSON.stringify({ trace: planInfo.trace, gaps: planInfo.gaps, current_step: planInfo.plan.header.current_step }, null, 2).slice(0, 60000)
      const snapshotText = buildReportSnapshotText(events, basisSeq).slice(0, 140000)
      await writeFile(join(OUT, 'report-record.json'), recordText, 'utf8')
      await writeFile(join(OUT, 'report-snapshot.txt'), snapshotText, 'utf8')
      await writeFile(join(OUT, 'report-prompt.txt'), buildReportPrompt({
        sessionId, basisSeq, recordText, snapshotText,
        previousPanelFields: Object.fromEntries(Object.entries(baseline).filter(([k]) => ['incident_env', 'incident_timeline', 'failure_process', 'upstream_timeline'].includes(k))),
      }), 'utf8')
    }
    console.log(JSON.stringify(result, null, 2))
  } finally {
    await rm(tmp, { recursive: true, force: true })
  }
}
main().catch((err) => { console.error(err); process.exit(1) })

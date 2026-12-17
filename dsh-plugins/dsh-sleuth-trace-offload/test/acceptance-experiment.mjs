#!/usr/bin/env node
// Fixed-sample acceptance experiment for issue #794 design (deterministic, no live LLM).
// It checks trace materialization, crash recovery, gaps, duplicates, late facts,
// panel projection, report structure/staleness and measures main-agent note overhead.
import assert from 'node:assert/strict'
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { buildPlan, extractRawNotes } from '../lib/collector.js'
import { runStore, runReportLint, runPython } from '../lib/store.js'
import { TRACE_NOTE_TOOL } from '../lib/index.js'
const REPO = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..')

const user = (seq, ts, text) => ({ seq, time: ts, type: 'user/message', data: { message: { role: 'user', content: [{ type: 'text', text }] } } })
const noteEvent = (seq, ts, id, notes, extraTool = false) => {
  const content = [{ type: 'tool-call', id, name: 'trace_note', arguments: JSON.stringify({ notes }) }]
  if (extraTool) content.push({ type: 'tool-call', id: `${id}-read`, name: 'read', arguments: { path: 'knowledge/x.yaml' } })
  return { seq, time: ts, type: 'assistant/message', data: { message: { role: 'assistant', content } } }
}
const noteReceipt = (seq, ts, id) => ({
  seq, time: ts, type: 'tool/result',
  data: { message: { role: 'tool', source: { kind: 'tool', callId: id }, toolCallId: id, content: [{ type: 'text', text: '已记录 1 条判断' }], isError: false } },
})
const withNoteReceipts = (events) => {
  const have = new Set()
  for (const ev of events) {
    if (ev.type !== 'tool/result') continue
    const msg = (ev.data && ev.data.message) || ev.data || {}
    const id = String(msg.toolCallId || msg.callId || (msg.source && msg.source.callId) || '')
    if (id) have.add(id)
  }
  const out = []
  for (const ev of events) {
    out.push(ev)
    if (ev.type === 'assistant/message') {
      for (const b of (ev.data && ev.data.message && ev.data.message.content) || []) {
        if (b && b.type === 'tool-call' && b.name === 'trace_note' && b.id && !have.has(String(b.id))) {
          have.add(String(b.id))
          out.push(noteReceipt(ev.seq, ev.time, String(b.id)))
        }
      }
    } else if (ev.type === 'tool/call') {
      const d = ev.data || {}
      const id = String(d.callId || d.id || '')
      if (String(d.name || '') === 'trace_note' && id && !have.has(id)) {
        have.add(id)
        out.push(noteReceipt(ev.seq, ev.time, id))
      }
    }
  }
  return out
}
const triage = (scope = 'quick') => ({ step: 1, action: 'triage', output: '开始排查', reason: '判域和方向', routed: ['inference/vllm-ascend'], scope })
const hit = (extra = {}) => ({ step: 3, action: 'hit', case: 'DEMO-CASE-1', output: '先改端口', reason: '端口越界，占用已排除', summary: '实验结论摘要', ...extra })
const reportJson = {
  report_md: `## 0 基本信息
最后更新：2026-12-15
${'x'.repeat(120)}

## 1 TL;DR
${'先给结论和下一步动作，再列出关键证据。'.repeat(2)}

## 2 背景与现场材料
背景${'x'.repeat(90)}

## 3 证据链
\`\`\`bash
grep -n error x.log
\`\`\`
证据${'x'.repeat(160)}

## 5 机制图
\`\`\`mermaid
flowchart TD
  A["问题"] --> B["结论"]
  classDef prob fill:#FEE2E2,stroke:#DC2626,color:#7F1D1D
  classDef evid fill:#E0F2FE,stroke:#0284C7,color:#075985
  classDef concl fill:#DCFCE7,stroke:#16A34A,color:#14532D
  class A prob
  class B concl
\`\`\`
图注：问题到结论的因果顺序。

## 6 修复方案
修复${'x'.repeat(100)}

## 7 当前状态与下一步
状态${'x'.repeat(70)}

## 10 修订记录
初稿，依据初始判断记录生成。`, 
  panel_fields: { incident_env: 'A2', incident_timeline: [{ id: 'inc-1', what: '报错' }], failure_process: { axis: 'time', nodes: [] }, upstream_timeline: [] },
}
const schemaChars = JSON.stringify(TRACE_NOTE_TOOL.parameters).length

function metrics(name, events, info) {
  const raw = extractRawNotes(events)
  const callIds = new Set(raw.map((x) => x.id))
  let bundled = 0
  for (const ev of events) {
    if (ev.type !== 'assistant/message') continue
    const blocks = ev.data?.message?.content || []
    const hasNote = blocks.some((b) => b.type === 'tool-call' && b.name === 'trace_note')
    const hasOther = blocks.some((b) => b.type === 'tool-call' && b.name !== 'trace_note')
    if (hasNote && hasOther) bundled += 1
  }
  const noteChars = raw.reduce((n, x) => n + JSON.stringify(x.rawArgs || {}).length, 0)
  return {
    scenario: name, notes: info.notes.length, rejected: info.rejected.length, gaps: info.gaps.length,
    toolCalls: callIds.size, bundledCalls: bundled, extraRoundCandidates: callIds.size - bundled,
    noteChars, schemaChars,
  }
}

async function main() {
  const rows = []
  const results = []
  const tmp = await mkdtemp(join(tmpdir(), 'trace-offload-exp-'))
  const root = join(tmp, 'repo'); await mkdir(join(root, 'traces'), { recursive: true })
  try {
    // S1 quick path: no report requested, exact step, no fabricated events.
    {
      const events = withNoteReceipts([user(1, 1000, '快路问题'), noteEvent(2, 1100, 'q1', [triage('quick')], true), noteEvent(3, 1200, 'q2', [hit()])])
      const info = buildPlan({ sessionId: 'session-exp-quick', events, options: { nowMs: 1300 } })
      const res = await runStore({ root, plan: info.plan })
      assert.ok(res.ok)
      assert.equal(res.report_requested, false)
      assert.equal(res.current_step, 3)
      assert.ok(!/action: feedback/.test(await readFile(res.path, 'utf8')))
      rows.push(metrics('quick-path', events, info))
      results.push({ scenario: 'quick-path', ok: true, filename: res.filename })
    }
    // S2 full path + feedback step regression + report + report staleness.
    {
      const events = withNoteReceipts([user(1, 2000, '全路问题'), noteEvent(2, 2100, 'f1', [triage('full')]), noteEvent(3, 2200, 'f2', [hit({ report: true, transition: { to: 'resolved', kind: 'root_cause', severity: 'benign', fix_emitted: true, stop_reason: 'resolved_confirmed' } })]), noteEvent(4, 2300, 'f3', [{ step: 4, action: 'feedback', case: 'DEMO-CASE-1', outcome: 'not_resolved', output: '按建议改后仍复现', reason: '相同报错仍出现' }])])
      const info = buildPlan({ sessionId: 'session-exp-full', events, options: { nowMs: 2400 } })
      const res = await runStore({ root, plan: info.plan })
      assert.ok(res.ok); assert.equal(res.current_step, 4); assert.equal(res.scope, 'full'); assert.equal(res.report_requested, true)
      const reportPath = join(root, 'traces', res.filename.replace('.yaml', '.report.md'))
      await writeFile(reportPath, reportJson.report_md, 'utf8')
      const lint = await runReportLint({ root: REPO, reportPath, tracePath: res.path })
      assert.equal(lint.ok, true, lint.output)
      const rep = await runStore({ root, command: 'apply-report', plan: { harness_session: 'session-exp-full', filename: res.filename, report_update: { report_file: res.filename.replace('.yaml', '.report.md'), panel_fields: reportJson.panel_fields, basis_seq: 4, basis_version: 'v4', report_event_id: 'exp-report-1' } } })
      assert.ok(rep.ok); assert.equal(rep.report_status, 'ok')
      const later = buildPlan({ sessionId: 'session-exp-full', events: withNoteReceipts([...events, noteEvent(5, 2500, 'f4', [{ step: 4, action: 'feedback', case: 'DEMO-CASE-1', outcome: 'partial', output: '部分缓解', reason: '补充反馈' }])]), options: { nowMs: 2600 } })
      const stale = await runStore({ root, plan: later.plan })
      assert.equal(stale.report_status, 'stale')
      rows.push(metrics('full-path-feedback-report', events, info))
      results.push({ scenario: 'full-path-feedback-report', ok: true, report_lint: 'pass', stale_after_new_record: true })
    }
    // S3 missing judgment -> visible gap, not synthesized event.
    {
      const events = withNoteReceipts([user(1, 3000, '漏写判断'), noteEvent(2, 3100, 'm1', [triage('quick')]), noteEvent(3, 3200, 'm2', [{ step: 4, action: 'feedback', case: 'DEMO-CASE-1', outcome: 'not_resolved', output: '没解决', reason: '复现' }])])
      const info = buildPlan({ sessionId: 'session-exp-gap', events, options: { nowMs: 3300 } })
      assert.ok(info.gaps.some((g) => g.kind === 'feedback_without_preceding_judgment'))
      assert.equal(info.plan.header.trace.filter((e) => e.action === 'hit').length, 0)
      rows.push(metrics('missing-judgment-gap', events, info))
      results.push({ scenario: 'missing-judgment-gap', ok: true, gaps: info.gaps })
    }
    // S4 crash/restart: apply once after note, then re-apply same session with fresh objects; note appears once.
    {
      const events = withNoteReceipts([user(1, 4000, '崩溃恢复'), noteEvent(2, 4100, 'c1', [triage('full')]), noteEvent(3, 4200, 'c2', [hit({ report: true })])])
      const p1 = buildPlan({ sessionId: 'session-exp-crash', events, options: { nowMs: 4300 } })
      const r1 = await runStore({ root, plan: p1.plan })
      const p2 = buildPlan({ sessionId: 'session-exp-crash', events, options: { nowMs: 4400 } })
      const r2 = await runStore({ root, plan: p2.plan })
      assert.ok(r1.ok && r2.ok)
      const txt = await readFile(r2.path, 'utf8')
      assert.equal((txt.match(/action: hit/g) || []).length, 1)
      assert.equal((txt.match(/offload_applied_notes:/g) || []).length, 1)
      rows.push(metrics('crash-restart', events, p2))
      results.push({ scenario: 'crash-restart', ok: true, hit_events: 1 })
    }
    // S5 duplicate/replay vs independent same content.
    {
      const one = triage('quick')
      const events = withNoteReceipts([noteEvent(1, 5000, 'dup', [one]), { seq: 2, time: 5100, type: 'tool/call', data: { callId: 'dup', name: 'trace_note', arguments: { notes: [one] } } }, noteEvent(3, 5200, 'other', [one])])
      const info = buildPlan({ sessionId: 'session-exp-dup', events })
      assert.equal(info.notes.length, 2)
      rows.push(metrics('duplicate-vs-independent', events, info))
      results.push({ scenario: 'duplicate-vs-independent', ok: true, notes: 2 })
    }
    // S6 late fact does not rewrite judgment rows.
    {
      const events = withNoteReceipts([user(1, 6000, '迟到事实'), noteEvent(2, 6100, 'l1', [triage('quick')]), noteEvent(3, 6200, 'l2', [hit()])])
      const p1 = buildPlan({ sessionId: 'session-exp-late', events, options: { nowMs: 6300 } })
      const beforeHit = JSON.stringify(p1.plan.header.trace.find((e) => e.action === 'hit'))
      const withLate = [...events, { seq: 4, time: 6400, type: 'tool/result', data: { message: { role: 'tool', content: [{ type: 'text', text: 'late result' }] } } }]
      const p2 = buildPlan({ sessionId: 'session-exp-late', events: withLate, options: { nowMs: 6500 } })
      assert.equal(beforeHit, JSON.stringify(p2.plan.header.trace.find((e) => e.action === 'hit')))
      rows.push(metrics('late-fact', events, p2))
      results.push({ scenario: 'late-fact', ok: true, judgment_unchanged: true })
    }
    // S7 two sessions concurrently + same session concurrent replay.
    {
      const eventsA = withNoteReceipts([user(1, 7000, 'A'), noteEvent(2, 7100, 'a1', [triage('quick')])])
      const eventsB = withNoteReceipts([user(1, 7200, 'B'), noteEvent(2, 7300, 'b1', [triage('quick')])])
      const pa = buildPlan({ sessionId: 'session-exp-conc-a', events: eventsA })
      const pb = buildPlan({ sessionId: 'session-exp-conc-b', events: eventsB })
      const outs = await Promise.all([runStore({ root, plan: pa.plan }), runStore({ root, plan: pb.plan }), runStore({ root, plan: pa.plan })])
      assert.ok(outs.every((r) => r.ok))
      assert.notEqual(outs[0].filename, outs[1].filename)
      results.push({ scenario: 'two-sessions-concurrent', ok: true, files: [outs[0].filename, outs[1].filename] })
    }
    // S8 panel projection check (status bar data + timeline layers).
    {
      const { stdout } = await runPython([join(REPO, 'dsh-plugins/dsh-sleuth-copilot/lib/copilot_state.py'), '--root', REPO, '--traces', join(root, 'traces'), '--session', 'session-exp-full'], { maxBuffer: 4 * 1024 * 1024 })
      const st = JSON.parse(stdout)
      assert.equal(st.ok, true)
      assert.ok(st.bound && st.bound.summary)
      assert.equal(st.bound.extra.currentStep, 4)
      const { stdout: tlOut } = await runPython([join(REPO, 'dsh-plugins/dsh-sleuth-copilot/lib/copilot_state.py'), '--root', REPO, '--traces', join(root, 'traces'), '--timeline', st.bound.file], { maxBuffer: 4 * 1024 * 1024 })
      const tl = JSON.parse(tlOut)
      assert.equal(tl.ok, true)
      assert.equal(tl.incidentEnv, 'A2')
      results.push({ scenario: 'panel-projection', ok: true, summary_present: true, timeline_layers_present: true })
    }
    results.push({ scenario: 'report-structure-lint', ok: true, lint: 'pass' })
    const totalNotes = rows.reduce((n, r) => n + r.notes, 0)
    const totalCalls = rows.reduce((n, r) => n + r.toolCalls, 0)
    const totalChars = rows.reduce((n, r) => n + r.noteChars, 0)
    console.log(JSON.stringify({ ok: true, schemaChars, totals: { scenarios: rows.length, notes: totalNotes, noteToolCalls: totalCalls, noteChars: totalChars }, rows, results }, null, 2))
  } finally {
    await rm(tmp, { recursive: true, force: true })
  }
}

main().catch((err) => { console.error(err); process.exit(1) })

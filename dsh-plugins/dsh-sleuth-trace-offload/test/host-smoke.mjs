#!/usr/bin/env node
// Deterministic acceptance-level tests for dsh-sleuth-trace-offload v2.
import assert from 'node:assert/strict'
import { cp, mkdir, mkdtemp, readdir, readFile, rm, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  buildPlan as rawBuildPlan, extractRawNotes, validateNote, buildReportSnapshotText, isValidReportFile,
} from '../lib/collector.js'
import { runStore, runTraceTransition, pythonEnv, runPython } from '../lib/store.js'
import { buildReportPrompt, extractJsonObject, validateReportPayload } from '../lib/report.js'
import { apply, TRACE_NOTE_TOOL } from '../lib/index.js'
import { normalizeConfig } from '../lib/core.js'
import { buildMainBypassContext, checkTraceWriteToolGuard, looksLikeDiagnoseEvent } from '../lib/sleuth-contract.js'
const REPO = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..')

let passed = 0
async function test(name, fn) {
  await fn()
  passed += 1
  console.log(`ok - ${name}`)
}

function tc(id, notes) { return { type: 'tool-call', id, name: 'trace_note', arguments: JSON.stringify({ notes }) } }
function assistant(seq, ts, id, notes) {
  return { seq, time: ts, type: 'assistant/message', data: { message: { role: 'assistant', content: [tc(id, notes)] } } }
}
function user(seq, ts, text) {
  return { seq, time: ts, type: 'user/message', data: { message: { role: 'user', content: [{ type: 'text', text }] } } }
}
function noteReceipt(seq, ts, id, text = '已记录 1 条判断', isError = false) {
  return {
    seq, time: ts, type: 'tool/result',
    data: {
      message: {
        role: 'tool',
        source: { kind: 'tool', callId: id },
        toolCallId: id,
        content: [{ type: 'text', text }],
        isError,
      },
    },
  }
}
function traceNoteCallsIn(ev) {
  if (!ev || typeof ev !== 'object') return []
  if (ev.type === 'assistant/message' || ev.type === 'message') {
    const msg = ev.data && ev.data.message && typeof ev.data.message === 'object' ? ev.data.message : ev.data
    const content = msg && Array.isArray(msg.content) ? msg.content : []
    return content
      .filter((b) => b && typeof b === 'object' && ['tool-call', 'tool_use', 'toolCall'].includes(b.type)
        && String(b.name || b.toolName || '') === 'trace_note')
      .map((b) => ({ id: String(b.id || b.callId || ''), seq: ev.seq, ts: ev.time }))
      .filter((c) => c.id)
  }
  if (ev.type === 'tool/call') {
    const data = ev.data && typeof ev.data === 'object' ? ev.data : {}
    if (String(data.name || data.toolName || '') !== 'trace_note') return []
    return [{ id: String(data.callId || data.id || ''), seq: ev.seq, ts: ev.time }].filter((c) => c.id)
  }
  return []
}
function withNoteReceipts(events) {
  const have = new Set()
  for (const ev of events || []) {
    if (ev && ev.type === 'tool/result') {
      const msg = (ev.data && ev.data.message) || ev.data || {}
      const id = String(msg.toolCallId || msg.callId || (msg.source && msg.source.callId) || '')
      if (id) have.add(id)
    }
  }
  const out = []
  for (const ev of events || []) {
    out.push(ev)
    for (const call of traceNoteCallsIn(ev)) {
      if (have.has(call.id)) continue
      have.add(call.id)
      out.push(noteReceipt(call.seq, call.ts, call.id))
    }
  }
  return out
}
function buildPlan(input) {
  return rawBuildPlan({ ...input, events: withNoteReceipts(input.events) })
}
const HIT = {
  step: 3, action: 'hit', case: 'DEMO-CASE-1', output: '先改端口',
  reason: '端口越界；占用已排除', summary: '最终摘要',
  transition: { to: 'resolved', kind: 'root_cause', severity: 'benign', fix_emitted: true, stop_reason: 'resolved_confirmed' },
  report: true,
}

async function makeRoot() {
  const root = await mkdtemp(join(tmpdir(), 'trace-offload-v2-'))
  await mkdir(join(root, 'traces'), { recursive: true })
  await mkdir(join(root, '.local'), { recursive: true })
  await writeFile(join(root, '.local', 'settings.json'), JSON.stringify({ trace_offload: { enabled: true } }), 'utf8')
  return root
}

async function main() {
  await test('note validation rejects malformed notes and accepts valid multi-note calls', async () => {
    const good = validateNote({ step: 3, action: 'hit', case: 'DEMO-1', output: 'o', reason: 'r' })
    assert.equal(good.ok, true)
    const bad = validateNote({ step: 9, action: 'nope', output: '', reason: '' })
    assert.equal(bad.ok, false)
    assert.ok(bad.errors.length >= 3)
    assert.equal(validateNote({ step: 2, action: 'feedback', output: 'o', reason: 'r', outcome: 'bad' }).ok, false)
    const used = validateNote({
      step: 4, action: 'run_check', output: 'o', reason: 'r',
      cases_used: [{ id: 'DEMO-1', compat_state: 'mismatch', used_fields: ['source_ref', 'quickly_check'] }],
    })
    assert.equal(used.ok, true)
    assert.equal(validateNote({
      step: 4, action: 'run_check', output: 'o', reason: 'r',
      cases_used: [{ id: 'DEMO-1', compat_state: 'bad' }],
    }).ok, false)
    assert.equal(validateNote({
      step: 4, action: 'run_check', output: 'o', reason: 'r',
      cases_used: [{ id: 'DEMO-1', compat_state: 'match', used_fields: [1] }],
    }).ok, false)
    assert.equal(validateNote({
      step: 4, action: 'run_check', output: 'o', reason: 'r',
      cases_used: [{ id: 'DEMO-1', compat_state: 'mismatch' }],
    }).ok, false)
    assert.equal(validateNote({
      step: 4, action: 'run_check', output: 'o', reason: 'r',
      cases_used: [{ id: 'DEMO-1', compat_state: 'mismatch', used_fields: [] }],
    }).ok, false)
    const res = await TRACE_NOTE_TOOL.execute({ notes: [{ ...HIT, transition: undefined, report: undefined }] })
    assert.equal(res.ok, true)
    const badRes = await TRACE_NOTE_TOOL.execute({ notes: [{ step: 0, action: 'hit', output: 'o', reason: 'r' }] })
    assert.equal(badRes.ok, false)
    assert.match(badRes.message, /被拒绝/)
  })

  await test('cases_used note reaches the trace top level through the store', async () => {
    const events = [
      user(1, 1000, '版本不匹配的案例'),
      assistant(2, 1100, 'n1', [{
        step: 4, action: 'run_check', output: '版本不匹配，当线索', reason: 'compat mismatch',
        cases_used: [{ id: 'DEMO-1', compat_state: 'mismatch', used_fields: ['source_ref', 'quickly_check'] }],
      }]),
      assistant(3, 1200, 'n2', [{
        step: 6, action: 'report', output: '收尾', reason: '补记录',
        cases_used: [{ id: 'DEMO-1', compat_state: 'mismatch', used_fields: ['source_ref'] }],
      }]),
    ]
    const info = buildPlan({ sessionId: 'session-cases', events, options: { nowMs: 1300 } })
    assert.deepEqual(info.plan.notes[0].args.cases_used, [{
      id: 'DEMO-1', compat_state: 'mismatch', used_fields: ['source_ref', 'quickly_check'],
    }])
    const root = await makeRoot()
    try {
      const applied = await runStore({ root, plan: info.plan })
      assert.ok(applied.ok, JSON.stringify(applied))
      const { stdout: casesUsedOut } = await runPython([
        '-c',
        'import sys,yaml,json; d=yaml.safe_load(open(sys.argv[1],encoding="utf-8")); print(json.dumps(d.get("cases_used"), ensure_ascii=False))',
        applied.path,
      ])
      assert.deepEqual(JSON.parse(casesUsedOut), [
        { id: 'DEMO-1', compat_state: 'mismatch', used_fields: ['source_ref'] },
      ])
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  await test('collector builds notes, exact steps, default evidence and gaps', async () => {
    const events = [
      user(1, 1796780186000, 'HCCL 报端口越界'),
      { seq: 2, time: 1796780186100, type: 'tool/call', data: { callId: 'r1', name: 'read', arguments: { path: 'knowledge/x.yaml' } } },
      assistant(3, 1796780187000, 'n1', [{ step: 1, action: 'triage', output: '先查', reason: '端口越界', routed: ['inference/vllm-ascend'], scope: 'full' }]),
      { seq: 4, time: 1796780188000, type: 'tool/result', data: { message: { role: 'tool', content: [{ type: 'text', text: 'case evidence' }] } } },
      assistant(5, 1796780189000, 'n2', [{ ...HIT, evidence_refs: ['r1', 'missing-command'] }]),
      assistant(6, 1796780190000, 'n3', [{ step: 4, action: 'feedback', case: 'DEMO-CASE-1', outcome: 'not_resolved', output: '还是报错', reason: '复现' }]),
    ]
    const info = buildPlan({ sessionId: 'session-abc12345', events, options: { nowMs: 1796780191000 } })
    assert.equal(info.notes.length, 3)
    assert.equal(info.plan.header.current_step, 4)
    assert.equal(info.plan.header.trace.find((e) => e.action === 'hit').step, 3)
    assert.equal(info.plan.header.trace.find((e) => e.action === 'feedback').step, 4)
    assert.ok(info.plan.header.trace.find((e) => e.action === 'hit').evidence.event_seqs.includes(4))
    assert.ok(info.gaps.some((g) => g.kind === 'unresolved_evidence_ref' && g.ref === 'missing-command'))
    assert.match(buildReportSnapshotText(events, 6), /case evidence/)
  })

  await test('schema and prompt carry the five-block summary rule and report notice', async () => {
    const noteProps = TRACE_NOTE_TOOL.parameters.properties.notes.items.properties
    assert.match(noteProps.summary.description, /600 字/)
    assert.match(noteProps.summary.description, /第一句/)
    assert.match(noteProps.transition.properties.summary.description, /兜底/)
    assert.match(noteProps.report_file.description, /traces\/<单文件名>\.report\.md/)
    const full = buildMainBypassContext('full')
    assert.match(full, /五块写，合计不超过 600 字/)
    assert.match(full, /transition\.summary 只是旧入口的兜底/)
    assert.match(full, /报告在后台生成，完成后在 Ascend Sleuth 面板查看/)
    assert.doesNotMatch(buildMainBypassContext('off'), /报告在后台生成/)
  })

  await test('new and revised report prompts carry evidence and the same risk and version constraints', async () => {
    const input = {
      sessionId: 'report-example', basisSeq: 8,
      recordText: '{"trace":[{"step":4,"output":"测试记录"}]}',
      snapshotText: '测试原文',
    }
    for (const previousReportText of ['', '上轮报告示例']) {
      const prompt = buildReportPrompt({ ...input, previousReportText })
      const instructions = prompt.split(input.recordText)[0]
      assert.ok(prompt.includes(input.recordText) && prompt.includes(input.snapshotText))
      assert.match(instructions, /直接写实验条件.*不要沿用.*实验组号.*不能按编号猜/)
      assert.equal(prompt.includes('上轮报告示例'), Boolean(previousReportText))
      for (const marker of [
        '## 1 TL;DR', 'compat_state', 'mismatch', 'unknown', 'case_fix_suppressed:',
        'data-loss-risk', '先停训练、保留现场、通知 owner',
      ]) {
        assert.ok(instructions.includes(marker), marker)
      }
    }
  })

  await test('malformed note calls are rejected and never enter trace', async () => {
    const info = buildPlan({
      sessionId: 'session-bad', events: [
        assistant(1, 1000, 'bad', [{ step: 7, action: 'hit', output: 'x', reason: 'y' }]),
      ],
    })
    assert.equal(info.notes.length, 0)
    assert.equal(info.rejected.length, 1)
    assert.equal(info.plan.header.trace.length, 0)
  })

  await test('same call id replay dedupes; independent identical notes both survive', async () => {
    const n = { step: 1, action: 'triage', output: 'o', reason: 'r', routed: [], scope: 'quick' }
    const events = [
      assistant(1, 1000, 'same', [n]),
      { seq: 2, time: 1100, type: 'tool/call', data: { callId: 'same', name: 'trace_note', arguments: { notes: [n] } } },
      assistant(3, 1200, 'other', [n]),
    ]
    const info = buildPlan({ sessionId: 'session-dup', events })
    assert.equal(info.notes.length, 2)
    assert.deepEqual(new Set(info.notes.map((x) => x.id)), new Set(['same:0', 'other:0']))
  })

  await test('rejected trace_note call is skipped as a whole and resending keeps one copy', async () => {
    const validA = { step: 1, action: 'triage', output: '先查端口', reason: '报错签名', routed: ['inference/vllm-ascend'], scope: 'full' }
    const validB = { step: 2, action: 'load_index', output: '读索引', reason: '找候选', considered_candidates: ['a', 'b'] }
    const rejectedCall = assistant(1, 1000, 'call-bad', [validA, validB])
    const rejectedResult = noteReceipt(2, 1010, 'call-bad', 'trace_note 被拒绝：notes[1]: reference_lookup 必填 purpose', false)
    const resent = assistant(3, 1100, 'call-good', [validA, validB])
    const okResult = noteReceipt(4, 1110, 'call-good')
    const info = rawBuildPlan({ sessionId: 'session-reject', events: [rejectedCall, rejectedResult, resent, okResult] })
    assert.equal(info.notes.length, 2)
    assert.deepEqual(new Set(info.notes.map((x) => x.id)), new Set(['call-good:0', 'call-good:1']))
    assert.equal(info.plan.header.trace.length, 2)
    assert.equal(info.rejected.length, 0, 'a rejected call is skipped by receipt, not validated per note')

    // 手工回退或 host 抛错（isError）同样视为整条拒绝。
    for (const text of ['本会话已退回手工 trace，trace_note 未记录；请按手工 trace 路径维护', '{"ok":false,"message":"trace_note 被拒绝：bad"}']) {
      const other = rawBuildPlan({
        sessionId: 'session-reject-2',
        events: [assistant(1, 1000, 'call-x', [validA]), noteReceipt(2, 1010, 'call-x', text)],
      })
      assert.equal(other.notes.length, 0, text)
    }
    const isError = rawBuildPlan({
      sessionId: 'session-reject-3',
      events: [assistant(1, 1000, 'call-y', [validA]), noteReceipt(2, 1010, 'call-y', 'host error', true)],
    })
    assert.equal(isError.notes.length, 0)
  })

  await test('trace_note call waits for its tool/result before entering trace', async () => {
    const note = { step: 1, action: 'triage', output: '先查端口', reason: '报错签名', routed: [], scope: 'full' }
    const call = assistant(1, 1000, 'pending-1', [note])
    const before = rawBuildPlan({ sessionId: 'session-pending', events: [call] })
    assert.equal(before.notes.length, 0, 'no result yet must stay pending')
    assert.equal(before.plan.header.trace.length, 0)
    const after = rawBuildPlan({ sessionId: 'session-pending', events: [call, noteReceipt(2, 1010, 'pending-1')] })
    assert.equal(after.notes.length, 1)
    assert.equal(after.plan.header.trace[0].note_id, 'pending-1:0')
  })

  await test('trace_note call without receipt enters trace once its turn has ended, with a gap', async () => {
    const note = { step: 1, action: 'triage', output: '先查端口', reason: '报错签名', routed: [], scope: 'full' }
    const call = assistant(1, 2000, 'lost-1', [note])
    const ended = rawBuildPlan({
      sessionId: 'session-lost-receipt',
      events: [call, { seq: 2, time: 2010, type: 'turn/end', data: { turn: 1 } }],
    })
    assert.equal(ended.notes.length, 1, 'turn/end closes the wait window for a missing receipt')
    assert.equal(ended.plan.header.trace[0].action, 'triage')
    assert.equal(ended.plan.header.trace[0].note_id, 'lost-1:0')
    assert.equal(ended.plan.header.trace[0].source, 'trace_note')
    assert.ok(ended.gaps.some((g) => g.kind === 'missing_note_receipt'
      && g.note_id === 'lost-1:0' && g.seq === 1 && g.step === 1), JSON.stringify(ended.gaps))
    // A later turn/start is also evidence the call's turn is over (a killed process may never
    // persist its turn/end).
    const restarted = rawBuildPlan({
      sessionId: 'session-lost-receipt',
      events: [call, { seq: 2, time: 2010, type: 'turn/start', data: { turn: 2 } }],
    })
    assert.equal(restarted.notes.length, 1)
    assert.ok(restarted.gaps.some((g) => g.kind === 'missing_note_receipt'))
    // Without any later turn boundary the call stays pending; a later receipt still decides it.
    assert.equal(rawBuildPlan({ sessionId: 'session-lost-receipt', events: [call] }).notes.length, 0)
    const received = rawBuildPlan({
      sessionId: 'session-lost-receipt',
      events: [call, { seq: 2, time: 2010, type: 'turn/end', data: {} }, noteReceipt(3, 2020, 'lost-1', 'trace_note 被拒绝：bad')],
    })
    assert.equal(received.notes.length, 0, 'a real rejection receipt still wins over receipt-lost')
    assert.equal(received.gaps.some((g) => g.kind === 'missing_note_receipt'), false)
  })

  await test('receipt-lost resume call is dropped and no longer defers the session', async () => {
    const oldTrace = 'old-trace.yaml'
    const resumeNote = { step: 2, action: 'resume', output: '续接旧 trace', reason: '读旧 trace', scope: 'full', resume_from: oldTrace }
    const call = assistant(1, 2500, 'resume-lost', [resumeNote])
    const ended = rawBuildPlan({
      sessionId: 'session-resume-lost',
      events: [call, { seq: 2, time: 2510, type: 'turn/end', data: { turn: 1 } }],
    })
    assert.equal(ended.notes.length, 0, 'an unconfirmed resume target must not be resumed')
    assert.equal(ended.plan.resume_from, undefined)
    assert.equal(ended.deferredResume, false, 'an orphaned resume call must not block later writes')
    assert.equal(ended.plan.header.trace.length, 0)
    assert.equal(ended.facts.length, 0, 'no empty shell trace is produced for this event slice')
    assert.ok(ended.gaps.some((g) => g.kind === 'missing_note_receipt'
      && g.note_id === 'resume-lost:0' && g.step === 2), JSON.stringify(ended.gaps))
    // A later ordinary judgment is written; the conversation continues as a new trace.
    const recovered = rawBuildPlan({
      sessionId: 'session-resume-lost',
      events: [
        call,
        { seq: 2, time: 2510, type: 'turn/end', data: { turn: 1 } },
        { seq: 3, time: 2600, type: 'user/message', data: { message: { role: 'user', content: [{ type: 'text', text: '继续排' }] } } },
        assistant(4, 2700, 'normal-2', [{ step: 1, action: 'triage', output: '按新单继续', reason: 'resume 未确认', routed: [], scope: 'full' }]),
        noteReceipt(5, 2710, 'normal-2'),
      ],
    })
    assert.equal(recovered.deferredResume, false)
    assert.equal(recovered.notes.length, 1)
    assert.equal(recovered.plan.resume_from, undefined)
    assert.equal('deferred_resume' in recovered.plan, false)
    assert.equal(recovered.plan.header.trace.find((e) => e.note_id === 'normal-2:0').action, 'triage')
  })

  await test('invalid report_file is stripped from a valid note and recorded as a gap', async () => {
    const note = { step: 3, action: 'hit', case: 'DEMO-1', output: '修法', reason: '证据', summary: '摘要' }
    const events = [
      assistant(1, 1000, 'rf', [{ ...note, report_file: 'traces/x.yaml' }, { ...note, report_file: 'traces/ok.report.md' }]),
    ]
    const info = buildPlan({ sessionId: 'session-rf', events })
    assert.equal(info.notes.length, 2, 'invalid report_file must not reject the judgment')
    const trace = info.plan.header.trace
    assert.equal('report_file' in trace.find((e) => e.note_id === 'rf:0'), false)
    assert.equal(trace.find((e) => e.note_id === 'rf:1').report_file, 'traces/ok.report.md')
    assert.ok(info.gaps.some((g) => g.kind === 'invalid_report_file' && g.note_id === 'rf:0' && g.ref === 'traces/x.yaml'))
    assert.equal(info.plan.notes[0].args.report_file, undefined)
    assert.equal(isValidReportFile('traces/ok.report.md'), true)
    assert.equal(isValidReportFile('traces/x.yaml'), false)
    assert.equal(isValidReportFile('/tmp/x.report.md'), false)
    assert.equal(isValidReportFile('traces/sub/x.report.md'), false)
    assert.equal(isValidReportFile('traces/../x.report.md'), false)
    assert.equal(isValidReportFile('traces/.x.report.md'), false)
    assert.equal(isValidReportFile('traces/a\nb.report.md'), false)
    assert.equal(isValidReportFile('traces/a\u0000b.report.md'), false)
  })

  await test('pending or rejected resume note defers the flush until its target is confirmed', async () => {
    const oldTrace = 'old-trace.yaml'
    const resumeNote = { step: 2, action: 'resume', output: '续接旧 trace', reason: '读旧 trace', scope: 'full', resume_from: oldTrace }
    const call = assistant(1, 1000, 'resume-call', [resumeNote])
    const readResult = { seq: 2, time: 1010, type: 'tool/result', data: { message: { role: 'tool', toolCallId: 'read-1', content: [{ type: 'text', text: 'evidence' }] } } }
    const pending = rawBuildPlan({ sessionId: 'session-resume-pending', events: [call, readResult] })
    assert.equal(pending.notes.length, 0)
    assert.equal(pending.plan.resume_from, undefined)
    assert.equal(pending.deferredResume, true, 'resume target must not be lost to a pending receipt window')
    const ready = rawBuildPlan({ sessionId: 'session-resume-pending', events: [call, noteReceipt(2, 1010, 'resume-call')] })
    assert.equal(ready.deferredResume, false)
    assert.equal(ready.plan.resume_from, oldTrace)
    const rejected = rawBuildPlan({
      sessionId: 'session-resume-rejected',
      events: [assistant(1, 1000, 'resume-bad', [resumeNote]), noteReceipt(2, 1010, 'resume-bad', 'trace_note 被拒绝：bad')],
    })
    assert.equal(rejected.notes.length, 0)
    assert.equal(rejected.deferredResume, true, 'a rejected resume call may be resent; do not create a new trace first')
    const recovered = rawBuildPlan({
      sessionId: 'session-resume-rejected',
      events: [
        assistant(1, 1000, 'resume-bad', [resumeNote]),
        noteReceipt(2, 1010, 'resume-bad', 'trace_note 被拒绝：bad'),
        assistant(3, 1200, 'normal-1', [{ step: 1, action: 'triage', output: '按新单继续', reason: 'resume 调用未成功', routed: [], scope: 'full' }]),
        noteReceipt(4, 1210, 'normal-1'),
      ],
    })
    assert.equal(recovered.deferredResume, false, 'later accepted notes must release the rejected-resume latch')
    assert.equal(recovered.notes.length, 1)
    assert.equal(recovered.plan.resume_from, undefined)
    assert.equal('deferred_resume' in recovered.plan, false)
    const root = await makeRoot()
    try {
      const applied = await runStore({ root, plan: recovered.plan })
      assert.ok(applied.ok, JSON.stringify(applied))
      assert.match(await readFile(applied.path, 'utf8'), /action: triage/)
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  await test('feedback returning to step 4 stays 4 and late facts do not rewrite judgment rows', async () => {
    const base = [
      user(1, 1000, '问题'),
      { seq: 2, time: 1050, type: 'tool/call', data: { callId: 'c1', name: 'read', arguments: { path: 'x.log' } } },
      assistant(3, 1100, 'n1', [{ step: 3, action: 'hit', case: 'DEMO-1', output: 'o', reason: 'r' }]),
      assistant(4, 1200, 'n2', [{ step: 4, action: 'feedback', case: 'DEMO-1', outcome: 'not_resolved', output: '没解决', reason: '复现' }]),
    ]
    const root = await makeRoot()
    try {
      const p1 = buildPlan({ sessionId: 'session-step', events: base, options: { nowMs: 1300 } })
      assert.equal(p1.plan.header.current_step, 4)
      const r1 = await runStore({ root, plan: p1.plan })
      assert.ok(r1.ok)
      const before = await readFile(r1.path, 'utf8')
      const hitBefore = buildPlan({ sessionId: 'session-step', events: base }).plan.header.trace.find((e) => e.action === 'hit')
      const late = [...base, { seq: 5, time: 1400, type: 'tool/result', data: { message: { role: 'tool', callId: 'c1', content: [{ type: 'text', text: 'late tool result' }] } } }]
      const p2 = buildPlan({ sessionId: 'session-step', events: late, options: { nowMs: 1500 } })
      const hitAfter = p2.plan.header.trace.find((e) => e.action === 'hit')
      assert.deepEqual(hitAfter, hitBefore)
      const r2 = await runStore({ root, plan: p2.plan })
      assert.ok(r2.ok)
      const after = await readFile(r2.path, 'utf8')
      const factsPath = join(root, 'traces', '.offload', r2.filename.replace(/\.yaml$/, '.facts.jsonl'))
      const factsText = await readFile(factsPath, 'utf8')
      assert.match(factsText, /late tool result/)
      assert.doesNotMatch(after, /late tool result/)
      assert.notEqual(after, before)
      assert.match(after, /current_step: 4/)
      assert.match(after, /facts_count: 5/)
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  await test('writer preserves panel workflow edits, marks report stale, and keeps old panel fields', async () => {
    const root = await makeRoot()
    try {
      const events = [
        assistant(1, 1000, 'n1', [{ step: 1, action: 'triage', output: 'o', reason: 'r', routed: [], scope: 'full' }]),
        assistant(2, 1100, 'n2', [HIT]),
      ]
      const info = buildPlan({ sessionId: 'session-panel', events, options: { nowMs: 1200 } })
      const r = await runStore({ root, plan: info.plan })
      assert.ok(r.ok)
      // Simulate panel write via yaml edit (same fields trace_transition touches).
      let text = await readFile(r.path, 'utf8')
      text = text.replace('status: resolved', 'status: resolved\nreports:\n- at: "2026-12-15T01:00:00"\n  source: field\n  result: from_report')
      await writeFile(r.path, text, 'utf8')
      const reportPlan = {
        harness_session: 'session-panel', filename: r.filename,
        report_update: {
          report_file: r.filename.replace('.yaml', '.report.md'),
          panel_fields: { incident_env: 'A2', incident_timeline: [{ id: 'inc-1', what: 'err' }], failure_process: { axis: 'time', nodes: [] }, upstream_timeline: [] },
          basis_seq: 2, basis_version: 'v2', report_event_id: 'report:2:x',
        },
      }
      const rep = await runStore({ root, command: 'apply-report', plan: reportPlan })
      assert.ok(rep.ok)
      const p2 = buildPlan({ sessionId: 'session-panel', events: [...events, assistant(3, 1300, 'n3', [{ step: 4, action: 'feedback', case: 'DEMO-CASE-1', outcome: 'partial', output: '部分缓解', reason: '新反馈' }])], options: { nowMs: 1400 } })
      const r3 = await runStore({ root, plan: p2.plan })
      assert.equal(r3.report_status, 'stale')
      const doc = await readFile(r.path, 'utf8')
      assert.match(doc, /reports:/)
      assert.match(doc, /incident_env: A2/)
      assert.match(doc, /report_status: stale/)
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  await test('manual trace is never overwritten', async () => {
    const root = await makeRoot()
    try {
      const events = [assistant(1, 1000, 'n1', [HIT])]
      const info = buildPlan({ sessionId: 'session-manual', events })
      await writeFile(join(root, 'traces', info.plan.filename), 'session_id: x\nharness_session: session-manual\ntrace: []\n', 'utf8')
      const res = await runStore({ root, plan: info.plan })
      assert.equal(res.ok, false)
      assert.equal(res.code, 'E_MANUAL_TRACE')
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  await test('write guard allows evidence files and still denies trace files and shell writes', async () => {
    const root = await makeRoot()
    try {
      const allowed = [
        { toolName: 'write', args: { file_path: 'traces/evidence/2026-12-17-demo/coverage.md' } },
        { toolName: 'write', args: { file_path: join(root, 'traces', 'evidence', 'demo', 'coverage.md') } },
        { toolName: 'edit', args: { path: 'traces/evidence/demo/note.txt' } },
        { toolName: 'apply_patch', args: { patch: '*** Begin Patch\n*** Add File: traces/evidence/demo/patched.md\n+cited\n*** End Patch' } },
        { toolName: 'write', args: { file_path: 'README.md' } },
        { toolName: 'bash', args: { command: "python3 - <<'PY'\nwith open('traces/' + sid + '.yaml', 'r', encoding='utf-8') as f:\n    print(f.read())\nPY" } },
        { toolName: 'bash', args: { command: "python3 - <<'PY'\nfrom pathlib import Path\ntext = Path('traces/x.yaml').read_text(encoding='utf-8')\nprint(text)\nPY" } },
      ]
      for (const c of allowed) {
        assert.equal(
          checkTraceWriteToolGuard({ ...c, cwd: root, sleuthRoot: root }),
          undefined,
          `${c.toolName} ${JSON.stringify(c.args)}`,
        )
      }
      const denied = [
        { toolName: 'write', args: { file_path: 'traces/x.yaml' } },
        { toolName: 'write', args: { file_path: 'traces/x.report.md' } },
        { toolName: 'write', args: { file_path: 'traces/evidence/../x.yaml' } },
        { toolName: 'write', args: { file_path: 'traces/evidence-old/x.txt' } },
        { toolName: 'write', args: { file_path: 'traces/.offload/x.jsonl' } },
        { toolName: 'write', args: { file_path: 'traces/.offload-tmp/x.json' } },
        { toolName: 'edit', args: { path: join(root, 'traces', 'x.yaml') } },
        { toolName: 'apply_patch', args: { patch: '*** Begin Patch\n*** Update File: traces/evidence/../x.yaml\n@@\n-a\n+b\n*** End Patch' } },
        { toolName: 'bash', args: { command: 'printf hi > traces/evidence/demo/a.txt' } },
        { toolName: 'bash', args: { command: 'python3 scripts/trace_begin.py --slug demo' } },
        { toolName: 'bash', args: { command: 'python3 scripts/trace_transition.py 2026-12-24-demo --to resolved --kind root_cause' } },
        { toolName: 'bash', args: { command: 'python3 scripts/trace_transition.py 2026-12-24-demo --field report --report-source field --report-result resolved' } },
        { toolName: 'bash', args: { command: 'python3 scripts/trace_transition.py 2026-12-24-demo --field candidate --candidate-index 0' } },
        { toolName: 'bash', args: { command: 'python3 scripts/trace_begin.py --slug demo --field sedimented' } },
        { toolName: 'bash', args: { command: 'python3 scripts/trace_transition.py 2026-12-24-demo --field sedimented --state submitted --inbox-path postmortems/inbox/demo.md --json' } },
        { toolName: 'bash', args: { command: 'for s in a b; do python3 scripts/trace_transition.py "$s" --field sedimented --state submitted --json; done' } },
        { toolName: 'bash', args: { command: "python3 - <<'PY'\nwith open('traces/' + sid + '.yaml', 'w', encoding='utf-8') as f:\n    f.write('x')\nPY" } },
      ]
      for (const c of denied) {
        const denial = checkTraceWriteToolGuard({ ...c, cwd: root, sleuthRoot: root })
        assert.equal(typeof denial, 'string', `${c.toolName} ${JSON.stringify(c.args)}`)
      }
      const shellDenial = checkTraceWriteToolGuard({
        toolName: 'bash',
        args: { command: 'printf hi > traces/evidence/demo/a.txt' },
        cwd: root,
        sleuthRoot: root,
      })
      assert.match(shellDenial, /证据/)
      assert.match(shellDenial, /文件工具/)
      if (process.platform === 'darwin' || process.platform === 'win32') {
        const upper = checkTraceWriteToolGuard({
          toolName: 'write',
          args: { file_path: 'TRACES/x.yaml' },
          cwd: root,
          sleuthRoot: root,
        })
        assert.equal(typeof upper, 'string', 'case-insensitive filesystems must still deny uppercase traces paths')
      }
      if (process.platform !== 'win32') {
        await mkdir(join(root, 'traces', 'evidence', 'demo'), { recursive: true })
        await symlink(join(root, 'traces', 'x.yaml'), join(root, 'traces', 'evidence', 'demo', 'link.yaml'))
        const linkDenial = checkTraceWriteToolGuard({
          toolName: 'write',
          args: { file_path: 'traces/evidence/demo/link.yaml' },
          cwd: root,
          sleuthRoot: root,
        })
        assert.equal(typeof linkDenial, 'string', 'an evidence symlink pointing at a trace file must stay denied')
        await symlink('.', join(root, 'traces', 'evidence', 'demo', 'esc'))
        const dotDotDenial = checkTraceWriteToolGuard({
          toolName: 'write',
          args: { file_path: 'traces/evidence/demo/esc/../coverage.md' },
          cwd: root,
          sleuthRoot: root,
        })
        assert.equal(typeof dotDotDenial, 'string', 'a symlink followed by .. must not be treated as evidence')
        await symlink('..', join(root, 'traces', 'evidence', 'demo', 'dirlink'))
        const dirLinkDenial = checkTraceWriteToolGuard({
          toolName: 'write',
          args: { file_path: 'traces/evidence/demo/dirlink/coverage.md' },
          cwd: root,
          sleuthRoot: root,
        })
        assert.equal(typeof dirLinkDenial, 'string', 'an evidence directory symlink must not be treated as evidence')
      }
      assert.doesNotMatch(buildMainBypassContext('full'), /YAML、证据或报告/)
      assert.doesNotMatch(buildMainBypassContext('off'), /YAML 或证据文件/)
      assert.match(buildMainBypassContext('full'), /to-postmortem.*trace_sediment_state/)
      assert.match(buildMainBypassContext('off'), /knowledge-groom.*trace_sediment_state/)
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  await test('trace_sediment_state tool writes through trace_transition with agent attribution', async () => {
    const root = await makeRoot()
    try {
      const { ctx, registeredTools } = makeFakeCtx()
      const calls = []
      let reply = { ok: true }
      apply(ctx, {
        repo: root,
        runTransition: async (args) => { calls.push(args); return reply },
      })
      const tool = registeredTools.find((t) => t.name === 'trace_sediment_state')
      assert.ok(tool, 'trace_sediment_state should be registered')
      assert.deepEqual(tool.parameters.required, ['session', 'state'])
      const session = makeFakeSession(root, 'session-sediment')
      const exec = { agent: { session } }
      let res = await tool.execute({
        session: '2026-12-24-demo', state: 'submitted', inboxPath: 'postmortems/inbox/demo.md',
      }, exec)
      assert.equal(res.ok, true)
      assert.deepEqual(calls[0], {
        root, python: '', session: '2026-12-24-demo', state: 'submitted',
        caseId: '', inboxPath: 'postmortems/inbox/demo.md',
      })
      res = await tool.execute({ session: '2026-12-24-demo', state: 'knowledge', caseId: 'DEMO-1' }, exec)
      assert.equal(res.ok, true)
      assert.equal(calls[1].caseId, 'DEMO-1')
      assert.equal(calls[1].state, 'knowledge')
      for (const bad of [
        { session: '2026-12-24-demo', state: 'done' },
        { session: '../bad', state: 'submitted' },
        { session: '2026-12-24-demo', state: 'submitted', caseId: '../bad' },
      ]) {
        res = await tool.execute(bad, exec)
        assert.equal(res.ok, false, JSON.stringify(bad))
      }
      assert.equal(calls.length, 2, 'invalid args must not reach trace_transition')
      reply = { ok: false, code: 'E_NOT_FOUND', message: '这一单不在这台机器上' }
      res = await tool.execute({ session: 'missing', state: 'submitted' }, exec)
      assert.equal(res.ok, false)
      assert.equal(res.code, 'E_NOT_FOUND')
      assert.match(res.message, /不在/)
      assert.equal((await tool.execute({ session: 'x', state: 'submitted' })).ok, false, 'needs a session context')
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  await test('runTraceTransition writes sedimented through the real trace_transition script', async () => {
    const root = await makeRoot()
    try {
      await cp(join(REPO, 'scripts'), join(root, 'scripts'), { recursive: true })
      await cp(join(REPO, 'trace-status.yaml'), join(root, 'trace-status.yaml'))
      const tracePath = join(root, 'traces', 'sediment-smoke.yaml')
      await writeFile(tracePath, [
        'session_id: sediment-smoke',
        'status: resolved',
        'updated_at: "2026-12-24T00:00:00+08:00"',
        'summary: 示例',
        'sedimented: {state: none}',
        'trace: []',
        '',
      ].join('\n'), 'utf8')
      const res = await runTraceTransition({
        root, python: process.env.SLEUTH_TEST_PYTHON || '', session: 'sediment-smoke',
        state: 'submitted', inboxPath: 'postmortems/inbox/demo.md',
      })
      assert.equal(res.ok, true, JSON.stringify(res))
      assert.equal(res.changed.includes('sediment_history'), true)
      const text = await readFile(tracePath, 'utf8')
      assert.match(text, /state: "submitted"/)
      assert.match(text, /sediment_history:/)
      assert.match(text, /"by": "agent"/)
      assert.match(text, /"source": "agent"/)
      assert.match(text, /inbox_path: "postmortems\/inbox\/demo.md"/)
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  await test('apply-report writes arrow/emoji panel fields under a GBK console env', async () => {
    assert.equal(pythonEnv({ PYTHONIOENCODING: 'gbk', PATH: 'keep-me' }).PYTHONIOENCODING, 'utf-8')
    assert.equal(pythonEnv({ PYTHONUTF8: '0', PATH: 'keep-me' }).PYTHONUTF8, '1')
    assert.equal(pythonEnv({ PYTHONIOENCODING: 'gbk', PATH: 'keep-me' }).PATH, 'keep-me')
    const root = await makeRoot()
    const prevIo = process.env.PYTHONIOENCODING
    const prevUtf8 = process.env.PYTHONUTF8
    try {
      process.env.PYTHONIOENCODING = 'gbk'
      process.env.PYTHONUTF8 = '0'
      const events = [assistant(1, 1000, 'n1', [HIT])]
      const info = buildPlan({ sessionId: 'session-gbk', events, options: { nowMs: 1100 } })
      const r = await runStore({ root, plan: info.plan })
      assert.ok(r.ok)
      const rep = await runStore({ root, command: 'apply-report', plan: {
        harness_session: 'session-gbk', filename: r.filename,
        report_update: {
          report_file: r.filename.replace('.yaml', '.report.md'),
          panel_fields: {
            incident_env: { note: 'prefill ↔ decode 双向 🚀' },
            incident_timeline: [], failure_process: { axis: 'time', nodes: [] }, upstream_timeline: [],
          },
          basis_seq: 1, basis_version: 'v1', report_event_id: 'report:1:gbk',
        },
      } })
      assert.equal(rep.ok, true, JSON.stringify(rep))
      assert.equal(rep.report_status, 'ok')
      const doc = await readFile(r.path, 'utf8')
      assert.match(doc, /prefill ↔ decode 双向 🚀/)
      assert.match(doc, /report_status: ok/)
      assert.match(doc, /kind: report_revision/)
    } finally {
      if (prevIo === undefined) delete process.env.PYTHONIOENCODING
      else process.env.PYTHONIOENCODING = prevIo
      if (prevUtf8 === undefined) delete process.env.PYTHONUTF8
      else process.env.PYTHONUTF8 = prevUtf8
      await rm(root, { recursive: true, force: true })
    }
  })

  await test('report JSON parsing and payload validation', async () => {
    const raw = '```json\n' + JSON.stringify({ report_md: '## 0 基本信息\n' + 'x'.repeat(300), panel_fields: { incident_env: 'e', incident_timeline: [], failure_process: { axis: 'time', nodes: [] }, upstream_timeline: [] } }) + '\n```'
    const parsed = extractJsonObject(raw)
    assert.equal(validateReportPayload(parsed).ok, true)
    assert.equal(validateReportPayload({ report_md: 'short' }).ok, false)
  })

  // Panel read compatibility via the real copilot state script.
  await test('copilot_state.py projects new trace fields and timeline layers', async () => {
    const root = await makeRoot()
    try {
      const events = [
        user(1, 1000, 'HCCL 报端口越界'),
        assistant(2, 1100, 'n1', [{ step: 1, action: 'triage', output: '先查端口', reason: '报错签名', routed: ['inference/vllm-ascend'], scope: 'full', detected_platform: 'A2', detected_framework: 'vllm-ascend', detected_category: 'interrupt' }]),
        assistant(3, 1200, 'n2', [HIT]),
      ]
      const info = buildPlan({ sessionId: 'session-panel-read', events, options: { nowMs: 1300 } })
      const res = await runStore({ root, plan: info.plan })
      assert.ok(res.ok)
      await runStore({ root, command: 'apply-report', plan: {
        harness_session: 'session-panel-read', filename: res.filename,
        report_update: {
          report_file: res.filename.replace('.yaml', '.report.md'),
          panel_fields: { incident_env: 'A2 vllm', incident_timeline: [{ id: 'inc-1', at: '2026-12-15T01:00:00+08:00', what: '报错', source: 'log', step: 1 }], failure_process: { axis: 'time', nodes: [{ id: 'n1', what: '失败' }] }, upstream_timeline: [] },
          basis_seq: 3, basis_version: 'v3', report_event_id: 'report:3:y',
        },
      } })
      const { stdout } = await runPython([
        join(REPO, 'dsh-plugins/dsh-sleuth-copilot/lib/copilot_state.py'),
        '--root', REPO, '--traces', join(root, 'traces'), '--session', 'session-panel-read',
      ], { maxBuffer: 4 * 1024 * 1024 })
      const state = JSON.parse(stdout)
      assert.equal(state.ok, true)
      assert.equal(state.bound.summary, '最终摘要')
      assert.equal(state.bound.extra.currentStep, 3)
      assert.equal(state.bound.extra.reportStatus, 'ok')
      const { stdout: tOut } = await runPython([
        join(REPO, 'dsh-plugins/dsh-sleuth-copilot/lib/copilot_state.py'),
        '--root', REPO, '--traces', join(root, 'traces'), '--timeline', res.filename,
      ], { maxBuffer: 4 * 1024 * 1024 })
      const tl = JSON.parse(tOut)
      assert.equal(tl.ok, true)
      assert.equal(tl.incidentEnv, 'A2 vllm')
      assert.ok(Array.isArray(tl.incident) && tl.incident.length === 1)
      assert.ok(tl.failureProcess && tl.failureProcess.nodes.length === 1)
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  await test('copilot_state.py truncates over-600-char summary with a visible marker', async () => {
    const root = await makeRoot()
    try {
      const longSummary = '结论短句。' + '现象与背景'.repeat(200)
      const events = [
        user(1, 1000, 'HCCL 报端口越界'),
        assistant(2, 1100, 's1', [{
          step: 4, action: 'hit', case: 'DEMO-1', output: '修端口', reason: '越界',
          summary: longSummary,
        }]),
      ]
      const info = buildPlan({ sessionId: 'session-long-summary', events, options: { nowMs: 1200 } })
      const res = await runStore({ root, plan: info.plan })
      assert.ok(res.ok)
      const { stdout } = await runPython([
        join(REPO, 'dsh-plugins/dsh-sleuth-copilot/lib/copilot_state.py'),
        '--root', REPO, '--traces', join(root, 'traces'), '--session', 'session-long-summary',
      ], { maxBuffer: 4 * 1024 * 1024 })
      const state = JSON.parse(stdout)
      assert.equal(state.ok, true)
      assert.equal(state.bound.summary.length, 600)
      assert.ok(state.bound.summary.endsWith('……'), 'truncated summary keeps the marker')
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  // Full plugin integration with a fake DSH host and injected report model / lint.

  await test('resume_from selects the target trace and marks the resume event with the current session', async () => {
    assert.equal(validateNote({ step: 2, action: 'resume', output: '续接', reason: '恢复', scope: 'full', resume_from: 'diag-1' }).ok, true)
    const events = [
      user(1, 1000, '/resume-diagnosis'),
      assistant(2, 1100, 'resume-call', [{ step: 2, action: 'resume', output: '续接 diag-1，恢复到 step 2', reason: '读旧 trace', scope: 'full', resume_from: 'diag-1' }]),
      assistant(3, 1200, 'after', [{ step: 3, action: 'run_check', output: '继续检查', reason: '第二步', resume_from: 'other-trace' }]),
    ]
    const info = buildPlan({ sessionId: 'session-new', events, options: { nowMs: 1300 } })
    assert.equal(info.plan.resume_from, 'diag-1')
    const resumeEvent = info.plan.header.trace.find((e) => e.action === 'resume')
    assert.equal(resumeEvent.harness_session, 'session-new')
    assert.equal('resume_from' in resumeEvent, false)
    assert.ok(info.gaps.some((g) => g.kind === 'conflicting_resume_from' && g.ref === 'other-trace'))
  })

  await test('diagnose triggers require an explicit activation, not reasoning or repo tool args', async () => {
    assert.equal(looksLikeDiagnoseEvent(user(1, 1000, '/diagnose HCCL 报错')), true)
    assert.equal(looksLikeDiagnoseEvent(user(1, 1000, '/resume-diagnosis 2026-12-05-msmm-audio-baseline')), true)
    assert.equal(looksLikeDiagnoseEvent(user(1, 1000, '<skill_content name="diagnose"> 正文')), true)
    assert.equal(looksLikeDiagnoseEvent({ seq: 1, time: 1000, type: 'tool/call', data: { name: 'skill', arguments: { name: 'diagnose' } } }), true)
    assert.equal(looksLikeDiagnoseEvent({ seq: 1, time: 1000, type: 'tool/call', data: { name: 'skill', arguments: JSON.stringify({ name: 'resume-diagnosis' }) } }), true)
    assert.equal(looksLikeDiagnoseEvent({ seq: 1, time: 1000, type: 'tool/call', data: { name: 'vllm_kb_code', arguments: {} } }), true)

    // Repo-fix sessions read, grep and reason about these files without diagnosing anything.
    assert.equal(looksLikeDiagnoseEvent(user(1, 1000, 'https://github.com/pillumina/ascend-sleuth/issues/796 这个问题')), false)
    assert.equal(looksLikeDiagnoseEvent({ seq: 1, time: 1000, type: 'assistant/message', data: { message: { role: 'assistant', content: [{ type: 'reasoning', text: '这里改 triage-tree.yaml 与 knowledge/_index/，还要看 skills/diagnose/SKILL.md 和 resume-diagnosis' }] } } }), false)
    assert.equal(looksLikeDiagnoseEvent({ seq: 1, time: 1000, type: 'tool/call', data: { name: 'bash', arguments: { command: 'grep -rn triage-tree.yaml knowledge/_index skills/diagnose/SKILL.md .' } } }), false)
    assert.equal(looksLikeDiagnoseEvent({ seq: 1, time: 1000, type: 'tool/call', data: { name: 'read', arguments: { path: 'skills/diagnose/SKILL.md' } } }), false)
    assert.equal(looksLikeDiagnoseEvent({ seq: 1, time: 1000, type: 'tool/call', data: { name: 'skill', arguments: { name: 'grill-me' } } }), false)
  })

  await test('repo-fix session gets no prompt and no trace; explicit diagnosis signal turns both on', async () => {
    const root = await makeRoot()
    try {
      const { ctx, handlers, promptEntries } = makeFakeCtx()
      apply(ctx, {
        repo: root,
        reportModel: async () => { throw new Error('repo-fix session must not trigger a report') },
        reportLint: () => ({ ok: true, output: '' }),
      })
      const promptText = (session) => {
        const entry = promptEntries.find((e) => e && e.name === 'sleuth-trace-offload')
        return entry ? entry.text({ session }) : ''
      }
      const mkSend = (session) => async (ev) => {
        session.events.push(ev)
        session.seq = Math.max(session.seq, ev.seq)
        for (const h of handlers['session/event'] || []) h(session, ev)
      }

      const repoFix = makeFakeSession(root, 'session-repo-fix')
      const sendFix = mkSend(repoFix)
      await sendFix(user(1, 1000, 'https://github.com/pillumina/ascend-sleuth/issues/796 这个问题'))
      await sendFix(assistant(2, 1100, 'f1', [{ step: 1, action: 'triage', output: '本仓缺陷单，修检查脚本', reason: 'issue #796 指向 scripts/panel_render_check.js', routed: ['repo-fix'], scope: 'quick' }]))
      await sendFix({ seq: 3, time: 1150, type: 'tool/call', data: { callId: 'c1', name: 'bash', arguments: { command: 'grep -rn "triage-tree.yaml\\|knowledge/_index/\\|skills/diagnose/SKILL.md" .' } } })
      await sendFix(assistant(4, 1200, 'f2', [{ step: 2, action: 'run_check', output: '跑面板检查', reason: '复现失败项' }]))
      await sendFix({ seq: 5, time: 1250, type: 'turn/end', data: {} })
      assert.equal(promptText(repoFix), '', 'non-diagnosis session must not receive the offload prompt')
      await new Promise((r) => setTimeout(r, 250))
      const files = await readdir(join(root, 'traces'))
      assert.equal(files.filter((f) => f.endsWith('.yaml')).length, 0, 'a trace_note call in a non-diagnosis session must not create a trace')

      const diag = makeFakeSession(root, 'session-diag')
      const sendDiag = mkSend(diag)
      assert.equal(promptText(diag), '', 'before any diagnosis signal there is no prompt')
      await sendDiag(user(1, 3000, '/diagnose HCCL 报错'))
      assert.match(promptText(diag), /Trace 外置模式已开启/, 'explicit diagnosis signal injects the offload prompt')
      await sendDiag(assistant(2, 3100, 'd1', [{ step: 1, action: 'triage', output: '先查', reason: '端口越界', routed: ['inference/vllm-ascend'], scope: 'full' }]))
      let diagTrace = ''
      for (let i = 0; i < 80 && !diagTrace; i++) {
        await new Promise((r) => setTimeout(r, 50))
        for (const f of await readdir(join(root, 'traces'))) {
          if (!f.endsWith('.yaml')) continue
          const txt = await readFile(join(root, 'traces', f), 'utf8')
          if (/harness_session: session-diag/.test(txt)) diagTrace = txt
        }
      }
      assert.ok(diagTrace, 'a real diagnosis session still gets its trace')
      assert.match(diagTrace, /action: triage/)
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  await test('manual trace conflict hands the session back to manual mode without touching other sessions', async () => {
    const root = await makeRoot()
    try {
      const manualPath = join(root, 'traces', 'manual-815.yaml')
      await writeFile(manualPath, 'session_id: manual-815\nharness_session: session-conflict\ntrace: []\n', 'utf8')
      const { ctx, handlers, registeredTools, guards, promptEntries, routes } = makeFakeCtx()
      let reportCalls = 0
      apply(ctx, {
        repo: root,
        reportModel: async () => { reportCalls += 1; throw new Error('fallback session must not start a report') },
        reportLint: () => ({ ok: true, output: '' }),
      })
      const promptText = (session) => {
        const entry = promptEntries.find((e) => e && e.name === 'sleuth-trace-offload')
        return entry ? entry.text({ session }) : ''
      }
      const mkSend = (session) => async (ev) => {
        session.events.push(ev)
        session.seq = Math.max(session.seq, ev.seq)
        for (const h of handlers['session/event'] || []) h(session, ev)
      }

      const session = makeFakeSession(root, 'session-conflict')
      const send = mkSend(session)
      await send(user(1, 1190000000000, '/diagnose 端口越界'))
      await send(assistant(2, 1190000010000, 'c1', [{
        step: 1, action: 'triage', output: '先查端口', reason: '报错指向端口越界',
        routed: ['inference/vllm-ascend'], scope: 'full',
      }]))
      let notice = ''
      for (let i = 0; i < 80 && !notice; i++) {
        await new Promise((r) => setTimeout(r, 50))
        const text = promptText(session)
        if (text.includes('退回手工')) notice = text
      }
      assert.match(notice, /退回手工/)
      assert.match(notice, /traces\/manual-815\.yaml/)
      assert.match(notice, /新开一个 DSH 会话/)
      assert.match(notice, /trace_offload/)
      assert.match(notice, /告诉用户/)
      assert.match(notice, /不要调用 trace_note/)
      const repeated = promptText(session)
      assert.equal(repeated, notice, 'provider text must be stable across assembly and refresh calls')
      assert.match(notice, /trace_offload\.enabled/)
      const assembly = await handlers['system-prompt/assemble'][0](
        { contexts: [] },
        { session },
        async () => ({ contexts: [] }),
      )
      const added = assembly.contexts.find((c) => c.name === 'sleuth-trace-offload')
      assert.ok(added, 'onPromptAssemble should add the offload context')
      assert.equal(added.text, notice)

      assert.equal(
        guards[0]({ name: 'write', arguments: { file_path: join(root, 'traces', 'x.yaml') }, agent: { session } }),
        undefined,
        'the fallback session may write its manual trace',
      )

      const other = makeFakeSession(root, 'session-other')
      const sendOther = mkSend(other)
      await sendOther(user(1, 1190000100000, '/diagnose 另一个报错'))
      assert.match(promptText(other), /Trace 外置模式已开启/)
      assert.match(
        guards[0]({ name: 'write', arguments: { file_path: join(root, 'traces', 'x.yaml') }, agent: { session: other } }),
        /禁止主代理直接写入/,
      )
      assert.equal(
        guards[0]({ name: 'write', arguments: { file_path: 'traces/evidence/other/a.md' }, agent: { session: other } }),
        undefined,
      )
      const maintenance = makeFakeSession(root, 'session-maintenance')
      assert.equal(
        guards[0]({ name: 'write', arguments: { file_path: join(root, 'traces', 'x.yaml') }, agent: { session: maintenance } }),
        undefined,
        'a non-diagnosis session in the same repo is outside the offload write guard',
      )

      const noteArgs = { notes: [{ step: 2, action: 'run_check', output: '继续查', reason: '看端口配置' }] }
      const refused = await registeredTools[0].execute(noteArgs, { agent: { session } })
      assert.equal(refused.ok, false)
      assert.match(refused.message, /退回手工/)
      assert.equal((await registeredTools[0].execute(noteArgs, { agent: { session: other } })).ok, true)

      const before = await callOffloadRoute(routes, 'GET', '/status')
      const row = before.sessions.find((s) => s.sessionId === 'session-conflict')
      assert.equal(row.status, 'manual')
      assert.match(row.lastSkipReason, /manual-815\.yaml/)
      assert.equal(before.stats.totalFailed, 0)
      const activityBefore = before.activityLog.filter((a) => a.sessionId === 'session-conflict').length
      const syncResp = await callOffloadRoute(routes, 'POST', '/sync', JSON.stringify({ sessionId: 'session-conflict' }))
      assert.deepEqual(syncResp.queued, [])
      assert.equal(syncResp.skipped[0].sessionId, 'session-conflict')
      assert.match(syncResp.skipped[0].reason, /退回手工/)

      await send(assistant(3, 1190000020000, 'c2', [{
        step: 2, action: 'run_check', output: '按手工 trace 继续', reason: '插件不接管',
        summary: '已退回手工 trace', report: true,
        transition: { to: 'resolved', kind: 'root_cause', severity: 'benign', fix_emitted: true, stop_reason: 'resolved_confirmed' },
      }]))
      await send({ seq: 4, time: 1190000030000, type: 'turn/end', data: {} })
      await new Promise((r) => setTimeout(r, 350))
      const after = await callOffloadRoute(routes, 'GET', '/status')
      const activityAfter = after.activityLog.filter((a) => a.sessionId === 'session-conflict').length
      assert.equal(activityAfter, activityBefore, 'fallback should not retry the writer on later events')
      assert.equal(after.stats.totalFailed, 0)
      assert.equal(reportCalls, 0)
      const yamlFiles = (await readdir(join(root, 'traces'))).filter((f) => f.endsWith('.yaml'))
      assert.ok(yamlFiles.includes('manual-815.yaml'))
      for (const f of yamlFiles) {
        if (f === 'manual-815.yaml') continue
        assert.doesNotMatch(
          await readFile(join(root, 'traces', f), 'utf8'),
          /harness_session: session-conflict/,
          `fallback session must not get a new trace file: ${f}`,
        )
      }
      assert.match(await readFile(manualPath, 'utf8'), /trace: \[\]/, 'manual trace must stay untouched')

      const syncSession = makeFakeSession(root, 'session-sync')
      await writeFile(join(root, 'traces', 'manual-sync.yaml'), 'session_id: manual-sync\nharness_session: session-sync\ntrace: []\n', 'utf8')
      const sendSync = mkSend(syncSession)
      await sendSync(user(1, 1190000200000, '/diagnose 再来一单'))
      await sendSync(assistant(2, 1190000210000, 's1', [{
        step: 1, action: 'triage', output: '先查', reason: '先收集证据',
        routed: ['inference/vllm-ascend'], scope: 'full',
      }]))
      const firstSync = await callOffloadRoute(routes, 'POST', '/sync', JSON.stringify({ sessionId: 'session-sync' }))
      assert.deepEqual(firstSync.queued, [])
      assert.equal(firstSync.skipped[0].sessionId, 'session-sync')
      const syncRow = (await callOffloadRoute(routes, 'GET', '/status')).sessions.find((s) => s.sessionId === 'session-sync')
      assert.equal(syncRow.status, 'manual')
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  await test('plugin integration: trace_note tool, turn-end report, failure status and retry', async () => {
    const root = await makeRoot()
    try {
      const { ctx, handlers, registeredTools } = makeFakeCtx()
      let reportCalls = 0
      let failReport = false
      const plugin = {
        reportModel: async () => {
          reportCalls += 1
          if (failReport) throw new Error('model unavailable')
          return JSON.stringify({
            report_md: `## 0 基本信息
最后更新：2026-12-15
${'x'.repeat(120)}

## 1 TL;DR
先给结论和下一步动作，再列出关键证据。${'x'.repeat(30)}

## 2 背景与现场材料
背景${'x'.repeat(80)}

## 3 证据链
\`\`\`bash
grep -n error x.log
\`\`\`
证据${'x'.repeat(150)}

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
状态${'x'.repeat(60)}

## 10 修订记录
初稿`, 
            panel_fields: { incident_env: 'A2', incident_timeline: [], failure_process: { axis: 'time', nodes: [] }, upstream_timeline: [] },
          })
        },
        reportLint: () => ({ ok: true, output: '' }),
      }
      apply(ctx, { repo: root, ...plugin })
      assert.equal(registeredTools.length, 2)
      assert.deepEqual(registeredTools.map((t) => t.name).sort(), ['trace_note', 'trace_sediment_state'])
      const session = makeFakeSession(root, 'session-integration')
      const send = async (ev) => {
        session.events.push(ev)
        session.seq = Math.max(session.seq, ev.seq)
        for (const h of handlers['session/event'] || []) h(session, ev)
      }
      await send(user(1, 1000, '/diagnose HCCL 报错'))
      await send(assistant(2, 1100, 'n1', [{ step: 1, action: 'triage', output: '先查', reason: '端口越界', routed: ['inference/vllm-ascend'], scope: 'full' }]))
      await send({ seq: 3, time: 1150, type: 'tool/call', data: { callId: 'r1', name: 'read', arguments: { path: 'knowledge/x.yaml' } } })
      await send({ seq: 4, time: 1160, type: 'tool/result', data: { message: { role: 'tool', content: [{ type: 'text', text: 'evidence' }] } } })
      await send(assistant(5, 1200, 'n2', [HIT]))
      await send({ seq: 6, time: 1250, type: 'turn/end', data: {} })
      const tracePath = join(root, 'traces', '2026-12-09-trace-session-.yaml')
      // find actual trace file
      let file = ''
      for (let i = 0; i < 80 && !file; i++) {
        await new Promise((r) => setTimeout(r, 50))
        const files = await import('node:fs/promises').then((m) => m.readdir(join(root, 'traces')))
        const cand = files.find((f) => f.endsWith('.yaml') && !f.startsWith('.'))
        if (cand) {
          const txt = await readFile(join(root, 'traces', cand), 'utf8')
          if (/report_status: ok/.test(txt)) file = cand
        }
      }
      assert.ok(file, 'trace report should become ok')
      assert.ok(reportCalls >= 1)
      const txt = await readFile(join(root, 'traces', file), 'utf8')
      assert.match(txt, /trace_producer: dsh-sleuth-trace-offload/)
      assert.match(txt, /action: hit/)
      assert.match(txt, /incident_env: A2/)
      assert.match(txt, /action: report/)
      const repExists = await readFile(join(root, 'traces', file.replace('.yaml', '.report.md')), 'utf8')
      assert.match(repExists, /## 10 修订记录/)
      // Report failure path on another session with same fake host
      const failedSession = makeFakeSession(root, 'session-fail')
      failReport = true
      const send2 = async (ev) => {
        failedSession.events.push(ev)
        failedSession.seq = Math.max(failedSession.seq, ev.seq)
        for (const h of handlers['session/event'] || []) h(failedSession, ev)
      }
      await send2(user(0, 1990, '/diagnose HCCL 报错'))
      await send2(assistant(1, 2000, 'f1', [{ step: 1, action: 'triage', output: 'o', reason: 'r', routed: [], scope: 'full' }]))
      await send2(assistant(2, 2100, 'f2', [HIT]))
      await send2({ seq: 3, time: 2200, type: 'turn/end', data: {} })
      let failedDoc = ''
      for (let i = 0; i < 80; i++) {
        await new Promise((r) => setTimeout(r, 50))
        const files = await import('node:fs/promises').then((m) => m.readdir(join(root, 'traces')))
        const cand = files.find((f) => f.endsWith('.yaml') && !f.startsWith('.') && f.includes('session-'))
        const all = files.filter((f) => f.endsWith('.yaml') && !f.startsWith('.'))
        for (const c of all) {
          const t = await readFile(join(root, 'traces', c), 'utf8')
          if (/harness_session: session-fail/.test(t) && /report_status: failed/.test(t)) failedDoc = t
        }
        if (failedDoc) break
      }
      assert.match(failedDoc, /report_status: failed/)
      assert.match(failedDoc, /report_error: model unavailable/)
    } finally { await rm(root, { recursive: true, force: true }) }
  })


  await test('report status shows running then ok/failed on desktop and headless paths', async () => {
    const reportJson = JSON.stringify({
      report_md: '## 0 基本信息\n最后更新：2026-12-17\n' + 'x'.repeat(260),
      panel_fields: {
        incident_env: 'A2', incident_timeline: [],
        failure_process: { axis: 'time', nodes: [] }, upstream_timeline: [],
      },
    })
    const findTrace = async (root, sessionId) => {
      for (const f of await readdir(join(root, 'traces'))) {
        if (!f.endsWith('.yaml') || f.startsWith('.')) continue
        const text = await readFile(join(root, 'traces', f), 'utf8')
        if (text.includes(`harness_session: ${sessionId}`)) return { file: f, text }
      }
      return null
    }
    const waitFor = async (root, sessionId, re) => {
      for (let i = 0; i < 120; i++) {
        const found = await findTrace(root, sessionId)
        if (found && re.test(found.text)) return found.text
        await new Promise((r) => setTimeout(r, 30))
      }
      const last = await findTrace(root, sessionId)
      return last ? last.text : ''
    }
    async function scenario({ webServer, fail }) {
      const root = await makeRoot()
      try {
        const { ctx, handlers } = makeFakeCtx({ webServer })
        let release
        const gate = new Promise((resolve) => { release = resolve })
        let entered = false
        apply(ctx, {
          repo: root,
          reportModel: async () => {
            entered = true
            await gate
            if (fail) throw new Error('model unavailable')
            return reportJson
          },
          reportLint: () => ({ ok: true, output: '' }),
        })
        const sessionId = `session-report-${webServer ? 'desktop' : 'headless'}-${fail ? 'fail' : 'ok'}`
        const session = makeFakeSession(root, sessionId)
        const send = async (ev) => {
          session.events.push(ev)
          session.seq = Math.max(session.seq, ev.seq)
          for (const h of handlers['session/event'] || []) h(session, ev)
        }
        await send(user(1, 1000, '/diagnose HCCL 报错'))
        await send(assistant(2, 1100, 'r1', [{ step: 1, action: 'triage', output: '先查', reason: '端口越界', routed: ['inference/vllm-ascend'], scope: 'full' }]))
        await send(assistant(3, 1200, 'r2', [HIT]))
        const stopping = handlers['agent/turn-stopping'][0]({ agent: { session } })
        if (!webServer) {
          // headless 等整段任务：reportModel 尚未放行时也应能从 trace 读到 running。
          const runningText = await waitFor(root, sessionId, /report_status: running/)
          assert.match(runningText, /report_started_at: '?\d{4}-/)
          assert.match(runningText, /report_status: running/)
          release()
          await stopping
        } else {
          // 桌面档 fire-and-forget：handler 先返回，报告在后台继续。
          await stopping
          const runningText = await waitFor(root, sessionId, /report_status: running/)
          assert.match(runningText, /report_status: running/)
          assert.match(runningText, /report_started_at: '?\d{4}-/)
          for (let i = 0; i < 100 && !entered; i++) await new Promise((r) => setTimeout(r, 10))
          assert.equal(entered, true)
          const { stdout } = await runPython([
            join(REPO, 'dsh-plugins/dsh-sleuth-copilot/lib/copilot_state.py'),
            '--root', REPO, '--traces', join(root, 'traces'), '--session', sessionId,
          ], { maxBuffer: 4 * 1024 * 1024 })
          const state = JSON.parse(stdout)
          assert.equal(state.bound.extra.reportStatus, 'running')
          release()
        }
        const finalRe = fail ? /report_status: failed/ : /report_status: ok/
        const finalText = await waitFor(root, sessionId, finalRe)
        assert.match(finalText, finalRe)
        if (fail) assert.match(finalText, /report_error: model unavailable/)
        const { stdout } = await runPython([
          join(REPO, 'dsh-plugins/dsh-sleuth-copilot/lib/copilot_state.py'),
          '--root', REPO, '--traces', join(root, 'traces'), '--session', sessionId,
        ], { maxBuffer: 4 * 1024 * 1024 })
        const state = JSON.parse(stdout)
        assert.equal(state.ok, true)
        assert.equal(state.bound.extra.reportStatus, fail ? 'failed' : 'ok')
        if (fail) assert.match(state.bound.extra.reportError, /model unavailable/)
      } finally { await rm(root, { recursive: true, force: true }) }
    }
    await scenario({ webServer: true, fail: false })
    await scenario({ webServer: true, fail: true })
    await scenario({ webServer: false, fail: false })
    await scenario({ webServer: false, fail: true })
  })

  await test('report-start failure retries once and lands running when the retry succeeds', async () => {
    const root = await makeRoot()
    try {
      const reportJson = JSON.stringify({
        report_md: '## 0 基本信息\n最后更新：2026-12-17\n' + 'x'.repeat(260),
        panel_fields: { incident_env: 'A2', incident_timeline: [], failure_process: { axis: 'time', nodes: [] }, upstream_timeline: [] },
      })
      const { ctx, handlers } = makeFakeCtx({ webServer: false })
      let startCalls = 0
      let release
      const gate = new Promise((resolve) => { release = resolve })
      let entered = false
      apply(ctx, {
        repo: root,
        runStore: async (args) => {
          if (args.command === 'report-start') {
            startCalls += 1
            if (startCalls === 1) return { ok: false, code: 'E_LOCK_TIMEOUT', message: 'trace write lock timeout' }
          }
          return await runStore(args)
        },
        reportModel: async () => { entered = true; await gate; return reportJson },
        reportLint: () => ({ ok: true, output: '' }),
      })
      const sessionId = 'session-start-retry'
      const session = makeFakeSession(root, sessionId)
      const send = async (ev) => {
        session.events.push(ev)
        session.seq = Math.max(session.seq, ev.seq)
        for (const h of handlers['session/event'] || []) h(session, ev)
      }
      const findTrace = async (re) => {
        for (let i = 0; i < 200; i++) {
          const files = await readdir(join(root, 'traces'))
          for (const f of files) {
            if (!f.endsWith('.yaml') || f.startsWith('.')) continue
            const text = await readFile(join(root, 'traces', f), 'utf8')
            if (text.includes(`harness_session: ${sessionId}`) && re.test(text)) return text
          }
          await new Promise((r) => setTimeout(r, 30))
        }
        return ''
      }
      await send(user(1, 1000, '/diagnose HCCL 报错'))
      await send(assistant(2, 1100, 'n1', [{ step: 1, action: 'triage', output: '先查', reason: '端口越界', routed: [], scope: 'full' }]))
      await send(assistant(3, 1150, 'n2', [HIT]))
      await send({ seq: 4, time: 1200, type: 'turn/end', data: {} })
      const stopping = handlers['agent/turn-stopping'][0]({ agent: { session } })
      const runningText = await findTrace(/report_status: '?running/)
      assert.match(runningText, /report_status: '?running/)
      assert.match(runningText, /report_started_at: '?\d{4}-/)
      assert.equal(startCalls, 2, 'the first failed report-start must be retried exactly once')
      for (let i = 0; i < 200 && !entered; i++) await new Promise((r) => setTimeout(r, 10))
      assert.equal(entered, true)
      release()
      await stopping
      assert.match(await findTrace(/report_status: ok/), /report_status: ok/)
      assert.doesNotMatch(runningText, /report_error: report-start/)
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  await test('report-start failure is written to the trace and report generation still completes', async () => {
    const root = await makeRoot()
    try {
      const reportJson = JSON.stringify({
        report_md: '## 0 基本信息\n最后更新：2026-12-17\n' + 'x'.repeat(260),
        panel_fields: { incident_env: 'A2', incident_timeline: [], failure_process: { axis: 'time', nodes: [] }, upstream_timeline: [] },
      })
      const { ctx, handlers, routes } = makeFakeCtx({ webServer: true })
      let startCalls = 0
      let release
      const gate = new Promise((resolve) => { release = resolve })
      apply(ctx, {
        repo: root,
        runStore: async (args) => {
          if (args.command === 'report-start') {
            startCalls += 1
            return { ok: false, code: 'E_NOT_FOUND', message: '未找到目标 Trace' }
          }
          return await runStore(args)
        },
        reportModel: async () => { await gate; return reportJson },
        reportLint: () => ({ ok: true, output: '' }),
      })
      const sessionId = 'session-start-dead'
      const session = makeFakeSession(root, sessionId)
      const send = async (ev) => {
        session.events.push(ev)
        session.seq = Math.max(session.seq, ev.seq)
        for (const h of handlers['session/event'] || []) h(session, ev)
      }
      const findTrace = async (re) => {
        for (let i = 0; i < 200; i++) {
          const files = await readdir(join(root, 'traces'))
          for (const f of files) {
            if (!f.endsWith('.yaml') || f.startsWith('.')) continue
            const text = await readFile(join(root, 'traces', f), 'utf8')
            if (text.includes(`harness_session: ${sessionId}`) && re.test(text)) return text
          }
          await new Promise((r) => setTimeout(r, 30))
        }
        return ''
      }
      await send(user(1, 1000, '/diagnose HCCL 报错'))
      await send(assistant(2, 1100, 'n1', [{ step: 1, action: 'triage', output: '先查', reason: '端口越界', routed: [], scope: 'full' }]))
      await send(assistant(3, 1150, 'n2', [HIT]))
      await send({ seq: 4, time: 1200, type: 'turn/end', data: {} })
      await handlers['agent/turn-stopping'][0]({ agent: { session } })
      const failedText = await findTrace(/report_status: ['"]?failed/)
      assert.match(failedText, /report_status: ['"]?failed/)
      assert.match(failedText, /report_error: ['"]?report-start: E_NOT_FOUND/)
      assert.equal(startCalls, 2, 'report-start must be attempted twice before failing visibly')
      const missing = await callOffloadRoute(routes, 'POST', '/report-retry', JSON.stringify({ sessionId: 'session-nope' }))
      assert.equal(missing.ok, false)
      assert.equal(missing.code, 'E_NO_SESSION')
      release()
      const okText = await findTrace(/report_status: ok/)
      assert.match(okText, /report_status: ok/)
      assert.match(okText, /report_error: ['"]{2}/)
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  await test('report-retry endpoint forces a new report after a failed report job', async () => {
    const root = await makeRoot()
    try {
      const reportJson = JSON.stringify({
        report_md: '## 0 基本信息\n最后更新：2026-12-17\n' + 'x'.repeat(260),
        panel_fields: { incident_env: 'A2', incident_timeline: [], failure_process: { axis: 'time', nodes: [] }, upstream_timeline: [] },
      })
      const { ctx, handlers, routes } = makeFakeCtx({ webServer: true })
      let modelCalls = 0
      let failModel = true
      apply(ctx, {
        repo: root,
        reportModel: async () => {
          modelCalls += 1
          if (failModel) throw new Error('model unavailable')
          return reportJson
        },
        reportLint: () => ({ ok: true, output: '' }),
      })
      const sessionId = 'session-retry'
      const session = makeFakeSession(root, sessionId)
      const send = async (ev) => {
        session.events.push(ev)
        session.seq = Math.max(session.seq, ev.seq)
        for (const h of handlers['session/event'] || []) h(session, ev)
      }
      const findTrace = async (re) => {
        for (let i = 0; i < 200; i++) {
          const files = await readdir(join(root, 'traces'))
          for (const f of files) {
            if (!f.endsWith('.yaml') || f.startsWith('.')) continue
            const text = await readFile(join(root, 'traces', f), 'utf8')
            if (text.includes(`harness_session: ${sessionId}`) && re.test(text)) return text
          }
          await new Promise((r) => setTimeout(r, 30))
        }
        return ''
      }
      await send(user(1, 1000, '/diagnose HCCL 报错'))
      await send(assistant(2, 1100, 'n1', [{ step: 1, action: 'triage', output: '先查', reason: '端口越界', routed: [], scope: 'full' }]))
      await send(assistant(3, 1150, 'n2', [HIT]))
      await send({ seq: 4, time: 1200, type: 'turn/end', data: {} })
      await handlers['agent/turn-stopping'][0]({ agent: { session } })
      const failedText = await findTrace(/report_status: ['"]?failed/)
      assert.match(failedText, /report_error: model unavailable/)
      const callsWhenFailed = modelCalls
      failModel = false
      const retried = await callOffloadRoute(routes, 'POST', '/report-retry', JSON.stringify({ sessionId }))
      assert.equal(retried.ok, true)
      const okText = await findTrace(/report_status: ok/)
      assert.match(okText, /report_status: ok/)
      assert.equal(modelCalls, callsWhenFailed + 1, 'forced retry runs the report model again after failure')
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  await test('plugin integration: receipt-lost trace_note lands in the trace after turn/end', async () => {
    const root = await makeRoot()
    try {
      const { ctx, handlers } = makeFakeCtx({ webServer: false })
      apply(ctx, {
        repo: root,
        reportModel: async () => { throw new Error('report must not run without report: true') },
        reportLint: () => ({ ok: true, output: '' }),
      })
      const sessionId = 'session-lost-int'
      const session = makeFakeSession(root, sessionId, { autoReceipts: false })
      const send = async (ev) => {
        session.events.push(ev)
        session.seq = Math.max(session.seq, ev.seq)
        for (const h of handlers['session/event'] || []) h(session, ev)
      }
      const traceText = async () => {
        const files = (await readdir(join(root, 'traces'))).filter((f) => f.endsWith('.yaml') && !f.startsWith('.'))
        let text = ''
        for (const f of files) text += await readFile(join(root, 'traces', f), 'utf8')
        return text
      }
      await send(user(1, 1000, '/diagnose HCCL 报错'))
      await send(assistant(2, 1100, 'lost-int', [{ step: 1, action: 'triage', output: '先查端口', reason: '报错签名', routed: [], scope: 'full' }]))
      // 回合还没结束：无回执的调用保持 pending，不写进 trace。
      await new Promise((r) => setTimeout(r, 120))
      const before = await traceText()
      assert.doesNotMatch(before, /action: triage/)
      assert.doesNotMatch(before, /missing_note_receipt/)
      await send({ seq: 3, time: 1200, type: 'turn/end', data: {} })
      let text = ''
      for (let i = 0; i < 120 && !/missing_note_receipt/.test(text); i++) {
        await new Promise((r) => setTimeout(r, 30))
        text = await traceText()
      }
      assert.match(text, /action: triage/)
      assert.match(text, /missing_note_receipt/)
      assert.match(text, /note_id: lost-int:0/)
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  await test('plugin integration: lightweight report off skips report model and marks trace', async () => {
    const root = await makeRoot()
    try {
      await writeFile(join(root, '.local', 'settings.json'), JSON.stringify({ trace_offload: { enabled: true, report: 'off' } }), 'utf8')
      assert.equal(normalizeConfig({ enabled: true, report: 'off' }).report, 'off')
      assert.equal(normalizeConfig({ enabled: true }).report, 'full')
      assert.match(buildMainBypassContext('off'), /轻量档/)
      assert.match(buildMainBypassContext('off'), /不需要带 report: true/)
      const { ctx, handlers, registeredTools } = makeFakeCtx()
      let reportCalls = 0
      apply(ctx, {
        repo: root,
        reportModel: async () => { reportCalls += 1; throw new Error('lightweight must not call report model') },
        reportLint: () => ({ ok: true, output: '' }),
      })
      assert.equal(registeredTools.length, 2)
      const session = makeFakeSession(root, 'session-light')
      const send = async (ev) => {
        session.events.push(ev)
        session.seq = Math.max(session.seq, ev.seq)
        for (const h of handlers['session/event'] || []) h(session, ev)
      }
      await send(user(1, 1000, '/diagnose HCCL 报错'))
      await send(assistant(2, 1100, 'n1', [{ step: 1, action: 'triage', output: '先查', reason: '端口越界', routed: ['inference/vllm-ascend'], scope: 'full' }]))
      await send(assistant(3, 1200, 'n2', [HIT]))
      await send({ seq: 4, time: 1250, type: 'turn/end', data: {} })
      let file = ''
      for (let i = 0; i < 80 && !file; i++) {
        await new Promise((r) => setTimeout(r, 50))
        const files = await import('node:fs/promises').then((m) => m.readdir(join(root, 'traces')))
        const cand = files.find((f) => f.endsWith('.yaml') && !f.startsWith('.'))
        if (cand) file = cand
      }
      assert.ok(file, 'lightweight trace should be written')
      await new Promise((r) => setTimeout(r, 200))
      assert.equal(reportCalls, 0)
      const txt = await readFile(join(root, 'traces', file), 'utf8')
      assert.match(txt, /report_mode: ['"]?off/)
      assert.match(txt, /action: hit/)
      assert.doesNotMatch(txt, /report_status: ok/)
      const files = await import('node:fs/promises').then((m) => m.readdir(join(root, 'traces')))
      assert.equal(files.some((f) => f.endsWith('.report.md')), false)
      const { stdout } = await runPython([
        join(REPO, 'dsh-plugins/dsh-sleuth-copilot/lib/copilot_state.py'),
        '--root', REPO, '--traces', join(root, 'traces'), '--session', 'session-light',
      ], { maxBuffer: 4 * 1024 * 1024 })
      const state = JSON.parse(stdout)
      assert.equal(state.ok, true)
      assert.equal(state.bound.extra.reportMode, 'off')
      assert.equal(state.bound.extra.hasReport, false)
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  await test('plugin integration: pending resume receipt does not create a second trace', async () => {
    const root = await makeRoot()
    try {
      const oldInfo = buildPlan({
        sessionId: 'session-old-trace',
        events: [
          user(1, 1000, '/diagnose 旧问题'),
          assistant(2, 1100, 'old1', [{ step: 1, action: 'triage', output: '先查', reason: '旧理由', routed: ['inference/vllm-ascend'], scope: 'full', summary: '旧摘要' }]),
        ],
        options: { nowMs: 1200, filename: 'old-trace.yaml' },
      })
      const oldRes = await runStore({ root, plan: oldInfo.plan })
      assert.ok(oldRes.ok)
      const oldBefore = await readFile(oldRes.path, 'utf8')
      const { ctx, handlers } = makeFakeCtx()
      apply(ctx, {
        repo: root,
        reportModel: async () => { throw new Error('no report should be generated here') },
        reportLint: () => ({ ok: true, output: '' }),
      })
      const session = makeFakeSession(root, 'session-resume-pending', { autoReceipts: false })
      const send = async (ev) => {
        session.events.push(ev)
        session.seq = Math.max(session.seq, ev.seq)
        for (const h of handlers['session/event'] || []) h(session, ev)
      }
      await send(user(1, 2000, '/resume-diagnosis old-trace'))
      // 同一条 assistant 消息里先调 read，再带 resume_from 的 trace_note；read 回执先到。
      await send({
        seq: 2, time: 2100, type: 'assistant/message',
        data: {
          message: {
            role: 'assistant',
            content: [
              { type: 'tool-call', id: 'read-1', name: 'read', arguments: { path: 'knowledge/x.yaml' } },
              { type: 'tool-call', id: 'note-resume', name: 'trace_note', arguments: JSON.stringify({ notes: [{ step: 2, action: 'resume', output: '续接旧 trace', reason: '读旧 trace', scope: 'full', resume_from: 'old-trace' }] }) },
            ],
          },
        },
      })
      await send({ seq: 3, time: 2200, type: 'tool/result', data: { message: { role: 'tool', toolCallId: 'read-1', content: [{ type: 'text', text: 'evidence' }] } } })
      await new Promise((r) => setTimeout(r, 200))
      const during = (await readdir(join(root, 'traces'))).filter((f) => f.endsWith('.yaml'))
      assert.deepEqual(during, ['old-trace.yaml'], 'pending resume receipt must not create a new trace')
      assert.equal(await readFile(oldRes.path, 'utf8'), oldBefore)

      await send(noteReceipt(4, 2300, 'note-resume'))
      let after = ''
      for (let i = 0; i < 80; i++) {
        await new Promise((r) => setTimeout(r, 50))
        after = await readFile(oldRes.path, 'utf8')
        if (/offload_resume_session: session-resume-pending/.test(after)) break
      }
      assert.match(after, /offload_resume_session: session-resume-pending/)
      assert.match(after, /action: resume/)
      const filesAfter = (await readdir(join(root, 'traces'))).filter((f) => f.endsWith('.yaml'))
      assert.deepEqual(filesAfter, ['old-trace.yaml'])
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  await test('plugin integration: new-session resume writes old trace and revises the same report', async () => {
    const root = await makeRoot()
    try {
      const { ctx, handlers, registeredTools } = makeFakeCtx()
      let reportCalls = 0
      const prompts = []
      const reportMd = (n) => `## 0 基本信息
最后更新：2026-12-16
${'x'.repeat(80)}

## 1 TL;DR
续接后的结论与下一步。${'x'.repeat(30)}

## 2 背景与现场材料
背景${'x'.repeat(80)}

## 3 证据链
\`\`\`bash
grep -n error x.log
\`\`\`
证据${'x'.repeat(120)}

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
状态${'x'.repeat(60)}

## 10 修订记录
第 ${n} 次修订`
      apply(ctx, {
        repo: root,
        reportModel: async (args) => {
          reportCalls += 1
          prompts.push(args.prompt)
          return JSON.stringify({
            report_md: reportMd(reportCalls),
            panel_fields: { incident_env: reportCalls === 1 ? '旧环境' : '旧环境 + 新证据', incident_timeline: [], failure_process: { axis: 'time', nodes: [] }, upstream_timeline: [] },
          })
        },
        reportLint: () => ({ ok: true, output: '' }),
      })
      assert.equal(registeredTools.length, 2)
      const mkSend = (session) => async (ev) => {
        session.events.push(ev)
        session.seq = Math.max(session.seq, ev.seq)
        for (const h of handlers['session/event'] || []) h(session, ev)
      }
      const oldSession = makeFakeSession(root, 'session-old')
      const sendOld = mkSend(oldSession)
      await sendOld(user(1, 1000, '/diagnose HCCL 报错'))
      await sendOld(assistant(2, 1100, 'old-triage', [{ step: 1, action: 'triage', output: '先查端口', reason: '报错签名', routed: ['inference/vllm-ascend'], scope: 'full' }]))
      await sendOld(assistant(3, 1200, 'old-hit', [HIT]))
      await sendOld({ seq: 4, time: 1250, type: 'turn/end', data: {} })
      let file = ''
      for (let i = 0; i < 80 && !file; i++) {
        await new Promise((r) => setTimeout(r, 50))
        const files = await import('node:fs/promises').then((m) => m.readdir(join(root, 'traces')))
        for (const cand of files.filter((f) => f.endsWith('.yaml') && !f.startsWith('.'))) {
          const txt = await readFile(join(root, 'traces', cand), 'utf8')
          if (/harness_session: session-old/.test(txt) && /report_status: ok/.test(txt)) file = cand
        }
      }
      assert.ok(file, 'old session report should be generated')
      assert.equal(reportCalls, 1)
      const oldReportPath = join(root, 'traces', file.replace(/\.yaml$/, '.report.md'))
      assert.match(await readFile(oldReportPath, 'utf8'), /第 1 次修订/)
      const oldTraceBefore = await readFile(join(root, 'traces', file), 'utf8')
      assert.match(oldTraceBefore, /action: hit/)

      const newSession = makeFakeSession(root, 'session-new')
      const sendNew = mkSend(newSession)
      const resumeStem = file.replace(/\.yaml$/, '')
      await sendNew(user(1, 2000, '/resume-diagnosis 继续上次那个'))
      await sendNew(assistant(2, 2100, 'new-resume', [{ step: 2, action: 'resume', output: '续接旧单，恢复到第 2 步', reason: '读旧 trace 和报告', scope: 'full', resume_from: resumeStem }]))
      await sendNew({ seq: 3, time: 2200, type: 'tool/call', data: { callId: 'new-read', name: 'read', arguments: { path: 'knowledge/x.yaml' } } })
      await sendNew(assistant(4, 2300, 'new-hit', [{ step: 3, action: 'hit', case: 'DEMO-CASE-1', output: '结合新证据确认根因', reason: '旧结论加新证据', summary: '续接后的摘要', report: true, transition: { to: 'resolved', kind: 'root_cause', severity: 'benign', fix_emitted: true, stop_reason: 'resolved_confirmed' } }]))
      await sendNew({ seq: 5, time: 2350, type: 'turn/end', data: {} })
      let newTrace = ''
      for (let i = 0; i < 100; i++) {
        await new Promise((r) => setTimeout(r, 50))
        newTrace = await readFile(join(root, 'traces', file), 'utf8')
        if (/report_status: ok/.test(newTrace) && /第 2 次修订/.test(await readFile(oldReportPath, 'utf8'))) break
      }
      assert.equal(reportCalls, 2)
      assert.match(prompts[1], /第 1 次修订/, 'revised report prompt should carry the previous report')
      assert.match(newTrace, /harness_session: session-old/)
      assert.match(newTrace, /harness_session: session-new/)
      assert.match(newTrace, /action: resume/)
      assert.match(newTrace, /action: triage/)
      assert.match(newTrace, /action: hit/)
      assert.match(newTrace, /current_step: 3/)
      assert.match(newTrace, /summary: 续接后的摘要/)
      assert.match(newTrace, /offload_seq_offset: 4/)
      assert.match(newTrace, /report_basis_seq: 9/)
      assert.match(newTrace, /report_status: ok/)
      assert.match(await readFile(oldReportPath, 'utf8'), /第 2 次修订/)
      const filesAfter = await import('node:fs/promises').then((m) => m.readdir(join(root, 'traces')))
      assert.equal(filesAfter.filter((f) => f.endsWith('.yaml')).length, 1, 'resume should not create a second trace file')
      const { stdout: boundOut } = await runPython([
        join(REPO, 'dsh-plugins/dsh-sleuth-copilot/lib/copilot_state.py'),
        '--root', REPO, '--traces', join(root, 'traces'), '--session', 'session-new',
      ], { maxBuffer: 4 * 1024 * 1024 })
      const bound = JSON.parse(boundOut)
      assert.equal(bound.ok, true)
      assert.ok(bound.bound, 'panel should bind the resuming session to the old trace')
      assert.equal(bound.bound.file, file)
      assert.ok((bound.bound.extra.resumeSessions || []).includes('session-new'))
    } finally { await rm(root, { recursive: true, force: true }) }
  })

  console.log(`host smoke ok: ${passed} groups`)
}

function makeFakeCtx(options = {}) {
  const handlers = {}
  const registeredTools = []
  const guards = []
  const promptEntries = []
  const routes = []
  const services = {
    tools: {
      register(tool) { registeredTools.push(tool); return () => {} },
      guard(fn) { guards.push(fn); return () => {} },
      get() { return undefined },
      getAll() { return [] },
    },
    systemPrompt: { context(entry) { promptEntries.push(entry); return () => {} } },
    llm: { stream() { throw new Error('no live llm in test') } },
    agents: { get() { return null }, list() { return [] } },
    webServer: { register(route) { routes.push(route); return () => {} } },
  }
  if (options.webServer === false) delete services.webServer
  function child(names) {
    const c = {
      effect(fn) { try { const r = fn(); if (typeof r === 'function') void r } catch {} },
      get(name) { return services[name] },
    }
    for (const n of names) c[n] = services[n]
    return c
  }
  const ctx = {
    inject(names, cb) {
      const r = cb(child(names))
      if (typeof r === 'function') void r
    },
    on(event, fn) { (handlers[event] ||= []).push(fn); return () => {} },
    get(name) { return services[name] },
    effect(fn) { try { const r = fn(); if (typeof r === 'function') void r } catch {} },
  }
  return { ctx, handlers, registeredTools, guards, promptEntries, routes }
}

async function callOffloadRoute(routes, method, pathname, body) {
  const route = routes.find((r) => r && r.path === '/trace-offload/api')
  assert.ok(route, 'offload HTTP route should be registered')
  let raw = ''
  const res = {
    setHeader() {},
    writeHead() {},
    end(text) { raw = String(text || '') },
  }
  const req = {
    method,
    url: `/trace-offload/api${pathname}`,
    async *[Symbol.asyncIterator]() { if (body !== undefined) yield body },
  }
  await route.handler(req, res)
  return JSON.parse(raw)
}

function makeFakeSession(root, id, options = {}) {
  const s = {
    id, seq: 0, events: [],
    header: { cwd: root, origin: 'main' },
    snapshotEvents(from, to) { return s.events.filter((e) => e.seq >= from && e.seq <= to) },
    requestContext() { return {} },
    requestHeader() { return {} },
  }
  // 真实 DSH 会在 trace_note 工具返回后落一条 tool/result；测试夹具用同一 seq 补一条成功回执，
  // 不改变原有事件序号断言。需要验证「等待回执 / 整条拒绝」的用例直接用 rawBuildPlan 显式构造回执。
  const rawEvents = s.events
  const rawPush = rawEvents.push.bind(rawEvents)
  if (options.autoReceipts !== false) {
    rawEvents.push = (...items) => {
      for (const ev of items) {
        rawPush(ev)
        for (const call of traceNoteCallsIn(ev)) {
          rawPush(noteReceipt(call.seq, call.ts, call.id))
        }
      }
      return rawEvents.length
    }
  }
  return s
}

main().catch((err) => { console.error(err); process.exit(1) })

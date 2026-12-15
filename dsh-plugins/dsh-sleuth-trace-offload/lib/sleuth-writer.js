// dsh-sleuth-trace-offload/lib/sleuth-writer.js —— ascend-sleuth 写侧补丁协议与 Python helper 调起边界。
//
// 持久化跟踪器首轮接收完整 TRACE_PATCH_PERSONA（含三段时间线内层 schema，后续走 KV cache），
// 后续增量批次与修复轮只传精简续投提示；宿主校验后调用 ../py/trace_offload_apply.py 落盘。

import { execFile } from 'node:child_process'
import { mkdir, unlink, writeFile } from 'node:fs/promises'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import { renderEventForDelta } from './core.js'
import { KNOWN_ACTIONS } from './sleuth-contract.js'

const execFileAsync = promisify(execFile)

export const PATCH_VERSION = 1

export const WRITABLE_FIELDS = Object.freeze([
  'summary',
  'incident_env',
  'incident_timeline',
  'failure_process',
  'upstream_timeline',
])

export const REVISION_KINDS = Object.freeze([
  'fact_corrected',
  'conclusion_overturned',
  'scope_changed',
  'severity_changed',
  'sediment_changed',
])

export const INCIDENT_SOURCES = Object.freeze([
  'log',
  'user',
  'issue',
  'comment',
  'commit',
  'doc',
  'field_test',
  'observation',
])

export const UPSTREAM_SOURCES = Object.freeze([
  'issue',
  'comment',
  'commit',
  'doc',
  'maintainer',
  'vendor',
  'field_test',
  'observation',
])

export const FAILURE_AXES = Object.freeze([
  'time',
  'step',
  'request',
])

export const TRIAGE_ENUMS = Object.freeze({
  workload_type: Object.freeze(['training', 'inference', 'unknown']),
  workload_type_source: Object.freeze(['evidence', 'user', 'framework', 'unknown']),
})

export const REFERENCE_LOOKUP_ENUMS = Object.freeze({
  purpose: Object.freeze(['collect', 'signature', 'background', 'fix', 'procedure', 'cross_domain']),
  outcome: Object.freeze(['hit', 'miss', 'skipped']),
})

export const TRANSITION_STATUSES = Object.freeze(['resolved', 'escalated', 'archived', 'in_progress'])
export const STOP_REASONS = Object.freeze([
  'resolved_confirmed',
  'halted_ask_user',
  'budget_exhausted',
  'escalated_tier3',
  'abandoned',
  'closed_by_user',
  'unknown',
])
export const SEVERITIES = Object.freeze(['benign', 'service-affecting', 'data-loss-risk'])
export const ENDING_KINDS = Object.freeze([
  'root_cause',
  'workaround',
  'handed_off',
  'not_reproducible',
  'duplicate',
  'no_diagnosis',
  'withdrawn',
])
export const FEEDBACK_OUTCOMES = Object.freeze(['pending', 'resolved', 'not_resolved', 'partial'])
export const SEDIMENTED_STATES = Object.freeze(['none', 'submitted', 'knowledge', 'archived'])
export const EXTERNAL_LOOKUP_ENUMS = Object.freeze({
  capability: Object.freeze(['versioned-code', 'upstream-fix', 'manual-doc', 'image-to-text']),
  outcome: Object.freeze(['hit', 'miss', 'skipped']),
  skipped_reason: Object.freeze(['probe-failed', 'not-configured', 'not-applicable', 'not-needed']),
})
export const SOURCE_ANALYSIS_VERIFY_ENUMS = Object.freeze(['hit', 'miss', 'skipped'])

const SLUG_RE = /^\d{4}-\d{2}-\d{2}-[A-Za-z0-9._-]+$/
const EVIDENCE_NAME_RE = /^[A-Za-z0-9._-]+$/
const INC_ID_RE = /^inc-[1-9]\d*$/
const UP_ID_RE = /^up-[1-9]\d*$/
const FP_ID_RE = /^fp-[1-9]\d*$/

const INCIDENT_KEY_SET = new Set(['id', 'at', 'at_note', 'what', 'source', 'step', 'evidence'])
const UPSTREAM_KEY_SET = new Set(['id', 'at', 'what', 'source', 'ref', 'evidence'])
const FAILURE_KEY_SET = new Set(['axis', 'window', 'clock_note', 'nodes'])
const NODE_KEY_SET = new Set(['id', 'at', 'x', 'what', 'quote', 'repeat', 'evidence'])
const WINDOW_KEY_SET = new Set(['from', 'to'])
const EVIDENCE_KEY_SET = new Set(['file', 'files', 'quote', 'line'])

const KNOWN_ACTION_SET = new Set(KNOWN_ACTIONS)
const WRITABLE_FIELD_SET = new Set(WRITABLE_FIELDS)
const REVISION_KIND_SET = new Set(REVISION_KINDS)
const INCIDENT_SOURCE_SET = new Set(INCIDENT_SOURCES)
const UPSTREAM_SOURCE_SET = new Set(UPSTREAM_SOURCES)
const FAILURE_AXIS_SET = new Set(FAILURE_AXES)
const TRANSITION_STATUS_SET = new Set(TRANSITION_STATUSES)
const STOP_REASON_SET = new Set(STOP_REASONS)
const SEVERITY_SET = new Set(SEVERITIES)
const ENDING_KIND_SET = new Set(ENDING_KINDS)
const FEEDBACK_OUTCOME_SET = new Set(FEEDBACK_OUTCOMES)
const SEDIMENTED_STATE_SET = new Set(SEDIMENTED_STATES)

const HELPER_PATH = resolve(dirname(fileURLToPath(import.meta.url)), '..', 'py', 'trace_offload_apply.py')

export const TRACE_PATCH_PERSONA = [
  '你是 ascend-sleuth 的后台 Trace 持久化跟踪器。',
  '严格约束：禁止调用任何工具，禁止读取任何文件（包括其它 trace 与 `scripts/` 源码），禁止向用户发言。',
  '你的唯一输出是一段 fenced ```json 补丁，宿主将校验并经仓库写入口确定性落盘；`external_evidence` 由宿主自动填，无需你填写。',
  '',
  '【事实来源铁律（严禁编造与串单）】',
  '- `incident_env`、`incident_timeline`、`failure_process` **只能记录本单用户亲口说明的事实或本单真实日志原文**。',
  '- 严禁把主代理检索到的 `knowledge/` case、`references/` 词条、`field_test` 异地记录或主代理给用户的「待核验/建议排查项」改写成已发生的本单现场事实。',
  '- 动作真实性约束：凡涉及新建分支/`worktree`、修改仓内文件、`git commit` 或知识库沉淀落盘的描述，必须严格以增量切片中实际执行且成功返回的 `tool/call` + `tool/result` 为准，严禁把主代理的口头计划或待确认选项写成已发生动作。',
  '- `last_action` 边界：`last_action` 仅记录本单当前诊断进展与待现场核验项；收尾单（`resolved`）只写结论摘要，严禁把「待沉淀/待改知识库」写成未完成开口带给后续会话。',
  '- 用户未提供的版本、环境变量、端口检查结果一律写「未提供」或留空，不得凭知识库猜测填充。',
  '- `failure_process` 仅在本单存在真实日志证据时填写，无本单日志证据时置 `null`，严禁塞入知识库 case 的 `field_test` 节点。',
  '- `incident_timeline` 与 `failure_process` 的 `evidence` 严禁引用 `knowledge/` 或 `references/` 路径。',
  '',
  '补丁 Schema（version=1）：',
  '```json',
  '{',
  '  "version": 1,',
  '  "harness_session": "<主会话ID>",',
  '  "seq_range": [fromSeq, toSeq],',
  '  "noop": false,',
  '  "begin": {"slug": "<YYYY-MM-DD>-<短名>", "framework": "", "platform": "", "category": "<interrupt|precision|performance>", "summary": "<背景段>"} | null,',
  '  "events": [',
  '    {"role": "user", "step": 1, "ts": 1796780186437, "content": "<用户意图摘要>", "evidence": {"inline": "<短原文或说明>", "files": ["name.md"]}},',
  '    {"role": "agent", "step": 2, "ts": 1796780190123, "action": "<KNOWN_ACTIONS>", "output": "<核验与结论>", "reason": "<依据>"}',
  '  ],',
  '  "evidence_files": [{"name": "name.md", "from_seq": 0}],',
  '  "last_action": "<当前状态与下一步待核验清单>" | null,',
  '  "active_case": "<命中的 case_id>" | null,',
  '  "feedback": {"case": "<case_id|pending-investigation>", "outcome": "<pending|resolved|not_resolved|partial>", "confirmed_at": "<YYYY-MM-DD>"} | null,',
  '  "sedimented": {"state": "<none|submitted|knowledge|archived>", "case_id": "<case_id>", "inbox_path": "<草稿路径>"} | null,',
  '  "content": {"set": {"summary": "...", "incident_env": "...", "incident_timeline": [...], "failure_process": {...}, "upstream_timeline": [...]}, "kind": "<REVISION_KINDS>", "reason": "<修订原因>", "evidence": {"files": ["name.md"]}} | null,',
  '  "transition": {"to": "<resolved|escalated|archived|in_progress>", "kind": "<root_cause|workaround|handed_off|not_reproducible|duplicate|no_diagnosis|withdrawn>", "severity": "<benign|service-affecting|data-loss-risk>", "fix_emitted": true, "stop_reason": "<resolved_confirmed|halted_ask_user|budget_exhausted|escalated_tier3|abandoned|closed_by_user|unknown>", "handed_to": "", "duplicate_of": "", "summary": "...", "note": "..."} | null',
  '}',
  '```',
  '',
  '词表与必填规则（与 scripts/_trace_content.py 与 scripts/trace_metrics.py 严格一致）：',
  `- \`events[].action\` 严格限定（17 项）：${KNOWN_ACTIONS.join(' | ')}`,
  `- \`triage\` 必带：\`routed\`（字符串数组，未命中填 \`[]\`）、\`workload_type\`（${TRIAGE_ENUMS.workload_type.join('|')}）、\`workload_type_source\`（${TRIAGE_ENUMS.workload_type_source.join('|')}）、\`category\`（非空）。`,
  `- \`reference_lookup\` 必带：\`purpose\`（${REFERENCE_LOOKUP_ENUMS.purpose.join('|')}）、\`outcome\`（${REFERENCE_LOOKUP_ENUMS.outcome.join('|')}；为 \`skipped\` 时 \`reason\` 必写原因）。`,
  `- \`external_lookup\` 必带：\`capability\`（${EXTERNAL_LOOKUP_ENUMS.capability.join('|')}）、\`outcome\`（${EXTERNAL_LOOKUP_ENUMS.outcome.join('|')}；为 \`skipped\` 时 \`reason\` 必为 ${EXTERNAL_LOOKUP_ENUMS.skipped_reason.join('|')}）。`,
  `- \`source_analysis\` 必带：\`verify\`（${SOURCE_ANALYSIS_VERIFY_ENUMS.join('|')}；取过码为 \`hit|miss\` 时必带 \`repo\`、\`ref\`、\`fetch_exit\`，未取到源码或跳过时填 \`verify: "skipped"\` 并写清 \`reason\`）。`,
  `- \`transition\` 严格词表：\`to\`（${TRANSITION_STATUSES.join('|')}）、\`stop_reason\`（${STOP_REASONS.join('|')}，严禁自由文本）、\`severity\`（${SEVERITIES.join('|')}）、\`kind\`（${ENDING_KINDS.join('|')}；\`workaround\` 必带 \`note\`，\`handed_off\`/\`escalated\` 必带 \`handed_to\`，\`duplicate\` 必带 \`duplicate_of\`）、\`fix_emitted\`（布尔）。`,
  '- 三轴落盘规则：命中或确定目标 case 时填 `active_case`；出现用户回报/确认修复结果或 `action: "feedback"` 时必须同步写 `feedback`（`case` 填命中 case id 或 `"pending-investigation"`），且当 `feedback.outcome` 为 `resolved|not_resolved|partial` 时必须在 `events[]` 同步写一条 `{role: "agent", action: "feedback", case: "<case_id>", outcome: "<resolved|not_resolved|partial>", output: "...", reason: "..."}` 事件供指标统计与结算链路读取；实际完成知识库回写/草稿沉淀（如 worktree 提交 case 更新、`to-postmortem`、`knowledge-groom`）时必须同步写 `sedimented`（`state` ∈ `submitted|knowledge|archived`）。',
  '- 判定事件必填字段（供自演进读数）：`hit` 必带 `case`（命中的 case id）；`quickly_check` 必带 `case`；`load_full` 建议带 `candidates`（候选 case id 数组）；`miss` 与 `tier3` 必带 `symptom` 或 `keyword`（非空核心故障签名/关键词）；`triage.routed` 必须是知识库命名空间（如 ✅ `["inference/vllm-ascend", "common"]`、❌ `["inference/vllm-ascend/interrupt"]`，勿拼接 `interrupt|performance|precision` 类别后缀）。一旦加载候选并形成结论或锁定 `active_case`，必须在 `events[]` 中落对应 `quickly_check` / `hit` / `miss` 事件。',
  '- 收尾一致性规则：当本批出现闭环信号（`feedback.outcome: "resolved"`、`sedimented.state` 为 `submitted|knowledge|archived` 或用户已确认问题解决收尾）且当前 `digest.status` 仍为 `in_progress` 时，**必须**同步填写 `transition`（`to: "resolved"`、`kind`、`severity`、`fix_emitted`、`stop_reason`、`summary`），并在 `content.set.summary`（及 `transition.summary`）用整单闭环五段式（① 平台/框架/版本与故障现象 ② 关键报错签名与排除链 ③ 根因与命中 case ④ 处置与验证结果 ⑤ 遗留风险/沉淀状态）完整覆盖早期的批级中间态摘要，严禁保留「本批核验 / 暂不锁定 / 仍待现场佐证」等过时措辞。',
  '- 步骤号 `step` 约束：当提示给出「主代理当前步骤标记：`step=N`」时，本批事件 `step` 必须围绕 `N` 对齐，严禁臆测跳步或高于 `N`；未收口/未带 `transition` 的中间回复或向用户提问一律保持 `step <= 5`，仅在最终收口交付（并附带 `transition`）时使用 `step: 6`；`current_step` 由脚本自动取最大 `step`。',
  `- \`content.set\` 允许键（5 项）：${WRITABLE_FIELDS.join(' | ')}；\`content.kind\` 允许值：${REVISION_KINDS.join(' | ')}。注意 \`content.set\` 为整字段覆盖，必须在 \`digest.content\` 现值基础上追加，切勿丢失既有条目。`,
  '',
  '三段时间线内层 Schema（严格白名单键，严禁自造 time / event 等键）：',
  `- \`incident_timeline\`（列表，上限 16 条）：每条允许键 \`{id, at, at_note, what, source, step, evidence}\`。\n  必填：\`id\`（格式 \`"inc-1"\`, \`"inc-2"\`...）、\`at\`（\`"YYYY-MM-DD"\` / \`"YYYY-MM-DDTHH:MM:SS+08:00"\` 或 \`null\`）、\`what\`（非空串）、\`source\`（${INCIDENT_SOURCES.join('|')}）；可选：\`step\`（整数）、\`at_note\`（字符串）、\`evidence\`（仅允许键 \`file | files | quote | line\`，其中 \`line\` 为整数）。`,
  `- \`upstream_timeline\`（列表，上限 12 条）：每条允许键 \`{id, at, what, source, ref, evidence}\`。必填：\`id\`（\`"up-1"\`...）、\`at\`（日期/ISO 时间或 \`null\`）、\`what\`（非空串）、\`source\`（${UPSTREAM_SOURCES.join('|')}）；可选：\`ref\`（字符串）、\`evidence\`。`,
  `- \`failure_process\`（对象，非列表）：允许键 \`{axis, window, clock_note, nodes}\`。\`axis\` 必填（${FAILURE_AXES.join('|')}）；\`window\` 为 \`{"from": "...", "to": "..."}\` 或 \`null\`；\`nodes\` 必填数组（上限 8 条），每节点允许键 \`{id, at, x, what, quote, repeat, evidence}\`，其中 \`id\`（\`"fp-1"\`...）、\`what\`（非空串）、\`quote\`（非空原文字段）必填，\`at\` 为日期/时间或 \`null\`。`,
  '- 时间戳对齐：每条事件的 `ts` 必须原样照抄增量文本中对应事件的 `ts`（> 1e12 的整数毫秒）。',
  '- 长原文引用：在 `evidence_files` 写 `{"name": "<文件名>.md", "from_seq": <事件seq>}`，宿主会自动提取该 `seq` 全文落盘并关联。',
  '- 无诊断增量时输出：`{"version":1,"harness_session":"<主会话ID>","seq_range":[fromSeq,toSeq],"noop":true}`。',
  '',
  '最小通过样例（含建单、events、incident_env 与 incident_timeline）：',
  '```json',
  '{',
  '  "version": 1,',
  '  "harness_session": "session-example",',
  '  "seq_range": [0, 3],',
  '  "noop": false,',
  '  "begin": {"slug": "2026-12-09-hccl-timeout", "framework": "vllm-ascend", "platform": "A2-910B", "category": "interrupt", "summary": "多机推理报错 HCCL timeout，排查根因。"},',
  '  "events": [',
  '    {"role": "user", "step": 1, "ts": 1796780186437, "content": "A2 双机推理报 HCCL timeout", "evidence": {"inline": "用户提问及日志摘要"}},',
  '    {"role": "agent", "step": 2, "ts": 1796780190500, "action": "triage", "routed": ["inference/vllm-ascend", "common"], "workload_type": "inference", "workload_type_source": "user", "category": "interrupt", "output": "路由到 inference/vllm-ascend 与 common 命名空间", "reason": "报错含 HCCL timeout"}',
  '  ],',
  '  "evidence_files": [],',
  '  "last_action": "已完成建单与分型，待核对通信网卡环境变量配置",',
  '  "content": {',
  '    "set": {',
  '      "incident_env": "A2-910B 双机推理，vLLM-Ascend",',
  '      "incident_timeline": [',
  '        {"id": "inc-1", "at": null, "at_note": "用户首次反馈时间未知", "what": "双机拉起推理时触发 HCCL timeout", "source": "user", "step": 1}',
  '      ]',
  '    },',
  '    "kind": "fact_corrected",',
  '    "reason": "建单同步记录环境与首条现场时间线"',
  '  },',
  '  "transition": null',
  '}',
  '```',
].join('\n')

function todayDateStamp() {
  return new Date().toISOString().slice(0, 10)
}

/**
 * Build the self-contained user prompt containing inline delta events and current trace digest.
 * Continuation turns intentionally omit verbose schema instructions to preserve KV cache prefix.
 */
export function buildPatchPrompt({
  sessionId,
  model,
  fromSeq,
  toSeq,
  deltaText,
  digest,
  currentStepHint = 0,
  repairNote = '',
  isContinuation = false,
}) {
  const hasTrace = Boolean(digest && digest.found)
  const lines = []
  if (repairNote) {
    lines.push('【上次输出的补丁未通过校验，请严格按以下错误修正后重新输出唯一的 ```json 补丁】')
    lines.push(repairNote)
    lines.push('')
  }
  if (isContinuation) {
    lines.push(`继续增量更新 \`${sessionId}\` 的切片 \`[${fromSeq}, ${toSeq})\`（model: \`${model || 'unknown'}\`），保持相同输出格式，只输出一个 \`\`\`json 补丁。`)
  } else {
    lines.push(`请根据以下主会话 \`${sessionId}\` 的增量事件切片 \`[${fromSeq}, ${toSeq})\`（model: \`${model || 'unknown'}\`）与当前 trace digest，直接输出一个符合 schema 的 \`\`\`json 补丁。`)
    lines.push('提醒：不要调用任何工具，也不要读取工作区其它文件。')
  }
  lines.push('')
  if (!hasTrace) {
    lines.push(`- 建单提示：当前尚无 \`harness_session: ${sessionId}\` 对应的 trace。若本批属于诊断过程，必须在补丁中提供 \`begin\`（\`slug\` 格式建议 \`${todayDateStamp()}-<英文短名>\`）；若本批非诊断过程，设置 \`"noop": true\`。`)
  } else {
    lines.push(`- 已有 trace：\`${digest.traceFile}\`（slug: \`${digest.slug}\`，status: \`${digest.status}\`，已落盘 ${digest.eventCount} 条事件，maxTs=${digest.maxTs ?? 'null'}）。禁止再填 \`begin\`（可填 \`null\`），且必须跳过 \`ts <= ${digest.maxTs ?? 0}\` 的已落盘事件。`)
  }
  if (Number.isInteger(currentStepHint) && currentStepHint > 0) {
    lines.push(`- 主代理当前步骤标记：step=${currentStepHint}（本批事件 step 应围绕此阶段记录，切勿虚高到后续步骤）。`)
  }
  lines.push('')
  lines.push('## 当前 Trace Digest（JSON）')
  lines.push('```json')
  lines.push(JSON.stringify(digest || { found: false }, null, 2))
  lines.push('```')
  lines.push('')
  lines.push('## 增量事件切片（已内联）')
  lines.push(String(deltaText || '').trim())
  return lines.join('\n')
}

/**
 * Extract the JSON patch object from subagent text output.
 * Prefers fenced ```json blocks, falling back to outermost `{ ... }`.
 * @param {string} text
 * @returns {{ patch?: any, error?: string }}
 */
export function extractPatchJson(text) {
  const raw = String(text || '').trim()
  if (!raw) return { error: '子代理输出为空，未产出 JSON 补丁' }

  const fenceMatch = raw.match(/```(?:json)?\s*([\s\S]*?)```/i)
  const candidates = []
  if (fenceMatch && fenceMatch[1]) {
    candidates.push(fenceMatch[1].trim())
  }
  const firstBrace = raw.indexOf('{')
  const lastBrace = raw.lastIndexOf('}')
  if (firstBrace >= 0 && lastBrace > firstBrace) {
    candidates.push(raw.slice(firstBrace, lastBrace + 1))
  }

  let lastErr = '未找到合法 JSON 对象'
  for (const cand of candidates) {
    try {
      const parsed = JSON.parse(cand)
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        return { patch: parsed }
      }
      lastErr = '补丁顶层必须是 JSON 对象'
    } catch (err) {
      lastErr = `JSON 解析失败：${String((err && err.message) || err)}`
    }
  }
  return { error: lastErr }
}

function checkAllowedKeys(errs, where, obj, allowedSet) {
  for (const k of Object.keys(obj)) {
    if (!allowedSet.has(k)) {
      errs.push(`${where} 含未知键 "${k}"（允许：${[...allowedSet].join('、')}）`)
    }
  }
}

function checkEvidenceObj(errs, where, evid, { forbidKbPaths = false } = {}) {
  if (evid === undefined || evid === null) return
  if (typeof evid !== 'object' || Array.isArray(evid)) {
    errs.push(`${where}.evidence 必须是对象`)
    return
  }
  checkAllowedKeys(errs, `${where}.evidence`, evid, EVIDENCE_KEY_SET)
  if (evid.file !== undefined && typeof evid.file !== 'string') {
    errs.push(`${where}.evidence.file 必须是字符串`)
  }
  if (evid.files !== undefined && (!Array.isArray(evid.files) || evid.files.some((f) => typeof f !== 'string'))) {
    errs.push(`${where}.evidence.files 必须是字符串数组`)
  }
  if (evid.quote !== undefined && typeof evid.quote !== 'string') {
    errs.push(`${where}.evidence.quote 必须是字符串`)
  }
  if (evid.line !== undefined && !Number.isInteger(evid.line)) {
    errs.push(`${where}.evidence.line 必须是整数`)
  }
  if (forbidKbPaths) {
    const kbRe = /(?:^|[\\/])(knowledge|references)[\\/]/i
    const refs = []
    if (typeof evid.file === 'string' && evid.file.trim()) refs.push(evid.file.trim())
    if (Array.isArray(evid.files)) {
      for (const f of evid.files) {
        if (typeof f === 'string' && f.trim()) refs.push(f.trim())
      }
    }
    if (refs.some((r) => kbRe.test(r))) {
      errs.push(`${where}.evidence 不得将 knowledge/ 或 references/ 知识库案例作为本单现场证据写入`)
    }
  }
}

const EXTERNAL_SKIPPED_RULES = [
  [/probe.?fail|401|403|404|5\d\d|timeout|超时|不通|失败|拒绝|连接|network|rate\s*limit|unavailable|凭证|异常|不可用/i, 'probe-failed'],
  [/not.?config|未配|没配|未配置|端点|endpoint|未安装|未启用|未开启|关闭/i, 'not-configured'],
  [/not.?applic|不适用|框架不|非\s*vllm/i, 'not-applicable'],
  [/not.?need|不需要|用不上|无需|已有|足够/i, 'not-needed'],
]

const STOP_REASON_RULES = [
  [/确认|解决|未复现|已修复|生效|confirmed|resolved|fixed/i, 'resolved_confirmed'],
  [/等待|回报|询问|待用户|ask.?user|waiting/i, 'halted_ask_user'],
  [/预算|上下文|超限|token|budget|limit/i, 'budget_exhausted'],
  [/转交|上游|深度|tier\s*3|escalat/i, 'escalated_tier3'],
  [/放弃|材料不足|撤回|abandon|withdraw/i, 'abandoned'],
  [/用户关闭|面板收尾|closed.?by.?user/i, 'closed_by_user'],
]

const SEVERITY_RULES = [
  [/data.?loss|数据丢失|损坏/i, 'data-loss-risk'],
  [/service.?affect|影响服务|中断|崩溃|退出|high|critical|medium|严重/i, 'service-affecting'],
  [/benign|不影响|low|minor|轻微/i, 'benign'],
]

const ROUTED_CATEGORY_SUFFIX_RE = /\/(interrupt|performance|precision)$/i

function normalizeRoutedNamespace(entry) {
  if (typeof entry !== 'string') return ''
  let s = entry.trim().replace(/\\/g, '/').replace(/^\.\//, '').replace(/^\/+/, '').replace(/^knowledge\//i, '').replace(/\/+$/, '')
  if (!s) return ''
  const parts = s.split('/').filter(Boolean)
  if (parts.length >= 3 && ROUTED_CATEGORY_SUFFIX_RE.test(s)) {
    parts.pop()
    s = parts.join('/')
  }
  return s
}

function normalizeEvidenceValue(raw) {
  if (typeof raw === 'string') {
    const t = raw.trim()
    return t ? { files: [t] } : null
  }
  if (Array.isArray(raw)) {
    const items = raw.map((x) => (typeof x === 'string' ? x.trim() : '')).filter(Boolean)
    return items.length > 0 ? { files: items } : null
  }
  return raw
}

function matchCanonicalEnum(raw, allowed) {
  if (typeof raw !== 'string') return null
  const trimmed = raw.trim()
  if (!trimmed) return null
  if (allowed.includes(trimmed)) return trimmed
  const lower = trimmed.toLowerCase()
  const dash = lower.replace(/_/g, '-')
  const under = lower.replace(/-/g, '_')
  for (const item of allowed) {
    const itemLower = item.toLowerCase()
    if (itemLower === lower || itemLower === dash || itemLower === under) {
      return item
    }
  }
  return null
}

function mapByKeywordRules(text, rules, fallback = null) {
  for (const [re, target] of rules) {
    if (re.test(text)) return target
  }
  return fallback
}

/**
 * Deterministically normalize trivial enum casing/separators and map known free-text enum fields
 * (`external_lookup.reason`, `transition.stop_reason`, `transition.severity`) to canonical vocabularies
 * before running `validatePatchShape`, preserving original explanation text when needed.
 * @param {any} patch
 * @returns {{ patch: any, notes: string[] }}
 */
export function normalizePatchEnums(patch) {
  if (!patch || typeof patch !== 'object' || Array.isArray(patch) || patch.noop === true) {
    return { patch, notes: [] }
  }

  const notes = []
  const next = { ...patch }

  const normalizeField = (obj, key, allowed, pathLabel) => {
    if (!obj || typeof obj !== 'object' || typeof obj[key] !== 'string' || !obj[key].trim()) return false
    const matched = matchCanonicalEnum(obj[key], allowed)
    if (matched && matched !== obj[key]) {
      notes.push(`${pathLabel}.${key} "${obj[key]}" -> "${matched}"`)
      obj[key] = matched
      return true
    }
    return false
  }

  if (Array.isArray(patch.events)) {
    next.events = patch.events.map((rawEv, idx) => {
      if (!rawEv || typeof rawEv !== 'object' || Array.isArray(rawEv) || rawEv.role !== 'agent') {
        return rawEv
      }
      const ev = { ...rawEv }
      const where = `events[${idx}]`
      normalizeField(ev, 'action', KNOWN_ACTIONS, where)

      if (ev.action === 'triage') {
        normalizeField(ev, 'workload_type', TRIAGE_ENUMS.workload_type, where)
        normalizeField(ev, 'workload_type_source', TRIAGE_ENUMS.workload_type_source, where)
        if (Array.isArray(ev.routed)) {
          const deduped = []
          const seen = new Set()
          let changed = false
          for (const item of ev.routed) {
            const normItem = normalizeRoutedNamespace(item)
            if (normItem !== item) changed = true
            if (normItem && !seen.has(normItem)) {
              seen.add(normItem)
              deduped.push(normItem)
            }
          }
          if (changed || deduped.length !== ev.routed.length) {
            notes.push(`${where}.routed ${JSON.stringify(ev.routed)} -> ${JSON.stringify(deduped)}`)
            ev.routed = deduped
          }
        }
      } else if (ev.action === 'reference_lookup') {
        normalizeField(ev, 'purpose', REFERENCE_LOOKUP_ENUMS.purpose, where)
        normalizeField(ev, 'outcome', REFERENCE_LOOKUP_ENUMS.outcome, where)
      } else if (ev.action === 'external_lookup') {
        normalizeField(ev, 'capability', EXTERNAL_LOOKUP_ENUMS.capability, where)
        normalizeField(ev, 'outcome', EXTERNAL_LOOKUP_ENUMS.outcome, where)
        if (ev.outcome === 'skipped') {
          const matchedReason = matchCanonicalEnum(ev.reason, EXTERNAL_LOOKUP_ENUMS.skipped_reason)
          if (matchedReason) {
            if (matchedReason !== ev.reason) {
              notes.push(`${where}.reason "${ev.reason}" -> "${matchedReason}"`)
              ev.reason = matchedReason
            }
          } else {
            const rawReason = String(ev.reason || '').trim()
            const probeText = `${rawReason} ${String(ev.output || '')}`
            const mapped = mapByKeywordRules(probeText, EXTERNAL_SKIPPED_RULES, 'not-needed')
            const curOut = String(ev.output || '').trim()
            if (rawReason && !curOut.includes(rawReason)) {
              ev.output = curOut ? `${curOut}（跳过原因：${rawReason}）` : `跳过原因：${rawReason}`
            }
            ev.reason = mapped
            notes.push(`${where}.reason "${rawReason}" -> "${mapped}"`)
          }
        }
      } else if (ev.action === 'source_analysis') {
        normalizeField(ev, 'verify', SOURCE_ANALYSIS_VERIFY_ENUMS, where)
        const hasVal = (v) => v !== undefined && v !== null && String(v).trim() !== ''
        const hasCodeMeta = hasVal(ev.repo) && hasVal(ev.ref) && hasVal(ev.fetch_exit)
        if (!SOURCE_ANALYSIS_VERIFY_ENUMS.includes(ev.verify)) {
          const nextVerify = hasCodeMeta ? 'hit' : 'skipped'
          notes.push(`${where}.verify ${JSON.stringify(ev.verify ?? '')} -> "${nextVerify}"`)
          ev.verify = nextVerify
        } else if ((ev.verify === 'hit' || ev.verify === 'miss') && !hasCodeMeta) {
          notes.push(`${where}.verify "${ev.verify}" -> "skipped" (缺少 repo/ref/fetch_exit)`)
          ev.verify = 'skipped'
        }
      }
      return ev
    })
  }

  if (patch.feedback && typeof patch.feedback === 'object' && !Array.isArray(patch.feedback)) {
    next.feedback = { ...patch.feedback }
    normalizeField(next.feedback, 'outcome', FEEDBACK_OUTCOMES, 'feedback')
  }

  if (patch.sedimented && typeof patch.sedimented === 'object' && !Array.isArray(patch.sedimented)) {
    next.sedimented = { ...patch.sedimented }
    normalizeField(next.sedimented, 'state', SEDIMENTED_STATES, 'sedimented')
  }

  if (patch.content && typeof patch.content === 'object' && !Array.isArray(patch.content)) {
    next.content = { ...patch.content }
    normalizeField(next.content, 'kind', REVISION_KINDS, 'content')
    if (
      next.content.evidence !== undefined
      && next.content.evidence !== null
      && (typeof next.content.evidence === 'string' || Array.isArray(next.content.evidence))
    ) {
      next.content.evidence = normalizeEvidenceValue(next.content.evidence)
      notes.push('content.evidence -> object')
    }
    if (next.content.set && typeof next.content.set === 'object' && !Array.isArray(next.content.set)) {
      const nextSet = { ...next.content.set }
      let setMutated = false
      const normalizeTimelineEvidence = (rows, label) => {
        if (!Array.isArray(rows)) return rows
        let arrMutated = false
        const mapped = rows.map((row, idx) => {
          if (row && typeof row === 'object' && (typeof row.evidence === 'string' || Array.isArray(row.evidence))) {
            arrMutated = true
            notes.push(`${label}[${idx}].evidence -> object`)
            return { ...row, evidence: normalizeEvidenceValue(row.evidence) }
          }
          return row
        })
        if (arrMutated) setMutated = true
        return arrMutated ? mapped : rows
      }
      if (Array.isArray(nextSet.incident_timeline)) {
        nextSet.incident_timeline = normalizeTimelineEvidence(nextSet.incident_timeline, 'incident_timeline')
      }
      if (Array.isArray(nextSet.upstream_timeline)) {
        nextSet.upstream_timeline = normalizeTimelineEvidence(nextSet.upstream_timeline, 'upstream_timeline')
      }
      if (nextSet.failure_process && typeof nextSet.failure_process === 'object' && Array.isArray(nextSet.failure_process.nodes)) {
        const mappedNodes = normalizeTimelineEvidence(nextSet.failure_process.nodes, 'failure_process.nodes')
        if (mappedNodes !== nextSet.failure_process.nodes) {
          nextSet.failure_process = { ...nextSet.failure_process, nodes: mappedNodes }
          setMutated = true
        }
      }
      if (setMutated) next.content.set = nextSet
    }
  }

  if (patch.transition && typeof patch.transition === 'object' && !Array.isArray(patch.transition)) {
    const tr = { ...patch.transition }
    next.transition = tr
    normalizeField(tr, 'to', TRANSITION_STATUSES, 'transition')
    normalizeField(tr, 'kind', ENDING_KINDS, 'transition')

    if (typeof tr.stop_reason === 'string' && tr.stop_reason.trim()) {
      const matchedSr = matchCanonicalEnum(tr.stop_reason, STOP_REASONS)
      if (matchedSr) {
        if (matchedSr !== tr.stop_reason) {
          notes.push(`transition.stop_reason "${tr.stop_reason}" -> "${matchedSr}"`)
          tr.stop_reason = matchedSr
        }
      } else {
        const rawSr = tr.stop_reason.trim()
        const mappedSr = mapByKeywordRules(rawSr, STOP_REASON_RULES, 'unknown')
        tr.stop_reason = mappedSr
        notes.push(`transition.stop_reason "${rawSr}" -> "${mappedSr}"`)
      }
    }

    if (typeof tr.severity === 'string' && tr.severity.trim()) {
      const matchedSev = matchCanonicalEnum(tr.severity, SEVERITIES)
      if (matchedSev) {
        if (matchedSev !== tr.severity) {
          notes.push(`transition.severity "${tr.severity}" -> "${matchedSev}"`)
          tr.severity = matchedSev
        }
      } else {
        const rawSev = tr.severity.trim()
        const mappedSev = mapByKeywordRules(rawSev, SEVERITY_RULES, null)
        if (mappedSev) {
          tr.severity = mappedSev
          notes.push(`transition.severity "${rawSev}" -> "${mappedSev}"`)
        }
      }
    }
  }

  return { patch: next, notes }
}

const STALE_SUMMARY_RE = /本批核验|暂不锁定|仍待现场|待现场.{0,6}佐证/i

function isTraceOpen(digest) {
  const status = String((digest && digest.status) || '').trim()
  return !status || status === 'in_progress' || status === 'unknown'
}

export function hasClosingSignal(patch) {
  if (!patch || typeof patch !== 'object') return false
  if (patch.feedback && typeof patch.feedback === 'object' && patch.feedback.outcome === 'resolved') {
    return true
  }
  if (
    patch.sedimented
    && typeof patch.sedimented === 'object'
    && ['submitted', 'knowledge', 'archived'].includes(patch.sedimented.state)
  ) {
    return true
  }
  return false
}

/**
 * Synthesize a deterministic closing transition when a repair turn still omits `transition`
 * despite explicit closing signals (`feedback.outcome=resolved` or `sedimented` persisted).
 * @param {any} patch
 * @param {any} digest
 * @returns {{ patch: any, synthesized: boolean, summary: string }}
 */
export function synthesizeClosingTransition(patch, digest) {
  if (!patch || typeof patch !== 'object' || Array.isArray(patch) || patch.noop === true) {
    return { patch, synthesized: false, summary: '' }
  }
  if (!isTraceOpen(digest) || !hasClosingSignal(patch) || patch.transition) {
    return { patch, synthesized: false, summary: '' }
  }
  const stopReason = (patch.feedback && patch.feedback.outcome === 'resolved')
    || (digest && digest.feedback && digest.feedback.outcome === 'resolved')
    ? 'resolved_confirmed'
    : 'unknown'
  const fallbackSummary = String(
    (patch.content && patch.content.set && patch.content.set.summary)
    || patch.last_action
    || '',
  ).trim().slice(0, 600)
  const transition = {
    to: 'resolved',
    kind: 'root_cause',
    fix_emitted: true,
    stop_reason: stopReason,
    ...(fallbackSummary ? { summary: fallbackSummary } : {}),
  }
  return {
    patch: { ...patch, transition },
    synthesized: true,
    summary: `to=resolved, stop_reason=${stopReason}`,
  }
}

function resolveEffectiveCaseId(patch, digest) {
  const raw = String(
    (patch && typeof patch.active_case === 'string' && patch.active_case.trim())
    || (digest && digest.active_case)
    || '',
  ).trim()
  return raw && raw !== 'pending-investigation' ? raw : ''
}

/**
 * Synthesize missing judgment events/fields (`hit`, `miss`/`tier3` symptom fallback) on a repair turn
 * when `active_case` is locked or judgment metadata was partially omitted, keeping metrics unblocked.
 * @param {any} patch
 * @param {any} digest
 * @returns {{ patch: any, notes: string[] }}
 */
export function synthesizeMissingJudgmentEvents(patch, digest) {
  if (!patch || typeof patch !== 'object' || Array.isArray(patch) || patch.noop === true) {
    return { patch, notes: [] }
  }
  const notes = []
  const events = Array.isArray(patch.events)
    ? patch.events.map((e) => (e && typeof e === 'object' ? { ...e } : e))
    : []
  const effectiveCaseId = resolveEffectiveCaseId(patch, digest)

  for (let i = 0; i < events.length; i++) {
    const ev = events[i]
    if (!ev || typeof ev !== 'object' || ev.role !== 'agent') continue
    if (ev.action === 'hit' && !String(ev.case || '').trim() && effectiveCaseId) {
      ev.case = effectiveCaseId
      notes.push(`events[${i}].case -> "${effectiveCaseId}"`)
    } else if ((ev.action === 'miss' || ev.action === 'tier3') && !String(ev.symptom || '').trim() && !String(ev.keyword || '').trim()) {
      const fbSymptom = String(ev.output || ev.reason || ev.action).trim().slice(0, 80)
      if (fbSymptom) {
        ev.symptom = fbSymptom
        notes.push(`events[${i}].symptom (fallback)`)
      }
    }
  }

  const hasValidHit = events.some((e) => e && e.role === 'agent' && e.action === 'hit' && String(e.case || '').trim())
  const digestHasHit = Boolean(digest && digest.hasHitEvent)
  const isClosingToResolved = Boolean(patch.transition && String(patch.transition.to || '').trim() === 'resolved')
  const shouldSynthesizeHit = Boolean(effectiveCaseId)
    && !hasValidHit
    && !digestHasHit
    && (Boolean(typeof patch.active_case === 'string' && patch.active_case.trim() && patch.active_case.trim() !== 'pending-investigation') || hasClosingSignal(patch) || isClosingToResolved)

  if (shouldSynthesizeHit) {
    const closeIdx = events.findIndex((e) => e && e.role === 'agent' && (e.action === 'report' || e.action === 'feedback'))
    const usedTs = new Set()
    let maxValidTs = Number(digest && digest.maxTs) || 0
    if (Number.isInteger(digest && digest.maxTs)) usedTs.add(digest.maxTs)
    for (const ev of events) {
      if (ev && Number.isInteger(ev.ts)) {
        usedTs.add(ev.ts)
        if (ev.ts > maxValidTs) maxValidTs = ev.ts
      }
    }
    const baseTs = maxValidTs > 1_000_000_000_000 ? maxValidTs : Date.now()
    const step = closeIdx >= 0
      ? Math.max(1, Math.min(5, Number(events[closeIdx].step) || Number(digest && digest.current_step) || 5))
      : Math.max(1, Math.min(5, Number(digest && digest.current_step) || (events.length > 0 ? Number(events[events.length - 1].step) || 5 : 5)))
    let candTs
    if (closeIdx >= 0 && Number.isInteger(events[closeIdx].ts) && events[closeIdx].ts > 1_000_000_000_001) {
      const prevTs = closeIdx > 0 && Number.isInteger(events[closeIdx - 1]?.ts) ? events[closeIdx - 1].ts : 0
      if (prevTs > 1_000_000_000_000 && prevTs + 1 < events[closeIdx].ts) {
        candTs = prevTs + 1
      } else {
        candTs = Math.max(1_000_000_000_001, events[closeIdx].ts - 1)
      }
    } else {
      candTs = baseTs + 1
    }
    while (usedTs.has(candTs)) {
      candTs += 1
    }
    const ts = candTs

    const hitEvent = {
      role: 'agent',
      step,
      ts,
      action: 'hit',
      case: effectiveCaseId,
      output: `命中知识库 case ${effectiveCaseId}（由宿主按 active_case 自动补全判定事件）`,
      reason: `顶层 active_case 已锁定为 ${effectiveCaseId}，自动补齐 hit 事件以接通自演进读数`,
    }
    if (closeIdx >= 0) {
      events.splice(closeIdx, 0, hitEvent)
    } else {
      events.push(hitEvent)
    }
    notes.push(`synthesized hit event (case=${effectiveCaseId})`)
  }

  return {
    patch: notes.length > 0 ? { ...patch, events } : patch,
    notes,
  }
}

/**
 * Ensure `trace[]` contains a `{role: "agent", action: "feedback", case, outcome}` event
 * whenever top-level `feedback.outcome` settles (`resolved|not_resolved|partial`),
 * keeping `trace_metrics.py` (`feedback_capture`) and `settle_trace_feedback.py` aligned with top-level `feedback`.
 * @param {any} patch
 * @param {any} digest
 * @returns {{ patch: any, notes: string[] }}
 */
export function synthesizeMissingFeedbackEvent(patch, digest) {
  if (!patch || typeof patch !== 'object' || Array.isArray(patch) || patch.noop === true) {
    return { patch, notes: [] }
  }
  const notes = []
  const events = Array.isArray(patch.events)
    ? patch.events.map((e) => (e && typeof e === 'object' ? { ...e } : e))
    : []

  const fbObj = (patch.feedback && typeof patch.feedback === 'object')
    ? patch.feedback
    : (digest && digest.feedback && typeof digest.feedback === 'object' ? digest.feedback : null)
  const fbOutcome = String((fbObj && fbObj.outcome) || '').trim()
  const fbCase = String((fbObj && fbObj.case) || resolveEffectiveCaseId(patch, digest) || '').trim()
  const settledOutcomes = new Set(['resolved', 'not_resolved', 'partial'])

  for (let i = 0; i < events.length; i++) {
    const ev = events[i]
    if (!ev || typeof ev !== 'object' || ev.role !== 'agent' || ev.action !== 'feedback') continue
    if (!String(ev.case || '').trim() && fbCase) {
      ev.case = fbCase
      notes.push(`events[${i}].case -> "${fbCase}"`)
    }
    if (!String(ev.outcome || '').trim() && settledOutcomes.has(fbOutcome)) {
      ev.outcome = fbOutcome
      notes.push(`events[${i}].outcome -> "${fbOutcome}"`)
    }
  }

  const patchHasSettledFeedback = events.some(
    (e) => e && typeof e === 'object' && e.role === 'agent' && e.action === 'feedback' && settledOutcomes.has(String(e.outcome || '').trim()),
  )
  const digestHasFeedback = Boolean(digest && digest.hasFeedbackEvent)
  if (settledOutcomes.has(fbOutcome) && fbCase && !patchHasSettledFeedback && !digestHasFeedback) {
    const usedTs = new Set()
    let maxValidTs = Number(digest && digest.maxTs) || 0
    if (Number.isInteger(digest && digest.maxTs)) usedTs.add(digest.maxTs)
    for (const ev of events) {
      if (ev && Number.isInteger(ev.ts)) {
        usedTs.add(ev.ts)
        if (ev.ts > maxValidTs) maxValidTs = ev.ts
      }
    }
    let candTs = (maxValidTs > 1_000_000_000_000 ? maxValidTs : Date.now()) + 1
    while (usedTs.has(candTs)) {
      candTs += 1
    }
    const lastStep = events.length > 0 ? Number(events[events.length - 1]?.step) || 0 : 0
    const step = Math.max(1, Math.min(6, lastStep || Number(digest && digest.current_step) || 6))
    events.push({
      role: 'agent',
      step,
      ts: candTs,
      action: 'feedback',
      case: fbCase,
      outcome: fbOutcome,
      output: `现场反馈结果：${fbCase} -> ${fbOutcome}（由宿主按顶层 feedback 自动补全事件）`,
      reason: `顶层 feedback.outcome=${fbOutcome} 已落盘，自动补齐 feedback 事件以接通指标与结算链路`,
    })
    notes.push(`synthesized feedback event (case=${fbCase}, outcome=${fbOutcome})`)
  }

  return {
    patch: notes.length > 0 ? { ...patch, events } : patch,
    notes,
  }
}

/**
 * Fast client-side structural validation of a parsed patch before resolving refs or calling Python helper.
 * Validates both event-level and inner timeline schemas so mistakes get caught cleanly.
 * @param {any} patch
 * @param {{ sessionId: string, fromSeq?: number, toSeq?: number, digest?: any, attempt?: number }} ctxInfo
 * @returns {string[]}
 */
export function validatePatchShape(patch, ctxInfo = {}) {
  const errs = []
  if (!patch || typeof patch !== 'object' || Array.isArray(patch)) {
    return ['补丁顶层必须是 JSON 对象']
  }
  if (patch.version !== PATCH_VERSION) {
    errs.push(`version 必须为 ${PATCH_VERSION}，当前=${String(patch.version)}`)
  }
  const sid = String(patch.harness_session || '').trim()
  if (!sid) {
    errs.push('缺少 harness_session')
  } else if (ctxInfo.sessionId && sid !== ctxInfo.sessionId) {
    errs.push(`harness_session=${sid} 与主会话 ${ctxInfo.sessionId} 不一致`)
  }

  if (patch.external_evidence !== undefined && patch.external_evidence !== null && patch.external_evidence !== '') {
    if (patch.external_evidence !== 'on' && patch.external_evidence !== 'off') {
      errs.push(`external_evidence 必须为 on 或 off，当前=${String(patch.external_evidence)}`)
    }
  }

  if (patch.noop === true) return errs

  if (patch.begin !== undefined && patch.begin !== null) {
    if (typeof patch.begin !== 'object' || Array.isArray(patch.begin)) {
      errs.push('begin 必须是对象或 null')
    } else {
      const slug = String(patch.begin.slug || '').trim()
      if (!slug || !SLUG_RE.test(slug)) {
        errs.push(`begin.slug 不符合 <YYYY-MM-DD>-<短名>：${slug}`)
      }
    }
  }

  if (patch.evidence_files !== undefined && patch.evidence_files !== null) {
    if (!Array.isArray(patch.evidence_files)) {
      errs.push('evidence_files 必须是数组')
    } else {
      patch.evidence_files.forEach((item, idx) => {
        if (!item || typeof item !== 'object') {
          errs.push(`evidence_files[${idx}] 必须是对象`)
          return
        }
        const name = String(item.name || '')
        if (!name || name === '.' || name === '..' || !EVIDENCE_NAME_RE.test(name)) {
          errs.push(`evidence_files[${idx}].name 非法：${name}`)
        }
        const hasText = typeof item.text === 'string'
        const hasFromSeq = typeof item.from_seq === 'number' && Number.isInteger(item.from_seq) && item.from_seq >= 0
        if (!hasText && !hasFromSeq) {
          errs.push(`evidence_files[${idx}] 必须提供 text 或整数 from_seq`)
        }
      })
    }
  }

  if (patch.events !== undefined && patch.events !== null && !Array.isArray(patch.events)) {
    errs.push('events 必须是数组')
  } else if (Array.isArray(patch.events)) {
    patch.events.forEach((ev, idx) => {
      const where = `events[${idx}]`
      if (!ev || typeof ev !== 'object' || Array.isArray(ev)) {
        errs.push(`${where} 必须是对象`)
        return
      }
      if (ev.role !== 'user' && ev.role !== 'agent') {
        errs.push(`${where}.role 必须是 user 或 agent`)
        return
      }
      if (!Number.isInteger(ev.step) || ev.step < 1 || ev.step > 6) {
        errs.push(`${where}.step 必须是 1..6 整数`)
      }
      if (!Number.isInteger(ev.ts) || ev.ts <= 1_000_000_000_000) {
        errs.push(`${where}.ts 必须是 > 1e12 的整数毫秒时间戳`)
      }
      if (ev.role === 'user') {
        if (!String(ev.content || '').trim()) errs.push(`${where}.content 不能为空`)
      } else {
        const action = String(ev.action || '').trim()
        if (!KNOWN_ACTION_SET.has(action)) errs.push(`${where}.action=${action} 不在 KNOWN_ACTIONS 词表`)
        if (!String(ev.output || '').trim()) errs.push(`${where}.output 不能为空`)
        if (!String(ev.reason || '').trim()) errs.push(`${where}.reason 不能为空`)
        if (action === 'triage') {
          if (!Array.isArray(ev.routed)) errs.push(`${where} (triage) 缺少数组 routed`)
          if (!TRIAGE_ENUMS.workload_type.includes(ev.workload_type)) errs.push(`${where}.workload_type 非法`)
          if (!TRIAGE_ENUMS.workload_type_source.includes(ev.workload_type_source)) errs.push(`${where}.workload_type_source 非法`)
          if (!String(ev.category || '').trim()) errs.push(`${where} (triage) 缺少 category`)
        } else if (action === 'reference_lookup') {
          if (!REFERENCE_LOOKUP_ENUMS.purpose.includes(ev.purpose)) errs.push(`${where}.purpose 非法`)
          if (!REFERENCE_LOOKUP_ENUMS.outcome.includes(ev.outcome)) errs.push(`${where}.outcome 非法`)
          if (ev.outcome === 'skipped' && !String(ev.reason || '').trim()) {
            errs.push(`${where} (reference_lookup skipped) 缺少 reason`)
          }
        } else if (action === 'external_lookup') {
          if (!EXTERNAL_LOOKUP_ENUMS.capability.includes(ev.capability)) {
            errs.push(`${where}.capability 必须属于 ${EXTERNAL_LOOKUP_ENUMS.capability.join('|')}`)
          }
          if (!EXTERNAL_LOOKUP_ENUMS.outcome.includes(ev.outcome)) {
            errs.push(`${where}.outcome 必须属于 ${EXTERNAL_LOOKUP_ENUMS.outcome.join('|')}`)
          }
          if (ev.outcome === 'skipped' && !EXTERNAL_LOOKUP_ENUMS.skipped_reason.includes(ev.reason)) {
            errs.push(`${where} (external_lookup skipped).reason 必须属于 ${EXTERNAL_LOOKUP_ENUMS.skipped_reason.join('|')}`)
          }
        } else if (action === 'source_analysis') {
          if (!SOURCE_ANALYSIS_VERIFY_ENUMS.includes(ev.verify)) {
            errs.push(`${where} (source_analysis).verify 必须属于 ${SOURCE_ANALYSIS_VERIFY_ENUMS.join('|')}`)
          } else if (ev.verify === 'hit' || ev.verify === 'miss') {
            const missingMeta = ['repo', 'ref', 'fetch_exit'].filter(
              (k) => ev[k] === undefined || ev[k] === null || String(ev[k]).trim() === '',
            )
            if (missingMeta.length > 0) {
              errs.push(`${where} (source_analysis ${ev.verify}) 缺少 ${missingMeta.join('、')}`)
            }
          }
        } else if (action === 'hit') {
          if (!String(ev.case || '').trim()) {
            errs.push(`${where} (hit) 必须带非空 case`)
          }
        } else if (action === 'miss' || action === 'tier3') {
          if (!String(ev.symptom || '').trim() && !String(ev.keyword || '').trim()) {
            errs.push(`${where} (${action}) 必须带非空 symptom 或 keyword（供内容缺口报告聚合）`)
          }
        }
      }
    })
  }

  if (patch.content !== undefined && patch.content !== null) {
    if (typeof patch.content !== 'object' || Array.isArray(patch.content)) {
      errs.push('content 必须是对象或 null')
    } else {
      const setObj = patch.content.set
      if (!setObj || typeof setObj !== 'object' || Array.isArray(setObj) || Object.keys(setObj).length === 0) {
        errs.push('content.set 必须是非空对象')
      } else {
        for (const [key, val] of Object.entries(setObj)) {
          if (!WRITABLE_FIELD_SET.has(key)) {
            errs.push(`content.set.${key} 不在允许字段范围`)
            continue
          }
          if (val === null) continue
          if (key === 'incident_timeline') {
            if (!Array.isArray(val)) {
              errs.push('content.set.incident_timeline 必须是数组')
            } else {
              if (val.length > 16) errs.push(`content.set.incident_timeline 超过上限 16 条（当前 ${val.length}）`)
              val.forEach((row, i) => {
                const w = `incident_timeline[${i}]`
                if (!row || typeof row !== 'object' || Array.isArray(row)) {
                  errs.push(`${w} 必须是对象`)
                  return
                }
                checkAllowedKeys(errs, w, row, INCIDENT_KEY_SET)
                if (!INC_ID_RE.test(String(row.id || ''))) errs.push(`${w}.id 必须匹配 inc-<n>`)
                if (!String(row.what || '').trim()) errs.push(`${w}.what 不能为空`)
                if (!INCIDENT_SOURCE_SET.has(row.source)) errs.push(`${w}.source=${String(row.source)} 不在枚举（${INCIDENT_SOURCES.join('|')}）`)
                if (row.step !== undefined && row.step !== null && (!Number.isInteger(row.step))) errs.push(`${w}.step 必须是整数`)
                checkEvidenceObj(errs, w, row.evidence, { forbidKbPaths: true })
              })
            }
          } else if (key === 'upstream_timeline') {
            if (!Array.isArray(val)) {
              errs.push('content.set.upstream_timeline 必须是数组')
            } else {
              if (val.length > 12) errs.push(`content.set.upstream_timeline 超过上限 12 条（当前 ${val.length}）`)
              val.forEach((row, i) => {
                const w = `upstream_timeline[${i}]`
                if (!row || typeof row !== 'object' || Array.isArray(row)) {
                  errs.push(`${w} 必须是对象`)
                  return
                }
                checkAllowedKeys(errs, w, row, UPSTREAM_KEY_SET)
                if (!UP_ID_RE.test(String(row.id || ''))) errs.push(`${w}.id 必须匹配 up-<n>`)
                if (!String(row.what || '').trim()) errs.push(`${w}.what 不能为空`)
                if (!UPSTREAM_SOURCE_SET.has(row.source)) errs.push(`${w}.source=${String(row.source)} 不在枚举（${UPSTREAM_SOURCES.join('|')}）`)
                checkEvidenceObj(errs, w, row.evidence)
              })
            }
          } else if (key === 'failure_process') {
            if (typeof val !== 'object' || Array.isArray(val)) {
              errs.push('content.set.failure_process 必须是对象')
            } else {
              checkAllowedKeys(errs, 'failure_process', val, FAILURE_KEY_SET)
              if (!FAILURE_AXIS_SET.has(val.axis)) errs.push(`failure_process.axis 必须属于 ${FAILURE_AXES.join('|')}`)
              if (val.window !== undefined && val.window !== null) {
                if (typeof val.window !== 'object' || Array.isArray(val.window)) {
                  errs.push('failure_process.window 必须是对象或 null')
                } else {
                  checkAllowedKeys(errs, 'failure_process.window', val.window, WINDOW_KEY_SET)
                }
              }
              if (!Array.isArray(val.nodes)) {
                errs.push('failure_process.nodes 必须是数组')
              } else {
                if (val.nodes.length > 8) errs.push(`failure_process.nodes 超过上限 8 条（当前 ${val.nodes.length}）`)
                val.nodes.forEach((node, i) => {
                  const w = `failure_process.nodes[${i}]`
                  if (!node || typeof node !== 'object' || Array.isArray(node)) {
                    errs.push(`${w} 必须是对象`)
                    return
                  }
                  checkAllowedKeys(errs, w, node, NODE_KEY_SET)
                  if (!FP_ID_RE.test(String(node.id || ''))) errs.push(`${w}.id 必须匹配 fp-<n>`)
                  if (!String(node.what || '').trim()) errs.push(`${w}.what 不能为空`)
                  if (!String(node.quote || '').trim()) errs.push(`${w}.quote 不能为空`)
                  checkEvidenceObj(errs, w, node.evidence, { forbidKbPaths: true })
                })
              }
            }
          }
        }
      }
      if (!REVISION_KIND_SET.has(patch.content.kind)) {
        errs.push(`content.kind=${String(patch.content.kind)} 不在 REVISION_KINDS 词表`)
      }
      if (!String(patch.content.reason || '').trim()) {
        errs.push('content.reason 不能为空')
      }
      checkEvidenceObj(errs, 'content', patch.content.evidence)
    }
  }

  if (patch.active_case !== undefined && patch.active_case !== null && typeof patch.active_case !== 'string') {
    errs.push('active_case 必须是字符串或 null')
  }

  if (patch.feedback !== undefined && patch.feedback !== null) {
    if (typeof patch.feedback !== 'object' || Array.isArray(patch.feedback)) {
      errs.push('feedback 必须是对象或 null')
    } else {
      if (!FEEDBACK_OUTCOME_SET.has(patch.feedback.outcome)) {
        errs.push(`feedback.outcome 必须属于 ${FEEDBACK_OUTCOMES.join('|')}`)
      }
      if (!String(patch.feedback.case || '').trim()) {
        errs.push('feedback.case 不能为空（填写命中 case id 或 "pending-investigation"）')
      }
      if (patch.feedback.confirmed_at !== undefined && patch.feedback.confirmed_at !== null && typeof patch.feedback.confirmed_at !== 'string') {
        errs.push('feedback.confirmed_at 必须是字符串')
      }
    }
  }

  if (patch.sedimented !== undefined && patch.sedimented !== null) {
    if (typeof patch.sedimented !== 'object' || Array.isArray(patch.sedimented)) {
      errs.push('sedimented 必须是对象或 null')
    } else {
      if (!SEDIMENTED_STATE_SET.has(patch.sedimented.state)) {
        errs.push(`sedimented.state 必须属于 ${SEDIMENTED_STATES.join('|')}`)
      }
      if (patch.sedimented.case_id !== undefined && patch.sedimented.case_id !== null && typeof patch.sedimented.case_id !== 'string') {
        errs.push('sedimented.case_id 必须是字符串')
      }
      if (patch.sedimented.inbox_path !== undefined && patch.sedimented.inbox_path !== null && typeof patch.sedimented.inbox_path !== 'string') {
        errs.push('sedimented.inbox_path 必须是字符串')
      }
    }
  }

  const hasFeedbackEvent = Array.isArray(patch.events) && patch.events.some(
    (ev) => ev && typeof ev === 'object' && ev.role === 'agent' && ev.action === 'feedback',
  )
  const effectiveFeedbackOutcome = String(
    (patch.feedback && typeof patch.feedback === 'object' ? patch.feedback.outcome : '')
    || (ctxInfo.digest && ctxInfo.digest.feedback ? ctxInfo.digest.feedback.outcome : '')
    || '',
  ).trim()
  if (hasFeedbackEvent && !effectiveFeedbackOutcome) {
    errs.push('出现 feedback 事件时必须同步提供顶层 feedback（含 case 与 outcome）')
  }

  if (patch.transition !== undefined && patch.transition !== null) {
    if (typeof patch.transition !== 'object' || Array.isArray(patch.transition) || !String(patch.transition.to || '').trim()) {
      errs.push('transition 必须包含非空 to 字段')
    } else {
      const tr = patch.transition
      const toVal = String(tr.to || '').trim()
      if (!TRANSITION_STATUS_SET.has(toVal)) {
        errs.push(`transition.to=${toVal} 不在枚举（${TRANSITION_STATUSES.join('|')}）`)
      }
      const srVal = tr.stop_reason !== undefined && tr.stop_reason !== null ? String(tr.stop_reason).trim() : ''
      if (srVal && !STOP_REASON_SET.has(srVal)) {
        errs.push(`transition.stop_reason=${srVal} 不在枚举（${STOP_REASONS.join('|')}）`)
      }
      const sevVal = tr.severity !== undefined && tr.severity !== null ? String(tr.severity).trim() : ''
      if (sevVal && !SEVERITY_SET.has(sevVal)) {
        errs.push(`transition.severity=${sevVal} 不在枚举（${SEVERITIES.join('|')}）`)
      }
      const kindVal = tr.kind !== undefined && tr.kind !== null ? String(tr.kind).trim() : ''
      if (kindVal && !ENDING_KIND_SET.has(kindVal)) {
        errs.push(`transition.kind=${kindVal} 不在枚举（${ENDING_KINDS.join('|')}）`)
      }
      if (tr.fix_emitted !== undefined && tr.fix_emitted !== null && typeof tr.fix_emitted !== 'boolean') {
        errs.push('transition.fix_emitted 必须是布尔值')
      }
      if ((toVal === 'escalated' || kindVal === 'handed_off') && !String(tr.handed_to || '').trim()) {
        errs.push('transition.to=escalated 或 kind=handed_off 必须提供非空 handed_to')
      }
      if (kindVal === 'duplicate') {
        const dup = String(tr.duplicate_of || '').trim()
        if (!dup.startsWith('case:') && !dup.startsWith('session:')) {
          errs.push('transition.kind=duplicate 的 duplicate_of 必须以 case: 或 session: 开头')
        }
      }
      if (kindVal === 'workaround' && !String(tr.note || '').trim()) {
        errs.push('transition.kind=workaround 必须提供非空 note')
      }
      const effectiveActiveCase = String(
        (typeof patch.active_case === 'string' && patch.active_case.trim())
        || (ctxInfo.digest && ctxInfo.digest.active_case)
        || '',
      ).trim()
      if (toVal === 'resolved' && effectiveActiveCase && !effectiveFeedbackOutcome) {
        errs.push('已绑定 active_case 时，transition.to=resolved 必须同步或预先写入 feedback.outcome')
      }
    }
  }

  const attempt = ctxInfo.attempt ?? 0
  const traceOpen = isTraceOpen(ctxInfo.digest)
  const closingSignal = hasClosingSignal(patch)
  const isClosingToResolved = Boolean(patch.transition && String(patch.transition.to || '').trim() === 'resolved')

  if (traceOpen && closingSignal && !patch.transition) {
    errs.push('检测到闭环信号（feedback.outcome=resolved 或 sedimented 已落盘），但当前 trace 仍为 in_progress 且缺少 transition；请补全 transition（to/kind/severity/fix_emitted/stop_reason/summary）并同步更新终态 summary')
  }

  if (attempt === 0 && (closingSignal || isClosingToResolved) && ctxInfo.digest && ctxInfo.digest.found) {
    const updatedSummary = String(
      (patch.content && patch.content.set && patch.content.set.summary)
      || (patch.transition && patch.transition.summary)
      || '',
    ).trim()
    if (!updatedSummary) {
      errs.push('收尾批次必须在 content.set.summary 或 transition.summary 中提供整单闭环五段式摘要，以覆盖早期批级中间态 summary')
    } else if (STALE_SUMMARY_RE.test(updatedSummary)) {
      errs.push('收尾 summary 仍包含中间态措辞（本批核验/暂不锁定/仍待现场佐证），请改写为整单闭环终态摘要')
    }
  }

  const effectiveCaseId = resolveEffectiveCaseId(patch, ctxInfo.digest)
  const agentEvents = Array.isArray(patch.events) ? patch.events.filter((e) => e && typeof e === 'object' && e.role === 'agent') : []
  const patchHasHit = agentEvents.some((e) => e.action === 'hit' && String(e.case || '').trim())
  const patchHasJudgment = agentEvents.some((e) => ['quickly_check', 'hit', 'miss'].includes(e.action))
  const patchHasLoadFull = agentEvents.some((e) => e.action === 'load_full')
  const patchHasReportOrFeedback = agentEvents.some((e) => e.action === 'report' || e.action === 'feedback')
  const activeCaseChanged = Boolean(
    typeof patch.active_case === 'string'
    && patch.active_case.trim()
    && patch.active_case.trim() !== 'pending-investigation'
    && patch.active_case.trim() !== String((ctxInfo.digest && ctxInfo.digest.active_case) || '').trim(),
  )
  const digestHasHit = Boolean(ctxInfo.digest && ctxInfo.digest.hasHitEvent)
  const digestHasJudgment = Boolean(ctxInfo.digest && ctxInfo.digest.hasJudgmentEvent)

  if (effectiveCaseId && (activeCaseChanged || closingSignal || isClosingToResolved) && !patchHasHit && !digestHasHit) {
    errs.push(`已锁定 active_case=${effectiveCaseId}，但 trace 缺少 {action: "hit", case: "${effectiveCaseId}"} 判定事件，请补写 hit 事件`)
  }
  if (attempt === 0 && patchHasLoadFull && (patchHasReportOrFeedback || closingSignal || isClosingToResolved || activeCaseChanged) && !patchHasJudgment && !digestHasJudgment) {
    errs.push('本批包含候选全文加载（load_full）并给出阶段结论，但缺少 quickly_check / hit / miss 判定事件，请补充对应判定事件')
  }

  return errs
}

/**
 * Expand `evidence_files[].from_seq` into full untruncated event text using `renderEventForDelta`.
 * Returns a new patch object safe to pass to `trace_offload_apply.py`.
 * @param {any} patch
 * @param {Map<number, any> | Record<string, any>} eventsBySeq
 */
export function resolveEvidenceRefs(patch, eventsBySeq) {
  if (!patch || typeof patch !== 'object') return patch
  const rawFiles = Array.isArray(patch.evidence_files) ? patch.evidence_files : []
  const resolvedFiles = rawFiles.map((item) => {
    if (!item || typeof item !== 'object') return item
    if (typeof item.text === 'string') {
      const { from_seq: _drop, ...rest } = item
      return rest
    }
    const seqNum = Number(item.from_seq)
    let ev = null
    if (eventsBySeq instanceof Map) {
      ev = eventsBySeq.get(seqNum)
    } else if (eventsBySeq && typeof eventsBySeq === 'object') {
      ev = eventsBySeq[seqNum] ?? eventsBySeq[String(seqNum)]
    }
    const fullText = ev ? renderEventForDelta(ev, { fullText: true }) : ''
    return {
      name: String(item.name || ''),
      text: fullText || `[未能解析 seq=${seqNum} 对应的原件文本]`,
    }
  })
  return {
    ...patch,
    evidence_files: resolvedFiles,
  }
}

function splitPythonCommand(value) {
  const parts = String(value || '').trim().split(/\s+/).filter(Boolean)
  if (parts.length === 0) return null
  return { cmd: parts[0], args: parts.slice(1) }
}

function parseHelperStdout(stdout, stderr, exitCode) {
  const lines = String(stdout || '').trim().split(/\r?\n/).filter(Boolean)
  for (let i = lines.length - 1; i >= 0; i--) {
    try {
      const parsed = JSON.parse(lines[i])
      if (parsed && typeof parsed === 'object') {
        return { exitCode, ...parsed }
      }
    } catch {
      // 继续向上找最后一行合法 JSON。
    }
  }
  return {
    exitCode,
    ok: false,
    error: String(stderr || stdout || `helper exited with code ${exitCode}`).trim(),
    errors: [],
  }
}

/**
 * Create the host-side sleuth writer bound to `py/trace_offload_apply.py`.
 * Follows `dsh-sleuth-autoclose` Python discovery conventions (python3 -> python -> py -3).
 * @param {{ pythonOverride?: string, helperPath?: string }} [options]
 */
export function createSleuthWriter(options = {}) {
  const helperPath = options.helperPath || HELPER_PATH
  let cachedOverride = String(options.pythonOverride || '').trim()
  let cachedPython = null

  async function probePython() {
    const candidates = []
    const configured = splitPythonCommand(cachedOverride)
    if (configured) candidates.push(configured)
    for (const rawCand of ['python3', 'python', 'py -3']) {
      const cand = splitPythonCommand(rawCand)
      if (cand) candidates.push(cand)
    }
    const env = { ...process.env, PYTHONIOENCODING: 'utf-8' }
    for (const cand of candidates) {
      try {
        const verRes = await execFileAsync(
          cand.cmd,
          [...cand.args, '--version'],
          { timeout: 5000, windowsHide: true, env },
        )
        const verText = `${verRes.stdout || ''}${verRes.stderr || ''}`
        if (!verText.includes('Python 3')) continue
        await execFileAsync(
          cand.cmd,
          [...cand.args, '-c', 'import yaml'],
          { timeout: 5000, windowsHide: true, env },
        )
        return cand
      } catch {
        // 尝试下一个 Python 候选（Windows 上 python3 常为 Store 占位程序）。
      }
    }
    return null
  }

  async function resolvePython(override) {
    const nextOverride = override !== undefined ? String(override || '').trim() : cachedOverride
    if (nextOverride !== cachedOverride) {
      cachedOverride = nextOverride
      cachedPython = null
    }
    if (cachedPython) return cachedPython
    cachedPython = await probePython()
    return cachedPython
  }

  async function runHelper(subArgs) {
    const py = await resolvePython()
    if (!py) {
      return {
        exitCode: -1,
        ok: false,
        error: '未找到带 PyYAML 的 Python（可在设置 trace_offload.python 指定）',
        errors: [],
      }
    }
    try {
      const res = await execFileAsync(
        py.cmd,
        [...py.args, helperPath, ...subArgs],
        {
          timeout: 60_000,
          maxBuffer: 4 * 1024 * 1024,
          windowsHide: true,
          env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
        },
      )
      return parseHelperStdout(res.stdout, res.stderr, 0)
    } catch (err) {
      const code = typeof err?.code === 'number' ? err.code : 4
      return parseHelperStdout(err?.stdout, err?.stderr || err?.message, code)
    }
  }

  return {
    resolvePython,
    async digest({ mainRoot, sessionId, tracesDir }) {
      const args = ['--root', String(mainRoot)]
      if (tracesDir) args.push('--traces', String(tracesDir))
      args.push('digest', '--harness-session', String(sessionId))
      return runHelper(args)
    },
    async apply({ mainRoot, patch, tmpDir, tracesDir }) {
      const dir = tmpDir || join(String(mainRoot), 'traces', '.offload-tmp')
      await mkdir(dir, { recursive: true })
      const safeSid = String(patch?.harness_session || 'sess').replace(/[^A-Za-z0-9._-]/g, '_')
      const range = Array.isArray(patch?.seq_range) ? `${patch.seq_range[0] ?? 0}-${patch.seq_range[1] ?? 0}` : String(Date.now())
      const patchPath = join(dir, `${safeSid}-${range}-${Math.random().toString(36).slice(2, 6)}.patch.json`)
      await writeFile(patchPath, JSON.stringify(patch, null, 2), 'utf8')
      try {
        const args = ['--root', String(mainRoot)]
        if (tracesDir) args.push('--traces', String(tracesDir))
        args.push('apply', '--patch-file', patchPath)
        return await runHelper(args)
      } finally {
        await unlink(patchPath).catch(() => {})
      }
    },
  }
}

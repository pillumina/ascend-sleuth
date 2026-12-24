// dsh-sleuth-trace-offload/lib/sleuth-contract.js —— ascend-sleuth 读侧与主代理侧契约边界。
//
// 本文件负责：仓根识别、主代理旁路指令、诊断会话特征判定与 KNOWN_ACTIONS 词表；
// 写侧由 collector.js、../py/trace_offload_store.py 完成；本文件只放主代理侧契约与只读判定。

import { existsSync, lstatSync, readFileSync, statSync } from 'node:fs'
import { access } from 'node:fs/promises'
import { dirname, isAbsolute, join, relative, resolve } from 'node:path'
import { isHostNoiseText } from './dsh-adapter.js'

export const SETTINGS_REL = '.local/settings.json'
export const OFFLOAD_STATE_REL = 'traces/.offload-state.json'
export const OFFLOAD_TMP_REL = 'traces/.offload-tmp'

// 与 scripts/trace_metrics.py 的 KNOWN_ACTIONS 及 skills/diagnose/references/diagnosis-trace.md 严格对齐。
export const KNOWN_ACTIONS = Object.freeze([
  'triage',
  'load_index',
  'quickly_check',
  'load_full',
  'run_check',
  'hit',
  'miss',
  'tier3',
  'feedback',
  'reference_lookup',
  'triage_semantic',
  'source_analysis',
  'attribution',
  'resume',
  'procedure_follow',
  'report',
  'external_lookup',
])

export async function looksLikeSleuthRoot(dir) {
  if (!dir) return false
  try {
    await access(join(dir, 'scripts', 'trace_begin.py'))
    return true
  } catch {
    return false
  }
}

/**
 * Synchronously resolve the main `ascend-sleuth` checkout root from `cwd`.
 * Handles subdirectories and `git worktree` checkouts (via `.git` file `gitdir:` pointer)
 * without spawning subprocesses, so synchronous DSH hooks (`systemPrompt.context`, `tools.guard`) can run inline.
 * @param {string} cwd
 * @returns {string}
 */
export function findSleuthRootSync(cwd) {
  if (!cwd) return ''
  let dir = resolve(String(cwd))
  for (let depth = 0; depth < 8; depth++) {
    if (existsSync(join(dir, 'scripts', 'trace_begin.py'))) {
      const dotGit = join(dir, '.git')
      try {
        if (existsSync(dotGit) && statSync(dotGit).isFile()) {
          const text = readFileSync(dotGit, 'utf8')
          const match = /^\s*gitdir:\s*(.+)\s*$/im.exec(text)
          if (match) {
            const gitDir = resolve(dir, match[1].trim())
            const commonRoot = gitDir.replace(/[\\/]\.git[\\/]worktrees[\\/][^\\/]+$/, '')
            if (commonRoot && commonRoot !== gitDir && existsSync(join(commonRoot, 'scripts', 'trace_begin.py'))) {
              return commonRoot
            }
          }
        }
      } catch {
        // 忽略 .git worktree 解析异常，退回当前目录。
      }
      return dir
    }
    const parent = dirname(dir)
    if (!parent || parent === dir) break
    dir = parent
  }
  return ''
}

const TRACE_WRITE_DENIAL =
  'Trace 外置模式已开启：禁止主代理直接写入或编辑 traces/ 目录下的轨迹和报告文件，也不执行 trace_*.py（证据文件可写入 traces/evidence/，请用文件工具写，shell 对 traces/ 的常见写入方式仍会被拒绝）。请用 trace_note 记录关键判断，继续诊断并回复用户（允许只读 traces/）。'

const FILE_WRITE_TOOLS = new Set([
  'write',
  'edit',
  'write_file',
  'edit_file',
  'create_file',
  'replace_file_content',
  'multi_replace_file_content',
])

const SHELL_TOOLS = new Set([
  'pwsh',
  'bash',
  'powershell',
  'shell',
  'exec',
  'run_command',
])

const FORBIDDEN_TRACE_SCRIPT_INTERP_RE =
  /(?:^|[\s;|&(])(?:[\w.:\\/-]*python(?:3|\d+(?:\.\d+)*)?(?:\.exe)?|py(?:\.exe)?)\s+(?:[^\n;|&]*?\s)?["']?(?:[\w.:\\/-]*[\\/])?(trace_begin|trace_content|trace_usage|link_harness_sessions|verify_evidence|report_lint|trace_transition)\.py(?:["'\s]|$|[;|&])/i

const FORBIDDEN_TRACE_SCRIPT_DIRECT_RE =
  /(?:^|[;|&(\r\n])\s*["']?(?:\.[\\/])?(?:[\w.:\\/-]*[\\/])?(trace_begin|trace_content|trace_usage|link_harness_sessions|verify_evidence|report_lint|trace_transition)\.py(?:["'\s]|$|[;|&])/i

// 启发式匹配：只覆盖常见的 shell 写文件写法（重定向、tee/touch、PowerShell 写命令、内联 Python），
// 不承诺拦截 cp/mv/sed -i 等所有写入形式。
const TRACE_SHELL_WRITE_PATTERNS = [
  />>?\s*['"]?(?:[\w.:\\/-]*[\\/])?traces[\\/]/i,
  /\b(?:Set-Content|Add-Content|Out-File|New-Item)\b[^\n;|&]*traces[\\/]/i,
  /\b(?:tee|touch)\b[^\n;|&]*traces[\\/]/i,
  /\bopen\s*\([^)]*traces[\\/][^)]*['"][wax+]/i,
  /traces[\\/][^\n;|&]*\.write_(?:text|bytes)\s*\(/i,
]

function parseToolArgs(raw) {
  if (!raw) return {}
  if (typeof raw === 'object') return raw
  if (typeof raw === 'string') {
    try {
      const parsed = JSON.parse(raw)
      return parsed && typeof parsed === 'object' ? parsed : {}
    } catch {
      return {}
    }
  }
  return {}
}

function normalizeForCompare(p) {
  const abs = resolve(String(p))
  return process.platform === 'win32' || process.platform === 'darwin' ? abs.toLowerCase() : abs
}

function isPathUnderTraces(targetPath, cwd, sleuthRoot) {
  if (!targetPath || !sleuthRoot) return false
  const raw = String(targetPath).trim().replace(/^['"]|['"]$/g, '')
  if (!raw) return false
  const base = cwd ? resolve(String(cwd)) : resolve(String(sleuthRoot))
  const resolvedTarget = normalizeForCompare(isAbsolute(raw) ? raw : resolve(base, raw))
  const tracesDir = normalizeForCompare(join(String(sleuthRoot), 'traces'))
  const rel = relative(tracesDir, resolvedTarget)
  return rel === '' || (!rel.startsWith('..') && !isAbsolute(rel))
}

function isPathUnderEvidence(targetPath, cwd, sleuthRoot) {
  if (!targetPath || !sleuthRoot) return false
  const raw = String(targetPath).trim().replace(/^['"]|['"]$/g, '')
  if (!raw) return false
  // 词法 resolve 会先把 esc/.. 折成 evidence 下的路径，但内核按原始路径解析符号链接 esc
  // 后可能落到 traces/ 的其它位置；证据白名单不接受带 .. 段的写法。
  if (raw.split(/[\\/]+/).includes('..')) return false
  const base = cwd ? resolve(String(cwd)) : resolve(String(sleuthRoot))
  const resolvedTarget = normalizeForCompare(isAbsolute(raw) ? raw : resolve(base, raw))
  const evidenceDir = normalizeForCompare(join(String(sleuthRoot), 'traces', 'evidence'))
  const rel = relative(evidenceDir, resolvedTarget)
  if (rel === '' || rel.startsWith('..') || isAbsolute(rel)) return false
  return !hasSymlinkComponent(resolvedTarget, sleuthRoot)
}

// 目标或其祖先（在仓库根以内）已存在且是符号链接时不按证据放行。
function hasSymlinkComponent(targetAbs, sleuthRoot) {
  const rootAbs = normalizeForCompare(String(sleuthRoot))
  let cur = targetAbs
  while (cur && cur !== rootAbs && cur.length > rootAbs.length) {
    try {
      if (lstatSync(cur).isSymbolicLink()) return true
    } catch {
      // 尚未创建的路径分量跳过，继续检查已存在的祖先。
    }
    const parent = dirname(cur)
    if (parent === cur) break
    cur = parent
  }
  return false
}

function isDeniedTracesPath(targetPath, cwd, sleuthRoot) {
  return isPathUnderTraces(targetPath, cwd, sleuthRoot) && !isPathUnderEvidence(targetPath, cwd, sleuthRoot)
}

/**
 * 收尾流程只回写来源 trace 的工作流字段（沉淀状态），不写诊断内容；写入器会保留这块。
 * 允许逐单串联或循环调用 trace_transition.py --field sedimented，但不能夹带其它 trace
 * 脚本，也不能通过管道、重定向、命令替换改变执行者或绕过保护的写入口。
 */
function allowsSedimentedTransition(cmd) {
  if (/[<>|`]|\$\(/.test(cmd)) return false
  let sawTransition = false
  for (const segment of String(cmd).split(/&&|;|\r?\n/)) {
    const match = FORBIDDEN_TRACE_SCRIPT_INTERP_RE.exec(segment)
      || FORBIDDEN_TRACE_SCRIPT_DIRECT_RE.exec(segment)
    if (!match) continue
    sawTransition = true
    if (!/^trace_transition$/i.test(match[1])) return false
    if (!/--field(?:=|\s+)['"]?sedimented['"]?\b/i.test(segment)) return false
  }
  return sawTransition
}

/**
 * Synchronous pre-tool guard check for main agents when Trace Offload is enabled.
 * Blocks writes/edits to `traces/` except evidence files under `traces/evidence/`, and blocks
 * trace-bookkeeping scripts (allowing `trace_transition.py --field sedimented`, all read
 * operations, and KB/worktree flows).
 * @param {{ toolName?: string, args?: unknown, cwd?: string, sleuthRoot?: string }} params
 * @returns {string | undefined}
 */
export function checkTraceWriteToolGuard({ toolName, args, cwd, sleuthRoot }) {
  if (!sleuthRoot) return undefined
  const name = String(toolName || '').trim().toLowerCase()
  if (!name) return undefined

  const parsed = parseToolArgs(args)

  if (FILE_WRITE_TOOLS.has(name)) {
    const targetPath =
      parsed.file_path ??
      parsed.path ??
      parsed.filePath ??
      parsed.target_file ??
      parsed.TargetFile ??
      ''
    return isDeniedTracesPath(targetPath, cwd, sleuthRoot) ? TRACE_WRITE_DENIAL : undefined
  }

  if (name === 'apply_patch') {
    const patchText = String(parsed.patch ?? parsed.input ?? parsed.diff ?? (typeof args === 'string' ? args : ''))
    for (const line of patchText.split(/\r?\n/)) {
      const mPatch = /^\*\*\*\s+(?:Add|Update|Delete|Move\s+to)\s*(?:File)?:\s*(.+)$/i.exec(line)
      if (mPatch && isDeniedTracesPath(mPatch[1], cwd, sleuthRoot)) {
        return TRACE_WRITE_DENIAL
      }
      const mDiff = /^(?:\+\+\+|\-\-\-)\s+[ab]\/(.+)$/.exec(line)
      if (mDiff && isDeniedTracesPath(mDiff[1], cwd, sleuthRoot)) {
        return TRACE_WRITE_DENIAL
      }
    }
    return undefined
  }

  if (SHELL_TOOLS.has(name)) {
    const cmd = String(parsed.command ?? parsed.cmd ?? parsed.script ?? (typeof args === 'string' ? args : ''))
    if (!cmd) return undefined

    const scriptMatch = FORBIDDEN_TRACE_SCRIPT_INTERP_RE.exec(cmd) || FORBIDDEN_TRACE_SCRIPT_DIRECT_RE.exec(cmd)
    if (scriptMatch) {
      const scriptName = scriptMatch[1]
      if (allowsSedimentedTransition(cmd)) {
        return undefined
      }
      return `Trace 外置模式已开启：禁止主代理运行 ${scriptName}.py。请用 trace_note 记录关键判断；工作流字段由面板或后台写入器维护。`
    }

    if (TRACE_SHELL_WRITE_PATTERNS.some((re) => re.test(cmd))) {
      return TRACE_WRITE_DENIAL
    }
  }

  return undefined
}

/**
 * Build the runtime bypass context injected into the main agent when trace offload is enabled.
 * Deliberately permits READ-ONLY access to `traces/` (for similar-case check and `resume-diagnosis`)
 * and allows explicit sedimentation write-backs (`to-postmortem`).
 */
export function buildMainBypassContext(reportMode = 'full') {
  const reportOff = reportMode === 'off'
  return [
    '【Trace 外置模式已开启】',
    reportOff
      ? '后台插件会从会话事件自动生成 traces/ 记录；当前为轻量档，不生成报告。主代理只负责诊断判断：诊断期间不要执行 trace_*.py，不要直接新建或修改 traces/ 下的 YAML 或报告文件；证据文件可写入 traces/evidence/。允许只读 traces/*.yaml 与 traces/*.report.md。'
      : '后台插件会从会话事件自动生成 traces/ 记录和报告。主代理只负责诊断判断：诊断期间不要执行 trace_*.py，不要直接新建或修改 traces/ 下的 YAML 或报告文件；证据文件可写入 traces/evidence/。允许只读 traces/*.yaml 与 traces/*.report.md。',
    '每完成一个关键判断或收到用户反馈，就尽快调用 trace_note；一次可传多条 notes，但不要把整轮判断攒到最后一次调用。每条包含 step（1–6，按实际步骤原样填）、action（沿用现有动作词表）、output（给用户的结论或动作）、reason（判断依据）。hit/quickly_check 必填 case，feedback 必填 outcome，triage 必填 routed，reference_lookup 必填 purpose 与 outcome。',
    '可附带：summary（收尾时给人读的摘要）、last_action（还在等什么）、missing（缺什么材料）、excluded_cases、cases_used（本单最终用过的 case：{id, compat_state, used_fields}）、sediment_candidates、evidence_refs（工具调用 id、文件路径或命令行；不要填会话事件序号）。',
    'summary 的写法：全路收尾按现象（含读数）、排除链、根因、处置、状态五块写，合计不超过 600 字；第一句先写能单独读懂的问题与结论，状态条标题取这一句。快路一句话即可。知道来源（工单、群、会话标识）时在开头写明。transition.summary 只是旧入口的兜底，不要用它代替 note 级 summary。',
    '如果本次是新 DSH 会话的 resume-diagnosis：先只读旧 trace 和报告，第一条 trace_note 带 `action: "resume"`、`resume_from: "<旧 trace 的 session_id 或文件名>"`、实际 `step`、`scope: "full"`（续接会话后续判断不用再带 resume_from）。插件会把事件续写回旧 trace，顶层 session_id / harness_session / created_at 保持原值，resume 事件自动带当前会话的 harness_session；不要直接改 traces/ 下的 YAML 或报告文件（证据文件可写 traces/evidence/）。',
    reportOff
      ? '第一次判断用 scope 声明本次是 quick 还是 full；当前为轻量档，收尾不需要带 report: true（即使带了也不会生成报告）。收尾判断可带 transition：{to: "resolved"|"escalated"|"archived"|"in_progress", kind, severity, fix_emitted, stop_reason, note}。step 回退就写实际步骤，不再使用隐藏的 step 标记。'
      : '第一次判断用 scope 声明本次是 quick 还是 full；全路收尾判断带 report: true。收尾判断可带 transition：{to: "resolved"|"escalated"|"archived"|"in_progress", kind, severity, fix_emitted, stop_reason, note}。step 回退就写实际步骤，不再使用隐藏的 step 标记。全路收尾的回复里说明报告在后台生成，完成后在 Ascend Sleuth 面板查看。',
    '诊断期间不要调用任何 trace_*.py 记账脚本，也不要等待报告写完；用户显式发起 /to-postmortem 或 /knowledge-groom 后，按对应 skill 用 trace_transition.py --field sedimented 回写来源 trace 的沉淀状态是允许的。继续诊断并按正常流程回复用户。',
  ].join('\n')
}

/**
 * Build the runtime context after the background writer refused an existing manual trace.
 * DSH materializes a context provider's text as a durable snapshot only when it changes, so
 * this text must stay stable across assemblies (providers are evaluated more than once per step).
 */
export function buildManualFallbackContext({ filename = '' } = {}) {
  const target = filename ? `traces/${filename}` : '目标 trace 文件'
  return [
    '【Trace 外置模式已退回手工】',
    `${target} 已存在，插件不覆盖也不接管它（它不是本插件生成的，或属于另一个会话）；本会话改为手工 trace 维护，不再由后台写入 trace 或报告。`,
    '请按仓库原有的手工 trace 路径继续维护（即使设置里 trace_offload.enabled 仍为 true 也以本条为准），不要调用 trace_note。',
    '要恢复外置：新开一个 DSH 会话重新诊断，由插件建单；要整仓改走手工：在 Ascend Sleuth → Async Trace 设置里关闭 trace_offload。请用一句话告诉用户本会话已退回手工 trace 维护。',
  ].join('\n')
}

/**
 * Decide whether an event explicitly starts or continues an ascend-sleuth diagnosis.
 *
 * Only trust acts of intent: the user running `/diagnose` or `/resume-diagnosis`, the
 * host activating that skill, or the sleuth KB retrieval tools being called. Assistant
 * reasoning and ordinary tool arguments are NOT signals — editing or grepping
 * `triage-tree.yaml`, `knowledge/_index/` or a diagnose `SKILL.md` happens in ordinary
 * repo-fix sessions too, and the assistant's own reasoning must never flip a session
 * into diagnosis mode by itself.
 * @param {any} event
 */
export function looksLikeDiagnoseEvent(event) {
  if (!event || typeof event !== 'object') return false
  const type = event.type || ''
  const data = event.data && typeof event.data === 'object' ? event.data : event

  if (type === 'tool/call') {
    const toolName = String(data.name || data.toolName || '')
    if (/^vllm_kb_/i.test(toolName)) return true
    if (toolName === 'skill') return isDiagnoseSkillName(skillNameOfArgs(data.arguments ?? data.input))
    return false
  }
  if (type !== 'user/message' && type !== 'message') return false

  const rawText = extractEventPlainText(data)
  if (!rawText) return false
  // DSH expands a slash skill into a <skill_content name="diagnose"> message. It looks
  // like host noise, but for these two skills it is the activation record.
  if (/^\s*<skill_content\b[^>]*\bname=["'](diagnose|resume-diagnosis)["']/i.test(rawText)) return true
  if (isHostNoiseText(rawText)) return false
  return /^\s*\/(?:skill:)?(diagnose|resume-diagnosis)(?=\s|$)/i.test(rawText)
}

function skillNameOfArgs(args) {
  let parsed = args
  if (typeof parsed === 'string') {
    try { parsed = JSON.parse(parsed) } catch { return '' }
  }
  if (!parsed || typeof parsed !== 'object') return ''
  const raw = parsed.name ?? parsed.skill ?? parsed.skillName ?? ''
  return typeof raw === 'string' ? raw.trim() : ''
}

function isDiagnoseSkillName(name) {
  return /^(?:[^/]*[/:])?(diagnose|resume-diagnosis)$/i.test(String(name || '').trim())
}

function extractEventPlainText(data) {
  if (typeof data === 'string') return data
  if (!data || typeof data !== 'object') return ''
  const msg = data.message && typeof data.message === 'object' ? data.message : data
  const content = msg.content ?? data.content ?? msg.text ?? data.text
  if (typeof content === 'string') return content
  if (Array.isArray(content)) {
    return content
      .map((b) => (b && typeof b === 'object' ? (b.text || b.thinking || b.reasoning || '') : String(b || '')))
      .join('\n')
  }
  return JSON.stringify(data)
}

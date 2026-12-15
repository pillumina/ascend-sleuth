// dsh-sleuth-trace-offload/lib/sleuth-contract.js —— ascend-sleuth 读侧与主代理侧契约边界。
//
// 本文件负责：仓根识别、主代理旁路指令、诊断会话特征判定与 KNOWN_ACTIONS 词表；
// 写侧补丁 schema 与 Python helper 调用在 ./sleuth-writer.js 与 ../py/trace_offload_apply.py。

import { existsSync, readFileSync, statSync } from 'node:fs'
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
  'Trace 外置模式已开启：禁止主代理直接写入或编辑 traces/ 目录下的轨迹、证据或报告文件，后台跟踪器会自动异步落盘。请继续诊断并回复用户（允许只读 traces/）。'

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
  return process.platform === 'win32' ? abs.toLowerCase() : abs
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

/**
 * Synchronous pre-tool guard check for main agents when Trace Offload is enabled.
 * Strictly blocks writes/edits to `traces/` and trace-bookkeeping scripts
 * (allowing `trace_transition.py --field sedimented`, all read operations, and KB/worktree flows).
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
    return isPathUnderTraces(targetPath, cwd, sleuthRoot) ? TRACE_WRITE_DENIAL : undefined
  }

  if (name === 'apply_patch') {
    const patchText = String(parsed.patch ?? parsed.input ?? parsed.diff ?? (typeof args === 'string' ? args : ''))
    for (const line of patchText.split(/\r?\n/)) {
      const mPatch = /^\*\*\*\s+(?:Add|Update|Delete|Move\s+to)\s*(?:File)?:\s*(.+)$/i.exec(line)
      if (mPatch && isPathUnderTraces(mPatch[1], cwd, sleuthRoot)) {
        return TRACE_WRITE_DENIAL
      }
      const mDiff = /^(?:\+\+\+|\-\-\-)\s+[ab]\/(.+)$/.exec(line)
      if (mDiff && isPathUnderTraces(mDiff[1], cwd, sleuthRoot)) {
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
      if (/^trace_transition$/i.test(scriptName) && /--field(?:=|\s+)['"]?sedimented['"]?\b/i.test(cmd)) {
        return undefined
      }
      return `Trace 外置模式已开启：禁止主代理运行 ${scriptName}.py 进行轨迹记账，后台跟踪器会自动调用仓库脚本落盘。请继续定位并回复用户。`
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
export function buildMainBypassContext() {
  return [
    '【Trace 外置模式已开启】',
    '后台插件正在自动从本会话事件流汇总诊断轨迹并落盘 `traces/`。为避免干扰当前问题定位：',
    '1. 诊断过程中，主代理禁止**新建或修改** `traces/` 下的轨迹与证据文件（`traces/<session_id>.yaml`、`traces/evidence/`、`traces/*.report.md`），禁止执行 `trace_begin.py`、`trace_content.py`、`trace_usage.py`、`link_harness_sessions.py`、`verify_evidence.py`、`report_lint.py` 及用于诊断过程记账的 `trace_transition.py`。',
    '2. **允许只读** `traces/*.yaml` 与 `traces/*.report.md`：开屏相似单检测与 `/skill:resume-diagnosis` 恢复现场照常只读执行，但续接过程本身不再由主代理写入 `resume` 事件（交由后台子代理补记）。相似单只读历史 `traces/*.yaml` 仅作结论参考，严禁承接旧单的 `last_action` 作为本会话待办；若命中已 `resolved` 的旧单，只向用户提示旧结论并确认按新现场独立排查还是仅核对旧结论，不混用旧单沉淀开口。',
    '3. 诊断会话内严禁把「继续 / 好的」等泛化短句解读为沉淀或改库指令；任何 `git worktree`、修改 `knowledge/` / `references/` / `postmortems/` 或 `git commit` 动作，必须等待用户显式调用 `/skill:to-postmortem`、`/skill:to-reference`、`/skill:knowledge-groom` 或明确要求改库后方可执行（仅 `/skill:to-postmortem` 后允许按该 skill 规则运行 `trace_transition.py --field sedimented` 回写沉淀状态），否则只做诊断答复与收尾，不得改动任何 tracked 文件与 git 分支。',
    '4. 正常保留所有面向用户的诊断交互（流程选择、缺口追问、`severity` 提示、修复方案与结果回报指令）。',
    '5. 每轮面向用户回复的末尾空一行，单独附一行 Markdown 隐藏注释标记 `[//]: # (step:N)`（`N` 为当前所处的 diagnose 流程步骤 1~6；必须与上一行之间保留一个空行，DSH 会将其解析为隐藏定义节点而不渲染到正文），供后台轨迹记录准确对齐步骤号。',
  ].join('\n')
}

/**
 * Strict diagnose-session detection for `auto` trigger mode.
 * Only matches explicit sleuth diagnostic skills / KB retrieval tools / triage assets,
 * avoiding false positives when editing plugins or writing docs mentioning generic words like "报错" or "npu".
 * @param {any} event
 */
export function looksLikeDiagnoseEvent(event) {
  if (!event || typeof event !== 'object') return false
  const type = event.type || ''
  if (type !== 'user/message' && type !== 'assistant/message' && type !== 'tool/call' && type !== 'message') {
    return false
  }
  const data = event.data && typeof event.data === 'object' ? event.data : event
  const rawText = extractEventPlainText(data)
  if (!rawText || isHostNoiseText(rawText)) return false

  if (type === 'tool/call') {
    const toolName = String(data.name || data.toolName || '')
    const argsText = JSON.stringify(data.arguments ?? data.input ?? {})
    if (/^vllm_kb_/i.test(toolName)) return true
    if (toolName === 'skill' && /\b(diagnose|resume-diagnosis)\b/i.test(argsText)) return true
    return /triage-tree\.yaml|knowledge[\\/]_index|skills[\\/](diagnose|resume-diagnosis)[\\/]SKILL\.md/i.test(argsText)
  }

  return (
    /\/skill:(diagnose|resume-diagnosis)\b/i.test(rawText) ||
    /\b(resume-diagnosis|triage-tree\.yaml)\b/i.test(rawText) ||
    /knowledge[\\/]_index[\\/]/i.test(rawText) ||
    /skills[\\/](diagnose|resume-diagnosis)[\\/]SKILL\.md/i.test(rawText)
  )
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

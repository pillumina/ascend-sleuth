// Thin wrapper around py/trace_offload_store.py and repository scripts.
import { execFile } from 'node:child_process'
import { mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

const execFileAsync = promisify(execFile)
const HERE = dirname(fileURLToPath(import.meta.url))
const HELPER = join(HERE, '..', 'py', 'trace_offload_store.py')

function splitPythonCommand(value) {
  const parts = String(value || '').trim().split(/\s+/).filter(Boolean)
  return parts.length ? { cmd: parts[0], args: parts.slice(1) } : null
}

// Windows 中文控制台与管道的默认编码是 GBK（cp936），Python 以 ensure_ascii=False
// 打印 JSON 时遇到 ↔、emoji 就会抛 UnicodeEncodeError。所有 Python 子进程都走
// 这一份 UTF-8 环境，别只在探测解释器时设置。
export function pythonEnv(base = process.env) {
  return { ...base, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' }
}

let cachedOverride = null
let cachedPython = null

// Same discovery discipline as the other DSH Python bridges:
// configured -> python3 -> python -> py -3, require Python 3.x and PyYAML.
export async function resolvePython(configPython = '') {
  const override = String(configPython || process.env.SLEUTH_TEST_PYTHON || '').trim()
  if (cachedOverride !== override) {
    cachedOverride = override
    cachedPython = null
  }
  if (cachedPython) return cachedPython
  const candidates = []
  const configured = splitPythonCommand(override)
  if (configured) candidates.push(configured)
  for (const rawCand of ['python3', 'python', 'py -3']) {
    const cand = splitPythonCommand(rawCand)
    if (cand) candidates.push(cand)
  }
  const env = pythonEnv()
  for (const cand of candidates) {
    try {
      const ver = await execFileAsync(cand.cmd, [...cand.args, '--version'], { timeout: 5000, windowsHide: true, env })
      const verText = `${ver.stdout || ''}${ver.stderr || ''}`
      if (!verText.includes('Python 3')) continue
      await execFileAsync(cand.cmd, [...cand.args, '-c', 'import yaml'], { timeout: 5000, windowsHide: true, env })
      cachedPython = cand
      return cand
    } catch {}
  }
  return null
}

// 起一次 Python 子进程。解释器交给 resolvePython() 找，环境固定走 pythonEnv()，
// 调用方不必各自记得带 UTF-8，也不需要写死 python3。
export async function runPython(scriptArgs, { python = '', timeout = 30_000, maxBuffer = 4 * 1024 * 1024, cwd } = {}) {
  const py = await resolvePython(python)
  if (!py) throw new Error('未找到带 PyYAML 的 Python 3（可用 SLEUTH_TEST_PYTHON 或 trace_offload.python 指定）')
  return execFileAsync(py.cmd, [...py.args, ...scriptArgs], {
    timeout, maxBuffer, windowsHide: true, ...(cwd ? { cwd } : {}), env: pythonEnv(),
  })
}

async function withPlanFile(plan, fn) {
  const dir = await mkdtemp(join(tmpdir(), 'sleuth-offload-plan-'))
  const file = join(dir, 'plan.json')
  try {
    await writeFile(file, JSON.stringify(plan), 'utf8')
    return await fn(file)
  } finally {
    await rm(dir, { recursive: true, force: true })
  }
}

export async function runStore({ root, plan, command = 'apply', python = '' }) {
  const py = await resolvePython(python)
  if (!py) return { ok: false, code: 'E_NO_PYTHON', message: '未找到带 PyYAML 的 Python 3（可在设置 trace_offload.python 指定）' }
  return withPlanFile(plan, async (planFile) => {
    try {
      const res = await execFileAsync(py.cmd, [...py.args, HELPER, command, '--root', root, '--plan', planFile], {
        timeout: 30_000, maxBuffer: 4 * 1024 * 1024, windowsHide: true, env: pythonEnv(),
      })
      const text = String(res.stdout || '').trim()
      try { return JSON.parse(text) } catch {
        return { ok: false, code: 'E_BAD_OUTPUT', message: text.slice(0, 500) }
      }
    } catch (err) {
      const out = String((err && err.stdout) || '').trim()
      if (out) {
        try { return JSON.parse(out) } catch {}
      }
      return { ok: false, code: 'E_EXEC', message: String((err && err.message) || err) }
    }
  })
}

// 外置模式下主代理回写沉淀状态的受控入口：走仓库的 trace_transition.py，
// 由它校验词表、拿后台写入器的同一把按会话锁并追加审计。
export async function runTraceTransition({
  root, python = '', session, state, caseId = '', inboxPath = '',
  by = 'agent', source = 'agent', timeout = 60_000,
}) {
  const py = await resolvePython(python)
  if (!py) return { ok: false, code: 'E_NO_PYTHON', message: '未找到带 PyYAML 的 Python 3（可在设置 trace_offload.python 指定）' }
  const argv = [
    join(root, 'scripts', 'trace_transition.py'), String(session), '--root', root,
    '--field', 'sedimented', '--state', String(state), '--by', String(by), '--source', String(source), '--json',
  ]
  if (caseId) argv.push('--case-id', String(caseId))
  if (inboxPath) argv.push('--inbox-path', String(inboxPath))
  try {
    const res = await execFileAsync(py.cmd, [...py.args, ...argv], {
      cwd: root, timeout, maxBuffer: 1024 * 1024, windowsHide: true, env: pythonEnv(),
    })
    const text = String(res.stdout || '').trim()
    try { return JSON.parse(text) } catch {
      return { ok: false, code: 'E_BAD_OUTPUT', message: text.slice(0, 500) || 'trace_transition 没有输出 JSON' }
    }
  } catch (err) {
    const out = String((err && err.stdout) || '').trim()
    if (out) {
      try { return JSON.parse(out) } catch {}
    }
    return { ok: false, code: 'E_EXEC', message: String((err && err.message) || err) }
  }
}

export async function runReportLint({ root, reportPath, tracePath, python = '', timeoutMs = 30_000 }) {
  const py = await resolvePython(python)
  if (!py) return { ok: false, output: '未找到带 PyYAML 的 Python 3' }
  try {
    const res = await execFileAsync(py.cmd, [
      ...py.args, join(root, 'scripts', 'report_lint.py'), reportPath, '--trace', tracePath, '--quiet',
    ], { cwd: root, timeout: timeoutMs, maxBuffer: 1024 * 1024, windowsHide: true, env: pythonEnv() })
    return { ok: true, output: String(res.stdout || '').trim() }
  } catch (err) {
    const out = [err && err.stdout, err && err.stderr].filter(Boolean).join('\n').trim()
    return { ok: false, output: out.slice(0, 1500) || String((err && err.message) || err) }
  }
}

// Config/state helpers for dsh-sleuth-trace-offload v2.
import { readFileSync } from 'node:fs'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { access } from 'node:fs/promises'
import { dirname, join } from 'node:path'

export const SETTINGS_REL = '.local/settings.json'
export const DEFAULT_CONFIG = Object.freeze({
  enabled: false,
  report: 'full',
  provider: '',
  model: '',
  python: '',
  maxReportAttempts: 3,
  reportBackoffMs: 250,
})

function finiteOr(v, min, max, fallback) {
  const n = Number(v)
  return Number.isFinite(n) ? Math.max(min, Math.min(max, Math.round(n))) : fallback
}

export function normalizeConfig(raw) {
  const o = raw && typeof raw === 'object' ? raw : {}
  return {
    enabled: o.enabled === true,
    report: o.report === 'off' ? 'off' : 'full',
    provider: typeof o.provider === 'string' ? o.provider.trim() : '',
    model: typeof o.model === 'string' ? o.model.trim() : '',
    python: typeof o.python === 'string' ? o.python.trim() : '',
    maxReportAttempts: finiteOr(o.maxReportAttempts, 1, 5, DEFAULT_CONFIG.maxReportAttempts),
    reportBackoffMs: finiteOr(o.reportBackoffMs, 0, 10000, DEFAULT_CONFIG.reportBackoffMs),
  }
}

export async function readOffloadConfig(mainRoot) {
  try {
    const text = await readFile(join(mainRoot, SETTINGS_REL), 'utf8')
    const parsed = JSON.parse(text)
    return normalizeConfig(parsed && parsed.trace_offload)
  } catch {
    return { ...DEFAULT_CONFIG }
  }
}

export function readOffloadConfigSync(mainRoot) {
  try {
    const parsed = JSON.parse(readFileSync(join(mainRoot, SETTINGS_REL), 'utf8'))
    return normalizeConfig(parsed && parsed.trace_offload)
  } catch {
    return { ...DEFAULT_CONFIG }
  }
}

export async function writeOffloadConfig(mainRoot, patch) {
  const path = join(mainRoot, SETTINGS_REL)
  let data = {}
  try {
    const parsed = JSON.parse(await readFile(path, 'utf8'))
    if (parsed && typeof parsed === 'object') data = parsed
  } catch {}
  const merged = normalizeConfig({ ...(data.trace_offload || {}), ...(patch || {}) })
  data.trace_offload = merged
  await mkdir(dirname(path), { recursive: true })
  await writeFile(path, JSON.stringify(data, null, 2) + '\n', 'utf8')
  return merged
}

export async function isSleuthRoot(dir) {
  if (!dir) return false
  try { await access(join(dir, 'scripts', 'trace_begin.py')); return true } catch { return false }
}

export function shortSessionId(sessionId, len = 8) {
  return String(sessionId || '').trim().replace(/^session-/, '').slice(0, len)
}

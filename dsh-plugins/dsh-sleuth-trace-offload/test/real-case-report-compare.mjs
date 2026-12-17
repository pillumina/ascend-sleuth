#!/usr/bin/env node
// Compare the model-written report from the real-case replay with the baseline report.
import { execFile } from 'node:child_process'
import { readFile, writeFile } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import { validateReportPayload } from '../lib/report.js'
import { runReportLint } from '../lib/store.js'
const execFileAsync = promisify(execFile)
const REPO = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..')
function arg(name, fallback) { const i = process.argv.indexOf(`--${name}`); return i >= 0 && process.argv[i + 1] ? process.argv[i + 1] : fallback }
const OUT = arg('out', '/tmp/trace-offload-realcase-run3')

function headings(md) {
  return [...md.matchAll(/^##\s+(.+)$/gm)].map((m) => m[1].trim())
}
function sectionBodies(md) {
  const map = new Map()
  const parts = md.split(/^##\s+/m).slice(1)
  for (const p of parts) {
    const [first, ...rest] = p.split(/\r?\n/)
    map.set(first.trim(), rest.join('\n').trim())
  }
  return map
}
function visualMetrics(md) {
  const fences = [...md.matchAll(/^```(\w*)\s*$/gm)].map((m) => m[1] || '(plain)')
  const counts = {}
  for (const f of fences) counts[f] = (counts[f] || 0) + 1
  return {
    chars: md.length,
    lines: md.split(/\r?\n/).length,
    h2: (md.match(/^##\s+/gm) || []).length,
    h3: (md.match(/^###\s+/gm) || []).length,
    mermaidBlocks: (md.match(/^```mermaid\s*$/gm) || []).length,
    classDefs: (md.match(/\bclassDef\s+/g) || []).length,
    classAssignments: (md.match(/^\s*class\s+/gm) || []).length,
    figureCaptions: (md.match(/图注[：:]/g) || []).length,
    codeFences: counts,
    bashFences: (md.match(/^```(?:bash|sh|shell|console)\s*$/gm) || []).length,
    tables: (md.match(/^\|.*\|$/gm) || []).length,
    blockquotes: (md.match(/^>\s/gm) || []).length,
    inlineCodeSpans: (md.match(/`[^`\n]+`/g) || []).length,
    maxLineChars: Math.max(...md.split(/\r?\n/).map((x) => x.length)),
  }
}
function keyTokens(md) {
  const re = /(?:[A-Za-z][A-Za-z0-9_.-]{4,}|\d+(?:\.\d+)?\s*(?:ms|s|%|GB|MB|KB|次|个|条|行|张))|(?:[A-Z][A-Z0-9]+(?:-[A-Z0-9]+)+)/g
  return [...new Set(md.match(re) || [])]
}

async function main() {
  const generatedRaw = await readFile(join(OUT, 'generated-report.json'), 'utf8')
  const parsed = JSON.parse(generatedRaw)
  const val = validateReportPayload(parsed)
  if (!val.ok) throw new Error('generated report invalid: ' + val.errors.join('; '))
  const baseline = await readFile(join(OUT, 'baseline-report.md'), 'utf8')
  const candidate = parsed.report_md
  const candidatePath = join(OUT, 'candidate-report.md')
  await writeFile(candidatePath, candidate, 'utf8')
  const lint = await runReportLint({ root: REPO, reportPath: candidatePath, tracePath: join(OUT, 'candidate-trace.yaml') })
  const canonical = (h) => String(h).replace('元信息', '基本信息').replace('依据链', '证据链').replace('沉淀建议', '后续整理建议').replace(/^\d+\s+/, '').trim()
  const bHeads = headings(baseline), cHeads = headings(candidate)
  const bSections = new Map([...sectionBodies(baseline)].map(([h, b]) => [canonical(h), b]))
  const cSections = new Map([...sectionBodies(candidate)].map(([h, b]) => [canonical(h), b]))
  const sectionCompare = [...bSections.keys()].map((h) => ({
    heading: h,
    baselineChars: bSections.get(h).length,
    candidateChars: cSections.get(h)?.length ?? null,
    present: cSections.has(h),
  }))
  const bTokens = keyTokens(baseline), cText = candidate.toLowerCase()
  const covered = bTokens.filter((t) => cText.includes(t.toLowerCase()))
  const result = {
    ok: true,
    lint,
    baseline: { chars: baseline.length, sections: bHeads.length, visual: visualMetrics(baseline) },
    candidate: { chars: candidate.length, sections: cHeads.length, headings: cHeads, panelFields: Object.keys(parsed.panel_fields || {}), visual: visualMetrics(candidate) },
    sectionCompare,
    keyTokenCoverage: { baselineTokens: bTokens.length, covered: covered.length, ratio: bTokens.length ? Number((covered.length / bTokens.length).toFixed(3)) : 1, missingSample: bTokens.filter((t) => !covered.includes(t)).slice(0, 20) },
  }
  await writeFile(join(OUT, 'report-comparison.json'), JSON.stringify(result, null, 2) + '\n', 'utf8')
  console.log(JSON.stringify(result, null, 2))
}
main().catch((err) => { console.error(err); process.exit(1) })

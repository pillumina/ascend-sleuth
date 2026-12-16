// Background report task helpers: prompt, strict JSON parsing and payload validation.
// The report model never decides which judgments happened and never writes YAML directly.

export function extractJsonObject(text) {
  const s = String(text || '').trim()
  if (!s) return null
  const candidates = []
  const fence = /```(?:json)?\s*([\s\S]*?)```/i.exec(s)
  if (fence) candidates.push(fence[1].trim())
  candidates.push(s)
  const first = s.indexOf('{')
  const last = s.lastIndexOf('}')
  if (first >= 0 && last > first) candidates.push(s.slice(first, last + 1))
  for (const c of candidates) {
    try {
      const v = JSON.parse(c)
      if (v && typeof v === 'object' && !Array.isArray(v)) return v
    } catch {}
  }
  return null
}

export function validateReportPayload(value) {
  const errors = []
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    return { ok: false, errors: ['报告输出必须是 JSON 对象'] }
  }
  if (typeof value.report_md !== 'string' || value.report_md.trim().length < 200) {
    errors.push('report_md 必须是非空 Markdown 报告')
  }
  const pf = value.panel_fields
  if (!pf || typeof pf !== 'object' || Array.isArray(pf)) {
    errors.push('panel_fields 必须是对象')
  } else {
    if ('incident_env' in pf && pf.incident_env !== null && typeof pf.incident_env !== 'string') errors.push('panel_fields.incident_env 必须是字符串或 null')
    for (const k of ['incident_timeline', 'upstream_timeline']) {
      if (k in pf && pf[k] !== null && !Array.isArray(pf[k])) errors.push(`panel_fields.${k} 必须是数组或 null`)
    }
    if ('failure_process' in pf && pf.failure_process !== null && (typeof pf.failure_process !== 'object' || Array.isArray(pf.failure_process))) errors.push('panel_fields.failure_process 必须是对象或 null')
  }
  return { ok: errors.length === 0, errors, value: errors.length === 0 ? value : null }
}

const REPORT_STYLE_CONTRACT = [
  '报告的版式与现有手工报告保持一致，读者体验优先：',
  '1. 必需二级标题按顺序使用：## 0 基本信息（含「最后更新」）、## 1 TL;DR、## 2 背景与现场材料、## 3 证据链、## 6 修复方案、## 7 当前状态与下一步、## 10 修订记录。有内容时才写源码分析、机制图、后续整理建议、附录；不要写空壳小节。',
  '2. ## 1 TL;DR 只放结论、关键证据和下一步，最多 6 行非空内容、整节不超过 600 字符；每行一句，机制与细节放到后面的小节。',
  '3. 机制图必须用 ```mermaid 代码块（flowchart TD/LR 或 sequenceDiagram），不要用 ASCII 树、纯文本箭头或普通代码块代替。图里用 classDef 给问题、证据、结论三类着色（可用：prob fill:#FEE2E2,stroke:#DC2626,color:#7F1D1D；evid fill:#E0F2FE,stroke:#0284C7,color:#075985；concl fill:#DCFCE7,stroke:#16A34A,color:#14532D），并用 class 指定节点。每个 Mermaid 图后紧跟一行「图注：……」，说明这张图讲什么、按什么顺序读。全路完整报告至少有 1 张带 classDef 和图注的 Mermaid 图；如果证据链包含候选排除或判定顺序，再加 1 张判定流程图（总共 1–3 张）。',
  '4. ## 3 证据链 的 3.1 日志定位过程按模板的「一步一块」写：每步写清查哪一层、可复制的 ```bash 命令、命中的证据原值（文件:行、数字、报错原文）以及据此下一步。只保留改变了下一步的命中或未命中，不粘贴大段输出，不要为每个数字重复解释。若本轮确实无日志材料，写明「本轮无日志材料（原因）」，可以不放命令。',
  '5. 全文保持手工报告的量级，先用短段落讲清因果，再给数据。不要在正文和附录重复同一事实。## 2 背景与现场材料 只写理解结论所需的现象、范围、目标和缺口，不重写证据链的推导。附录要短：9.1 用简洁列表列出实际使用的证据文件，9.2 只写复算口径，9.3 只放一次性可复制命令（不重复 3.1 的逐步命令）；整个附录控制在 3500 字符以内。',
  '6. 表格只用于阶段拆分、对照实验、修复分支等确实需要多列对齐的内容；全篇表格不超过 25 行（不计表头分隔行）和 3 个表。环境、文件清单、单条事实、时间线用短列表或段落，不要把长段说明或命令塞进表格。',
  '7. 保留原始数值、路径、字段名和报错原文；区分【已验证】【推测】【未验证】。不要编造数据或结论。',
  '8. 只输出一个有效 JSON，report_md 是完整 Markdown 字符串；不要在 JSON 外层再包代码围栏。',
  '示例（只学版式，内容换成当前案例）：```mermaid\nflowchart LR\n  A["现象"] --> B["证据"]\n  B --> C["结论"]\n  classDef prob fill:#FEE2E2,stroke:#DC2626,color:#7F1D1D\n  classDef evid fill:#E0F2FE,stroke:#0284C7,color:#075985\n  classDef concl fill:#DCFCE7,stroke:#16A34A,color:#14532D\n  class A prob\n  class B evid\n  class C concl\n```\n图注：从现象到结论的阅读顺序。',
].join('\n')

export function buildReportPrompt({ sessionId, basisSeq, recordText, snapshotText, previousPanelFields, previousReportText }) {
  return [
    '你在为一次昇腾 NPU 诊断写人读定位报告，并同时整理面板需要的结构化展示字段。',
    '你只负责阅读和写作；不要新增、删除或改写判断事件，也不要输出 YAML。',
    `会话：${sessionId}；依据的会话事件截止序号：${basisSeq}。`,
    '',
    REPORT_STYLE_CONTRACT,
    '',
    '## 判断记录（来自主代理当场写下的判断与程序提取的事实）',
    recordText,
    '',
    '## 原始会话切片（同一截止序号，截断处已标出）',
    snapshotText,
    '',
    '只输出一个严格的 JSON 对象，结构如下（不要代码围栏之外的任何文字）：',
    '{',
    '  "report_md": "完整 Markdown 报告，满足上面的版式约定。",',
    '  "panel_fields": {',
    '    "incident_env": "现场环境的事实摘要，没有则空字符串",',
    '    "incident_timeline": [{"id":"inc-1","at":"...","what":"...","source":"...","step":1,"evidence":{"files":[],"line":null,"quote":""}}],',
    '    "failure_process": {"axis":"time","window":null,"clock_note":"","nodes":[]},',
    '    "upstream_timeline": [{"id":"up-1","at":"...","what":"...","source":"...","ref":""}]',
    '  },',
    '  "candidates": [{"kind":"case|reference|triage","summary":"..."}]',
    '}',
    '没有证据的内容写清楚缺失或未验证，不要编造。面板字段只写有证据的内容，没有就空着。',
    '已有的面板字段（可据此修订，不要丢掉仍然有效的事实）：',
    JSON.stringify(previousPanelFields || {}).slice(0, 12000),
    ...(previousReportText ? [
      '',
      '## 已有报告（本次应修订同一份报告，而不是另起一份）',
      previousReportText,
      '',
      '请保留已有报告里仍然有效的结构、证据、结论与图；并入新证据、更新「最后更新」「当前状态与下一步」与「修订记录」，不要丢掉旧事实。',
    ] : []),
  ].join('\n')
}

function splitSections(md) {
  const map = new Map()
  const parts = String(md || '').split(/^##\s+/m).slice(1)
  for (const part of parts) {
    const [first, ...rest] = part.split(/\r?\n/)
    map.set(first.trim(), rest.join('\n'))
  }
  return map
}

// Background reports get stricter visual checks than generic report_lint:
// a full-path report must carry a real Mermaid diagram with captions and at least
// one copyable command block unless it explicitly says there were no logs.
export function validateReportStyle(reportMd) {
  const errors = []
  const md = String(reportMd || '')
  const sections = splitSections(md)
  const find = (needle) => [...sections.entries()].find(([h]) => h.includes(needle))
  const tl = find('TL;DR')
  if (tl) {
    const lines = tl[1].split(/\r?\n/).filter((x) => x.trim())
    if (lines.length > 6) errors.push(`TL;DR 有 ${lines.length} 行非空内容，最多 6 行`)
    if (tl[1].trim().length > 600) errors.push(`TL;DR 有 ${tl[1].trim().length} 字符，超过 600 字符上限`)
  }
  const mermaid = [...md.matchAll(/```mermaid\s*\n([\s\S]*?)```/g)].map((m) => ({ full: m[0], body: m[1], end: m.index + m[0].length }))
  if (mermaid.length === 0) errors.push('完整报告至少需要 1 个 ```mermaid 机制图（不能用 ASCII 树或普通代码块代替）')
  for (let i = 0; i < mermaid.length; i++) {
    const b = mermaid[i]
    if (!/\b(flowchart|sequenceDiagram|stateDiagram|mindmap)\b/.test(b.body)) errors.push(`Mermaid 图 ${i + 1} 缺少 flowchart / sequenceDiagram 等图类型`)
    if (!/classDef\s+/.test(b.body) || !/class\s+/.test(b.body)) errors.push(`Mermaid 图 ${i + 1} 缺少 classDef 与 class 语义着色`)
    const after = md.slice(b.end, b.end + 300)
    if (!/^\s*(?:\n\s*)?图注[：:]/.test(after)) errors.push(`Mermaid 图 ${i + 1} 后缺少「图注：」`)
  }
  const evidence = find('证据链')
  if (evidence) {
    const body = evidence[1]
    const hasCommand = /```(?:bash|sh|shell|console)\b/.test(body)
    const noLogs = /无日志材料|本轮无日志材料|没有日志材料/.test(body)
    if (!hasCommand && !noLogs) errors.push('证据链缺少可复制的 ```bash 命令块，也没有说明本轮无日志材料')
  }
  const tableRows = md.split(/\r?\n/).filter((line) => /^\|.*\|\s*$/.test(line) && !/^\|[\s:|-]+\|\s*$/.test(line)).length
  if (tableRows > 25) errors.push(`表格行 ${tableRows} 行，超过 25 行上限；请把环境、清单和单条事实改为短列表或段落`)
  const appendix = find('附录')
  if (appendix && appendix[1].trim().length > 3500) errors.push(`附录 ${appendix[1].trim().length} 字符，超过 3500 字符上限；删掉重复正文的内容，只留必要命令与口径`)
  return { ok: errors.length === 0, errors }
}

export function reportTempName(filename) {
  return `.${filename}.report.tmp.${process.pid}.${Date.now()}.${Math.random().toString(36).slice(2, 8)}`
}

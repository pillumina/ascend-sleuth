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
  '报告写给没有参加排查的工程师。让他能根据摘要决定下一步，能用正文核对判断。以下编号只用于写作检查。',
  '1. 必需二级标题按顺序使用：## 0 基本信息（含「最后更新」）、## 1 TL;DR、## 2 背景与现场材料、## 3 证据链、## 6 修复方案、## 7 当前状态与下一步、## 10 修订记录。有内容时才写源码分析、机制图、后续整理建议、附录；不要写空壳小节。',
  '2. ## 1 TL;DR 先答现场最关心的问题。用关键证据解释当前建议和适用条件，说明还不能确定什么、下一步由谁确认。最多 6 行非空内容，尽量控制在 600 字符以内（写作建议，超过不拒收）。按意思分段，机制与细节留在正文。',
  '3. 机制图按报告模板第 5 节来：有内容才写，不要凑图；图必须用 ```mermaid 代码块（flowchart TD/LR 或 sequenceDiagram），不要用 ASCII 树、纯文本箭头或普通代码块代替。flowchart 用 classDef 给问题、证据、结论三类着色（可用：prob fill:#FEE2E2,stroke:#DC2626,color:#7F1D1D；evid fill:#E0F2FE,stroke:#0284C7,color:#075985；concl fill:#DCFCE7,stroke:#16A34A,color:#14532D），并用 class 指定节点；sequenceDiagram 没有 classDef/class 语法，用默认样式。每张 Mermaid 图后紧跟一行「图注：……」，说明这张图讲什么、按什么顺序读。有源码分析或修复分支时按模板配图（总共 1–3 张）。',
  '4. ## 3 证据链 的 3.1 日志定位过程按模板的「一步一块」写：每步写清查哪一层、可复制的 ```bash 命令、实际结果（文件:行、数字、报错原文）以及结果怎样改变了判断。没找到报错时说明查过的范围，证据不足不能排除故障。只写影响后续排查的步骤，不粘贴大段输出。若本轮确实无日志材料，写明「本轮无日志材料（原因）」，可以不放命令。',
  '5. 用具体动作解释故障过程，首次出现的内部代号配中文含义。保留完整数据一次，后文引用对应步骤。## 2 背景与现场材料 只写理解结论所需的现象、范围、目标和缺口，不重写证据链的推导。附录要短：9.1 列现场时间线和证据文件，9.2 写上游查证结果，9.3 放一次性可复制命令（不重复 3.1），9.4 记录环境与复算条件；整个附录尽量控制在 3500 字符以内（写作建议，超过不拒收）。',
  '6. 表格只用于阶段拆分、对照实验、修复分支等确实需要多列对齐的内容；全篇表格尽量不超过 25 行（不计表头分隔行）和 3 个表（写作建议，超过不拒收）。环境、文件清单、单条事实、时间线用短列表或段落，不要把长段说明或命令塞进表格。',
  '7. 保留原始数值、路径、字段名和报错原文。分清本轮已验证、推测和历史数据，未验证的明确标出。多轮实验按实际轮次对照，标题、摘要、图表、正文和修订记录直接写实验条件，如关闭请求合并、恢复请求合并。不要沿用原始记录或旧报告里的实验组号（如 T1），也不把编号附在条件后。缺少条件就写明缺什么，不能按编号猜。原始引用、命令、版本和错误码不改。建议复测时保留原有的回切验证。同轮改了两项不能归因给其中一项。规避后未复现不能写成已修复，status: resolved 只代表诊断收尾，修复是否生效看实际反馈。不要编造数据或结论。',
  '8. 第 6 节仅用记录中已有的建议，保留前提、副作用、验证和回退方法。第 7 节说清等待哪项结果、它会怎样影响决定。',
  '9. 案例的 compat_state 为 mismatch 或 unknown 时，只在第 3 节写 case_fix_suppressed: <case-id>（用实际编号），说明版本哪里不同或缺什么信息，不引用其修复。data-loss-risk 时摘要先写「先停训练、保留现场、通知 owner」，全文不给修复或规避步骤。',
  '10. 材料截断、缺失或相互矛盾，无法核实最新风险或修复前提时，在摘要和第 6 节说明缺口，不据旧报告或早先的建议给出操作步骤。',
  '11. 只输出一个有效 JSON，report_md 是完整 Markdown 字符串，JSON 外不加代码围栏。',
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
    '只输出符合以下结构的 JSON 对象，外层不加代码围栏或说明。',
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
      '保留仍然有效的结构、证据、结论与图。新证据改变判断时，更新摘要、证据链和修复方案，标明哪条旧判断被什么证据推翻。同步更新「最后更新」「当前状态与下一步」与「修订记录」。',
    ] : []),
  ].join('\n')
}

export function reportTempName(filename) {
  return `.${filename}.report.tmp.${process.pid}.${Date.now()}.${Math.random().toString(36).slice(2, 8)}`
}

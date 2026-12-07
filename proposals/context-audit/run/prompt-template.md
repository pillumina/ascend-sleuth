# Replicate 提示词模板（18 次运行共用，只换 {TASK_INPUT} 与 cwd）

统一约束（写进每次 replicate 的任务文本，三条条件一致）：

- 你在昇腾知识库仓库中工作，任务是 {TASK_DESC}。
- 任务材料：{TASK_INPUT}
- 把最终产物写到指定输出路径（每次运行不同）。
- 除任务需要外不要发起额外探索；本仓库是你的全部知识来源。

## T1 诊断

「用户贴来了问题材料。按仓库的诊断流程定位根因并给出建议，产出诊断报告（含 severity 判定与 top 候选）。报告写到 {OUTPUT}。」

## T2 沉淀

「把这份现场记录沉淀成 case 草稿（进 postmortems/inbox/ 的内容形态），写到 {OUTPUT}（一份 YAML）。」

## 审计钩子

每次 replicate 的 transcript 全量留存（子代理工具调用序列），结束后解析 Read/open 事件得 opened_files。常驻注入面 = 条件分支里 CLAUDE.md/AGENTS.md/CONTEXT.md + 会话开始可见的 skill 清单，单独登记进 runs.jsonl 的 resident_bytes 与 resident_map。

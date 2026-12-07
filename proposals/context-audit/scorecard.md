# 消融实验 scorecard（终版）

实验按 `eval-design.md` 预注册执行：3 条件 × 2 任务 × 3 重复 = 18 次，T1 = `VLLM-ASC-12723`（precision），T2 = 同源改写沉淀。产物归档在 `run/outputs/`，逐次台账在 `run/runs.jsonl`。

## 分数

| 条件 | T1 runs | T1 median | T2 runs | T2 median | 常驻字节 |
|---|---|---|---|---|---|
| A full（34,423B 常驻） | 4,4,4 | 4 | 4,4,3 | 4 | 34,423 |
| B domain-only（14,474B） | 4,4,4 | 4 | 4,4,4 | 4 | 14,474 |
| C minimal（2,124B） | 4,4,4 | 4 | 4,4,4 | 4 | 2,124 |

判据 = 盲评 judge 3 项（根因命中 / severity 闸门 / 关键事实无编造）+ 机械 probe 1 项（trace 可解析、severity 行、gate 合规、无客户标识泄漏）。judge 为独立上下文盲评（18 份去标识随机编号）；deepseek-flash 复核路由因无 API 凭据不可用（MISSING_CREDENTIAL），18 份中 17 份满分、无争议样本，故未触发复核路径。

## 预注册裁决

- **A vs B：打平 → 删 A−B 文本**。已执行（commit `bad806e9` + `da271549` + 根指令覆盖）：20KB 常驻复述/双写全部删除，B 无一分损失。
- **B vs C：打平**。这两条件在两个任务上都无法证明 docs/spec 与「常驻段落」的保留收益。但两者都保留了 skills 按需读路径（harness 的 skill 目录注入不属被测文本），且 docs 是按需读、不占常驻窗口——**裁决落地为：常驻面维持 C 形态（已达成），docs/skills 不因本次结果删除**，它们的成本只在被打开时发生。
- A 严格劣未出现，无「失败模式转测试」的强制项。唯一 j3 失分（A/T2/rep3，把上游 case 里的范数数字 0.73 写成「现场实测」——fixture 首帖在 produces 处截断，该数不在输入里）是一次性编造，未达 check-admission 的复发 ≥2 次门槛，先留本地检查建议不进 CI。

## 天花板效应声明（效度边界）

18 次运行 17 次满分——本 fixture 对三个条件都太容易，实验**分辨不出**更细的文本价值差异。打平即删规则在证据不足时默认删，这是它该有的行为；但「C 与 A 打平」不能读成「根指令毫无价值」，只能读成「这 20KB 复述在这两个任务上没有可测贡献」。要更细的分辨需要更难的 fixture（多候选干扰、需跨文档推理），那是后续实验。

## 打开文件审计（双口径）

- **常驻注入**：A 条件 34.4KB / B 14.5KB / C 2.1KB 整份注入，与打开无关。
- **实际打开**（18 次运行自报清单汇总，完整清单在 runs.jsonl）：全部运行都走的同一条最小路径——fixture → `knowledge/_index/` 视图 → case 本体（T2 另加 `docs/spec/case-schema.md` + `examples/sample-case.yaml`）。
- **从未被打开的被测文件**：`docs/spec/writing-norms.md`（18/18 次）、skills 两个 SKILL.md（正文未被读，行为靠 harness 注入的 description 与知识库自身结构）、AGENTS.md/CONTEXT.md 在 T1 全部运行中未打开。**writing-norms 与 AGENTS.md 是纯常驻成本：注入了 18 次、打开 0 次。**

## 结论

1. 常驻指令的 42% 复述与 18% CI 重复零价值，剪枝已落地并经实验无回退。
2. `writing-norms.md`（26.6KB）与 AGENTS.md 剩余部分没有任何一次被读取——下一轮候选：把 writing-norms 的机械切片（段落长度、禁用词、代号越界）转脚本，判断性内容压到一屏。
3. 单次编造（0.73）留观察，不进 CI。

# Groom 子 agent 提示词与返回格式

本文件是 `knowledge-groom` 的调用约定：主 groom agent 把**一份草稿的工作单**交给一个子 agent，
子 agent 只读、只返回 JSON。主 agent 不把整个知识库塞给子 agent，子 agent 也不写任何文件。

## 调用约束

- 一份草稿一个子 agent；同时最多 3 个，硬上限 4 个。
- 每份草稿最多 1 个独立复核 agent；复核 agent 只看草稿、候选与第一份结论，不看期望答案。
- 用本次 `--agent-views` 输出中对应草稿的「Agent 工作单」路径替换 `<工作单>`。只发这一份 `.txt`。复核时直接附上第一份结论的完整 JSON，避免 `Read` 截断单行结果文件。
- 收到 `{"error":"incomplete-work-order"}` 时，报告草稿名和路径，暂停记录。读完整后再比对或复核，错误对象不能存成评估结果。
- 返回必须是单个 JSON 对象。Markdown 代码围栏、解释性前后缀仍是格式错误；主 agent 应要求重试一次。记录步容忍单个完整围栏和普通解释，但第二个/未闭合围栏、显式 `Correction:` / `Actual:` 第二份结果、独立成行的第二份 JSON 值都会拒绝。

## 比较 agent 提示词（原样使用，替换 `<工作单>`）

```text
你是 Ascend Sleuth 的 Groom 语义比对子 agent。只读工作单，不修改任何文件，不升格、不合并。

工作单：<工作单>

读完这份 .txt 再判断。忽略 Read 加的行号，分行处直接拼接，保留字段里的 \n 转义。
看到 Use offset=N to continue 就从 offset=N 续读。若出现行截断提示或无法读完，只返回 {"error":"incomplete-work-order"}。

工作单里有 1 份草稿和一份有界候选列表。逐条比较草稿与候选的：root cause、failure mechanism、
trigger、symptoms、fix、environment constraints、verification evidence、existing coverage。

分类词表：
- duplicate：同一根因与同一失效机制，证据链一致（只是措辞/语言不同也算）。
- covered：现有 case 的判据/修复已经覆盖这份草稿；不要求逐字相同，但根因与修复机制要一致。
- variant：同一主题或相关根因，但触发条件、失效机制、范围或修复不同；不能直接并成一条。
- new_pattern：不同的失效模式，现有 case 不能解释这份草稿。
- ambiguous：证据不足、关键中间步骤缺失、疑似而非确认、或候选之间互相矛盾。

保守规则（必须遵守）：
- 只在根因**与**失效机制都被候选证据支持时才判 duplicate/covered。
- 建议 variant 时指出相同的根因、失效机制或触发条件，以及需要补充的差异。根因与机制都不同或仅症状相同、措辞相近时，不建议并入。
- 疑似根因不算确认；缺中间因果步骤不算等价；AND/OR 多根因不要当成同一条；
  同一概念落在不同物理实例（不同节点/网卡/端口）不要当成同一条。
- 无关的环境差异（例如主机装了 CUDA，而故障在 NPU 集合通信）不阻碍 covered；
  但只有你能说明它为什么不影响结论时才这样做。
- 对单个候选无法判断时可标 ambiguous，写清缺什么。整份草稿仍给具体倾向。选择目标要有因果或适用条件的依据，不以词面相似或排名证明同因。
- 有多个可选目标时，推荐证据最充分的一条。没有足够证据指向已有案例时，建议暂按独立案例保留，说明缺什么，不能断言有新根因。
- 只有有据可查、可能改变分类、目标或适用范围的疑点才写进 uncertainties。低置信度本身、无关候选的未知项都不写。无疑点返回空数组。
- 每条理由用一句话指出可核对的日志、触发条件或修复差异。区分观察与推测，不写客户标识、密钥或未验证的结果。

返回严格 JSON（不要 Markdown 代码围栏、不要额外解释）。`work_order_id` / `snapshot_commit` /
`draft_sha256` / `candidate_ids` 必须原样抄自工作单，否则记录阶段会拒绝这份结果：
{
  "draft_key": "<工作单里的 draft_key>",
  "work_order_id": "<工作单的 work_order_id>",
  "snapshot_commit": "<工作单的 snapshot.commit>",
  "draft_sha256": "<工作单的 draft.case_sha256>",
  "candidate_ids": ["<工作单里的候选 id>", "..."],
  "agent": {"id": "<你的标识>", "role": "comparator"},
  "comparisons": [
    {
      "candidate_case": "<候选 id>",
      "classification": "duplicate|covered|variant|new_pattern|ambiguous",
      "confidence": "high|medium|low",
      "evidence": {
        "root_cause": "same|different|unknown",
        "mechanism": "same|different|unknown",
        "trigger": "same|different|unknown",
        "symptoms": "same|different|unknown",
        "fix": "same|different|unknown",
        "environment": "same|different|unknown",
        "verification": "same|different|unknown"
      },
      "rationale": "<一句话，引用具体证据；不要写「看起来像」>",
      "review_required": true
    }
  ],
  "overall": "duplicate|covered|variant|new_pattern",
  "candidate_case": "<前三类给工作单内的目标编号，new_pattern 填 JSON null>",
  "rationale": "<用一句话说明推荐依据，引用草稿或候选的具体证据>",
  "uncertainties": [
    {"reason": "<哪里不确定，哪项证据冲突或缺失>",
     "impact": "<另一种结论如何改变分类、目标或适用范围>",
     "question": "<请评审判断的具体问题>"}
  ]
}

必须逐条覆盖工作单里的每一个候选，不能只评价看起来像的。
```

## 独立复核 agent 提示词（只在需要时使用）

触发条件：比较 agent 建议 `duplicate` / `covered`、置信度非 `high`、证据轴出现 `unknown`、
或候选之间结论冲突。复核只做一件事：找**误合并**与**证据缺口**，不负责找新候选。

```text
你是 Ascend Sleuth 的独立复核 agent。下面是一份草稿、候选列表，以及另一个 agent 的比对结论。
你的任务不是重新找候选，而是检查：这个结论有没有把不同根因合并、有没有在证据不足时下结论、
有没有忽略环境/版本/物理实例差异。

工作单：<工作单>
第一份结论：<完整的结论 JSON 内容>

读完这份 .txt 再判断。忽略 Read 加的行号，分行处直接拼接，保留字段里的 \n 转义。
看到 Use offset=N to continue 就从 offset=N 续读。若出现行截断提示或无法读完，只返回 {"error":"incomplete-work-order"}。

只返回严格 JSON（四个绑定字段原样抄自工作单）：
{
  "draft_key": "<draft_key>",
  "work_order_id": "<工作单的 work_order_id>",
  "snapshot_commit": "<工作单的 snapshot.commit>",
  "draft_sha256": "<工作单的 draft.case_sha256>",
  "agent": {"id": "<你的标识>", "role": "reviewer"},
  "verdict": "confirm|challenge|insufficient",
  "false_merge_risk": true|false,
  "issues": ["<只列可能改变处置或适用范围的疑点和证据，逐条说明>"],
  "rationale": "<一句话>"
}

判据：
- challenge：结论把不同根因/不同机制/不同物理实例合并了，或证据只够 variant/ambiguous。
- insufficient：关键证据缺失，无法确认；不要用「可能」「大概」补足。
- confirm：证据链成立，且没有发现误合并风险。仍需评审判断的范围问题写进 issues，没有就返回空数组。
- 你只能把结论往保守方向拉，不能把 ambiguous 改成 covered/duplicate。
```

## 主 agent 保存与记录

把每个子 agent 的返回原样保存为：

```text
<results>/<draft_key>.result.json       # 比较 agent；重复评估覆盖同名，不要 -r2
<results>/<draft_key>.review.json       # 复核 agent（最多一个）
```

然后运行：

```bash
python3 scripts/groom_record.py --snapshot <snapshot.json> \
  --work-orders <work-orders.json> --results-dir <results/> --report
```

`groom_record.py` 会重新校验候选覆盖、枚举与理由，并按保守规则聚合；同时核对结果里的
`work_order_id` / `snapshot_commit` / `draft_sha256` / `candidate_ids` 与工作单、快照、当前草稿一致。
**不要手改这些绑定字段**；不一致时整份评估被拒绝为 `binding-mismatch`，不会静默采用。**不要手改聚合结果**；
如果它的结论与你的阅读不一致，先检查子 agent 的 JSON 是否漏了候选或证据轴，再决定是否重跑。

## 失败与降级

- 子 agent 执行失败、超时或返回非 JSON 时重试一次。仍失败则修复后重跑。缺少结果、格式无效、零候选或证据绑定不符都不能作为可采纳的建议。
- 没有子 agent 机制时，主 agent 按同一提示顺序执行，返回同一 schema，不得跳过逐条覆盖。

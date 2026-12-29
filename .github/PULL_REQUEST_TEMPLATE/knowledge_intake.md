<!-- 模板元数据（GitHub 不解析 PR 模板 frontmatter，置于注释内避免正文渲染成粗体块）：
  name: 知识注入（新 case / postmortem 转正）
  about: 新知识经 to-postmortem 整理、groom 预分诊后的升格 PR
  labels: []（按需 gh pr create --label）
PR body 正文从首个 "## " 区块开始。
  首屏一个视图的写法见 methodology.md 的「变更内容」一节；本模板的证据与合入风险由
  「完整性」与「高风险检查」两节承担。
-->

## 背景与动机

<!-- 写明三件事，一行一件事：这条知识从哪来（哪次诊断 / 反馈 / 外部对话）→ 不收会怎样（同类问题会被重新诊断一遍）→ 收进来之后覆盖到哪一类症状。
     写完整、工程师能直接读懂的句子，给具体事实或数字；不用比喻与自造缩写，也不写自我评价（如「已如实标注」）。
     这三件事开工时先写进本次任务记录（目录用 `python3 scripts/shared_dir.py proposals-tasks` 取，运行时件不进 git），PR 时原样复制过来；收尾现编的会写成过程叙述。 -->

- 触发：
- 不做的代价：
- 做完的变化：

## 审核简报

<!-- 只列本次实际新增或修改的案例。用 scripts/groom_brief.py 按提交差异生成，核对脱敏后填写。无本地评估的手工修改按同样格式填写，不虚构比对结果。 -->

### 逐项推荐

- <最终案例编号> · <推荐如何处理，涉及已有案例时写明编号>。<一句可核实的理由>（如有改判，写明最终选择及目标）

### 待评审的疑点

- <案例编号> · <哪里不确定，依据是什么>。<另一种结论会改变什么>。<请评审判断的具体问题>

<!-- 仅列仍有疑点的案例。没有疑点写「无」。仅提交复盘时两项均写「无」。 -->

## 初筛结论

<!-- 由 groom 周批审核产出，可机填。三分类之一，并附证据；证据指与现有 case 的比对结果（namespace、root_cause 重叠度）。 -->

- 分类：new_pattern / variant_of:\<case-id\> / covered_by:\<case-id\>
- 证据：
- 建议处置：升格 Tier 2 / 并入已有 case（扩 compat）/ 仅 postmortem 转正

## Groom 评估

<!-- 供机器读取的来源记录。由 groom 产出：把 `python3 scripts/groom_record.py --pr-marker --draft-key <key>` 的输出原样贴在下面。
     不要手改 assessed_commit / candidate_case / human_decision；合入前核对与 CI 读这段注释。 -->

```text
（粘贴 groom-assessment 注释）
```

## Agent 预核意见

<!-- 可选。由与作者不同的会话产出，作者不代填；低风险改动可留空。
     只写评审最需要判断的三件事；本类若有关键的正确性判断，并入结论一句。
     检查过什么、逐条证据与三项判定留在详细意见里。 -->

- 结论（`MERGE_READY: yes/no`，加一句最要紧的理由）：
- 问题（按严重程度逐条写，每条一句并给 `文件:行`；没有写「无」）：
- 详细意见（链接或路径）：

## 知识来源

- 来源类型：diagnose session / 外部对话 / 手工笔记 / wiki 导入
- investigation_quality：high / medium / low（决定初始 score，Beta 先验实例化，理论 §4.1）
- 初始 score 与理由：

## 脱敏自查

<!-- 人工填写，合入前必勾：日志片段不含内网 IP、密钥、token、客户名；集群规模与拓扑信息已泛化到诊断所需的最小粒度；无法脱敏的字段已移入私有仓并在此注明。 -->

- [ ] 日志片段不含内网 IP、密钥、token、客户名
- [ ] 集群规模/拓扑信息已泛化到诊断所需最小粒度
- [ ] 无法脱敏的字段已移入私有仓并在此注明

## 完整性

<!-- 机器校验：生成文件不随本 PR 提交（CI 先生成再检查 `build_index.py --check`，索引由主干 job 重建）；
     postmortem 放在 `postmortems/YYYY-QN/`（covered 也转正，不丢弃）；
     新 case 照 `examples/sample-case.yaml` 模板，category 形态不要混用。 -->

- [ ] 自动生成的文件不随本 PR 提交：CI 先生成再检查（`build_index.py --check`），索引由主干 job 重建
- [ ] postmortem 落位 `postmortems/YYYY-QN/`（covered 也转正，不是丢弃）
- [ ] 新 case 照 `examples/sample-case.yaml` 模板，category 形态未混用

## 高风险检查

未触碰以下任一项则无需双签；触碰任一项改用「知识修改」模板：

expected / fix_on_mismatch / compat 区间 / common/ 权威记录 / triage-tree

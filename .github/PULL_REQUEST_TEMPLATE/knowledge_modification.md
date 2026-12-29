<!-- 模板元数据（GitHub 不解析 PR 模板 frontmatter，置于注释内避免正文渲染成粗体块）：
  name: 知识修改（改已有 case 的关键字段）
  about: 修改 expected / fix_on_mismatch / compat / severity 等高风险字段，或合并 case
  labels: [kb/high-risk]（需 gh pr create --label kb/high-risk 显式打）
PR body 正文从首个 "## " 区块开始。
  首屏一个视图的写法见 methodology.md 的「变更内容」一节；本模板的证据与合入风险由
  「变更依据」与「影响与回退」两节承担。
-->

> 高风险变更：错误修改会污染后续所有诊断。需领域 owner + 体系维护人双签（原则六：代价大的变更多一道闸）。

## 背景与动机

<!-- 写明三件事，一行一件事：什么触发了这次修改（误诊归因 / fix 反馈 / 版本演进）→ 不改会怎样（哪一类诊断会继续出错）→ 改完哪一点不一样。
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

## 触发条件

<!-- 勾选全部适用项。 -->

- [ ] 修改 `expected` 值
- [ ] 修改 `fix_on_mismatch` / `rollback`
- [ ] 修改 `compat` 版本区间
- [ ] 修改 `severity` / `fix_side_effects`
- [ ] 新建 `common/` 权威记录
- [ ] 手动覆盖 `confidence.score`
- [ ] case 合并 / 拆分

## 变更依据

<!-- 必填：给出证据链，不接受"感觉应该改"。触发来源写误诊归因（trace 结论）/ fix 结果反馈 / 版本演进 / 其他；证据写 trace 摘录 / 反馈记录 / 版本发布说明。 -->

- 触发来源：误诊归因（trace 结论）/ fix 结果反馈 / 版本演进 / 其他
- 证据（trace 摘录 / 反馈记录 / 版本发布说明）：

## Groom 评估

<!-- 供机器读取的来源记录，如适用。本 PR 若来自 groom 升格或合并，把 `python3 scripts/groom_record.py --pr-marker --draft-key <key>` 的输出原样贴在下面；
     不要手改 assessed_commit / candidate_case / human_decision。 -->

```text
（粘贴 groom-assessment 注释）
```

## Agent 预核意见

<!-- 可选。由与作者不同的会话产出，作者不代填；低风险改动可留空。
     只写评审最需要判断的三件事；本类若有关键的归因判断，并入结论一句。
     检查过什么、逐条证据与三项判定留在详细意见里。 -->

- 结论（`MERGE_READY: yes/no`，加一句最要紧的理由）：
- 问题（按严重程度逐条写，每条一句并给 `文件:行`；没有写「无」）：
- 详细意见（链接或路径）：

## 双签

- [ ] 领域 owner：
- [ ] 体系维护人：

## 影响与回退

- 影响范围：哪些症状匹配路径会变化
- 回退方式：revert 本 PR 即可 / 其他（说明）
- [ ] 自动生成的文件不随本 PR 提交：索引由主干 job 重建（本地可跑 `python3 scripts/rebuild_generated.py --check` 预览；它会写工作区，看完 `git checkout -- <生成文件路径>` 还原）

## 关联更新

<!-- 如适用。 -->

- [ ] 对应 golden fixture 的 expected 已同步（否则回归假失败，docs/guide/eval.md）
- [ ] 引用本 case 的 references 已检查

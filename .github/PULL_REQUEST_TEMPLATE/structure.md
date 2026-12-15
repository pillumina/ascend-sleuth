<!-- 模板元数据（GitHub 不解析 PR 模板 frontmatter，置于注释内避免正文渲染成粗体块）：
  name: 路由与结构变更（triage-tree / namespace / 平台目录）
  about: 修改路由表、拆分/新建 namespace、调整目录结构
  labels: [kb/high-risk]（需 gh pr create --label kb/high-risk 显式打）
PR body 正文从首个 "## " 区块开始。
  首屏一个视图的写法见 methodology.md 的「变更内容」一节；本模板的证据与合入风险由
  「依据」与「迁移完整性检查单」两节承担。
-->

> 路由是共享资产：变更影响两个团队所有诊断的命中率。需双签；目录迁移必须同一 PR 完成全部关联更新。

## 背景与动机

<!-- 三行以内，一行一件事：什么数字或错例指向这次结构变更 → 不改会怎样（哪类 case 继续走错分支 / 容量继续超线）→ 改完哪一点不一样。
     写工程师能直接读的话：短句、动词开头，给具体事实或数字；不用比喻与自造缩写，也不写自我评价（如「已如实标注」）。
     这三行开工时先写进本次任务记录（目录用 `python3 scripts/shared_dir.py proposals-tasks` 取，运行时件不进 git），PR 时原样复制过来；收尾现编的会写成过程叙述。 -->

- 触发：
- 不做的代价：
- 做完的变化：

## 变更类型

- [ ] triage-tree 分支修改（增/改/删正则或 search_namespaces）
- [ ] namespace 拆分 / 新建
- [ ] 平台目录调整
- [ ] 其他结构变更：

## 依据

<!-- 数据驱动（原则十一）：写触发数据——路由准确率趋势 / 容量表数字 / trace 错例（附来源）。无数据支撑的路由变更不接受。 -->

- 触发数据：路由准确率趋势 / 容量表数字 / trace 错例（附来源）
- 无数据支撑的路由变更不接受

## Agent 预核意见

<!-- 可选。由与作者不同的会话产出，作者不代填；低风险改动可留空。
     只写评审最需要判断的三件事；本类若有关键的影响方向判断，并入结论一句。
     检查过什么、逐条证据与三项判定留在详细意见里。 -->

- 结论（`MERGE_READY: yes/no`，加一句最要紧的理由）：
- 问题（按严重程度逐条写，每条一句并给 `文件:行`；没有写「无」）：
- 详细意见（链接或路径）：

## 迁移完整性检查单

<!-- 目录变更必勾。 -->

- [ ] 新建命名空间时补齐两处展示：README 目录树一行、`scripts/metrics_health.py` 的 `NS_LABEL` 中文名
- [ ] case 文件迁移完成，`_archive/` 处置明确
- [ ] 路由 `search_namespaces` 同步（改的是 `triage-tree.d/<族>.yaml`，不是生成的 `triage-tree.yaml`）
- [ ] 自动生成的文件不随本 PR 提交：只改源文件；索引、路由聚合由主干 job 重建（本地可跑 `python3 scripts/rebuild_generated.py --check` 预览；它会写工作区，看完 `git checkout -- <生成文件路径>` 还原，不要提交结果）
- [ ] golden fixture 的 namespace 断言同步
- [ ] 受影响 case 的 references 路径修正

## 双签

- [ ] 领域 owner：
- [ ] 体系维护人：

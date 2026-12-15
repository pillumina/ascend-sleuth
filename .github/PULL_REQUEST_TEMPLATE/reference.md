<!-- 模板元数据（GitHub 不解析 PR 模板 frontmatter，置于注释内避免正文渲染成粗体块）：
  name: Reference 知识变更（导入 / 转正 / 修订）
  about: 先验知识层（references/）的词条导入、转正或修订
  labels: []（按需 gh pr create --label）
PR body 正文从首个 "## " 区块开始。
  首屏一个视图的写法见 methodology.md 的「变更内容」一节；本模板的证据与合入风险由
  「来源与验证状态」与「高风险检查」两节承担。
-->

## 背景与动机

<!-- 三行以内，一行一件事：哪条先验知识缺失或过期（谁在什么场景下找不到）→ 不补会怎样 → 补上之后回答哪类问题会不一样。
     写工程师能直接读的话：短句、动词开头，给具体事实或数字；不用比喻与自造缩写，也不写自我评价（如「已如实标注」）。
     这三行开工时先写进本次任务记录（目录用 `python3 scripts/shared_dir.py proposals-tasks` 取，运行时件不进 git），PR 时原样复制过来；收尾现编的会写成过程叙述。 -->

- 触发：
- 不做的代价：
- 做完的变化：

## 变更类型

- [ ] **导入**：to-reference 产出的新词条（`status: active` 直进正式 type 目录）→ 本 PR 评审通过、合入即生效
- [ ] **遗留 draft 转正**：历史 draft → active（修订 3 前产出；审核通过，无内容改动）
- [ ] **修订**：修改 active 词条内容（等于修改已生效知识 → **kb/high-risk 双签**，见下）

## 词条清单

<!-- 机器可填。 -->

| id | type | 内容 | 状态变更 |
|---|---|---|---|
| `ascend-xxx` | software-fact | 一句话摘要 | 导入（active，合入即生效） |
| …… | | | |

## 来源与验证状态

- 来源类型：`official-doc` / `engineer-input` / `case-derived`
- `verification`：`cross-checked-source`（说明核验范围）/ `auto-extracted`（评审需抽查）
- 词条间 `related_references` 互链情况（关联不合并）

## Agent 预核意见

<!-- 可选。由与作者不同的会话产出，作者不代填；低风险改动可留空。
     只写评审最需要判断的三件事；本类若有关键的来源可信度判断，并入结论一句。
     检查过什么、逐条证据与三项判定留在详细意见里。 -->

- 结论（`MERGE_READY: yes/no`，加一句最要紧的理由）：
- 问题（按严重程度逐条写，每条一句并给 `文件:行`；没有写「无」）：
- 详细意见（链接或路径）：

## 聚类检查

<!-- 机器可填：确认没有现有词条完全覆盖本次内容；数据集类（error-code / fault-pattern / env-var-table）确认族/域/模块归属正确，追加不新建；
     `applies_to` 从来源的结构化字段映射，不超出来源声明。 -->

- [ ] 去重：无现有词条完全覆盖本次内容
- [ ] 数据集类（error-code / fault-pattern / env-var-table）：族/域/模块归属正确，**追加不新建**（已有族则追加条目，不新建文件）
- [ ] `applies_to` 从来源结构化字段映射，未超出来源声明

## 完整性

<!-- 机器校验：CI 通过（verify_references.py --check：id 唯一、schema 强校验、深审门槛——active 词条产出时即达标）；
     词条不留注释行；status 与生命周期规则一致（导入即 active，遗留 draft 转正除外）。 -->

- [ ] CI 绿：`verify_references.py --check`（id 唯一、schema 强校验、深审门槛——active 词条产出时即达标）
- [ ] 词条零注释行（`grep -c "#"` = 0）
- [ ] `status` 与生命周期规则一致（导入即 active；遗留 draft 转正除外）

## EV 卡

<!-- 按准入范围判断，常规导入无需。 -->

- 常规词条**导入**（新增词条、不改行为面）**不需要 EV 卡**——决策记录即本模板的上述区块。
- 属于以下四类之一才需附记录：①从数据推断的归纳（case 归纳、扩 reference 家族）；②改行为面（triage 分支、skill 流程、闸门绑定、表族追加）；③修订已合入的 active 词条；④索引与统计规则类机制改动。
- 记录（如适用）：卡号；没有卡、且还有未做完的观察时，另记信号 `proposals/signals/<文件>`（只记剩余部分；随下一次周批入库，修复 PR 不带它）：

## 高风险检查

<!-- 修订场景必填。 -->

修订 active 词条内容 → 按知识修改规则 **kb/high-risk 双签**（methodology 模板 + 双 owner 签署）；仅导入（新词条即 active）与遗留 draft 转正不触发。小修（错别字、补一句）可直接改 YAML + 本 PR，大修用 `/to-reference --update <ref-id>`。

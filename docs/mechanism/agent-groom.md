# Agent Groom：知识快照、语义比对与合入前复核

一份草稿可能和已有案例重复。groom 先确定要对照的远端知识库版本，再让子 agent 逐条比较，把评估结果保存在本地。合入前还要核对这个版本是否发生了变化，以免按旧结论收录重复案例。

读者是维护知识库、会改 groom 流程或审这类 PR 的人；只跑诊断、不沉淀的人不必读。前置是 [operations.md](operations.md) 3.5（内容维护在每周流程里的位置）与 [records.md](records.md) 3.2（样本与状态字段）。

范围：`postmortems/inbox/` 到 `knowledge/` 升格之间的 intake 段，以及 PR 合入前的复核。不覆盖诊断的候选检索、先验知识层（`references/`）那一节、发布流程。

## 1 解决什么问题

多个贡献者各自在本地 inbox 里沉淀知识时，本地检查无法证明全局语义唯一：看不见别人未提交的草稿；即使抓取了 main，也可能在评估之后又有 PR 合入。原来的 groom 用当前检出里的 `knowledge/` 索引直接做预分诊，于是同一份草稿在不同机器上得到不同候选，报告里也没有字段能说明「这次比的是哪一版知识」。

本机制解决三件事：

- 把「比的是哪一版知识」变成可执行事实：抓取后解析提交，在独立 worktree 里展开，索引与提交对不上就重建；抓取失败默认不继续。
- 把「像不像」交给子 agent 做有界语义比对：候选来自脚本，判断由 agent 给出结构化结果；确定性脚本只做校验、保守聚合与写状态。
- 把「评估是否还成立」变成合入前可检查的条件：记录 `assessed_commit`，基线前进后能判过期；两个 PR 并发时，后合入的一方会被要求重跑。

明确不做：

- **不承诺全局唯一**。抓取是必要的，但不充分；平台侧不要求基线最新时，本机制不能阻止旧评估合入。
- **不自动合并、不自动升格、不删除草稿**。agent 的建议不是决定；升格仍走既有检查条件与人审。
- **不新建数据库或集中服务**。评估与提交记录留在本地，PR 正文只写给评审者看的内容。
- **不恢复确定性语义指纹方案**。根因改写、缺失中间步骤、AND/OR、多物理实例这些反例说明结构规范化不能单独承担语义身份；本机制把它们当作 agent 比对的对抗输入。

## 2 最小可执行模型

一次 groom 的最小循环只有四步，全部命令都在仓库根运行：

```bash
python3 scripts/groom_snapshot.py --list-remotes          # 多个远端时先让用户选；只有一个可跳过询问
python3 scripts/groom_snapshot.py --remote <name> --require-fresh  # 只有一个时可省略 --remote
python3 scripts/groom_candidates.py --snapshot <snapshot.json> --all --agent-views --out <work-orders.json>
# 按本次打印的「Agent 工作单」路径逐份派发，把返回 JSON 存到 <results>/<draft_key>.result.json
python3 scripts/groom_record.py --snapshot <snapshot.json> --work-orders <work-orders.json> --results-dir <results/>
```

产物是 `postmortems/inbox/.groom/assessments/<key>.yaml` 中的本地评估。用 `python3 scripts/groom_status.py` 查看本次判断和待核对项。列明改动与目标后，用户可一次同意处理并提 PR。仅确认分类时不推送。提交与合入后的核对方法见第 3.6 和 3.7 节。

三个概念贯穿全文：

| 概念 | 含义 | 存在哪 |
|---|---|---|
| 知识快照 | 一个确定的提交及其只读展开，带 `fresh` 与 `authoritative` 标记 | 共享 inbox 下 `.groom/snapshots/`，不进 git |
| 工作单 | 一份草稿、有界候选摘录、返回格式 | 整批 JSON 和可选的逐份阅读文本，不进 git |
| 评估状态 | `assessment`（agent 建议）、`human_decision`（人决定）、来源信息 | `postmortems/inbox/.groom/assessments/`，不进 git |

## 3 完整机制

### 3.1 快照：先确定比的是哪一版

groom 只在一个**抓取后解析出的提交**上比对；不 pull、不 merge、不改源工作区。

同步源由用户决定，不在流程里写死。每次同步前跑 `groom_snapshot.py --list-remotes`，它只列本机已经配置的远端名，不判断托管平台，也不输出地址。只有一个远端时直接使用，不再问用户；有多个时把名字给用户，问这次从哪个远端更新。用户要用的远端不在列表里，由用户提供名字和地址、自己 `git remote add`；agent 不猜。

`groom_snapshot.py` 的执行顺序：

1. `git fetch --no-tags <remote> <branch>`。失败时默认退出 2；只有显式 `--offline` 才退回本地已有引用。
2. `git rev-parse refs/remotes/<remote>/<branch>^{commit}` 得到提交，作为 `compared_against_commit`。
3. 建快照目录：有稀疏清单时用 `git worktree add --no-checkout --detach` 加 `git sparse-checkout` 三步展开；没有清单时退回整树 worktree。`git worktree` 或稀疏三步失败时，用 `git archive [<清单>]` 展开；archive 没有 `.git`，永远不满足复用条件，每次都会重铺。
4. 在快照里跑 `scripts/build_index.py --check`；不通过就重建，再校验一次。索引状态写进 meta：`verified`、`rebuilt`、`unavailable`。

快照只物化索引的输入集，不物化整棵树。默认清单是 `knowledge`（case 本体）、`scripts`（生成器与它的 import 链）、`metrics`（`metrics/entry-activity/` 决定每行的 `score`）。三项都是实测出来的最小依赖：去掉 `metrics` 后生成器不报错，但分数退回先验值、索引与仓库那份不再逐字节相同。`references/` 当前不在清单里：生成索引不需要它，但 `build_index.py --check` 的「先验 id 唯一性」一段会因目录缺失而静默跳过。

清单里在该提交不存在的路径会被跳过；缺了哪几项记在 meta 的 `checkout.missing` 里，`knowledge` 缺失直接失败。稀疏模式有一条固有规则：仓库根目录下的文件总是被包含，快照因此仍有约 1 MB 的根文件；清单外的目录则不落盘。复用前除了比 `HEAD` 与工作区改动，还要比对检出范围，否则稀疏下「没检出」与「没改」长得一样，范围会悄悄漂移。

复用前核对三件事：`HEAD` 必须等于目标提交；检出范围必须与当前期望一致；除 `knowledge/_index*` 之外不能有任何已跟踪或未跟踪改动。源 Case 被改过的快照不复用，整棵重建。

PR 合入后跑 `groom_sweep.py --fetch` 预览，确认后加 `--apply` 执行。实际收尾由 `groom_close_after_merge.py` 核实合入提交是否在目标分支上。基准取本机提 PR 的目标，取不到时依次尝试 `main` 和 `master`。无法确认时先运行 `git fetch`。手动调用 `groom_close_after_merge.py` 时可用 `--base-ref <ref>` 指定基准。`--allow-unmerged` 会跳过合入检查。这两个选项都只供手动收尾使用。

脚本核对本地登记、草稿、评估、批准和合入内容。写回诊断记录前，先锁定评估，将草稿移进 `.done/` 并再次核对实际移走的版本。核对、写回或记录收尾日志失败时恢复草稿，若原处已有同名新稿则保留两份并提示人工核对。重试时已写回的相同状态不会重复写入。

收尾成功后调用 `groom_cleanup.py --post-merge` 清理。清理时持有目录级锁，仅删除匹配的评估文件。仍有评估引用或刚创建不足 30 分钟的最新快照会保留，等占用解除后再清理。

读不出评估视为引用未知、不删快照；非终态决定与 `approval_stale` 一律保留。单条失败只保留该项并继续；非预期异常折成 `internal-error`，退出 2。

顺带清可弃中间件：`.groom/runs/` 下超过 1 天的目录与文件（可重生成，1 天是为了避开在途 run）；`.groom/` 下的 `*.tmp` 与 `.groom/tmp/` 内容超过 1 天（写盘或旧轮次残留）；没有任何评估或工作单引用、且超过 1 天的无主快照；「对应评估文件已不存在且超过 7 天」的残留锁，以及评估记录已归档到 `.done/<key>/` 的残留锁（归档后锁不可能再被持有，立即清）。有评估文件的锁一律保留，`.guard.lock` 不清，`latest.json` 指向的快照不删。

`sedimented` 描述知识沉淀到哪一步，清理状态描述本地产物还能不能删；两者相关但不等同。`fresh` 表示抓取成功，`authoritative` 表示 fresh 且索引可用；两者分开记录，因为「抓到了但索引坏了」和「没抓到」的处置不同。

### 3.2 候选工作单：把阅读面缩到有界

候选由词法信号从快照索引里选，最多 8 条；agent 不读全库。

`groom_candidates.py` 读快照的 `knowledge/_index.yaml`，对每份草稿：从标题、症状、根因、fix、tags、诊断命令里抽 token、缩写与中文字组；用 IDF 降低「训练」「启动」「失败」这类高频词的权重，按报错字面量、token 交集、缩写、标签、标题与症状重叠排序；同分类有词法证据的优先，`common/` 给固定席位，不足 3 条时用全库最高分补位；默认取 6 条、硬上限 8 条，池大小与省略数写进工作单。

每条候选只带判重需要的摘录（根因、fix、症状、compat、诊断前几步），不附全文。工作单里还写入返回格式与保守规则。这一步只负责召回：它不判断两条知识是否等价，也不把「没有词法重叠」当成「无关」。

`groom_record.py` 读取整批紧凑的 `work-orders.json`。加 `--agent-views` 后，脚本会为每份工作单另写一份 `work-orders.json.views/<work_order_id>.txt`，供比对和复核使用。两份内容都会占用磁盘空间。

DSH 的 `Read` 默认会截断超过 2,000 个 UTF-16 代码单元的行。阅读文本每行最多 1,800 个，超长日志也会分行。去掉行号和物理换行即可还原单份工作单，字段里的 `\n` 保持原样。一次读不完时，按页尾给出的 `offset` 续读。

### 3.3 子 agent 比对：有界、只读、逐条覆盖

每份草稿一个子 agent，同时最多 3 个（硬上限 4 个）；子 agent 只返回 JSON。

| 角色 | 输入 | 输出 | 不做什么 |
|---|---|---|---|
| 比较 agent | 一份工作单 | 每条候选的分类、置信度、证据维、理由 | 不写文件、不升格、不跨草稿 |
| 复核 agent（可选） | 工作单加第一份结论 | `confirm`、`challenge`、`insufficient`、误合并风险 | 不重新找候选，不能把 ambiguous 改成合并 |

分类限定为 `duplicate`、`covered`、`variant`、`new_pattern`、`ambiguous`。提示词要求逐条覆盖工作单里的每个候选；漏一条会让整份评估被记录阶段判为无效。没有子 agent 机制的 harness 按同一提示顺序执行、返回同一 schema；不允许退回「按本地旧索引直接判」。

### 3.4 校验、聚合与证据绑定

记录阶段用确定性规则把不一致、证据不足与高置信度误合并拦下来，并把一次评估的身份绑死。

`groom_record.py` 核对候选来源、逐条覆盖、分类、置信度、理由和复核格式。无效结果没有可批准的评估编号，先修复重评。分类建议与人的决定分开记录，遵循[设计原则](../spec/design-principles.md)第五、六、十条。

- 重复和覆盖都要求根因、机制相同。修复明确不同时改为变体。根因与机制都不同，或根因、机制、触发条件都没有相同证据时，不推荐并入变体。
- 有依据的目标按置信度排序，同档优先采用比对者推荐的目标，其次优先重复或覆盖，再按工作单顺序选取。多个有力目标冲突时仍给一个倾向，并列出其他目标。仅凭弱候选的未知项或置信度不能推断整份草稿有疑点。
- 没有合适目标或复核质疑重复、覆盖时，建议暂按独立案例保留，不断言根因不同。每份有效评估都给出可核对的理由。疑点可能改变分类、目标或适用范围时，另标 `ambiguous`，记录依据、影响、评审问题。
- 人可以确认推荐或改判，不必解决每个疑点。仍执行原有升格检查和高风险双签。`groom_decide.py` 分开记录技术分类、用户看到的原推荐和最终决定。比如技术分类为独立案例，证据不足时仍可推荐暂缓。
- `scripts/groom_brief.py` 对照提交差异与本地评估生成审核简报，只列实际提交的案例。简报展示原推荐及理由、最终选择、用户提供的可公开改判理由和待评审的疑点。旧记录缺少原推荐时只标明比对建议。简报不读取本地备注，也不参与授权。

`assessment_id` 是以下输入的哈希：快照提交、草稿 key、草稿内容指纹、每个候选的规范化内容指纹、结果文件的字节哈希、复核文件的字节哈希。结果 JSON 必须回显 `work_order_id`、`snapshot_commit`、`draft_sha256`、`candidate_ids`；`groom_record.py` 重新计算并对照当前草稿与快照。任一不符即 `promotion_gate.blocked_reason = binding-mismatch`，不采用结果。

规范化内容保留与判断、安全有关的字段：category、tags、symptoms、root_cause、fix、compat、platforms、severity、fix_side_effects、fix_type、quickly_check、diagnosis、verification。

字符串逐字保留，包括首尾空白、命令引号内空格、正则与换行。`tags`、`platforms`、`fix_side_effects` 这类集合列表排序，其余列表保序；`diagnosis` 的步骤顺序、每步的 `fix_on_mismatch` 与 `rollback` 变了会导致 `content-mismatch`。

升格时改 id、文件名、title 不会误伤。

人的批准也绑定到 `assessment_id` 与 `content_binding.sha256`。评估重跑后身份变化，旧批准保留在 `human_decision_history`，但 `human_decision_valid` 变为 false，`promotion_gate` 标 `approval-stale`；`--pr-marker` 不会把它写成有效授权。

### 3.5 本地状态：评估、人决定、身份分开

Agent 建议、人的决定和永久 Case 身份分别保存。`groom_status.py --decision-prompt` 保留命令行的逐条选项。人工整理时，Agent 查过记录后为每份有效草稿标出一个推荐项，并说明每个选项的理由。按独立问题数，1 至 4 题用提问工具，5 题及以上在聊天里按编号分轮，让用户输入题号和选择。用户可以改判、只答部分，或选「帮我回顾」「暂时查不到」。未答项保持待定。

Agent 先列明改动、目标仓库和分支。用户点「同意新增并提 PR」或明确指定按哪些项提 PR 后，Agent 逐份用 `groom_decide.py` 记录决定。检查通过后直接推送这些改动并提 PR，剩余技术疑点交给评审。只确认分类时仅记录决定。缺少授权或提交范围变化时，推送前另行确认。`groom_recheck.py` 是确定性检查，直接执行，不需要问人。

评估状态文件结构：

```yaml
schema: groom-assessment/v1
draft: <draft key>
assessment_id: <一次评估的哈希>
content_binding: {sha256: <规范化语义内容的哈希>, fields: [...]}
assessment: {proposed_novelty: duplicate | covered | variant | new_pattern,
             ambiguous: true, uncertainties: [{reason: ..., impact: ..., question: ...}],
             candidate_case: <case id 或 null>, confidence: high | medium | low,
             review_required: true, rationale: <一句话>, review_reasons: [...]}
human_decision: {decision: new_pattern | variant | covered | defer | reject,
                 assessment_id: <批准针对的那次评估>, content_sha256: <批准针对的那份内容>}
human_decision_valid: true | false
human_decision_history: [...]
provenance: {compared_against_commit: <sha>, target_ref: refs/remotes/<remote>/<branch>,
             snapshot_fresh: true | false, snapshot_authoritative: true | false, binding_ok: true | false}
history: [...]
```

几个行为：

- **原子写**：同目录临时文件加 `fsync` 加 `os.replace`；半份写入不会被读到，中断留下的临时文件不参与读取。
- **幂等**：同一份结果重跑，内容不变就不重写（时间戳与 `history` 不参与比较）。
- **不覆盖人决定**：重跑只更新 `assessment`；`human_decision` 原样保留，但只有 `assessment_id` 与 `content_binding.sha256` 都对得上时 `human_decision_valid` 才为 true；对不上时标 `approval-stale` 并阻塞升格，旧批准进 `human_decision_history`。
- **草稿字节不变**：评估写本地状态文件，不写回 `case.yaml`；永久 Case ID 只在升格时由人确认。
- **过期检测**：`groom_status.py` 按每份评估的 `target_ref` 解析当前目标提交，再检查 `knowledge/` 是否前进、草稿指纹是否变化。评估是目标祖先且知识确有前进时，报「知识库在评估后前进了 N 个文件」。
- **目标问题也标 STALE，但原因分开**：ref 不可用、评估 ref 与当前配置目标不一致、目标落后于评估基准、两边无法比较，都会阻塞升格，报告分别写原因。目标未配置或 ref 不可用时显式说明，不用 `origin/main` 静默替换。

### 3.6 提交前复核与本地登记

用 `groom_recheck.py --draft-key <key> --base <目标分支> --head HEAD` 核对本地批准、评估基准、候选、草稿和实际提交差异。可重复传 `--draft-key`。案例改名时写 `--draft-key <key>=<最终案例编号>`。复核失败时停止推送。

创建 PR 后，在同一条命令里把 `--head` 换成实际推送的提交号并加 `--pr-url <链接>`。复核通过后，脚本把 PR、提交号、最终案例编号和评估及草稿的指纹、案例和季度复盘的改动指纹写入已有的 `.groom/pr-state.json`。PR 正文无需机器标记。

处理评审意见并推送后，Agent 执行 `groom_recheck.py --refresh-pr <原PR链接> --base <远端>/<目标分支> --head <已推送提交号>`。脚本按原链接取回整批草稿，复核通过才更新登记。案例内容变化时，脚本指出需要重评的草稿并列出完整登记清单。仅重评受影响的草稿，用户重新确认后用 `--pr-url` 更新同一 PR。漏掉已登记的草稿会导致整批更新失败，原登记保留。

手动推送漏登记时，`groom_sweep.py --fetch --apply` 在平台确认合入后尝试补登记。它核对原 PR 链接、本地草稿和决定，按合入前的基准复核最新提交，并比对实际合入的案例和季度复盘。无法取到最新提交或核对失败时保留原登记和草稿。仅预览、跳过平台查询或指定旧预览版本时都不补登记。

### 3.7 收尾、撤销与合入后
> 加入[诊断打包](../../dsh-plugins/dsh-sleuth-autoclose/README.md)后，DSH 原「自动收尾」页改名为「自动沉淀」。「自动沉淀」只写本地复盘和草稿，手动运行 Groom 才会与知识库比对。只需要本地 `traces.zip` 时，关闭沉淀和收尾，点「立即打包」或开启「每日自动打包」。打包不会触发复盘、Groom、PR 查询或收尾，也不会修改来源诊断。

`groom_sweep.py --fetch` 预览，`--apply` 执行。平台提供合入状态、PR 最新提交和合入提交。脚本核对本地登记版本、草稿和批准，检查合入提交属于目标分支，并核对案例和季度复盘的实际改动。证据不足时保留草稿。核对通过后回写诊断状态，移动草稿并清理。旧 PR 仍可用 `groom_close_after_merge.py --pr-body-file <原正文文件> --merge <合入提交>` 核对旧标记。

| 决定 | 核对内容 | 成功后写入 |
|---|---|---|
| `covered`（含 agent 判 `duplicate`） | 转正后的 postmortem 在合入提交里存在；全文哈希写进 close-log 的 `content_sha256` 备查 | `archived` + 覆盖它的 case |
| `new_pattern` | 从提交产物的 `cases:` 按最终 id 取单条，`canonical_content_sha` 与本地记录一致 | `knowledge` + 最终 case id（改过 id 用 `--case-id`） |
| `variant` | 同 `new_pattern`，内容是修改后的 case | `knowledge` + 被并入的 case |

评估记录保留本地草稿与配套复盘的内容指纹。季度复盘可以在 PR 中重新撰写，文件名须与草稿键一致。同一批可以更新案例并提交引用该案例的其他复盘。登记时核对提交清单，收尾时核对实际合入的改动。复盘的全文哈希与路径写入收尾日志（`content_sha256`、`target_path`）。

没有 PR 的本地沉淀部署走 `groom_close_draft.py --no-pr --apply`。记录是 `merged` 的草稿默认也被它拦下；确实要按本地证据收尾时加 `--allow-close-merged`，那一步跳过合入提交的内容核对。两条旁路的收尾都在 close-log 里记 `mode`（`no-pr` / `merged-local`，正常收尾是 `after-merge`）。

后台轮次由 `groom_sweep.py` 跑：按 PR 记录挑出已合入的项，查一遍平台状态，逐项调用上面的收尾入口，结果写 `.groom/sweep-log.jsonl`。触发它的是 autoclose 插件的定时器（默认 24 小时、开关默认关）或 groom 开场。面板的「自动收尾」页读 PR 记录、`sweep-log`、`cleanup-log` 与插件状态，不自己算。

几条边界：写状态走 `trace_transition.py`（按 `trace-status.yaml` 校验状态词表）；草稿移进 `postmortems/inbox/.done/`，移动不删除、移回即复活；外部来源没有记录时只出队、不回写；记录文件不存在时只出队并记 `trace-missing`；`reject` 与 `defer` 不是终态，不动记录、不出队。`reject` 没有对应的 `sedimented` 状态——草稿确实提交过、没有转正，改回 `none` 等于抹掉事实。开场收尾与 Copilot 查到 merged 后的收尾走同一入口，`--allow-open-pr` 已废弃。

不放进 PR 检查的原因：`traces/` 与 `postmortems/inbox/` 是不进 git 的运行时件，PR 与 CI 的检出里没有它们。放进 `groom_recheck.py` 只能读到空目录，检查会退化成永远通过。

这道检查只能落在本地，靠收尾顺序保证：先 `groom_recheck`，开 PR，合入后跑本步（它内含 `groom_cleanup.py --post-merge`）。`--post-merge` 跳过过期判定，合入后无法再对旧基线重跑 groom。

撤销一次不成立的沉淀用 `scripts/sediment_undo.py --draft-key <key> [--apply]`，默认只打印计划。它做四件事：

- 把还在 inbox、PR 记录不存在或已关闭的草稿移进 `postmortems/inbox/.undone/`；
- 删掉它的评估状态文件；
- 把来源记录的 `sedimented` 改回 `none`（记录缺失或外部来源时跳过）；
- 清掉记录里那条已关闭的 PR 条目。

诊断状态不动：撤销还原 case 的沉淀状态，已收尾的单仍是收尾状态。`reject` 与 `defer` 是「认真看过但不采纳」，草稿与评估状态留在队列里；撤销是这份草稿本身被撤回，重新沉淀会从头开始。

合入后由主干 job 重建索引（`build_index.py` 的覆盖检查必须通过）；没有该 job 的部署按既有纪律在 main 上重建。`groom_recheck.py --post-merge` 可以在本地跑同一道覆盖检查。收尾与清理也在这一步：对每份 PR 用合入提交跑 `groom_close_after_merge.py`，它出队并回写记录后调 `groom_cleanup.py --post-merge` 清理。

## 4 边界与失败模式

| 情形 | 行为 | 是否静默 |
|---|---|---|
| 抓取失败 | 默认退出 2，不建快照；`--offline` 才继续 | 否：meta 与报告都标 stale 或非权威 |
| 索引与提交不一致 | 在快照内重建；重建失败标 `unavailable` | 否 |
| 子 agent 无结果、非 JSON、漏候选，或结果与工作单、快照、草稿指纹不一致 | 结果无效或绑定失败，退出 2，修复后重跑 | 否：写明原因 |
| 评估后知识前进、或草稿在评估后被改 | `STALE`；复核退出 2，草稿字节不被覆盖 | 否 |
| PR 提交内容与评估内容不一致 | `content-mismatch` | 否 |
| 提交的案例没有对应的评估记录 | `case-without-provenance` | 否 |
| 批准已失效 | 需要重新确认本次提交 | 否 |
| 决定为 pending、reject、defer 或 covered，但 PR 新增或修改了案例 | `decision-does-not-authorize` | 否 |
| 写入中断 | 旧文件仍完整；临时文件被忽略 | 否 |
| 两个 PR 并发 | 后合入方基线前进导致复核报过期；新 case 撞字面量报可能重复 | 不保证语义判重 |
| 离线 | 非权威快照；`promotion_gate` 阻塞 `stale-snapshot` | 否 |
| 旧状态文件损坏 | 备份成 `.corrupt-<时间>` 后重写 | 否：报告里提示 |
| covered 的 postmortem 还没转正 | 收尾脚本拦下，不写 `archived`、不出队，退出 2 | 否 |
| 来源记录文件不在本机 | 收尾脚本只出队、不写状态，记 `trace-missing` | 否：报告与日志写明 |

不能保证的事：语义等价的召回率、不同措辞或缺失证据下的判断正确率、所有并发草稿都被看见、agent 结论等同于事实。`assessment_id` 是内容与来源的声明，不是签名：有写权限的人可以复制一份真实评估的 id，它防的是「内容或证据与声明不一致」，不是伪造声明。子 agent 的「只读」是提示词与流程约束，不是沙箱；真正的写权限由 harness 与平台控制。合成样例上的数字不是生产准确率。

## 5 现状

### 5.1 已落地

原型已在仓库内实现并测试；生产部署还依赖平台侧的必需检查与基线最新（见本节 5.2）。

- 快照、候选、记录、决定、状态、合入前复核、收尾、清理八个脚本；确定性测试覆盖快照与离线、索引重建、候选有界、记录校验与聚合、幂等、损坏恢复、人决定保留、过期检测、并发 PR、两个独立 inbox、端到端「A 先合入、B 过期再重跑」、收尾的证据前置与出队。
- 验证命令：`python3 -m unittest tests.test_groom_snapshot tests.test_groom_candidates tests.test_groom_record tests.test_groom_status tests.test_groom_recheck tests.test_groom_workflow tests.test_groom_binding tests.test_groom_close_draft`。

### 5.2 蓝图

- 本地评估与批准不随 PR 上传。平台 CI 无法代替提交端的复核。
- 打开 PR 候选（`pr_radar` 类能力）：当前只比 main，在途 PR 的 case 仍可能互相撞车。
- 在真实（已脱敏）case 上做离线验证，再决定阈值与是否需要独立复核 agent；合并队列作为吞吐优化，不作为正确性前提。

### 5.3 已否决

- 用内容指纹或规范化结构作为永久 Case ID：研究记录里的误拆分与误合并反例说明它不能单独承担语义身份。
- 自动合并、自动升格、自动删草稿：与「agent 建议不是事实」冲突。
- 把 agent 的 `covered` 直接写成人决定：人机分家是这条流程的安全阀。

## 6 代码与文档入口

| 入口 | 作用 |
|---|---|
| `scripts/groom_snapshot.py` | 列出远端名、建快照、抓取、worktree、索引校验 |
| `scripts/groom_candidates.py` | 候选打分与有界工作单 |
| `scripts/groom_record.py` | 证据一致性校验、保守聚合、来源标记 |
| `scripts/groom_decide.py` | 写人决定 |
| `scripts/groom_status.py` | 状态与新鲜度 |
| `scripts/groom_recheck.py` | PR 合入前复核 |
| `scripts/groom_close_after_merge.py` | PR 合入后的统一收尾：核对证据、回写记录、草稿出队，再调清理 |
| `scripts/groom_close_draft.py` | 单步收尾：记录回写加草稿出队（无 PR 的本地沉淀部署） |
| `scripts/groom_sweep.py` | 查询合入状态、核对证据、调用收尾入口并写入 sweep-log |
| `scripts/draft_traces.py` | 检查诊断来源，校验并保存复盘和案例草稿 |
| `scripts/pack_traces.py` | 将有沉淀材料的诊断、报告和引用的证据打包到本机，无需等待现场反馈 |
| `scripts/groom_cleanup.py` | 合入后的快照与评估文件清理 |
| `scripts/sediment_undo.py` | 撤销一次不成立的沉淀（支持批量） |
| `scripts/groom_common.py` | 草稿发现、状态读写、git 工具 |
| `skills/knowledge-groom/SKILL.md` | 流程与判断规则 |
| `skills/knowledge-groom/references/subagent-prompts.md` | 子 agent 提示词与返回格式 |

## 7 外部参考

- GitHub 的 required status checks 与「Require branches to be up to date before merging」是这里说的平台侧前提；本仓只提供检查脚本，不提供平台强制。
- 语义去重的替代做法（向量检索、结构指纹、规则规范化）各有代价；本仓的检索仍走词法或结构，不做向量检索（见 [ADR-0002](../adr/0002-retrieval-no-rag-lightweight-index.md)）。本机制把语义判断放在 agent 侧，是为了在证据不足时能弃权，而不是用相似度阈值冒充等价。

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
- **不新建数据库或集中服务**。状态是本地 YAML，唯一进 git 的是 PR body 里的来源标记。
- **不恢复确定性语义指纹方案**。根因改写、缺失中间步骤、AND/OR、多物理实例这些反例说明结构规范化不能单独承担语义身份；本机制把它们当作 agent 比对的对抗输入。

## 2 最小可执行模型

一次 groom 的最小循环只有四步，全部命令都在仓库根运行：

```bash
python3 scripts/groom_snapshot.py --list-remotes          # 多个远端时先让用户选；只有一个可跳过询问
python3 scripts/groom_snapshot.py --remote <name> --require-fresh  # 只有一个时可省略 --remote
python3 scripts/groom_candidates.py --snapshot <snapshot.json> --all --inline --out <work-orders.json>
# 每份草稿交给一个子 agent；把返回 JSON 存到 <results>/<draft_key>.result.json
python3 scripts/groom_record.py --snapshot <snapshot.json> --work-orders <work-orders.json> --results-dir <results/>
```

产物是 `postmortems/inbox/.groom/assessments/<key>.yaml` 一份本地评估状态。人用 `groom_status.py` 看一屏，用 `groom_decide.py` 写决定；提 PR 时把 `groom_record.py --pr-marker` 的输出贴进 body。终态决定写盘、PR 合入后跑 `python3 scripts/groom_close_after_merge.py --pr-body-file <body> --merge <merge> --apply`，核对证据、回写来源记录的沉淀状态、把草稿移出队列并清理。没有 PR 的部署在评估写盘后跑 `groom_close_draft.py --no-pr --apply`。

三个概念贯穿全文：

| 概念 | 含义 | 存在哪 |
|---|---|---|
| 知识快照 | 一个确定的提交及其只读展开，带 `fresh` 与 `authoritative` 标记 | 共享 inbox 下 `.groom/snapshots/`，不进 git |
| 工作单 | 一份草稿、随附来源指纹、入选案例全文和审核要求 | 运行时 JSON，不进 git |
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

收尾清理按草稿删。PR 合入后跑 `groom_close_after_merge.py --pr-body-file <body> --merge <merge>`（默认只打印计划，`--apply` 才写）。它先确认这份提交在基准分支上：`git merge-base --is-ancestor <merge> <基准 ref>`。基准取本机提 PR 的目标，取不到退到 `main`、`master`；两者都没有就拒绝，用 `--base-ref <ref>` 指定或先 `git fetch`。`--allow-unmerged` 显式跳过这一步，等于不核对合入状态。

通过后它核对 PR body 里那段来源标记（marker）与本地评估是同一次评估（`assessment_id`、内容哈希、人决定），再从合入提交读产物并比对内容。之后写 trace、把草稿移进 `.done/`，最后调用 `groom_cleanup.py --post-merge` 清理。清理阶段持目录级清理锁；对得上的评估文件直接删除，快照只在「没有任何现存评估再引用该提交、且不是 30 分钟内刚建的那份」时才删。

读不出评估视为引用未知、不删快照；非终态决定与 `approval_stale` 一律保留。单条失败只保留该项并继续；非预期异常折成 `internal-error`，退出 2。

顺带清可弃中间件：`.groom/runs/` 下超过 1 天的目录与文件（可重生成，1 天是为了避开在途 run）；`.groom/` 下的 `*.tmp` 与 `.groom/tmp/` 内容超过 1 天（写盘或旧轮次残留）；没有任何评估或工作单引用、且超过 1 天的无主快照；「对应评估文件已不存在且超过 7 天」的残留锁，以及评估记录已归档到 `.done/<key>/` 的残留锁（归档后锁不可能再被持有，立即清）。有评估文件的锁一律保留，`.guard.lock` 不清，`latest.json` 指向的快照不删。

`sedimented` 描述知识沉淀到哪一步，清理状态描述本地产物还能不能删；两者相关但不等同。`fresh` 表示抓取成功，`authoritative` 表示 fresh 且索引可用；两者分开记录，因为「抓到了但索引坏了」和「没抓到」的处置不同。

### 3.2 候选工作单：把阅读面缩到有界

候选由词法信号从快照索引里选，最多 8 条；agent 不读全库。

`groom_candidates.py` 读快照的 `knowledge/_index.yaml`，对每份草稿：从标题、症状、根因、fix、tags、诊断命令里抽 token、缩写与中文字组；用 IDF 降低「训练」「启动」「失败」这类高频词的权重，按报错字面量、token 交集、缩写、标签、标题与症状重叠排序；同分类有词法证据的优先，`common/` 给固定席位，不足 3 条时用全库最高分补位；默认取 6 条、硬上限 8 条，池大小与省略数写进工作单。

完整工作单交给记录脚本。`--inline` 包含 `--agent-inputs` 的全部产物，另在工作单旁生成 `agents/<work_order_id>/message.txt`。宿主在独立短会话中直接发送文件内容。消息含比较提示词、单号、草稿、可引用的来源片段和候选摘要。比较者发现截断就停止，不自行查找文件。

根因和机制都明确不同的候选可以直接排除。其余候选按序号从 1 开始一次请求所需详情。宿主核对指纹和候选编号，直接附上对应的 `N.json` 内容。两部分合起来保留候选的全部字段。首条消息超过 24,000 字符时保留全文，提示主 agent 核对后节选来源。候选详情另按 `detail_chars` 控制在一次共 24,000 字符内。未读到的必要详情交人核对。

宿主把原始结果直接写入结果目录，主控只接收摘要。默认关闭工具，每稿最多两次模型调用。补读和格式纠正也计入次数。

DSH 可按需安装 [Groom 只读检索包](../../dsh-plugins/dsh-sleuth-groom/)，通过 `groom_review` 启动独立的 `spawn` 会话。该入口固定使用 `sleuth-groom` 工具集，不修改默认的 `subagent` 配置。比较者可用 `read`、`grep`、`glob` 核对技术机制和本稿原件。主控按[调用约束](../../skills/knowledge-groom/references/subagent-prompts.md#调用约束)列明可查路径，最多检索三次，每稿最多五次模型调用。工具集只限制操作类型，宿主仍须隔离不应读取的文件。

此模式的工作单指纹还包含输入格式和候选顺序。记录时，脚本根据工作单和本地来源重建单稿输入与详情，任一文件缺失或内容变化都拒绝采纳。来源文件无法读取或会话记录解析失败时，脚本跳过该稿并在 `skipped` 记录原因。能读取但证据卡格式错误时，保留工作单，修好前不派发。其他草稿照常处理。

### 3.3 子 agent 比对：有界、只读、逐条覆盖

每份草稿一个子 agent，同时最多 3 个（硬上限 4 个）；子 agent 只返回 JSON。

| 角色 | 输入 | 输出 | 不做什么 |
|---|---|---|---|
| 比较 agent | 一份工作单、随附来源及获准查阅的材料 | 单案例因果审核、每条候选的分类、置信度、证据维、理由 | 不写文件、不升格、不跨草稿 |
| 复核 agent（可选） | 工作单加第一份结论 | `confirm`、`challenge`、`insufficient`、误合并风险 | 不重新找候选，不能把 ambiguous 改成合并 |

分类限定为 `duplicate`、`covered`、`variant`、`new_pattern`、`ambiguous`。提示词要求逐条覆盖工作单里的每个候选；漏一条会让整份评估被记录阶段判为无效。没有子 agent 机制的 harness 按同一提示顺序执行、返回同一 schema；不允许退回「按本地旧索引直接判」。

比较 agent 独立判断原文的技术解释能否成立，并核对草稿有无遗漏。无需重新诊断。例如，日志同时出现写入失败和通信超时，仍要核对写入失败是否影响了同一通信组。原件只有两条报错时，应指出中间缺哪段证据。候选能解释机制，不能证明这次发生过什么。

短复盘与结构化报告读全文。长材料先读证据上下文、适用条件、处置过程和后续反馈，有矛盾再扩大范围。记录核过的段落和限制。关键部分不可读时不能确认完整性。每份草稿仍用一个比较 agent，沿用判重的按需复核。

### 3.4 校验、聚合与证据绑定

`to-postmortem` 优先保留可回查的原文位置。本地平铺草稿可随附同名 `.md` 和 `.sources.yaml`，目录草稿可随附 `postmortem.md` 和 `sources.yaml`。来源记录中的 `evidence_map` 按结论保存出处和必要的脱敏摘录，随草稿归档或撤销。自诊断草稿还能按 `source_session` 核对用户粘贴的原文和日志引文。没有随附正文时可核对 `verification.detail` 里的具体观测。

若关键依据仅见于补查的原件，比较者用 `incomplete` 记下出处和缺口。主 agent 回查原件，补录脱敏摘录后重建工作单并重审。脚本核对本地记录，无法保证远端原件后来没有修订，也不自动打开审核结果里给出的路径。来源的变化以本机文件和已保存的用户证据为准。

同一出处的依据分散在多处时，`evidence_map` 的 `quote` 可填脱敏原文列表。脚本按原顺序提供各段，每条来源引文须完整落在其中一段。节选缺少必要判据时标 `incomplete` 并说明需补哪段，不能据此断定原文否定草稿。

新建的 `--inline` 单号包含提示词指纹。`claim_ref: "all"` 引用整字段。字符串只有 `[1]`，列表可用从 1 开始的连续编号。记录时对误写为字符串的数组只解码一次，越界或跳号仍报错。也可用 `claim` 摘录同一字段的原文，允许折叠空白或跨相邻文本条目。

`case_ref` 从本稿的 `case_refs` 选一个键，如 `diagnosis.1.check`。脚本从工作单取回对应原句作为 `case_quote`，再按原规则核对。也可以直接填 `case_quote`，不能同时填两者。`fix_effect` 另记处置效果。只给出五个肯定结论和两处引文的旧记录不能授权入库。

`groom_record.py` 将定位错误记入 `quote_issues`，实质问题记入 `causal_issues`。只有定位错误时报 `quote-mismatch`，修正审核结果后重新记录。两者并存时优先报 `causal-review-required`。任一问题未解决都不能新增或替换案例。

| 证据与草稿的关系 | 处理 |
|---|---|
| 脱敏复盘已说明故障部件、原因和更换建议，未附日志原件 | 读完复盘可标 `full`。未附原件记入 `coverage.source_limits`，只提示 |
| 原文只提出根因推测，草稿保留了限定和依据 | 比较时用 `source_uncertain`，复核时写入 `source_question`。任一方提出即进入 `pending-human-review`，须由人对本次评估作出决定 |
| 草稿把推测写成事实、声称未经验证的效果、与来源相反，或核对不到必要证据 | 进入 `causal-review-required`，改稿或补证后再评估 |
| 原文明说告警复发，草稿只写曾经消失 | 在 `coverage.omissions` 列出会改变结论的遗漏，阻止入库 |
| 排查步骤已在 `diagnosis` 中保留，`fix` 只列处置 | 核对整稿中的步骤、顺序和适用条件，无须在 `fix` 重复排查 |

存在缺口、反证或遗漏时，仍允许暂缓、拒绝或只归档复盘。仅确认恢复不能证明根因。根因和措施有依据但效果尚未实测时，草稿的 `fix` 须注明「效果未验证」。原有的结单、双签和高危限制仍生效。

工作单使用 `groom-work-order/v3`，按草稿、来源指纹与候选全文核对版本。没有候选时保留审核结果，由人决定是否新增。`groom_decide.py`、`verify_case_draft.py --gate` 和 PR 标记生成都会重读草稿及来源。新增和替换案例的标记须包含 `causal_schema: groom-causal/v2` 与 `causal_review: supported`。引文和本地路径不进入标记。已合入的旧 PR 仍可按原标记收尾。

`groom_record.py` 先校验：候选必须来自工作单、逐条覆盖、枚举合法、理由非空。任一不满足，整份草稿记为 `ambiguous` 并进人工复核。校验通过后按保守规则聚合：

- 只有 `high` 置信度的 `duplicate` 或 `covered` 才可能成为建议；中、低置信度降为 `ambiguous`。
- 两个候选同时被高置信度判重复，降为 `ambiguous`，不自动选一个。
- 复核 agent 判 `challenge` 或标 `false_merge_risk`，降为 `ambiguous`。
- 证据一致性校验：分类是 `duplicate` 或 `covered`，但 agent 自己写的根因或机制不是 `same`，降为 `ambiguous`；根因与机制相同但 fix 明确不同，降为 `variant`；分类是 `variant` 但根因与机制都明确不同，降为 `ambiguous`。分类是 `new_pattern` 但根因、机制、修复都相同时也降为 `ambiguous`。

最后一条只检查 agent 给出的证据维与分类是否一致。中置信度的重复建议需要人工复核。

审核完因果依据后，判重仍可能需要人确认。例如，所有候选都判为 `new_pattern`，其中一条置信度为 `medium`，其余为 `high`，汇总结论就是 `new_pattern/medium`。判为 `covered/high` 时，也要人确认旧案例能否覆盖本稿。若没有其他复核理由，`review_reasons` 会指出相关候选。对缺少这条说明的旧记录，`groom_status.py` 只在显示时补充，不改写评估。

`assessment_id` 是以下输入的哈希：快照提交、草稿 key、草稿内容指纹、每个候选的规范化内容指纹、结果文件的字节哈希、复核文件的字节哈希。简短结果 `groom-inline/v1` 必须匹配本稿文件名和 `work_order_id`。每条 `candidate_no` 唯一且从 1 开始，记录脚本按工作单绑定的顺序还原候选 id。完整结果继续回显 `work_order_id`、`snapshot_commit`、`draft_sha256`、`candidate_ids`。两种格式都重新核对当前草稿与快照。任一不符即 `promotion_gate.blocked_reason = binding-mismatch`，不采用结果。

规范化内容保留与判断、安全有关的字段：category、tags、symptoms、root_cause、fix、compat、platforms、severity、fix_side_effects、fix_type、quickly_check、diagnosis、verification。

字符串逐字保留，包括首尾空白、命令引号内空格、正则与换行。`tags`、`platforms`、`fix_side_effects` 这类集合列表排序，其余列表保序；`diagnosis` 的步骤顺序、每步的 `fix_on_mismatch` 与 `rollback` 变了会导致 `content-mismatch`。

升格时改 id、文件名、title 不会误伤。

人的批准也绑定到 `assessment_id` 与 `content_binding.sha256`。评估重跑后身份变化，旧批准保留在 `human_decision_history`，但 `human_decision_valid` 变为 false，`promotion_gate` 标 `approval-stale`；`--pr-marker` 不会把它写成有效授权。

### 3.5 本地状态：评估、人决定、身份分开

agent 建议、人的决定、永久 Case 身份是三样东西，分别存。人审时跑 `groom_status.py --decision-prompt`，它把每份未决草稿整理成「评估、候选、理由、编号选项」的问答块；人回复编号和候选后再执行 `groom_decide.py`。`groom_recheck.py` 是确定性检查，直接执行，不需要问人。

评估状态文件结构：

```yaml
schema: groom-assessment/v1
draft: <draft key>
assessment_id: <一次评估的哈希>
content_binding: {sha256: <规范化语义内容的哈希>, fields: [...]}
assessment: {proposed_novelty: duplicate | covered | variant | new_pattern | ambiguous,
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
- **过期检测**：`groom_status.py` 按每份评估的 `target_ref` 解析当前目标提交，再检查 `knowledge/` 是否前进、草稿和随附来源的指纹是否变化。评估是目标祖先且知识确有前进时，报「知识库在评估后前进了 N 个文件」。
- **目标问题也标 STALE，但原因分开**：ref 不可用、评估 ref 与当前配置目标不一致、目标落后于评估基准、两边无法比较，都会阻塞升格，报告分别写原因。目标未配置或 ref 不可用时显式说明，不用 `origin/main` 静默替换。

### 3.6 PR 来源标记与合入前复核

评估必须跟着 PR 走到 CI，合入前检查它是否还对着当前基线。`groom_record.py --pr-marker` 生成一段 HTML 注释，含 `assessed_commit`、`assessment_id`、`assessed_content_sha256`、`proposed_novelty`、`candidate_case`、`human_decision` 与 `approval_stale`。

`groom_recheck.py` 在 PR 上做五类确定性检查：

1. 标记字段齐全、枚举合法、重复字段拒绝；`assessment_id` 与内容哈希是 64 位十六进制，人的两项必须与本次评估一致。`reject`、`defer` 不授权任何内容提交。
2. `assessed_commit` 在本仓库、是基线的祖先。
3. 从 `assessed_commit` 到基线，相关 `knowledge/` 是否变了（按草稿 category、`common/`、候选文件过滤）。变了就是过期，退出 2。
4. 每个被新增或修改的 Case 都要有标记；提交 Case 的规范化内容哈希必须等于标记的 `assessed_content_sha256`，否则 `content-mismatch`。`new_pattern` 只能授权新增文件；`variant` 只能授权修改已有 Case，且提交内容必须是草稿的完整最终内容；`covered` 不授权新增或修改。
5. PR 新增 case 与基线前进期间新增 case 是否有共同字面量；有就报 `possible-duplicate-after-merge`，要求人复核。它不判重复，只拦「看都没看」。

退出码：0 通过；2 需要重跑或复核；3 参数或 git 不可用。`--advisory` 只报告、不改变退出码。`--base` 省略时读主检出 `.local/settings.json` 的 `target`，与提 PR 目标一致；没有配置目标时退回 `origin/main` 并说明。

### 3.7 收尾、撤销与合入后

PR 合入后由 `groom_close_after_merge.py` 一次完成合入状态核对、证据核对、trace 回写、草稿出队与清理。提 PR 时不移草稿、不删评估记录，trace 停在 `submitted`。

```bash
MERGE=$(gh pr view <n> --json mergeCommit --jq .mergeCommit.oid)   # GitHub
git fetch <remote> <base>                                          # 本地没 fetch 时先补
python3 scripts/groom_close_after_merge.py --pr-body-file <pr-body.md> --merge "$MERGE" --apply
```

它先确认这份提交在基准分支上（`git merge-base --is-ancestor`），再核对 PR body 里的来源标记（marker）与本地评估（评估 id、内容指纹、人决定），最后从合入提交读取产物并比对内容。通过后才写 trace（`knowledge` / `archived`）、把草稿移进 `.done/`、写成功 close-log，最后调用 `groom_cleanup.py --post-merge`。任一步证据不足都保留待收尾，不写状态。

| 决定 | 核对内容 | 成功后写入 |
|---|---|---|
| `covered`（含 agent 判 `duplicate`） | 转正后的 postmortem 在合入提交里存在；全文哈希写进 close-log 的 `content_sha256` 备查 | `archived` + 覆盖它的 case |
| `new_pattern` | 从提交产物的 `cases:` 按最终 id 取单条，`canonical_content_sha` 与标记一致 | `knowledge` + 最终 case id（改过 id 用 `--case-id`） |
| `variant` | 同 `new_pattern`，内容是修改后的 case | `knowledge` + 被并入的 case |

`covered` 只核对「文件在合入提交里」，不比全文哈希：转正后的 postmortem 是在 PR 里新写的，评估阶段没有它的指纹可比。它的全文哈希与路径随收尾写进 close-log（`content_sha256`、`target_path`），供事后与合入内容对账。

没有 PR 的本地沉淀部署走 `groom_close_draft.py --no-pr --apply`。记录是 `merged` 的草稿默认也被它拦下；确实要按本地证据收尾时加 `--allow-close-merged`，那一步跳过合入提交的内容核对。两条旁路的收尾都在 close-log 里记 `mode`（`no-pr` / `merged-local`，正常收尾是 `after-merge`）。

后台轮次由 `groom_sweep.py` 跑：按 PR 记录挑出已合入的项，查一遍平台状态，逐项调用上面的收尾入口，结果写 `.groom/sweep-log.jsonl`。触发它的是 autoclose 插件的定时器（默认 24 小时、开关默认关）或 groom 开场。面板的「自动收尾」页读 PR 记录、`sweep-log`、`cleanup-log` 与插件状态，不自己算。

几条边界：写状态走 `trace_transition.py`（按 `trace-status.yaml` 校验状态词表）；草稿移进 `postmortems/inbox/.done/`，移动不删除、移回即复活；外部来源没有记录时只出队、不回写；记录文件不存在时只出队并记 `trace-missing`；`reject` 与 `defer` 不是终态，不动记录、不出队。`reject` 没有对应的 `sedimented` 状态——草稿确实提交过、没有转正，改回 `none` 等于抹掉事实。开场收尾与 Copilot 查到 merged 后的收尾走同一入口，`--allow-open-pr` 已废弃。

不放进 PR 检查的原因：`traces/` 与 `postmortems/inbox/` 是不进 git 的运行时件，PR 与 CI 的检出里没有它们，标记也不带会话号。放进 `groom_recheck.py` 只能读到空目录，检查会退化成永远通过。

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
| 子 agent 无结果、非 JSON、漏候选，或结果与工作单、快照、草稿指纹不一致 | 前者整份 `ambiguous` 加人工复核；后者 `binding-mismatch`，不采用结果，退出 2 | 否：写明原因 |
| 评估后知识前进、或草稿在评估后被改 | `STALE`；复核退出 2，草稿字节不被覆盖 | 否 |
| PR 提交内容与评估内容不一致 | `content-mismatch` | 否 |
| PR 的 Case 没有来源标记 | `case-without-provenance` | 否 |
| 人的批准绑定旧评估，或决定是 reject、defer、covered 但 PR 提交了内容 | `approval-stale`（标记输出 pending）；`decision-does-not-authorize` | 否 |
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
- 验证命令：`python3 -m unittest tests.test_groom_causality tests.test_groom_snapshot tests.test_groom_candidates tests.test_groom_record tests.test_groom_status tests.test_groom_recheck tests.test_groom_workflow tests.test_groom_binding tests.test_groom_close_draft`。

### 5.2 蓝图

- 平台侧若要把复核变成强制：在 ruleset 里增加一个跑 `groom_recheck.py` 的检查并设为必需，同时要求基线最新；本仓不新增 CI job。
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
| `scripts/groom_causality.py` | 来源摘录、每条结论的引文、遗漏与修复效果检查 |
| `scripts/groom_record.py` | 证据一致性校验、保守聚合、来源标记 |
| `scripts/groom_decide.py` | 写人决定 |
| `scripts/groom_status.py` | 状态与新鲜度 |
| `scripts/groom_recheck.py` | PR 合入前复核 |
| `scripts/groom_close_after_merge.py` | PR 合入后的统一收尾：核对证据、回写记录、草稿出队，再调清理 |
| `scripts/groom_close_draft.py` | 单步收尾：记录回写加草稿出队（无 PR 的本地沉淀部署） |
| `scripts/groom_sweep.py` | 后台轮次：查合入、取证、调收尾入口，写 sweep-log |
| `scripts/groom_cleanup.py` | 合入后的快照与评估文件清理 |
| `scripts/sediment_undo.py` | 撤销一次不成立的沉淀（支持批量） |
| `scripts/groom_common.py` | 草稿发现、状态读写、git 工具 |
| `skills/knowledge-groom/SKILL.md` | 流程与判断规则 |
| `skills/knowledge-groom/references/subagent-prompts.md` | 子 agent 提示词与返回格式 |

## 7 外部参考

- GitHub 的 required status checks 与「Require branches to be up to date before merging」是这里说的平台侧前提；本仓只提供检查脚本，不提供平台强制。
- 语义去重的替代做法（向量检索、结构指纹、规则规范化）各有代价；本仓的检索仍走词法或结构，不做向量检索（见 [ADR-0002](../adr/0002-retrieval-no-rag-lightweight-index.md)）。本机制把语义判断放在 agent 侧，是为了在证据不足时能弃权，而不是用相似度阈值冒充等价。

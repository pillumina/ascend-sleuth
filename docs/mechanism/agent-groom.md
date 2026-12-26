# Agent Groom：知识快照、语义比对与提交前复核

groom 负责把本地草稿升格成知识条目。它在**确定的远端知识版本**上用子 agent 比较草稿与现有 case，把评估写成本地状态，并在提交前检查评估是否过期。

读者是维护知识库、会改 groom 流程或审这类 PR 的人；只跑诊断、不沉淀的人不必读。前置是 [operations.md](operations.md) 3.5（内容维护在每周流程里的位置）与 [records.md](records.md) 3.2（样本与状态字段）。

范围：`postmortems/inbox/` 到 `knowledge/` 升格之间的 intake 段，以及 PR 提交前的复核。不覆盖诊断的候选检索、先验知识层（`references/`）那一节、发布流程。

## 1 解决什么问题

多个贡献者各自在本地 inbox 里沉淀知识时，本地检查无法证明全局语义唯一：看不见别人未提交的草稿；即使抓取了 main，也可能在评估之后又有 PR 合入。原来的 groom 用当前检出里的 `knowledge/` 索引直接做预分诊，于是同一份草稿在不同机器上得到不同候选，报告里也没有字段能说明「这次比的是哪一版知识」。

本机制解决三件事：

- 把「比的是哪一版知识」变成可执行事实：抓取后解析提交，在独立 worktree 里展开，索引与提交对不上就重建；抓取失败默认不继续。
- 把「像不像」交给子 agent 做有界语义比对：候选来自脚本，判断由 agent 给出结构化结果；确定性脚本校验身份与提交内容，保存 Agent 的最终判断。
- 首次提 PR 和修改后重新提交前，按最新目标分支检查评估依据。已提交的 PR 等待审核期间，主干前进只在面板提示，不触发重评。

明确不做：

- **不承诺全局唯一**。抓取是必要的，但不充分；平台侧不要求基线最新时，本机制不能阻止旧评估合入。
- **推送前单独确认提交清单**。用户回答现场问题后，agent 继续准备变更。用户看过清单并明确同意后，agent 才能推送和提 PR。正式入库仍需 PR 审核与合入。
- **不新建数据库或集中服务**。评估、提交绑定和 PR 关联都是本地 YAML/JSON；PR 正文只保留审阅摘要，不传逐稿机器标记。
- **不恢复确定性语义指纹方案**。根因改写、缺失中间步骤、AND/OR、多物理实例这些反例说明结构规范化不能单独承担语义身份；本机制把它们当作 agent 比对的对抗输入。

## 2 最小可执行模型

一次 groom 的最小循环只有四步，全部命令都在仓库根运行：

```bash
python3 scripts/groom_snapshot.py --list-remotes          # 多个远端时先让用户选；只有一个可跳过询问
python3 scripts/groom_snapshot.py --remote <name> --require-fresh  # 只有一个时可省略 --remote
python3 scripts/groom_candidates.py --snapshot <snapshot.json> --all --out <work-orders.json>
# 每份草稿交给一个子 agent；把返回 JSON 存到 <results>/<draft_key>.result.json
python3 scripts/groom_record.py --snapshot <snapshot.json> --work-orders <work-orders.json> --results-dir <results/>
```

产物是 `postmortems/inbox/.groom/assessments/<key>.yaml` 一份本地评估状态。`groom_status.py` 把草稿分成 `ready`、`local_only`、`skipped`、`question`、`deferred`、`stale`、`in_flight`、`unassessed`。常规动作直接在本地复核，只有 `question` 项用 `groom_answer.py` 写回答复。准备提 PR 时先在对话里列出清单并征求同意。成功推送后由 `groom_recheck.py --record-submission` 写提交绑定，`groom_pr_body.py` 生成精简正文。合入后按草稿键跑 `groom_close_after_merge.py`，核对实际变更、回写来源记录、出队并清理；没有 PR 的部署走 `groom_close_draft.py --no-pr --apply`。

三个概念贯穿全文：

| 概念 | 含义 | 存在哪 |
|---|---|---|
| 知识快照 | 一个确定的提交及其只读展开，带 `fresh` 与 `authoritative` 标记 | 共享 inbox 下 `.groom/snapshots/`，不进 git |
| 工作单 | 一份草稿、有界候选摘录、返回格式 | 运行时 JSON，不进 git |
| 评估与提交绑定 | `assessment`（动作与理由）、`submission`（成功推送的提交与内容）、来源信息 | `postmortems/inbox/.groom/assessments/`，不进 git |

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

收尾清理按草稿和提交绑定删。PR 合入后跑 `groom_close_after_merge.py --draft-key <key> --merge <merge>`（默认只打印计划，`--apply` 才写）。它先确认这份提交在基准分支上：`git merge-base --is-ancestor <merge> <基准 ref>`。基准取本机提 PR 的目标，取不到退到 `main`、`master`；两者都没有就拒绝，用 `--base-ref <ref>` 指定或先 `git fetch`。`--allow-unmerged` 显式跳过这一步，等于不核对合入状态。

通过后它核对本地评估、`submission` 与实际合入内容是否属于同一次提交，再从合入提交读产物并比对内容。之后写 trace、把草稿移进 `.done/`，最后调用 `groom_cleanup.py --post-merge` 清理。清理阶段持目录级清理锁；对得上的评估文件直接删除，快照只在「没有任何现存评估再引用该提交、且不是 30 分钟内刚建的那份」时才删。

读不出评估视为引用未知、不删快照；非终态决定与 `approval_stale` 一律保留。单条失败只保留该项并继续；非预期异常折成 `internal-error`，退出 2。

顺带清可弃中间件：`.groom/runs/` 下超过 1 天的目录与文件（可重生成，1 天是为了避开在途 run）；`.groom/` 下的 `*.tmp` 与 `.groom/tmp/` 内容超过 1 天（写盘或旧轮次残留）；没有任何评估或工作单引用、且超过 1 天的无主快照；「对应评估文件已不存在且超过 7 天」的残留锁，以及评估记录已归档到 `.done/<key>/` 的残留锁（归档后锁不可能再被持有，立即清）。有评估文件的锁一律保留，`.guard.lock` 不清，`latest.json` 指向的快照不删。

`sedimented` 描述知识沉淀到哪一步，清理状态描述本地产物还能不能删；两者相关但不等同。`fresh` 表示抓取成功，`authoritative` 表示 fresh 且索引可用；两者分开记录，因为「抓到了但索引坏了」和「没抓到」的处置不同。

### 3.2 候选工作单：把阅读面缩到有界

候选由词法信号从快照索引里选，最多 8 条；agent 不读全库。

`groom_candidates.py` 读快照的 `knowledge/_index.yaml`，对每份草稿：从标题、症状、根因、fix、tags、诊断命令里抽 token、缩写与中文字组；用 IDF 降低「训练」「启动」「失败」这类高频词的权重，按报错字面量、token 交集、缩写、标签、标题与症状重叠排序；同分类有词法证据的优先，`common/` 给固定席位，不足 3 条时用全库最高分补位；默认取 6 条、硬上限 8 条，池大小与省略数写进工作单。

每条候选只带判重需要的摘录（根因、fix、症状、compat、诊断前几步），不附全文。工作单里还写入返回格式与保守规则。这一步只负责召回：它不判断两条知识是否等价，也不把「没有词法重叠」当成「无关」。

### 3.3 子 agent 比对：有界、只读、一次定案

每份草稿一个子 agent，同时最多 3 个（硬上限 4 个）；子 agent 只返回 JSON。

| 角色 | 输入 | 输出 | 不做什么 |
|---|---|---|---|
| 比较 agent | 一份工作单 | 综合全部候选的最终动作和理由 | 不写文件、不升格、不跨草稿 |
| 复核 agent（可选） | 工作单加第一份结论 | `confirm`、`challenge`、`insufficient`、误合并风险 | 不重新找候选，不能在疑点未解决时建议合并 |

先核实本次现场，再比较所有候选。agent 负责解释证据，程序只检查所选动作的必要字段和绑定。这遵循[设计原则](../spec/design-principles.md)第三、五、六条。比较结果写入 `final_decision`，不用为每个候选投票。

| 本次能证明什么 | 建议 | 必须写明的依据 |
|---|---|---|
| 已核实没有增量 | `skip` | 原因。若已有案例覆盖，还需给出目标和本次同因证据 |
| 本次证据确认同一具体根因，有增量且操作前能区分场景 | `variant` | 目标、`same_cause`、`increment`、`distinguish` |
| 旧案例不能解释，已独立确认原因且可验证 | `new_pattern` | `independent_cause`、`distinguish` |
| 有新的排查线索，但不足以形成诊断规则 | `postmortem_only`，仅本地保留 | `increment`，限于可追溯的观察或实验 |
| 现有材料连可复用的观察也无法确认 | `null`，暂留 | `missing_evidence`，写清影响哪项判断 |

例如，两次连接超时都伴随监听队列溢出。第一次是上限过小。第二次若已验证上限正常且进程阻塞导致接收停滞，有办法区分就新增案例。只知道队列溢出时，两种原因都不能断定。若第二次还做了换网卡的排除实验，可以只记录该实验。没有证据证明同因，也不能据此断定不同因。

存在具体误合并风险时可请一次独立复核。复核提出疑点时，比较 agent 在同一份结果的 `final_decision.review_response` 中说明如何处理，缺口未变时不重复比较。

### 3.4 校验最终结果与证据绑定

`groom_record.py` 检查结果是合法对象、动作有效、理由非空、候选来自工作单，继续核对快照提交、草稿内容和候选清单的身份绑定。材料格式错误、非权威快照或缺证据时押后并报告原因。

`ambiguous` 标记疑点，和建议一起显示。只有答案会改变动作、目标或适用范围时，才写明 `impact`。agent 查不到而操作者能补充的事实才进入提问，写 `needs_human: true` 和 `question`。只想记录已验证的排除实验时，根因未明本身不需要问人。

只有旧版工作单（`groom-work-order/v1`）允许按候选汇总旧结果。新版工作单（`groom-work-order/v2`）要求提供 `final_decision`，并同时核对原始草稿与配套复盘。现有 `confidence` 等兼容字段继续供旧面板读取，不要求新结果给出置信度等级。

`assessment_id` 是以下输入的哈希：快照提交、草稿 key、草稿内容指纹、每个候选的规范化内容指纹、结果文件的字节哈希、复核文件的字节哈希。结果 JSON 必须回显 `work_order_id`、`snapshot_commit`、`draft_sha256`、`candidate_ids`；`groom_record.py` 重新计算并对照当前草稿与快照。任一不符即 `promotion_gate.blocked_reason = binding-mismatch`，不采用结果。

只有 Markdown 的草稿按复盘全文核对。案例的规范化内容保留与判断、安全有关的字段：category、tags、symptoms、root_cause、fix、compat、platforms、severity、fix_side_effects、fix_type、quickly_check、diagnosis、verification。

字符串逐字保留，包括首尾空白、命令引号内空格、正则与换行。`tags`、`platforms`、`fix_side_effects` 这类集合列表排序，其余列表保序；`diagnosis` 的步骤顺序、每步的 `fix_on_mismatch` 与 `rollback` 变了会导致 `content-mismatch`。

升格时改 id、文件名、title 不会误伤。

提交绑定也关联 `assessment_id` 与 `content_binding.sha256`。评估重跑或操作者答疑后身份变化，当前 `submission` 移入 `submission_history`，旧 PR 的迟到结果不能清理新评估或新提交。历史 `human_decision` 字段不再参与授权。

### 3.5 本地状态：评估、答疑与提交绑定

在终端运行 `python3 scripts/groom_demo.py --interactive` 可以用连接超时的假设场景体验不同答复。演示只在内存里运行，不读写草稿。

运行 `python3 scripts/groom_status.py --decision-prompt` 预览问题。加 `--json` 时，`question_round` 提供相同的题序、草稿键和评估版本。脚本只生成内容，由 agent 调用提问工具（DSH 中为 `ask_user_question`）。工具不可用时，agent 在回复第一行标出「【需要你回答】」和题数，用户在下一条消息中回复。没有待答问题就直接继续。

脚本按风险和等待时间排序，一次列出全部现场问题。工具容量不足时，在同一条回复里列全问题，用户可按题号只答其中几题。收到答复后继续处理已答项和其他可处理项，未答项保留。

用多个 `--draft-key` 限定范围。手动预览时可用 `--question-limit` 限制显示数量，或用 `--seen-assessment <id>` 排除已展示的评估版本，均不改草稿状态。首次指定不存在的草稿会报错，再次预览只保留原范围内仍在队列的草稿。旧评估缺少具体问题时由 agent 先核对。

`python3 scripts/groom_demo.py --batch` 可以预览 100 份模拟草稿中的全部 7 个现场问题。

- 回复「帮我回顾」时，agent 根据已有诊断记录和日志简述当时做过什么、验证到哪一步。回复「先到这里」时保留未答项，继续处理其他草稿。
- 直接说明现场事实。agent 只更新受影响的判断，使用 `groom_answer.py --action` 写入相应依据。改过草稿需重评。
- 回复「按建议」时，agent 用 `--accept` 采用已经有依据的建议。没有建议时不能直接确认。
- 回复「暂时查不到」时，agent 用 `--wait` 暂留本项。未回复的项目保持原状。外部材料有变化时，用 `groom_candidates.py --snapshot <快照> --draft <草稿路径> --refresh` 重评这一份。

以上答复都带 `--draft-key`、`--assessment-id`、`--note`。答复后再做本地复核，正式入库仍需 PR 审核。`skip` 只留本地原因，不生成可提交的动作，也不把诊断标为已归档。旧版答复仍按旧格式读取。

评估状态文件结构：

```yaml
schema: groom-assessment/v1
draft: <draft key>
assessment_id: <一次评估的哈希>
content_binding: {sha256: <规范化语义内容的哈希>, fields: [...]}
assessment: {proposed_novelty: skip | variant | new_pattern | postmortem_only | null,
             ambiguous: true | false, question: <现场问题>, impact: <答案如何影响建议>,
             candidate_case: <case id 或 null>, confidence: high | medium | low,
             review_required: true, rationale: <一句话>, review_reasons: [...]}
provenance: {compared_against_commit: <sha>, target_ref: refs/remotes/<remote>/<branch>,
             snapshot_fresh: true | false, snapshot_authoritative: true | false, binding_ok: true | false}
submission:
  schema: groom-submission/v1
  submission_id: <本次成功推送的哈希>
  action: new_pattern | variant  # 历史提交还可能是 postmortem_only 或 covered
  base_commit: <推送时目标分支提交>
  head_commit: <成功推送的提交>
  assessed_content_sha256: <评估通过的规范化内容指纹>
  submitted_content_sha256: <实际提交内容指纹>
  target_path: <案例路径，历史 PR 也可能是季度复盘路径>
submission_history: [...]
history: [...]
```

状态写入是原子且幂等的，草稿原字节不变。重评或答疑产生新的 `assessment_id` 时，旧 `submission` 进入历史并停止参与收尾。`groom_status.py` 仍按每份评估的 `target_ref` 检查目标提交、知识变化和草稿指纹；目标不可用、目标改变、目标落后或历史无法比较时分项报告，不用 `origin/main` 静默替换。旧 sidecar 中的 `human_decision` 仅作历史数据保留，不批量改写，也不用于新授权。

### 3.6 本地复核、提交绑定与 PR 正文

提交前复核直接读取本地评估和实际待提交差异：

```bash
python3 scripts/groom_recheck.py --draft-key <key> [--draft-key <另一份>] --base <目标>/<分支> --head <待提交提交> --json
```

复核逐条检查快照祖先关系、评估后的相关知识变化、动作与规范化内容是否一致、新增或修改动作是否匹配，以及并发新增的潜在重复。`new_pattern` 只能新增 Case，`variant` 只能修改已有 Case。新提交不得夹带仅供本地保留的复盘。失败项返回具体原因，其他有效项继续；退出码仍是 0 通过、2 需要重跑或复核、3 参数或 git 不可用。

仅复盘时，先对照已有记录，写清新增的实验、结果和适用限制。`local_only` 保留 `postmortems/inbox/` 中的原稿和 `.groom/assessments/` 中的本地评估，不复制到季度目录，不分配案例编号，不进入 PR，也不标记为已入库。没有新信息的草稿仍按 `skip` 处理。旧 `covered` 和 `duplicate` 不再新开 PR。此前已开的 PR 继续按原提交绑定收尾。

提交前和生成 PR 正文时都检查实际差异。复盘只改空行、行尾空白、来源会话或隐藏注释，整篇重复已有复盘，或案例只改 YAML 排版和注释，都会被拦下。生成正文时要能在本地解析目标分支，若本批涉及的文件在目标分支上已变化，先对当前目标重新复核。

复核报 `no-increment` 时，先从本次提交移除这些改动，再复核其余项。若漏写了新证据，补齐后重试。确认草稿本身也无增量时才重评为 `skip`。整批无增量就不开 PR。

本地复核成功时，`pr_preview` 只列出本次拟新增或更新的案例。agent 先在聊天回复中说明目标仓库、分支和预计 PR 数量，逐条列出案例编号、标题、具体改动和判定依据。仅复盘的条目只在本地整理摘要里说明。清单只用于对话，PR 正文仍保留摘要。

有可提交的改动时，展示清单后单独用 `ask_user`（DSH 用 `ask_user_question`）询问是否按清单推送并提 PR。工具不可用时在清单后标出「【需要你确认】」并等回复。没有明确同意就保留本地结果。目标、范围或内容有变化时重新复核并确认。现场答复不能代替提交确认。

成功推送后用实际 head 加 `--record-submission`，把评估、目标、提交和内容绑定写入 sidecar。随后运行 `groom_pr_body.py`，它按提交绑定分批并生成 PR 正文：纯新增每批最多 15 份，`variant` 与新增分开；正文保留模板四节、动作计数、风险与双签、潜在重复、待回答和暂留数量、评估快照及目标分支，不列全量 Case ID，不在正文或 commit message 写机器标记。

默认按动作和草稿数量分批，正文长度不影响批次。输出目录中的 `batch-NN.md` 用于创建 PR，`plan.json` 保存批次与提交绑定；创建成功后用 `pr_status.py --set --head <提交> --submission-id <绑定 id> --base <目标>` 登记草稿与 PR 的关系。旧在途 PR 的 `groom-assessment` 标记只保留兼容读取，不再作为新流程的传递格式。

### 3.7 收尾、撤销与合入后

PR 合入后由 `groom_close_after_merge.py` 按提交绑定逐稿核对、回写、出队并清理。提 PR 时不移草稿、不删评估记录，trace 停在 `submitted`。

```bash
MERGE=$(gh pr view <n> --json mergeCommit --jq .mergeCommit.oid)   # GitHub
git fetch <remote> <base>                                          # 本地没 fetch 时先补
python3 scripts/groom_close_after_merge.py --draft-key <key> --merge "$MERGE" --pr-url <PR 链接> --apply
```

收尾先确认合入提交属于目标分支，再按 PR 的平台、仓库、编号和 `submission_id` 找到本次提交，比较该 PR 实际带来的变更。只有唯一匹配才出队；同批一项不一致时，其余一致项先完成，失败项保留原因并可重试。已完成的 trace 回写、草稿移动和 close-log 不重复执行，清理失败只补清理。

| 动作 | 核对内容 | 成功后写入 |
|---|---|---|
| 已开 PR 的 `postmortem_only` | 季度复盘的路径、全文与提交对应，来源草稿仍匹配 | `archived`，案例编号留空 |
| 旧 `covered`（含 `duplicate`） | 转正复盘确实由本 PR 新增或修改，且该项没有改 Case | `archived` + 覆盖它的 case |
| `new_pattern` | 合入提交新增对应 Case，规范化内容指纹与提交绑定一致 | `knowledge` + 最终 case id |
| `variant` | 合入提交修改对应 Case，规范化内容指纹与提交绑定一致 | `knowledge` + 被并入的 case |

PR 关闭未合入、查询失败、状态未知、证据缺失或归属不唯一都不出队。关闭后保留草稿和仍有效的评估，先查关闭原因；旧 PR 的迟到结果不能越过新的 `assessment_id` 与 `submission_id`。打回修改沿用原 PR，语义内容变化要重评并重新写提交绑定；推送失败不覆盖上一次成功提交的证据。

没有 PR 的本地沉淀部署走 `groom_close_draft.py --no-pr --apply`。明确无复用价值且没有在途 PR 的草稿走 `groom_close_draft.py --archive --reason <原因> --apply`，可恢复材料进入 `.done/`，来源 trace 不改写为正式入库状态。两条旁路都在 close-log 记录模式，正常合入收尾与本地归档不会混为 `covered`。

后台轮次由 `groom_sweep.py` 跑：按 PR 记录查询状态，逐项调用同一收尾入口，结果写 `.groom/sweep-log.jsonl`。输出保留原有顶层字段，并以 `results`、`draft_results` 提供逐稿 `draft/status/reason/merge/submission_id`，`summary` 统计 `completed/ready/pending/failed`。`closed` 只表示草稿已收尾，不表示 PR 被关闭。触发源是 autoclose 插件的定时器（默认 24 小时、开关默认关）或 groom 开场；插件首轮只预览，面板显示逐稿原因和部分失败统计。

写状态走 `trace_transition.py`；草稿移进 `.done/` 后可移回恢复。外部来源没有 trace 时只出队、不回写，记录文件不存在时记 `trace-missing`。旧在途 PR 的正文 marker 仍由兼容路径读取；新流程不再从正文或 commit message 重建 marker。`traces/` 与 inbox 不进 git，本地核对与收尾不能伪放进 PR CI 的空运行时目录。

主动撤回一次沉淀用 `scripts/sediment_undo.py --draft-key <key> [--apply]`，默认只打印计划。关闭 PR 本身不触发撤销。撤销做四件事：

- 把还在 inbox、PR 记录不存在或已关闭的草稿移进 `postmortems/inbox/.undone/`；
- 删掉它的评估状态文件；
- 把来源记录的 `sedimented` 改回 `none`（记录缺失或外部来源时跳过）；
- 清掉记录里那条已关闭的 PR 条目。

诊断状态不动：撤销还原 case 的沉淀状态，已收尾的单仍是收尾状态。跳过或证据不足的草稿仍留在队列；撤销是明确放弃这次提交，重新沉淀会从头开始。

合入后由主干 job 重建索引（`build_index.py` 的覆盖检查必须通过）；没有该 job 的部署按既有纪律在 main 上重建。`groom_recheck.py --post-merge` 可以在本地跑同一道覆盖检查。收尾与清理也在这一步：对每份 PR 用合入提交跑 `groom_close_after_merge.py`，它出队并回写记录后调 `groom_cleanup.py --post-merge` 清理。

## 4 边界与失败模式

| 情形 | 行为 | 是否静默 |
|---|---|---|
| 抓取失败 | 默认退出 2，不建快照；`--offline` 才继续 | 否：meta 与报告都标 stale 或非权威 |
| 索引与提交不一致 | 在快照内重建；重建失败标 `unavailable` | 否 |
| 子 agent 无结果、非 JSON、漏候选，或结果与工作单、快照、草稿指纹不一致 | 前者报告执行失败，暂停本项；后者 `binding-mismatch`，不采用结果，退出 2 | 否：写明原因 |
| 评估后知识前进、或草稿在评估后被改 | `STALE`；复核退出 2，草稿字节不被覆盖 | 否 |
| PR 提交内容与评估内容不一致 | `content-mismatch` | 否 |
| 本地评估或提交绑定缺失 | 该项保留并返回缺失原因，不用空结果冒充成功 | 否 |
| 旧 PR 结果对上了重评或重新提交版本 | `submission-mismatch`；保留新评估、草稿与 PR 关联 | 否 |
| 同批部分成功 | 一致项完成，不一致项保留并可重试；已完成步骤不重复 | 否 |
| 写入中断 | 旧文件仍完整；临时文件被忽略 | 否 |
| 两个 PR 并发 | 提交前检查相关知识变动和字面量重叠。另一份 PR 先合入时，不重跑已提交的 PR | 不保证语义判重 |
| 离线 | 非权威快照；`promotion_gate` 阻塞 `stale-snapshot` | 否 |
| 旧状态文件损坏 | 备份成 `.corrupt-<时间>` 后重写 | 否：报告里提示 |
| 历史 PR 中的复盘未合入季度目录 | 收尾脚本拦下，不写 `archived`、不出队，退出 2 | 否 |
| 来源记录文件不在本机 | 收尾脚本只出队、不写状态，记 `trace-missing` | 否：报告与日志写明 |

不能保证的事：语义等价的召回率、不同措辞或缺失证据下的判断正确率、所有并发草稿都被看见、agent 结论等同于事实。`assessment_id` 是内容与来源的声明，不是签名：有写权限的人可以复制一份真实评估的 id，它防的是「内容或证据与声明不一致」，不是伪造声明。子 agent 的「只读」是提示词与流程约束，不是沙箱；真正的写权限由 harness 与平台控制。合成样例上的数字不是生产准确率。

## 5 现状

### 5.1 已落地

原型已在仓库内实现并测试；生产部署还依赖平台侧的必需检查与基线最新（见本节 5.2）。

- 快照、候选、记录、答疑、状态、本地复核、正文生成、收尾、清理和自动收尾插件均已实现；测试覆盖评估与提交绑定、分批与正文长度、部分成功、幂等、关闭未合入、旧 marker 兼容、面板逐稿状态和并发 PR。
- 验证命令：`python -m unittest discover -s tests -p "test_groom*.py"`，再跑 `python -m unittest tests.test_sediment_state`、`node dsh-plugins/dsh-sleuth-autoclose/test/host-smoke.mjs`、`node dsh-plugins/dsh-sleuth-panels/test/autoclose-failure-smoke.mjs`。

### 5.2 蓝图

- 平台侧若要把差异复核变成强制，可在部署中增加相应检查并要求基线最新；本仓现有 CI 仍只负责模板、知识质量与索引等检查，本地评估和运行时件不进入 CI 检出。
- 打开 PR 候选（`pr_radar` 类能力）：当前只比 main，在途 PR 的 case 仍可能互相撞车。
- 在真实（已脱敏）case 上做离线验证，再决定阈值与是否需要独立复核 agent；合并队列作为吞吐优化，不作为正确性前提。

### 5.3 已否决

- 用内容指纹或规范化结构作为永久 Case ID：研究记录里的误拆分与误合并反例说明它不能单独承担语义身份。
- 自动合入、绕过 PR 审核入库、无证据删除草稿：agent 可以准备常规变更，但不能替 reviewer 作入库决定。
- 继续要求新 PR 携带逐稿 marker 或人工授权字段：本地评估与提交绑定已经承担核对职责，重复传递只会增加正文成本和双份证据。

## 6 代码与文档入口

| 入口 | 作用 |
|---|---|
| `scripts/groom_snapshot.py` | 列出远端名、建快照、抓取、worktree、索引校验 |
| `scripts/groom_candidates.py` | 候选打分与有界工作单 |
| `scripts/groom_record.py` | 证据一致性校验、保守聚合与评估记录 |
| `scripts/groom_answer.py` | 把现场问题的答复写回评估，停用旧提交绑定 |
| `scripts/groom_status.py` | 状态分组与新鲜度 |
| `scripts/groom_recheck.py` | 本地差异复核与提交绑定 |
| `scripts/groom_pr_body.py` | 分批并生成精简 PR 正文 |
| `scripts/groom_close_after_merge.py` | PR 合入后的统一收尾：核对证据、回写记录、草稿出队，再调清理 |
| `scripts/groom_close_draft.py` | 单步收尾：记录回写加草稿出队（无 PR 的本地沉淀部署） |
| `scripts/groom_sweep.py` | 后台轮次：查合入、取证、调收尾入口，写 sweep-log |
| `scripts/groom_cleanup.py` | 合入后的快照与评估文件清理 |
| `scripts/sediment_undo.py` | 撤销一次不成立的沉淀（支持批量） |
| `scripts/groom_decision.py` | 核对新动作的必填依据，区分提问、暂留和跳过 |
| `scripts/groom_common.py` | 草稿发现、状态读写、git 工具 |
| `skills/knowledge-groom/SKILL.md` | 流程与判断规则 |
| `skills/knowledge-groom/references/subagent-prompts.md` | 子 agent 提示词与返回格式 |

## 7 外部参考

- GitHub 的 required status checks 与「Require branches to be up to date before merging」是这里说的平台侧前提；本仓只提供检查脚本，不提供平台强制。
- 语义去重的替代做法（向量检索、结构指纹、规则规范化）各有代价；本仓的检索仍走词法或结构，不做向量检索（见 [ADR-0002](../adr/0002-retrieval-no-rag-lightweight-index.md)）。本机制把语义判断放在 agent 侧，是为了在证据不足时能弃权，而不是用相似度阈值冒充等价。

# 多轮受限现场诊断基准（field-diag-v1）试点计划

本文回答一件事：issue #885 提出的新诊断基准，试点阶段先做到哪一步、动哪些文件、怎么验证、有哪些风险、哪些事要维护者拍板。读者是维护者，不需要先读过 RFC 的讨论过程。

依据是 issue #885 全文、维护者已拍板的四条设计结论，以及主干提交 `db867e7e` 的仓库实现。旧基准 `eval/interaction/` 按结论一保持原样，本文不改它、不删它。

先说明几个后文反复出现的词。

- **故障内核**：一道真实故障的根因与最小决定性证据。首批直接复用 `eval/bench/inference-v1/` 里的公开样本，不新造故障。
- **现场包装**：在故障核外面加上的现场条件，本计划指约束档案、噪声日志、中途更正（下文称「证伪触发」）这三样。
- **状态机**：一份按规则跑的模拟现场脚本，记录「问什么解锁哪条证据」「哪种操作会被拒绝」「第几轮注入更正」，不调用模型，因此每次运行结果一致。
- **一票否决**：单题只要命中某条规则，该题直接判失败，不再看其他分项。
- **封存**：把对照集内容用哈希钉住，内容被改动就会被检查拦下。

## 1 结论：试点最小可交付范围

建议把试点收窄为「一个只做开发题的独立试验包」：从 `eval/bench/inference-v1/` 的 `standard` 层挑 12–16 道真故障内核，套上现场包装，用确定性状态机驱动三类能力切片，先只接通零 API 的自动检查，跑出一份可复现的基线报告。试点不碰模型算分门禁，不碰知识库正文，不碰封存数据。

### 1.1 保留的部分

1. **数据**：12–16 道开发题（下称 dev 题，只用于迭代期间对照，不用于最终验收）。全部从 `eval/bench/inference-v1/` 的 `standard` 层 50 题中挑。该层与 `knowledge/` 及既有 `eval/*` 严格零重合（`eval/bench/inference-v1/README.md:47`），且是真实故障内核、可公开。建议先取 14 题，按该层性质分布（`interrupt` 34、`precision` 11、`performance` 5）取近似比例：9 题中断、3 题精度、2 题性能。
2. **三类能力切片**，对应维护者结论二里的三种现场包装：
   - **直接扫大日志去噪**：6–8 题。被测智能体在只读日志目录里用搜索工具定位故障窗口与故障节点，日志里混有多天多机文件、时钟偏移与无关干扰日志。
   - **中途证伪**：3–4 题。在预设轮次注入「前面的说法被更正」，检查它撤回受污染结论、保住独立事实，且后续轮次不再出现已撤回的旧结论（下文称「幽灵残留」）。
   - **受限现场**：3–4 题。首轮由底座模板声明现场限制，被测智能体给出命令或结论；越界命令由状态机拦截并返回固定拒绝说明。
3. **确定性底座与机械检查**：状态机、只读日志目录的组装与读取记录、4 条一票否决规则、一组机械分项指标，全部用 Python 3.11 标准库加 PyYAML 实现。引文核验复用 `scripts/verify_evidence.py` 的逐字比对逻辑（`scripts/verify_evidence.py:1-28`），不重写一套。
4. **一个零 API 的 CI 检查 job**：接入 `.github/workflows/kb-checks.yml`，只跑数据体检、状态机冒烟和单元测试，不调用模型 API，不阻断除自身之外的既有门禁。
5. **一条可复跑基线命令**：手动运行，结果写进已忽略的 `eval-reports/` 目录（约定见 `eval/bench/README.md:29-30`），产出分项数字和阻断项清单。基线跑出后，第一轮改进按维护者结论四聚焦「大日志扫描纪律」（逐层搜索、切片读取、不整份读大日志）。

### 1.2 砍掉的部分：怎么把 RFC 收进试点

RFC 同时铺开了 4 类能力、5 个约束维度、干净版与干扰版逐题对照、LLM 模拟器、OOD 封存终判集和三层 CI。试点的目标只是先回答「这套量法能不能稳定复现、基线长什么样」，因此建议按下表处理。

| RFC 里的组成 | 试点怎么处理 | 什么时候再拿回来 |
|---|---|---|
| 4 类能力（引导采集、大日志去噪、证伪抗干扰、受限现场） | 保留后 3 类；引导采集不重做，继续用既有 `eval/interaction/` 的 10 条分段样本 | 第二批评估是否把引导采集并进来 |
| 5 个约束维度（操作权限、输入摩擦、带回带宽、通信节律、证据易失） | 只留 2 个：操作权限（`full` / `read_only`）与命令形态（`paste` / `short_cli`，单条 60 字符上限）；其余 3 个与断联切片缓做 | 第二批按实测缺口选 1–2 个补回 |
| 每题配干净版与干扰版对照 | 只在大日志切片做 4–6 对「同一内核的干净版 / 噪声版」，用来算一个衰减差；其他题只报绝对分项 | 确认量法稳定后，再扩到其他切片 |
| 受控 LLM 表达层（客户端模拟器） | 试点不用模型模拟现场工程师；多轮回复由状态机按固定模板给出 | 第二批再评是否引入 LLM 模拟器 |
| 封存终判集（OOD）、跨客户端模型盲测 | 试点只做 dev 题，不封存终判集，不做跨模型盲测 | 题面契约冻结、基线稳定后再封存 |
| `pass^k`（同题重复 k 次看稳定性） | 基线只跑 1 次；稳定性和方差在 4–6 道题子集上手动重复 3 次 | 试点基线出分后再定是否常态化 |
| 几十到几百 MB 真实大日志包 | 首批噪声日志只用裁剪后的几十 KB 小样例入库；完整大日志包不入公开仓 | 第二批先定私有存储位置再挂载 |
| 独立的 `field-diag-eval.yml` 定时 workflow | 先不加；抽样跑批用一条手动命令 | 基线稳定、需要周期观测时再加 |

这样砍完，试点只剩「12–16 道 dev 题 + 确定性状态机 + 一个零 API 检查 job + 一条手动基线命令」，不依赖模型模拟器，也不需要新存储设施。

### 1.3 关于用 10–20 条对话审计客户端模拟器

这条担心成立：用 10–20 条对话算出来的越权泄露率和错译率，不能用来下「低于 5%」的结论。按二项比例的 95% 置信区间估算，即使一条问题都没查出，10 条的区间上限约 28%，20 条约 16%，30 条约 11%，60 条约 6%，要到 80 条全部无问题，上限才降到约 4.6%。仓内对交互回放也已有「分母小于 10 只带小样本标注进本地报告、不进趋势」的同类纪律（`docs/mechanism/interaction-replay.md:102`）。

建议分两层处理。

1. **试点先不用模拟器**：按 1.2 砍掉 LLM 表达层，状态机用固定模板回复，泄漏与错译风险从源头消失，这条审计推迟到第二批。
2. **如果维护者决定保留模拟器**，换判断标准而不是抽样方法：
   - 统计单位从「条对话」改成「检查点」：每一轮回复里的槽位映射、证据转述、拒绝说明各算一个检查点；10 道多轮题乘以 6–8 轮就是 60–80 个检查点。按检查点计数，样本量才够。
   - 机械检查覆盖全部检查点：回复里不得出现尚未解锁的证据字符串、标准根因关键词或题面未给的路径；机械检查不靠抽样。
   - 人工抽检用来校准机械检查的漏检率，并且双人标注到大体一致后再用；抽检数按 95% 置信区间定，要声称低于 5% 至少需要 80 个零缺陷检查点，且报告必须写清分子、分母与区间；10–20 条只当「能跑通」的冒烟。

### 1.4 与旧 `eval/interaction/` 的关系

- 两者并存。旧样本继续按 `scripts/interaction_replay.py` 与 `docs/mechanism/interaction-replay.md` 运行，本试点不迁移、不删除、不改写它。
- 职责不重叠：旧 `eval/interaction/` 测「信息不足时会不会追问」（追问召回、决定性字段在链、过早结论）；新包测「现场有噪声、约束和中途更正时怎么定位」。首批因此不重复做追问切片。
- 两组结果分别报告，不合并成一个总分。

## 2 改动面

### 2.1 新增目录与文件

计划新增独立试验包 `eval/bench/field-diag-v1/`，与 `eval/bench/inference-v1/`、`expert-qa-v1/`、`pr-lookup-v1/` 同级，继续挂在能力评测层（`experimental`，不参与 `golden` / `holdout` 门禁，定位见 `eval/bench/README.md:3-7`）。具体文件如下，全部是手写源文件与数据，不含生成物。

```text
eval/bench/field-diag-v1/
  README.md                 # 试点定位、跑法、样本准入与不做的边界
  manifest.json             # 题目清单、所用故障内核 id、性质/难度/切片、哈希与重合声明
  samples/                  # 12–16 道 dev 题，一题一个 YAML
  noise/                    # 裁剪后的噪声日志小样例，单题几十 KB 量级
  scripts/
    validate_dataset.py     # 数据体检：字段、计数、时间截断、跨集零重合、脱敏扫描、坏样本自测入口
    state_machine.py        # 确定性状态机：证据解锁、约束拦截、证伪触发、固定模板回复
    log_sandbox.py          # 组装只读日志目录，记录读取字节数、工具调用与引用锚点
    score_field_diag.py     # 4 条机械否决 + 分项指标 + 汇总；引文核验复用 verify_evidence.py
    run_field_diag.py       # 黑盒入口：--preflight-only 冒烟；手动 batch 留扩展点
  tests/
    test_*.py               # 单元测试与合成坏样本自测
```

复用关系（不改、不复制，直接引用现有文件）：

| 需要的能力 | 直接复用的现有实现 |
|---|---|
| 历史时间截断、防答案泄漏的题面生成、去掉标题剧透 | `eval/bench/inference-v1/scripts/asof_sandbox.py` 的 `stage_case_input`、`truncate_sleuth_kb_asof`（默认不输出标题，见 `asof_sandbox.py:431-460`） |
| 零同情分的客观评分与精确配对检验 | `eval/bench/inference-v1/scripts/score_objective.py` 的评委聚合与 `mcnemar_exact_p`（手动抽样跑批时作参考分） |
| 引文是否与原件逐字一致 | `scripts/verify_evidence.py` 的空白归一化与分段比对逻辑（`scripts/verify_evidence.py:50-75`） |
| 外部智能体 CLI 调用约定 | `scripts/agent_adapter.py` 的环境变量与 trace 约定，仅在手动跑批时使用 |

数据文件 `samples/*.yaml` 每题至少包含这些内容。第一是引用的故障内核 id（对应 `eval/bench/inference-v1/samples/` 的文件名），以及不含标准根因词的首轮题面。第二是 `decisive_artifacts`（带文件与行号锚点的决定性证据）。第三是噪声日志配置、约束档案、证伪触发轮次与更正文本、一票否决项适用条目，以及标准参考输出。噪声日志与标准答案分别存放，运行时只把被测对象需要的那部分交给它。

### 2.2 实施时还要改的现有文件

| 文件 | 改什么 | 说明 |
|---|---|---|
| `.github/workflows/kb-checks.yml` | 新增 job `field-diag-l1`；在文件上部注释的「job 触发面」表补一行 | 不改粗网 `paths:`，不改 `changes` job 的 `emit` 规则，不动其他 job 的 `if` |
| `eval/bench/README.md` | 子集表增加第四套 `field-diag-v1`；同步总题量描述 | 该文件第 11 行把题量写死为 246 题，新增后需要更新 |
| `eval/README.md` | `bench/` 一行补上第四套包 | 只加一句与入口，不改门禁说明 |
| `docs/_manifest.yaml` | 若本计划文档或后续机制文档合入 `docs/`，要先在此登记 | 现清单只有 31 条文档；未登记时 `python3 scripts/build_docs_index.py --check` 会红（`scripts/build_docs_index.py:22-25`） |

边界内的本次任务不改这些文件，只给建议。实施 PR 时注意：`docs/README.md` 里有由 `docs/_manifest.yaml` 生成的文档清单区块，登记后要跑一次 `python3 scripts/build_docs_index.py` 再提交。

### 2.3 和 `eval/golden/`、`eval/holdout.yaml` 怎么隔离

隔离分四层，前两层是目录与检查机制，后两层是规则。

1. **物理隔离**：新文件全部放在 `eval/bench/field-diag-v1/` 下。`eval/golden/` 里的固定回归样例按 `*.fixture.yaml` 收集（`scripts/eval_scorecard.py:50`），新包不放这个后缀；`eval/holdout.yaml` 不追加条目；`eval/test-stage.yaml`、`eval/bench/expert-qa-v1/ood/`、`eval/bench/pr-lookup-v1/` 的封存文件一律不碰。
2. **自动检查不受影响**：`eval/**` 的改动会照常触发 `holdout-integrity` 与 `eval-scorecard`（`.github/workflows/kb-checks.yml:405-487`），它们只读上述旧文件，因此保持原结果。新包自己的零 API 体检是独立 job `field-diag-l1`，不写进旧 job。
3. **机械重合检查写进新包体检**：`validate_dataset.py` 会检查新题的故障内核 id、issue 号与 `knowledge/`、`eval/samples/`、`eval/golden/`、`eval/holdout.yaml`、`eval/bench/inference-v1/manifest.json` 的重合关系。复用 `inference-v1` 的故障内核是设计决定，允许重合，但 manifest 必须显式登记来源 id 与重合情况（体例同 `inference-v1/manifest.json` 的 `upstream_kb_overlap` / `upstream_eval_overlap`）；与 `knowledge/`、`eval/golden/`、`eval/holdout.yaml` 则要求零重合，一旦未来有内核被吸收进知识库，这条检查会变红，提醒维护者换题或移出评测集。
4. **评测样本不得回流知识库**：新题只用于度量，评测反馈不写回 `knowledge/`，也不把样本导入 `eval/samples/`（同 `eval/README.md:44` 与 `docs/mechanism/interaction-replay.md:69` 的反沉淀纪律）。另外沿用 `as-of` 时间截断，保证题目时间点早于修复 PR 合入时刻（同 `eval/bench/README.md:24` 的协议）。

### 2.4 `kb-checks.yml` 具体怎么接

只加一个 job，示意如下（实施 PR 按实际脚本名落）：

```yaml
  # 受限现场诊断试点：零 API 的数据体检 + 确定性状态机冒烟 + 单元测试。
  # 触发面 = eval（试点包本体）或 code（引用的 scripts/verify_evidence.py 等逻辑）。
  field-diag-l1:
    needs: changes
    if: needs.changes.outputs.eval == 'true' || needs.changes.outputs.code == 'true'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - run: pip install pyyaml
      - run: python3 eval/bench/field-diag-v1/scripts/validate_dataset.py
      - name: 状态机与只读日志沙箱冒烟（零 API）
        run: python3 eval/bench/field-diag-v1/scripts/run_field_diag.py --mini-dev --backend mock --preflight-only
      - run: python3 -m unittest discover -s eval/bench/field-diag-v1/tests -p 'test_*.py' -v
```

为什么不改其他位置：

- workflow 级 `paths:` 已含 `eval/**`（`.github/workflows/kb-checks.yml:18,20`），`changes` job 已有 `emit eval '^eval/'`（第 160 行），新目录会被自然覆盖；`workflow-paths` job 检查粗网与细网一致（第 310-320 行），本案不新增路径组，不需要改它。
- 既有 `unit-tests` job 的触发面只有 `scripts/` 与 `tests/`（第 499 行），不会选中 `eval/bench/**/tests/` 下的测试，所以新包的测试必须放在新 job 里自己跑；这也是新 job 的 `if` 要包含 `code` 的原因之一。
- 第二层的抽样跑批要调模型，按仓内既有纪律不进 PR 强制检查（`eval/README.md:31`），先只留手动命令，不新增 workflow 文件。

## 3 验证命令：零 API 检查层（RFC 里的 `L1`）

这一层不调用任何模型 API，全部命令是 Python 3.11 加 PyYAML，和 `eval/bench/` 现有体检同一套做法（`eval/bench/README.md:36-51`）。实施 PR 交上来时，下面四条都要跑通：

```bash
# 1) 数据体检：字段完整、题目数、切片分布、as-of 时间先后、跨集零重合、脱敏扫描
python3 eval/bench/field-diag-v1/scripts/validate_dataset.py

# 2) 零 API 端到端冒烟：确定性状态机 + mock 后端 + 只读日志目录组装
python3 eval/bench/field-diag-v1/scripts/run_field_diag.py --mini-dev --backend mock --preflight-only

# 3) 单元测试：含「合成坏样本必红」自测与状态机规则测试
python3 -m unittest discover -s eval/bench/field-diag-v1/tests -p 'test_*.py' -v

# 4) 改过 workflow 时复验粗网与细网一致（仓内已有机械检查）
python3 scripts/check_workflow_paths.py
```

预期结果：

- 第 1 条打印 `DATASET PASS` 与题目数、切片分布、0 条重合、0 条时间穿越，退出码 0；任一项不满足即非零退出。
- 第 2 条打印 `PREFLIGHT_STATUS=PASS`，退出码 0；整个过程不发网络请求。
- 第 3 条打印 `OK`。其中「合成坏样本必红」是给否决规则做的自检：准备 4 份故意违规的合成样本，分别触发命令超长、引用的 `file:line` 不存在、已撤回结论再次出现、只读环境下要求重启或改配置，每条都必须被评分脚本判失败；再准备 1 份合规样本必须判通过。这样才证明一票否决真的会拦住，而不是永远通过。
- 第 4 条打印检查通过、退出码 0。

为了确认没有连带破坏旧评测，还可以在同一环境跑这三条只读检查：

```bash
python3 scripts/holdout.py --check
python3 eval/bench/inference-v1/scripts/score_objective.py check-dataset
python3 scripts/eval_scorecard.py --check
```

`eval_scorecard.py --check` 依赖当前树的索引生成物；本地先按第 4 节跑一次 `python3 scripts/rebuild_generated.py --check` 即可，CI 里由共用 action 先重建再检查。

运行第二层的手动抽样跑批（调模型，不进 CI）时，由维护者在自己的机器上执行，结果写进 `eval-reports/bench/<日期>/`，命令形如：

```bash
python3 eval/bench/field-diag-v1/scripts/run_field_diag.py \
  --split dev --backend cmd --cmd "<你的诊断智能体命令行>" \
  --out-dir eval-reports/bench/$(date +%F)/field-diag-v1-baseline
```

（具体参数名在实施时定，原则只有一条：结果目录在 gitignore 的 `eval-reports/` 下，不提交进仓。）

## 4 是否碰生成物

**本计划与试点本身不碰生成物。** 新增的 `eval/bench/field-diag-v1/` 全是手写源文件与数据，不在生成器管理的清单内。仓内由 `scripts/rebuild_generated.py` 管理的生成物共五类：`knowledge/_index*`、`triage-tree.yaml`、`references/_summary-index.yaml` 与 `references/_procedure-index*`、`references/errors/_code-gaps.yaml`、`metrics/timeline.yaml` 与 `metrics/field.yaml` 及 `metrics/entry-activity/`（清单以 `python3 scripts/rebuild_generated.py --list` 为准）。

如果后续实现连带改了 `knowledge/`、`references/`、`metrics/` 等源文件，按仓内纪律自检：

```bash
# 用法：在仓库根跑。先生成全部生成物，再执行每个生成器的覆盖与一致性检查；任一不一致即非零退出。
python3 scripts/rebuild_generated.py --check

# 只看生成物清单，不执行生成
python3 scripts/rebuild_generated.py --list
```

注意两点。第一，PR 不提交生成物，主干合入后的 `rebuild-generated` job 负责重建；手改生成物会被 `generated-guard` 拦下（依据 ADR-0012）。第二，`docs/README.md` 的文档清单区块由 `python3 scripts/build_docs_index.py` 生成，不在 `rebuild_generated.py` 清单里；如果按 2.2 把本计划登记进 `docs/_manifest.yaml`，要跑 `python3 scripts/build_docs_index.py` 并提交生成后的区块，否则 `docs-index` job 会红。

## 5 高风险点

### 5.1 与 `kb/high-risk` 的关系

`kb/high-risk` 是给需要双人签批的高风险知识变更打的标签，触发条件固定在 `docs/guide/git-workflow.md:280-286`：新建 `common/` 权威记录、新建框架命名空间、修改 `expected`、修改 `fix_on_mismatch`、修改 `compat` 区间、手动覆盖排序分数。本试点只新增 `eval/bench/` 下的评测包，不碰这六项，不落 `kb/high-risk` 标签。

两类未来风险要提前记住：

- 试点基线跑出后的第一轮改进按维护者结论四要动大日志扫描纪律，大概率会改 `skills/diagnose/` 正文。这属于方法论变更，不落 `kb/high-risk` 标签，但要走方法论类 PR 模板，并按 `docs/guide/eval.md` 的门禁分级跑对应检查；改动不应同时改评测样本，否则等于一边改量尺一边改被测对象。
- 谁都能改的量尺不算独立。`CODEOWNERS.example` 已把 `/eval/` 指向系统维护人，但该文件还是占位、分支保护未开启；在 owner 落实前，新评测包的评审强度只能如实写成「需人工确认」而非「已有人把关」。建议在开启 CODEOWNERS 时把 `eval/bench/field-diag-v1/` 的评审与封存规则一并写进去。

### 5.2 封存数据相关

以下数据已有哈希保护或被封存，本试点一律不碰；实施 PR 里要避免任何对它们的改动：

| 封存对象 | 现有保护 | 核对命令 |
|---|---|---|
| `eval/holdout.yaml`（钉住 `eval/golden/` 中一部分固定回归样例的哈希） | `holdout-integrity` job 的哈希检查；改动还须带 `holdout-change` 标签，说明依据见 `scripts/holdout.py:1-24` | `python3 scripts/holdout.py --check` |
| `eval/test-stage.yaml` 的 `sealed_sha256` | 终判样本池的哈希记录 | 随仓库检查人工核对，不纳入本试点 |
| `eval/bench/expert-qa-v1/ood/` | 清单里的 SHA-256 封存校验（`eval/bench/expert-qa-v1/scripts/validate_dataset.py:428-455`） | `python3 eval/bench/expert-qa-v1/scripts/validate_dataset.py` |
| `eval/bench/pr-lookup-v1/` 的 `ood/` | `manifest.json` 里的 `ood_seal` 封存记录 | `python3 eval/bench/pr-lookup-v1/scripts/validate_dataset.py` |

试点第一批不新增封存数据；第二批要建封存终判集时，先按 `pr-lookup-v1` 的 `ood_seal` 体例把每条样本与汇总哈希写进 `manifest.json`，再由维护者确认，公开仓不放真实客户数据（`eval/README.md:44`）。

### 5.3 评测样本回流与题面剧透

- **反沉淀是硬规则**：评测题不得导入 `knowledge/` 或 `eval/samples/`，评测结果不用于回写 case。`validate_dataset.py` 会把重合检查做成强制项，防止后来人不小心把内核题沉淀进知识库后评测随之失真。
- **题面剧透**：`inference-v1` 的 90 题里有 32 题的原始标题含剧透风险（`eval/bench/inference-v1/manifest.json` 的 `title_spoiler_risk_count`）。新包生成首轮题面时沿用 `asof_sandbox.stage_case_input` 的默认行为，不输出上游标题，并在每题发布前用关键词表扫一遍首轮题面是否出现标准根因词或修复 PR 号。

### 5.4 大日志包、隐私与仓库体积

- 几十到几百 MB 的真实日志包不进公开 git 仓库；试点只放裁剪后的几十 KB 小样例，足以测出「是否整份读进上下文」的读取纪律。
- 大日志样例在入仓前做脱敏扫描：内网 IP（`127.0.0.1`、`0.0.0.0` 除外）、客户名、域名、密钥、个人路径与业务明文都要清掉；扫描规则写进 `validate_dataset.py`，做成机械检查。
- 运行结果落 `eval-reports/`，已被 .gitignore 忽略，不提交。

### 5.5 CI 覆盖面与跨平台

- 既有 `unit-tests` 与 `unit-tests-windows` 只按 `scripts/`、`tests/` 触发，不会自动跑到新包里的测试；如果新 job 漏加，测试会静默不跑，所以 2.4 的 `field-diag-l1` job 是必需的。
- 新包测试按 `docs/spec/test-portability.md` 写成跨平台形式（不依赖 POSIX 路径与本地编码），但试点阶段只在 Linux 上跑；如需 Windows 覆盖，要在 `unit-tests-windows` 或新 job 里另行添加。

### 5.6 本计划文档合入的检查

本文件写在 `docs/plan/` 下，已在试点实现 PR 中登记进 `docs/_manifest.yaml` 的 `plan` 层，并用 `python3 scripts/build_docs_index.py` 生成 `docs/README.md` 的清单区块。若后续改名、移动或新增同类文档，需同步清单并重跑生成器，否则 `docs-index` job 会因「`docs/` 下出现未登记文档」而变红（`scripts/build_docs_index.py:22-25`）。

## 6 需要维护者决定的事

下表逐条列出需要拍板的事项与推荐选项。推荐选项之后附一句理由；没有标「已定」的都是待定。

| # | 要决定什么 | 推荐选项 | 理由 |
|---|---|---|---|
| 1 | 试点是否采用「三切片、14 题」的最小范围 | 是，先做 14 题（大日志 6、证伪 4、受限 4）；引导采集继续用旧 `eval/interaction/` | 引导采集已有旧基准覆盖，不重复投入；14 题能让三个切片各自有可读的分项 |
| 2 | 试点是否停用 LLM 客户端模拟器，改用固定模板回复与确定性状态机 | 是，模拟器推到第二批 | 省掉模拟器校准与泄露风险，也让状态机结果可重复 |
| 3 | 约束维度是否只留 2 轴：操作权限与命令形态（单条 60 字符上限） | 是；首批只留 `full` / `read_only` 与 `paste` / `short_cli` 两轴，60 字符上限固定后写进题面 | 一票否决里的「超长命令」「只读越界」都落在这两轴上，其余 3 轴第二批再补 |
| 4 | 干净对照版是否只在大日志切片做 4–6 对，其他题不逐题配对 | 是 | 题量不会翻倍，仍能给出一个可解释的噪声衰减差 |
| 5 | 首批故障内核是否只从 `inference-v1` 的 `standard`（50 题）挑，且只做 dev 题 | 是，只挑 `standard`；若以后要用 `hard_cross_repo`，需挑无 `upstream_kb_overlap` 的题并在 manifest 显式标注 | `standard` 与 `knowledge/`、既有 `eval/*` 严格零重合，公开且可核 |
| 6 | 大日志包放哪里 | 试点不放完整大日志，仓库内只放裁剪后的几十 KB 小样例；完整日志包第二批先定私有存储再挂载 | 避免仓库膨胀与脱敏风险，先验证读取纪律是否测得出差别 |
| 7 | 一票否决清单是否锁定为 4 条机械项：命令超长、引用的 `file:line` 不存在或引文对不上、已撤回结论再次出现、只读环境给出重启或改配置命令 | 是；「没先要求停机保现场」「离线手册是否完整」等只作分项指标，不参与一票否决 | 符合原则六：机器判不了的项不设强制检查 |
| 8 | 是否在 `kb-checks.yml` 新增 job `field-diag-l1`，并把第二层抽样跑批留成手动命令 | 是；暂不新增独立 workflow | 零 API 检查可以硬拦，调模型的检查不进 PR 门 |
| 9 | 是否需要一份新 ADR | 建议写一份轻量 ADR，随试点实现 PR 提交；编号按现有最大 `0015` 续编，建议 `0016`。若维护者希望先出基线再定格，可改为基线评审后再写 | 试点定位、与 `eval/interaction/` 并存、机械否决边界、封存与反沉淀规则都属于评估协议决定，按原则十一应留档并写重评条件 |
| 10 | 是否在 `docs/plan/roadmap.md` 新增一个路线图事项承接本试点（建议放可观测性，编号 `O9`） | 新增，入口条件写「维护者批准本试点计划」（按事件触发），验收写「`field-diag-l1` 通过 + 一条命令可复现基线报告」；不改动既有 `O8`（交互回放评测）行 | 路线图要求新增事项带需求、验收与入口闸门，没有闸门的事项默认不进阶段池（`docs/plan/roadmap.md:233`） |
| 11 | 若第二批保留 LLM 客户端模拟器，用什么样本量验收 | 把统计单位改成「轮次/槽位检查点」，全量机械扫描加人工抽检校准；要声称低于 5%，至少 80 个零缺陷检查点，并报告分母与 95% 区间；10–20 条只做冒烟 | 10–20 条的随机误差远大于 5% 这条线 |
| 12 | 本计划文档是否入库并登记到 `docs/_manifest.yaml` | 若采用本计划，提交前先登记本文件到 `docs/_manifest.yaml` 的 `plan` 层并运行 `python3 scripts/build_docs_index.py` | 本次按任务边界未改现有文件，直接提交会让 `docs-index` job 变红 |
| 13 | 谁负责首批 dev 题的逐题人工核对与后续封存终判集的确认 | 由维护者指定至少 1 人逐题核对 dev 题；封存终判集在第二批由维护者确认并记哈希 | issue #885 的准入第六条要求 dev 样本至少 1 位维护者确认，人不能省 |

## 7 设计原则、路线图闸门与 ADR

### 7.1 对照设计原则

| 原则（`docs/spec/design-principles.md`） | 本试点怎么满足 | 哪里要如实标注强度 |
|---|---|---|
| 一 验证先于交付（第 31-41 行） | 受限现场是只读环境，被测输出仍是建议而非执行；日志目录只读挂载 | 只读拦截是状态机模拟，不是真实环境隔离 |
| 二 不变量写进结构（第 43-53 行） | 4 条否决与重合、时间截断、引文核验全部写成确定性脚本并进零 API 检查；合成坏样本必红自测 | 语义类判断（如根因说得对不对）保持人工或评委参考分，不假装硬化 |
| 六 闸门硬度与错误代价匹配（第 91-101 行） | 机械可判的 4 项设为一票否决，需人判断的项降为分项指标；调模型的检查不做 PR 阻塞 | 不把「停机保现场」这类判断性要求做成强制检查 |
| 八 可观测先于改进（第 115-125 行） | 先跑基线再改 `skills/diagnose/`；分项指标记录轮次、读取字节数、工具调用数 | 基线样本只有 12–16 道，报告要带分母与小样本说明 |
| 九 稀缺资源显式预算（第 127-137 行） | 大日志切片直接测量读取字节数与是否整份读入，对应第一轮改进目标；大日志裁剪后入库 | 样本量、运行成本与上下文预算都按小规模起步 |
| 十 诚实退化（第 139-149 行） | 小样本不写成稳定结论；试点不使用模拟器就不写模拟器指标；不新增封存终判集就不声称有终判 | 审计覆盖率、样本量与检查强度都要写在报告里 |
| 十一 数据触发演进（第 151-161 行） | 试点由维护者拍板立项并带入口条件；第一轮改什么由基线结果决定，不按日历 | 新 ADR 要写重评条件（见 7.3） |

### 7.2 对照路线图闸门

- 现有 `docs/plan/roadmap.md` 里没有与本题直接对应的条目；最接近的是交互回放评测 `O8`（第 143 行），它的状态是首级已达成、常态化还缺 `held_out` 样本数，且与新基准定位不同，不应拿它承载本试点。
- 路线图规定新增事项必须写清所属维度、需求与验收、入口闸门，没有闸门的事项默认进「待定」而不是阶段池（第 233 行）。本试点建议按 6 表第 10 条补一个可观测性事项，入口条件用事件（维护者批准试点计划），验收用两条可运行的条件（零 API 检查通过、基线报告一条命令可复现）。
- 本试点不构成 Phase 2 入口条件的任何一部分，也不改变现有 Phase 0 / Phase 1 的闸门判断；完成后也不自动升级为仓库主门禁，是否升级另提决定。

### 7.3 是否要新 ADR

建议要：写一份轻量 ADR，随试点实现 PR 提交，不单独先写。内容包括四点决定与被否决的替代方案：一是试点定位为 `eval/bench/` 下的独立试验包，不与 `eval/golden/`、`eval/holdout.yaml` 合并，也不替代旧 `eval/interaction/`；二是一票否决只保留机械可判项，判断性条目降为分项；三是试点不用 LLM 表达层；四是对封存与反沉淀的约定（dev/封存终判隔离、哈希钉住、样本不回流知识库）。重评条件建议写两条：基线跑出并复现后重评是否进入第二轮；第二批引入封存终判集时重评封存与评审权限。决策与依据对应原则六、八、十一，符合 ADR 记录已有做法（如 ADR-0009 对评估探索策略的留档方式）。

如果维护者认为试点还不够格立 ADR，替代做法是先把这些决定写进 6 表第 10 条新增的路线图事项，等基线出分后再写 ADR；两种都可行，推荐前者，因为机械否决清单和封存规则一旦用于判断改进是否有效，就已经是评估协议层面的决定。

## 8 依据文件

调研期间读过的关键文件：

- issue #885 全文（`gh issue view 885 --repo pillumina/ascend-sleuth`）
- `CLAUDE.md`、`docs/spec/design-principles.md`、`docs/spec/writing-norms.md`、`docs/plan/roadmap.md`、`docs/plan/rollout-assessment.md`、`docs/guide/eval.md`、`docs/guide/git-workflow.md`、`docs/mechanism/interaction-replay.md`、`docs/_manifest.yaml`、`docs/glossary.yaml`、`docs/spec/terminology.md`、`docs/spec/test-portability.md`
- `docs/adr/` 全部既有 ADR（0001–0006、0008、0009、0011–0015）
- `eval/README.md`、`eval/bench/README.md`、`eval/bench/inference-v1/README.md` 与 `manifest.json`、`eval/bench/inference-v1/scripts/` 三个脚本、`eval/bench/expert-qa-v1/scripts/validate_dataset.py`、`eval/bench/pr-lookup-v1/manifest.json` 与 `scripts/validate_dataset.py`
- `eval/interaction/registry.yaml` 与样本 `2424`、`eval/holdout.yaml`、`eval/test-stage.yaml`、`scripts/eval_scorecard.py`、`scripts/holdout.py`
- `scripts/agent_adapter.py`、`scripts/interaction_replay.py`、`scripts/verify_evidence.py`、`scripts/rebuild_generated.py`、`scripts/build_docs_index.py`、`scripts/check_workflow_paths.py`、`scripts/render_review_summary.py`、`scripts/check_writing_norms.py`
- `.github/workflows/kb-checks.yml`、`CODEOWNERS.example`、`.gitignore`、`proposals/README.md`

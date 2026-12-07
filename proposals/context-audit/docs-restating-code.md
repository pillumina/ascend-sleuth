# docs/ 复述代码/生成物/YAML schema 审计（docs-restating-code）

审计对象：docs/ 中「手写本应由代码/schema/workflow 提供的可查事实」切片。权威文档不占常驻上下文，唯一病型是这类内容随代码漂移且不报错。抽查六篇：docs/guide/eval.md、scripts.md、git-workflow.md、metrics.md、docs/mechanism/evolution-mechanism.md、docs/spec/case-schema.md。

判定口径：
- **delete-point-to-source**：整段可由脚本 `--help`、schema 文件或 workflow yml 现查，复述无增益；
- **keep-as-example**：文档有教学/叙事职责（如给读者解释字段为什么这样设计），数值或清单应改成「现查命令 + 一句机制说明」，但节本身保留；
- 字数为该切片中文字符估算（含标点）。

## 明细

| 文件:行号 | 复述切片摘句 | 可现查的权威源 | 处置 | 估算字数 |
|---|---|---|---|---|
| docs/guide/scripts.md:58-69 | 环境变量表：`SLEUTH_TRACE`/`SLEUTH_DSH_BIN`/`ASCEND_SLEUTH_DEPLOYMENT` 等 13 个变量及主要读取处 | `grep -Rho 'SLEUTH_[A-Z_]*\|ASCEND_SLEUTH_[A-Z_]*' scripts/ \| sort -u` 或各脚本源码（读取处即 grep） | delete-point-to-source（保留一句「变量由 scripts/ 内 grep 现查」+ 表格删除；或降为 3 个最高频变量的示例） | ~450 |
| docs/guide/scripts.md:75 | 「没有自动测试的脚本」清单 13 个名字：`audit_skill_cost`、`auto_fetch`…`validate_rsi_replay` | `tests/` 目录引用关系现查（CI `unit-tests` 的 select_unit_tests.py 反向闭包）；或 `grep -L` 扫无对应测试的脚本 | delete-point-to-source（清单随测试新增必然漂移且不报错——清单本身就是本仓「不硬编码名单」纪律的反例） | ~150 |
| docs/guide/scripts.md:16-19 | 双角色模块清单：`index_read_cost`、`verify_references`、`score_entries`、`build_index`、`ev_board_data` 等 | `grep -l 'import ' scripts/*.py` 现查哪些入口被 import | keep-as-example（有行为指令「新代码不要再往入口写库函数」，清单可降为一例 + 现查命令） | ~200 |
| docs/guide/eval.md:72 | 「挑受影响 namespace/症状的 2-5 条，非全量 23」——golden 套件当前条数 23 硬编码 | `ls eval/golden/` 现算；且 eval.md:136 自述「数字一律现算，别在文档里写死」 | delete-point-to-source | ~30 |
| docs/guide/eval.md:150 | 「`inference 22/124` 不是逐框架覆盖」——两个硬编码数字 | `python3 scripts/eval_workload_type_coverage.py` 现算 | delete-point-to-source（保留机制解释，数字换现查命令） | ~40 |
| docs/guide/eval.md:255-266 | rank_candidates 基线行为详述：退出码三态（0/1/2）、`--top` 语义、8 类退 2 条件、`BASELINE_DEFAULT` 路径 | `python3 scripts/rank_candidates.py --help` 与脚本头注（BASELINE_DEFAULT 本身可 grep，文中已给命令） | keep-as-example（错误路径教学有价值；但 262-266 逐条罗列退 2 触发条件与脚本逐行重复，应收敛为「退 1=变差 / 退 2=不可比 + stderr 给重写命令」两句，细目指向 `--help`） | ~600 |
| docs/guide/eval.md:197-202,279 | 「候选一旦进池，两种键的 top3|≤5 分别是 5/5 与 11/12」「10 条筛漏…`sig=0` 且 `tok=0`」——一次性实测数字硬编码 | `python3 scripts/rank_candidates.py --eval` 现算（文中已给命令） | keep-as-example（结论「瓶颈在筛不在排」是叙事核心；具体数字标注「某次实测」即可，勿作当前值引用） | ~120 |
| docs/guide/git-workflow.md:322-328 | 门控映射表逐行复述 CI 命令：`eval_scorecard.py --check`、`holdout.py --check`、`eval_workload_type_coverage.py --check --require-workload-type training --require-workload-type inference`、`verify_proposals.py --check`、panel-checks 各脚本 | `.github/workflows/kb-checks.yml`（eval-scorecard 行 409、holdout 行 353、coverage 行 421、proposal-audit 行 315、panel-checks 行 564-620） | keep-as-example（表的职责是「强度标注」这一层，命令本身应只写 job 名 + 指向 yml；行 328 尤其长——把 coverage 门的所有开关语义又抄了一遍 eval.md:157-168） | ~1100 |
| docs/guide/git-workflow.md:404-411 | 预核触发与上限表：改动面 → 档位/轮数/字数（`≤6000 字符`、`≤3000 字符`、15/30 分钟等） | `python3 scripts/precheck.py policy --base origin/main`（文中 395 行自己写了这条命令，随后又抄了一份规则表） | delete-point-to-source（保留每档做什么的定性表 419-422，数值行删掉指向 policy 命令） | ~350 |
| docs/guide/git-workflow.md:248-252 | PR 模板五类名与 `pr-template` CI 校验规则（「缺首节即红」「CI 只查 `## ` 区块」） | `.github/workflows/kb-checks.yml` pr-template job 与 `.github/PULL_REQUEST_TEMPLATE/*` 本体 | keep-as-example（模板选择逻辑是流程指导；校验细节重复 CI，可压缩为一句「缺失即红，以 yml 为准」） | ~450 |
| docs/guide/git-workflow.md:79-88 | `check_minutes` 默认 30、夹到 5–720、轮询 60 秒、连续失败 3 次等数值 | `scripts/kb_sync.py` 与面板源码（`.local/settings.json` schema）现查 | keep-as-example（默认值属用户可见行为文档；但逐档默认值应集中一处而非散在散文里，且 60 秒轮询这类实现细节属代码） | ~300 |
| docs/guide/metrics.md:159-191 | 快照 schema 全字段 YAML 示例（periods 结构、12 个 metrics 键、sources 块） | `metrics/timeline.yaml` 生成物本体 + `verify_metrics.py` 的字段白名单 + `metrics_snapshot.py --kind live` 实产骨架 | keep-as-example（教学示例有职责；但示例里的数字 12/3/158/130/85/30 是旧期真实数据，会读成当前值——应换成 `xx` 占位并指 `metrics_snapshot.py`） | ~400 |
| docs/guide/metrics.md:276-278 | 闸门表复述 gates.yaml 全部 dimension 与数值：`cell_read_soft_tok`(>8000)/`cell_read_hard_tok`(>=20000) 等 | `metrics/gates.yaml`（gates 段逐条） | delete-point-to-source（数值+op 全部现查；gates.yaml 头注明写「同步 docs/guide/metrics.md 的『闸门与可解读性』节」——这正是双写点，应改为 gates.yaml 单写点、文档只讲「三面各判什么」） | ~350 |
| docs/guide/metrics.md:284-289 | 读入账四分项表的判线列（软 8000/硬 20000/不判） | `metrics/gates.yaml` gates 段 + `index_read_cost.py --json` | keep-as-example（分项「何时读」是机制解释；判线列删去指向 gates.yaml） | ~250 |
| docs/guide/metrics.md:197-203 | live 期号规则 `YYYY-Www-live-MMDD`、后缀 `-2`、豁免日 `2026-09-12` | `scripts/verify_metrics.py --check` 的实现与 `build_timeline.py` 后缀逻辑 | keep-as-example（规则解释「为什么带日期」有价值；格式串与豁免日期应指向校验器） | ~300 |
| docs/spec/case-schema.md:28-42 | 必需字段表 11 行（字段名、枚举值、校验方式） | `examples/sample-case.yaml`（canonical 示例）+ `python3 scripts/verify_case_draft.py --all` | keep-as-example（本文自定位为字段口径权威处，表格是职责所在；但「怎么判定」列逐行复述校验脚本行为，可收敛为表后一句「枚举与必填由 verify_case_draft.py --all 拦」——42 行反例段已经是这个写法） | ~500 |
| docs/spec/case-schema.md:137-143 | §5 逐 job 复述 CI 命令五条：`case-structure` 跑什么、`index-freshness` 先 rebuild 再 check、`metrics-validation` 三条命令等 | `.github/workflows/kb-checks.yml`（行 232-297） | keep-as-example（本节的真正内容是「哪些只能人审」对照；已进 CI 五条与 yml 逐条重复且无强度标注增量——可压成 job 名列表 + yml 指针，与人审清单形成对照即可） | ~350 |
| docs/mechanism/evolution-mechanism.md | （无切片）第 11 行明文声明「本文不写会过期的数字，需要时现算」并逐项给现查命令；全文未发现硬编码清单/数值/schema 复述 | — | 无需处置 | 0 |

## 小结

- 六篇合计复述字数估算约 **5900 字**（占抽查正文 ~15600 行中约 6%），集中在「与 CI 命令清单、gates 阈值、脚本行为细节」三类双写点；evolution-mechanism.md 零切片，是本仓「数字现算」纪律的正面样板。
- 最严重三篇：**docs/guide/git-workflow.md（约 2200 字）**——门控映射表逐行抄 kb-checks.yml、预核规则表抄 precheck.py policy，且同表内已给出可现查命令；**docs/guide/metrics.md（约 1300 字）**——闸门数值与快照 schema 双写（gates.yaml 头注自证这是双写点），示例还带旧期真实数字；**docs/spec/case-schema.md（约 850 字）**——CI 节与字段表逐行复述校验脚本行为（字段表本身属权威职责，扣掉后其实约 350 字超标）。
- 结构性观察：所有 delete-point-to-source 切片都违反同一条款——文件自己写着「以 yml 为准/数字现算」却仍抄了一份（git-workflow.md:332、eval.md:136、precheck 表）。修法方向一致：保留机制解释与强度标注，数值/清单/命令串换成现查命令，把双写点收敛到数据文件一侧。

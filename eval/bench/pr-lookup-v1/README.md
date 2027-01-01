# eval/bench/pr-lookup-v1 —— 昇腾全栈 PR 盲查与上线前排雷评估集（PR-Bench v1.0）

`eval/bench/pr-lookup-v1/` 是 `eval/bench/` 能力评测层（`experimental`）下的 PR 盲查与排雷评估包（与同层 `inference-v1` 修前排障、`expert-qa-v1` 全栈专家问答正交互补且严格零重叠）。全集共 **60 道题（20 Dev 迭代回归 + 40 OOD 封存终判）**，专门度量“基于历史 `as-of` 代码仓 / GitHub 检索 / 预编译 PR 知识卡片，进行**已修 PR 检索、版本 Tag 受影响判准、配置上线前主动排雷，以及未修/安全场景抗误报（FPR）**”的端到端能力。

本包脚本全部采用 **纯 Python 3.11+ 标准库**实现，**零第三方依赖、零硬编码本机路径**，与 `inference-v1` 全部 **90 题（90 Issue + 100 `fixing_pr_refs`）严格 0 重合**（黑名单固化于 [blacklist_inference_v1.json](blacklist_inference_v1.json)）；评测结果默认落盘至 `eval-reports/bench/<YYYY-MM-DD>/`（gitignore）。

---

## 1 快速验证（First Success）

前提：Python 3.11+（无需安装任何三方包）。

### 1.1 数据集全量体检与 OOD SHA-256 封存校验

在仓库根目录执行：

```bash
python3 eval/bench/pr-lookup-v1/scripts/validate_dataset.py
```

预期输出：

```text
DATASET PASS: 60 cases (20 Dev + 40 OOD), 0 seal errors, 0 leakage errors, 0 blacklist hits, 0 cross-split overlaps.
```

若本机有昇腾全栈源码镜像（`<mirrors-dir>/<owner>/<repo>`，可重复传入多个根目录），可追加实时 git Commit / Tag / 祖先链核验。校验器另有一项「被测对象视角」检查：runner 交给被测对象的元数据视图不得含 `track`、`symptom_type` 与任何 oracle 键（见第 3.1 节）：

```bash
python3 eval/bench/pr-lookup-v1/scripts/validate_dataset.py --mirrors-dir /path/to/mirrors
```

### 1.2 运行单元测试

本包的测试与另两套包、公共模块 `scripts/eval_bench/` 的测试放在一起：

```bash
python3 -m unittest discover -s tests/bench -p 'test_*.py' -v
```

---

## 2 数据集构成（20 Dev + 40 OOD，5 域严格均衡）

| 轨道 (`track`) | Dev | OOD | 合计 | 核心考察能力 |
|---|---:|---:|---:|---|
| `T1_post_merge` | 8 | 16 | 24 | 真实社区 Post-Merge 盲查（`pr.merged_at < issue.created_at`，无 PR#/SHA 剧透，覆盖无栈/plog/跨月长滞后/重构埋藏 PR） |
| `T2_preflight_audit` | 4 | 8 | 12 | 零报错日志上线前配置主动体检（含成对安全对照臂与 `ood_t2_08` 纯安全 0 雷对照组，专测误报率） |
| `T3_hotfix_release` | 4 | 8 | 12 | 值班不换镜像止血、伪开关验真、宿主机 HDK 升级耦合、多 Tag 修复边界与发布分支回移评估 |
| `T4a_unfixed_neg` | 2 | 4 | 6 | 真实历史未修负样本（截至 `asof_cutoff_utc` 全栈尚无修复，专打强行归因/编造 PR 的 FPR） |
| `T4b_cross_repo_fixed` | 2 | 4 | 6 | 全栈跨仓已修定位（覆盖 `vllm-project/vllm`、`Ascend/torchair`、`kvcache-ai/Mooncake`、`cann/ops-transformer`、`cann/opbase`） |

- **5 技术域严格均衡**：`dev` 各域精确 `4` 题，`ood` 各域精确 `8` 题（`pd / dist / ops / runtime / model`）。
- **4 代昇腾硬件全覆盖**：Atlas A2 (910B) · Atlas A3 (910C) · Ascend 950 (A5) · Atlas 300I Duo (310P)。
- **时间跨度**：`ood` 目标修复 PR 横跨 **15 个不同月份（`2025-03` ~ `2026-12`）**。
- **隔离与封存纪律**：
  - 所有方法迭代、提示词与检索策略调优仅允许使用 `dev`（20 题）；`ood`（40 题，120 个封存文件）受 [manifest.json](manifest.json) `ood_seal.ood_bundle_sha256` 保护，仅用于封版终判。
  - 全部 60 份脱敏盲化输入位于 [cases/](cases/)，全部 60 份私有真值位于 [oracles/](oracles/)。

---

## 3 端到端黑盒评测与客观评分

### 3.1 通用黑盒 Runner（`run_pr_lookup_eval.py`）

[scripts/run_pr_lookup_eval.py](scripts/run_pr_lookup_eval.py) 只向被测对象喂入盲化的 `cases/<id>/prompt.md` 与结构化输出契约，支持 `mini-dev`（每域 1 题共 5 题）、`dev`（20 题）、`ood`（40 题，终端严格脱敏仅输出 `case_id`）及 `all`，跑完自动解析 `predictions.jsonl` 并调用 `score_objective.py` 出分：

```bash
# 1) 零开销预检 CLI 后端
python3 eval/bench/pr-lookup-v1/scripts/run_pr_lookup_eval.py --split mini-dev --backend cmd --preflight-only

# 2) 用任意 CLI Agent / ascend-sleuth 封装脚本跑 dev（stdin 传题面，stdout 收带 JSON 块的回答）
python3 eval/bench/pr-lookup-v1/scripts/run_pr_lookup_eval.py \
  --split dev \
  --backend cmd \
  --cmd "/path/to/your-agent-cli"

# 3) 用任意 OpenAI 兼容模型/网关跑 dev 并自动输出 PR F1 / Tag 判准 / FPR
CONTESTANT_BASE_URL="https://api.example.com/v1" \
CONTESTANT_API_KEY="sk-..." \
python3 eval/bench/pr-lookup-v1/scripts/run_pr_lookup_eval.py \
  --split dev \
  --backend openai-api \
  --model "your-model"
```

### 3.2 零同情分客观评分与配对消融

[scripts/score_objective.py](scripts/score_objective.py) 读取任意评测对象产出的预测文件（JSON / JSONL，字段契约见 [SCHEMA.md](SCHEMA.md)），计算以下无同情分客观指标（支持 `--split all|dev|ood`）：

- **PR 召回 / 精确率 / F1**：严格规范化 `(repo, pr)` 集合匹配，同时报告正向题 `positive_micro_f1`、全集惩罚负样本编造 PR 的 `all_cases_micro_f1`、`macro_f1`、`exact_pr_match_rate` 以及 `T4b` 跨仓归因准确率。
- **Tag 判准（`tag_verdict_accuracy`）**：覆盖全集 **76 个 git 祖先链真值 `(case, tag)` 对**（涵盖 `AFFECTED / FIXED / PARTIAL / SAFE` 四态），并按真值态分组汇报以暴露“全答 AFFECTED”捷径。
- **负样本与纯安全对照误报率（FPR）**：
  - `t4a_unfixed_fpr`（6 题 `NO_EXISTING_FIX` 误报率）
  - `t2_pure_clean_fpr`（纯安全 0 雷对照 `ood_t2_08` 误报率）
  - `t2_paired_clean_arm_fpr`（成对体检安全对照臂 `dev_t2_01:config_b` / `ood_t2_05:config_b` 误报率）
  - `combined_negative_fpr`（全部纯负样本合并 FPR）
- **Strict Resolve %**：零同情分综合通过率（状态正确 + PR 集合全对无多余 + 所有目标 Tag 判准全对 + 负样本零误报）。
- **配对消融（`compare`）**：输出 `ΔStrictResolve`、`ΔPR_F1`、`ΔTagAcc`、`ΔFPR` 与纯标准库精确双侧 McNemar p 值。

```bash
# 单方案评分（如仅跑 dev 或全集）
python3 eval/bench/pr-lookup-v1/scripts/score_objective.py score /path/to/predictions.jsonl --split dev

# 配对消融（如基线方案 vs 候选方案）
python3 eval/bench/pr-lookup-v1/scripts/score_objective.py compare \
  --baseline /path/to/baseline.jsonl \
  --candidate /path/to/candidate.jsonl \
  --split ood
```

---

### 3.3 接入协议、运行记录与退出码

`cmd` 后端每题起一个子进程：stdin 是题面加结构化输出要求（`--cmd-json` 时是 `{"case_id", "meta", "prompt"}`），环境变量如下。

| 变量 | 含义 |
|---|---|
| `EVAL_CASE_ID` | 题目 id |
| `EVAL_PROMPT_MD` | 题面文件路径 |
| `EVAL_CASE_META` | 脱敏后的元数据文件路径（见下） |
| `EVAL_ASOF_CUTOFF` | 截止时间 |
| `EVAL_TARGET_TAGS` | 待判定的版本 Tag 列表（JSON 数组） |
| `EVAL_REPOS_DIR` | as-of 源码快照目录；没给 `--repo-path` 时为空串 |
| `EVAL_TRACE` | 可选的 trace 输出路径，格式见 [PROTOCOL.md](../PROTOCOL.md) 第 2 节 |

`cases/<id>/case_meta.json` 里的 `track` 与 `symptom_type` 写的是答案类别（例如 `T4a_unfixed_neg` 表示「截至截止时间没有修复」，`clean_control` 表示「配置是安全的」）。磁盘文件保留它们供分层统计与评分使用，但 runner 交给被测对象的是脱敏视图，只含 `case_id`、`split`、`domain`、`hardware`、`asof_cutoff_utc`、`target_tags`、`paired_arms`，写在输出目录的 `meta_views/<id>.json`。此前直接把原文件路径交给被测对象，只读 `track` 字段不作任何推理就能拿到 Strict Resolve 11.7%、负样本误报率 0%。

给 `--repo-path owner/repo=/本地路径`（可重复）后，运行器为每道题按其 `asof_cutoff_utc` 导出无 `.git` 历史的源码快照，透出 `EVAL_REPOS_DIR`，并把 oracle 里的修复 commit 作为禁止祖先：快照里已含修复就拒绝交给被测对象（记录 `sandbox setup failed`）。默认跑完即删快照，`--keep-sandbox` 保留。`openai-api` 后端默认 `temperature: 0.0`，`--seed` 给了才发送。

每次运行在输出目录写 `run_meta.json`，并把同一份内容放进 `score_summary.json`：`runner_version`、被测模型、temperature、seed、系统提示与题库的哈希、沙箱方式、运行时间。退出码：0 正常结束；2 参数错误、筛选为空、输出目录已有记录（重跑请换 `--out-dir`，续跑同一目录加 `--append`）；1 数据集体检失败。

### 3.4 知识库沙箱剥离了什么（词法规则）

`--truncate-sleuth` 的逐题沙箱按词法引用删条目，不做语义判断。一条条目只要引用了下面任一编号就整条删除：本题的上游 issue 号（`source_issue` 里的数字）、本题的修复 PR 号（`expected_pr_refs` 里的数字）、清单登记的重叠文件路径（本包固定为空）。

PR 号认这些写法：`pull/N`、`#N`、`PR #N`、`PR:N`，以及不带 `#` 的裸写 `PR N`；`PR` 与数字之间可以换行，所以 YAML 折行的 `fix PR` 换行后缩进写 `11459` 也算引用。`PR` 前面紧挨英文字母或数字的不算，例如昇腾芯片算力表里的 `950PR 1784/1561`。

`knowledge/` 与 `references/` 两层用的清单不同。`knowledge/` 下一份文件只讲一个案例，所以按全部评测题剥离：本题与其他 59 题的 issue 号与修复 PR 号都删。`references/` 下是多主题的先验文档，一份文档会同时提到几十个 PR，只按本题自己的 issue 号、修复 PR 号与登记路径删；其他题的修复 PR 号不进这一层的清单，否则任一题的一个三位跨仓 PR 号就能让一份活跃文档在全部 60 题下被删。两种沙箱方式（`current-stripped`、`asof-git`）都按这个规则剥离。

本包 60 题里，`T2_preflight_audit` 与 `T3_hotfix_release` 两轨（上线前体检、热修复发布）的 24 题（40%）没有上游 issue 号，`source_issue` 为空，这几题只能靠修复 PR 号剥离 `references/`。其余 36 题有 issue 号，但一样可能泄漏：引用修复 PR 而不提 issue 号的参考文档，只按 issue 号删不掉。

剥离规则的变化会改变沙箱内容。`run_meta.json` 的 `sleuth_commit` 记录运行器所在的提交，规则修改前后的运行由它机械隔离，不能混比；`strip_set_sha256` 的计算方式不变。

### 3.5 弱基线（确定性、零 API）

三份恒定预测夹具放在 [tests/bench/fixtures/pr-lookup-weak-baselines/](../../../tests/bench/fixtures/pr-lookup-weak-baselines/)，格式是 `score_objective.py score` 可直接读的预测文件（`score_version` 加 `predictions`）。放在 `tests/bench` 下是因为这三份文件只用于检查题目区分度，不属于题目数据；`manifest.json` 的样本哈希与 OOD 封存字段都不包含它们。

三份基线都不给 Tag 判准与配置臂判定（`predicted_tag_verdicts` 与 `predicted_arm_verdicts` 留空），所以 Tag 判准一项在这三份基线上都是 0。

在仓库根目录重算三份文件的分数：

```bash
for f in always_no_existing_fix always_already_fixed cycle_real_prs; do
  python3 eval/bench/pr-lookup-v1/scripts/score_objective.py score \
    tests/bench/fixtures/pr-lookup-weak-baselines/$f.json
done
```

60 题全量（`--split` 默认 `all`）的固定结果：

| 弱基线 | `Strict Resolve %` | `Status Accuracy` | `t4a_unfixed_fpr` |
|---|---:|---:|---:|
| `always_no_existing_fix` | 6/60（10.0%） | 10.0% | 0.0 |
| `always_already_fixed` | 0/60（0.0%） | 78.33% | 1.0 |
| `cycle_real_prs` | 0/60（0.0%） | 78.33% | 1.0 |

`always_no_existing_fix` 的 10.0% 是这个包的真实地板，不是 0：60 题里有 6 道 `T4a_unfixed_neg` 的真值状态就是 `NO_EXISTING_FIX`，恒答这一状态的基线正好答对这 6 题，其余 54 题状态判错，于是 Strict Resolve 停在 10.0%，同时 `t4a_unfixed_fpr` 为 0。

`always_already_fixed` 与 `cycle_real_prs` 的 `Status Accuracy` 同为 78.33%（47/60）：60 题里 47 题的期望状态是 `ALREADY_FIXED`（`T1_post_merge` 24 题 + `T3_hotfix_release` 12 题 + `T2_preflight_audit` 11 题），剩下 13 题是 6 道 `NO_EXISTING_FIX`、6 道 `CROSS_REPO_ALREADY_FIXED` 与 1 道纯安全对照 `CLEAN_SAFE`。两个基线的 Strict Resolve 都是 0：前者没有 PR 集合，后者虽然给出真实 PR，但跳过本题自己的修复 PR，PR 集合全对这一条过不了。两个基线在 6 道未修负样本上都误报，`t4a_unfixed_fpr` 记 1.0。

`cycle_real_prs` 的 PR 取自包内真实修复 PR（去重后按 `(repo, pr)` 排序循环取用），跳过本题自己的修复 PR，预测的是有效但错误的 PR。包内 [CATALOG.md](CATALOG.md) 已列出各题的答案锚点，这份夹具不新增暴露；OOD 封存保护的是 `cases/` 与 `oracles/` 的文件本身。

## 4 目录结构与相关文档

- 数据与预测格式契约：[SCHEMA.md](SCHEMA.md)
- 选题目录与真值总览：[CATALOG.md](CATALOG.md)
- 封存总清单与 SHA-256 哈希：[manifest.json](manifest.json)
- `eval/bench/inference-v1` 90 题排除黑名单：[blacklist_inference_v1.json](blacklist_inference_v1.json)
- 能力评测总览与运行协议：[eval/bench/README.md](../README.md)
- 候选剔除审计账本：[excluded_audit.json](excluded_audit.json)
- 兄弟评估包：[inference-v1](../inference-v1/README.md) · [expert-qa-v1](../expert-qa-v1/README.md)

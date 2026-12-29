---
name: issue-ingest
description: >
  从外部 issue 源（GitHub 等）批量导入案例知识：用户说「把这批 issue 沉淀成 case /
  导入某仓的 issue」时用。拉取、过滤、评估后走 to-postmortem 产 case 草稿进 inbox 待审。
  GitHub 源需要 gh CLI 已登录；GitCode 源需要 gitcode/gc CLI 已登录（或环境 token）。
---

# Issue Ingest

从上游仓库的 closed issue 批量沉淀 case。适合：团队想吸收某框架（vllm-ascend / vllm / mindspeed-llm…）的 issue 里的排障知识，而不想逐条手工翻 issue。

**自动化边界（拉取→沉淀全自动；升格分场景）**：本 skill 自动完成"拉取 → 过滤 → 评估 → 沉淀草稿 → 标记已导入"，产出 `status: draft` 的 case 草稿进 `postmortems/inbox/`——**不进诊断上下文**。升格分两种：
- **默认（人工审后转正）**：维护者批量审 inbox（knowledge-groom 例行维护）后转正——知识生效点（draft → active）是人；
- **自动化升格（owner 预授权源）**：本 skill 即 owner 配置的持续管道，其产出的草稿 verification 链完整（upstream-fix-merged 等外部验证）+ pre-triage 判别完成——**可直接调 knowledge-groom 升格入库提 PR**，不等例行维护（同 2026-W36 round2 全自动轮 22 case 先例；groom SKILL「触发场景区分」）。逐条人审不是自动化源的必经环节。

## 前置环境（不满足先处理，不跳过）

1. **gh CLI**：`gh --version` 检查；未安装 → 提示用户安装（`curl -fsSL https://cli.github.com/ | sh` 或包管理），装完重查；
2. **gh 登录**：`gh auth status` 检查；未登录 → 引导用户 `gh auth login`（选 GitHub.com → HTTPS → **Login with a web browser**，用户浏览器完成授权）——不要替用户输入凭据，等 auth status 通过；
3. **GitCode 源**：装 GitCode CLI（`npx -y atomgit-cli@latest install`）并登录（`gitcode auth login --web`，浏览器建 token 后在终端粘贴；也可用 `GITCODE_TOKEN` / `GC_TOKEN` 环境变量，优先级高于本地登录态）。未就绪时 `fetch_issues.py --host gitcode` 会直接报错并给修法，不回落到网页。GitCode 的缓存字段与 GitHub 一致：`number`（转整数）/`title`/`comments`/`closed_at`（取 `finished_at`）/`labels`（取 name）；没有 `state_reason`，filter 按未解析处理（只影响排序，不影响硬过滤）。

## 输入方式（按需交互：给得越全，问得越少）

```
/issue-ingest --repo vllm-project/vllm-ascend --labels triaged [--since <ISO时间>] [--min-comments 3] [--limit 20] [--mode auto|confirm]
/issue-ingest --repo vllm-project/vllm-ascend --issues 2767,3444,8359   # 只评估指定编号
/issue-ingest --host gitcode --repo cann/ops-nn --labels bug-report
/issue-ingest vllm-ascend                        # 半明确：调查后给建议
/issue-ingest "我想导入些昇腾训练框架的 issue"    # 不明确：引导问框架，再走半明确
```

| 用户给到什么 | agent 行为 |
|---|---|
| 完整参数（`--repo --labels ...`）| 直接执行（不打扰）|
| 半明确（框架名或仓库）| 查 `ingest-state.json` 该源有无 config → 有则复用（显示给用户，可改）；无则**调查 + 建议 + 确认**（见步骤 0）|
| 不明确 | 引导问框架 → 走半明确路径 |

- `--repo`：上游仓库（必填；半明确时 agent 从框架名映射，映射不了就问）
- `--labels`：issue 池（可覆盖 config / 映射表；默认按下表）
- `--issues`：只取指定编号（逗号分隔），与 `--labels` / `--since` 互斥，`--state` 对它不起作用。用于「人已经挑好这批」的场景（迁移外部 skill、回访已知问题）；输出仍是同一份精简缓存，后续 `issue_filter.py` 加 `--no-cursor` 照常排除已处理编号
- `--since`：增量游标（从 `ingest-state.json` 的 `last_fetch_oldest_closed` 续拉，或用户指定）
- `--min-comments`：最少评论数（默认 3，有排查过程的信号）
- `--limit`：候选上限（默认 20）
- `--mode`：`auto`（默认，批量自动评估沉淀）| `confirm`（候选列表给用户过目后再评估）

## 源配置固化（ingest-state.json 的 sources.<source>.config）

**交互中确认过的配置固化下来，同一仓库下次不再问同样的问题**——与 case/先验沉淀同一哲学。

- **生命周期**：首次导入某仓库 → 调查（label 体系/规模）→ 给建议 → 用户确认 → **写入 `config`**（labels / min_comments / limit / strategy 说明）；再次导入同仓库 → 读 `config` 直接执行（显示配置，用户可改）；用户改参数 → 覆盖 `config`
- **config 位置**：`ingest-state.json` → `sources.<source>.config`（与 processed/游标同处）
- **更新**：仓库 label 体系演进或策略变化 → 用户主动改参数时覆盖；无需显式清理

## 框架 label 映射（初始猜测；半明确路径先查 config，无 config 再调查确认）

| 框架 | 主池 | 说明 |
|---|---|---|
| vllm-ascend | `triaged` | 维护者确认过，信噪比最高；不够再扩 `bug` |
| vllm（上游）| `bug` | 无 triaged 体系时用 bug |
| 其他框架 | 调查后确认 | 先 `gh api repos/<repo>/labels` 看实际 label 体系再定，**不猜** |

## 流程

### 0. 配置（仅半明确/不明确路径；有 config 或无参数冲突时跳过）

```bash
# 查实际 label 体系（零 token）
gh api repos/<repo>/labels --jq '.[].name'
# 数候选池规模（可选，按 label 逐个数）
gh api "search/issues?q=repo:<repo>+is:issue+is:closed+label:<候选label>&per_page=1" --jq '.total_count'
```

给用户建议（主池 label、min_comments、limit、预计候选数），用户确认或调整 → **写入 `config`**；用户给了完整参数 → 跳过本步，直接执行（并把参数记入 config 供下次复用）。

### 1. 拉取（只拉元数据，不进 context）

```bash
python3 scripts/fetch_issues.py --repo <repo> --state closed --labels <labels> \
  [--since <游标>] --output /tmp/issues-<repo>.json
# 或：只取指定编号（GitHub 源的 PR 编号会被跳过并打印）
python3 scripts/fetch_issues.py --repo <repo> --issues 2767,3444,8359 --output /tmp/picked.json
# 按编号取时，下一步过滤加 --no-cursor（手挑编号不写池游标）
python3 scripts/issue_filter.py --cached /tmp/picked.json --state ingest-state.json \
  --source "github/<repo>" --no-cursor
```

只拉元数据（不含 body）。输出重定向文件，不进 context。编号不存在时直接报错，不静默少一条；GitCode 的合并请求编号走 issues 端点会 404，报错会提示核对编号。

`--no-cursor` 的理由：一小组指定编号的 `closed_at` 不代表池的时间边界，写进增量/补拉游标（`last_fetch_*`）会把它们挪坏。

### 2. 硬过滤 + 启发式排序（0 token）

```bash
python3 scripts/issue_filter.py --cached /tmp/issues-<repo>.json \
  --state ingest-state.json --source "github/<repo>" \
  [--labels <labels>] [--min-comments 3] [--limit 20] [--report /tmp/candidates.json]
```

已处理编号排除（幂等）、label 池、评论数、标题规则；候选按 label 优先级（triaged>bug）/ 已解决 / 评论数排序。读候选列表。

**增量缓存同样走本步统一过滤**——`--since` 拉出的新缓存也过 `issue_filter.py`（标题规则/评论数/已处理排除都要应用），**勿直接读增量文件跳过过滤**（增量里的 `[Doc]`/`[Feature]` 等标题规则条目会被滤掉，直接读会混进评估）。

### 3. 评估（~1-2K token/条，只花在候选上）

对候选逐条：`gh api repos/<repo>/issues/<n>` 取 **body + 评论**（issue 的 body 多为环境信息+现象，**根因和 fix 通常沉淀在评论里**——至少读最后 2-3 条评论，结论常在尾部；body 只读现象段落），判断：
- **可否沉淀**：症状→根因→fix 是否走通（根因有定论、fix 有方向即可，不必等社区验证）、是否昇腾相关、是否与现有 case 重复（对照 `knowledge/` 与 `postmortems/`）；
- 评论数多的不等于可沉淀（可能多问题未定论）——以"根因是否定论 + fix 是否明确"为判据，不只看评论热度；
- **fix 指向 PR 时，核对那个 PR 是否真的动了所述代码位**（零 token：`gh pr view <n> --json title,files`；要看具体行就 `gh api repos/<repo>/pulls/<n>/files` 看 patch）。关单评论里的"#NNNNN fix it"**不等于**该 PR 就是所述修复——先例：VLLM-ASC-12957 被记成"PR #14269 加了流同步"，而该 PR 实为删除 `batch_matmul_transpose` 算子，照 case 给用户的"升级到含 #14269 的版本"是**空路**。核对不上就写成待确认（草案 `fix_type: pending-investigation` + 注明"上游自述 PR 与所述修复不符"），不要记成既定修复；
- **版本号认准维度**：issue 里的 `VLLM_VERSION` 是 **vLLM** 的版本，镜像 tag（如 `quay.io/ascend/vllm-ascend:glm5.2-a3`）也不是 vllm-ascend 的版本号。写 `compat.ranges` 必须用 vllm-ascend 自身版本（`pip show vllm-ascend` 级别的事实）；取不到就留空或标注待补，**不要拿 vLLM 版本凑**——先例：VLLM-ASC-12461 的版本范围一度按现场的 `VLLM_VERSION=0.21.0` 误判；
- 不可沉淀（feature/讨论/无结论）→ 跳过，但记录到 `ingest-state.json` 的 `processed`（`--mark-imported` 一并标记，防反复评估）。

`--mode confirm`：先展示候选列表（编号/标题/评论数）给用户确认取舍，再评估。

### 4. 沉淀 + 同步 pre-triage（~3-5K token/条，产资产）

评估通过的 → 走 `/to-postmortem` 逐条提炼（症状/根因/fix/命名空间建议），产出 case 草稿 + postmortem 进 `postmortems/inbox/`。批量时逐条执行，不合并多 issue 为一条 case。

**产出时同步 pre-triage**（省去提交时重复判断）：用**命中 (namespace × category) 的读侧视图** `knowledge/_index/<ns>__<category>.list`（一行一条 case；category 未定回退 `<ns>.list`；已知 namespace 时不读全库总表）按 symptoms/tags 定位现有 case 候选，再全量读候选本体比对 root_cause 与 fix，给 `new_pattern` / `variant_of:<case-id>` / `covered_by:<case-id>` + 证据（简要），写入 draft 头注释（如 `# pre-triage: variant_of VLLM-ASC-XXXX（同算子×同网络，增量=维护者确认升级修复）`）。groom 复核该标签而非重判。

### 5. 标记已导入（幂等收尾）

```bash
python3 scripts/issue_filter.py --state ingest-state.json \
  --source "github/<repo>" --mark-imported <n1,n2,...>
```

把本次处理过的编号（含评估跳过与已沉淀）追加 `processed`——下次拉取不重导。评估跳过的不反复评估。

### 6. 说明哪些问题整理成了草稿

有写入失败时，先报实际写成的草稿数、失败数和如何重试，不能把评估通过数当成写入数。再交代拉取了多少条、多少条值得细看、评估通过几条、实际写出几份草稿。说明主要跳过原因。用 `python3 scripts/shared_dir.py inbox` 找到共享目录，给出实际路径。说明维护者会用 `/knowledge-groom` 批量审核，审核通过才会入库。

另报 `ingest-state.json` 已标记的条数，提醒其中包含跳过的编号。比如「看了 12 条问题，其中 3 条有足够的排查证据，已整理成草稿。其余 9 条这次跳过。12 条都已记录，下次不会重复导入。」只有实际写入状态文件后才能这样说。

### 7. 收尾 evolve-check（伴随演进评估，默认执行）

**先落执行记录**（evolve-check 读它作现场，不靠 agent 记忆）：
`python3 scripts/log_skill_exec.py --skill issue-ingest --products "<本轮产出 case id(submitted),...>" --reason "<一句话：拉取 N/评估 K/沉淀 M>" --source issue-ingest --tokens <估算>`

沉淀完成、出最终报告前，执行一次伴随演进评估（`read skills/evolve-check/SKILL.md`
遵循；**先按它的第 0 步读部署角色**），对照它的触发条件表看本轮现场：新 issue
类型 / 新错误码无覆盖、拉取与评估环节有重复手动动作，命中就记信号。同族归纳缺口由 `knowledge-groom` 每轮扫，不记。
**归纳 reference 只在 case 已升格入库后做**——本管道直接
升格的批次可当轮做；落在 inbox 等例行维护的由 `knowledge-groom` 的 R8 执行
（`sources[].cases` 不得引用未升格的草稿 id，CI 会红）。
按 `evolve-check` 的收尾说明把检查结果并入答复。

## 与既有 skill 的关系

- **to-postmortem**：issue 提炼复用其沉淀逻辑（本 skill 只做"外部源的预过滤与编排"，不重复提炼）；
- **knowledge-groom**：inbox 批量审、转正、索引重建在 groom 轮；
- **诊断**（diagnose）：沉淀的 case 转正后进入二级 case 层（Tier 2），下次诊断命中。

## 幂等与可重复

- `ingest-state.json`：`processed`（已处理编号，硬排除）+ `last_fetch_*_closed`（游标）+ `config`（用户确认过的源配置）——重复运行不重导、不重评估、不重问配置；
- 拉取无状态、过滤纯本地——管道可重复执行，结果稳定。

## 为什么需要专门入口

工程师不会为了"把 issue 翻一遍"写 postmortem；但上游 issue 里躺着大量已验证的排障知识（triaged = 维护者确认过）。专门的批量入口把门槛降到一条命令：拉取、过滤、评估、沉淀全自动，人只审转正。

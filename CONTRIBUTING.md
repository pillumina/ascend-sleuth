# 贡献指南

这份指南回答三件事：改动走哪条路、提交前自查什么、PR 正文怎么写评审才读得快。
细则不在这里重复：分支、门控与合入见 [docs/guide/git-workflow.md](docs/guide/git-workflow.md)；
词句规范见 [docs/spec/writing-norms.md](docs/spec/writing-norms.md) 与 [docs/spec/terminology.md](docs/spec/terminology.md)。

## 1 改动怎么走

1. 从最新 `main` 开 `kb/<用途>` 分支，改动以 PR 合入 `main`，不直推。
2. 多人或多个会话并发时，各自用独立 worktree（做法见 git-workflow 的「多 agent 并行」一节）。
3. 命中 [.github/CODEOWNERS](.github/CODEOWNERS) 路径的 PR 由对应 owner 审批；改 `expected`、
   `compat` 区间、`knowledge/common/` 权威记录这类高风险内容时，给 PR 打 `kb/high-risk`
   标签走双签（高风险清单见 git-workflow 的「高风险双签」一节）。
4. 知识内容（`knowledge/`、`postmortems/`）入库前脱敏：日志片段去掉内网 IP、密钥、token、
   客户名，集群拓扑泛化到诊断所需的最小粒度。

## 2 提交前自查

逐条命令以 [.github/workflows/kb-checks.yml](.github/workflows/kb-checks.yml) 与
[.github/workflows/pr-template.yml](.github/workflows/pr-template.yml) 的 `run:` 为准，这里不抄一份。最少跑的两条：

```bash
python3 scripts/rebuild_generated.py --check   # 生成物能从源完整重建（有自动重建 job 的部署）
python3 -m unittest discover tests             # 单元测试
```

PR 正文在本地先过一遍校验（CI 每个 PR 都会跑）：

```bash
python3 scripts/verify_pr_body.py < 拟提交正文.md                 # 模板结构 + 本机路径拦截
python3 scripts/verify_pr_body.py --strict-style < 拟提交正文.md  # 禁用词警告也按未通过处理
```

正文从 stdin 传入；不带管道直接运行脚本时，它会对 5 份模板与正反例跑一遍内置自检。

## 3 单个 PR 多大合适

净改动尽量控制在 300–400 行内。机械搬运、格式化与逻辑变化拆成不同的 PR，评审就能把
「没改坏别的东西」和「逻辑改对了」分开判。超过这个规模时，在 PR 的审阅导读里点名
哪几个文件承载逻辑变化，其余按机械搬运处理。

## 4 选哪套 PR 模板

`.github/PULL_REQUEST_TEMPLATE/` 下按变更对象分五类（创建 PR 时选择，或用 `?template=<文件名>` 直链）：

| 模板 | 什么时候用 |
|---|---|
| knowledge_intake.md | 新 case 升格、postmortem 转正，新知识进库 |
| knowledge_modification.md | 改已有 case 的 `expected`、`compat`、`severity` 等关键字段，或合并 case |
| reference.md | `references/` 词条的导入、遗留 draft 转正或修订 |
| methodology.md | 改 `skills/`、`scripts/`、`docs/`、`eval/` 等框架本身 |
| structure.md | triage-tree 分支增改、namespace 拆分或新建、平台目录调整 |

模板的必含区块由 CI 校验（`pr-template`，每个 PR 都跑）。知识类模板的「审核简报」节用
`python3 scripts/groom_brief.py` 按提交差异生成，核对脱敏后再填。

## 5 PR 正文怎么写，评审第一屏就能判

评审通常先读第一屏，再决定要不要展开。第一屏回答四件事：

1. 解决什么问题：一句写清现象与后果；动机放「背景与动机」节，不写「为了优化」。
2. 怎么看改前 / 改后：按改动类型选一种写法——
   - 行为或命令变化：三列短表（改动 / 改前 / 改后），一行一条；
   - 性能或成本：同一条件下的数字表，写明测量条件；
   - 界面改动：前后各一张截图；
   - 纯内部重构：第一行写明「外部行为与输出零变化」，再列等价性依据。
3. 重点审哪几个文件：点名 1–2 个承载逻辑变化的文件；纯测试或机械搬运的部分一行带过；
   明确列出这次没改什么（尤其没碰的高风险路径），评审不用猜。
4. 隐式取舍与回退：这次默认了什么、付出什么代价；出问题时 revert 本 PR 能否恢复，
   还是要额外步骤。

其余约定：测试结果第一屏只写一行；超过 15 行的验证输出放进 `<details>` 折叠；
不逐文件复述 diff；正文不出现仓库外的本机路径（校验脚本会拦截）；不逐条抄 CI 已经判过的检查结果。

不确定改动归属、或拿不准要不要提 PR 时，先开 issue 讨论。

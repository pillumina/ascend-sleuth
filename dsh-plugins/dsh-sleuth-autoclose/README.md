# dsh-sleuth-autoclose

## 自动沉淀

默认关闭。在知识库设置里先保存 GitHub 提交目标。到「自动沉淀」页核对仓库、目标分支、账号和模型服务，点击「开启并授权提 PR」。首次包括历史闭环记录。以后每周运行一次，DSH 关闭期间错过的任务在下次启动时补跑。

1. 插件运行 `groom_sweep.py --apply --fetch --json`，同步已登记的 PR 并收尾。
2. `sediment_auto.py --json` 有待整理记录时，插件通过 DSH 的 `agents.create` 启动独立会话。只开放本批材料读取、草稿写入和本地评估工具。没有新材料时跳过模型，仍查 `--ready --json` 清单。
3. `sediment_publish.py` 在目标分支上用临时 Git 索引生成提交，复用 `groom_recheck` 检查来源、增量和风险。每周至多一个 PR，新增和更新分开，先取一种动作的最多 15 项。仅复盘留在本地。需要补路由或新建目录的草稿留给人工处理。
4. 推送到本人新建的 `kb/<账号>/sediment-*` 分支，创建 PR 后登记到原 PR 记录。高风险 PR 标为 `kb/high-risk`，仍须双签。后台不会再推送到原分支、改 PR 或合入。检测凭据和内网地址不能替代审核时对客户信息的复核。

自动发布支持已明确保存的 github.com 同仓目标，要求 GitHub CLI 账号有推送权限。推送和创建 PR 前会重新检查授权、仓库和账号。变更后需要重新开启。关闭开关不撤回已发送的请求。

上次操作中断时，插件用共享 inbox 的 `.groom/weekly-attempt.json` 核对原提交，优先补录已创建的 PR。遇到原分支或 PR 已被修改时停止，交由本人核对。

## 仅自动收尾

旧版授权只收尾，不自动提 PR。也可以在「自动沉淀」页展开「仅自动收尾」，单独按原间隔运行。新装第一轮只预览，面板显示可执行、待核对与失败数量，以及每项 `status` / `reason` / `submission_id`，点
「确认并执行」后下一次才带 `--apply`。预览不会移动草稿或清理评估。已经有 `lastRun` 的老状态
按已确认迁移，不会升级后突然只出预览。

## 前置

- 解释器要有 PyYAML：`python -c "import yaml"` 能通过。插件探测解释器时会同时校验它。
- GitHub 状态查询走 `gh`：先 `gh auth login`，或让 DSH 进程环境里有 `GH_TOKEN`。

## 装

本插件是独立 bundle，装它才会插入它的插件行。面板包提供「自动沉淀」页。

### 默认安装

1. `node scripts/panel_install.js --all` 一次装六个包，含本插件。
2. 走插件页时粘贴本目录的绝对路径 `<仓库>/dsh-plugins/dsh-sleuth-autoclose`。
3. 界面提示需要重启时，完全退出 DSH 再打开。按需开启「自动沉淀」或「仅自动收尾」。只有后者在首次运行时先预览。

### 单独换装（开发）

下面两条在单独换装或调试时用：

```
plugin_manager install_bundle(target: '<本目录绝对路径>')
```

或：

```
<安装目录>/runtime/cli/bin/dsh plugin --profile <profile> add "<本目录绝对路径>"
```

`dsh plugin add` 只把包装进 profile 依赖，不会登记成 bundle；只走这条路时，还要在
profile 的 `dsh.profile.bundles` 里补 `dsh-sleuth-autoclose`，否则 DSH 启动时不会加载它。
`plugin_manager install_bundle` 会同时完成依赖与 bundle 登记。

装完重启 DSH 生效。

卸：

```
plugin_manager remove_bundle(target: 'dsh-sleuth-autoclose')
```

卸载后重启 DSH；插件的 `ctx.effect` 清理函数会停掉定时器与 30 秒配置轮询。

## 自动发现

| 项 | 规则 |
|---|---|
| 检出 | 依次看：当前会话的 `cwd`、插件自身所在检出（link 安装时就是仓库）、进程 `cwd`；每个候选先用 `git rev-parse --git-common-dir` 归到主检出，再找 `scripts/groom_sweep.py` |
| 解释器 | 依次探测 `python3`、`python`、`py -3`，只选能 `import yaml` 且版本为 3.x 的；宿主能跑但沙箱里跑不起来的候选会被跳过 |

启动时没找到检出的，30 秒后再找一次；用户打开一个检出后不需要重启 DSH。

## 配

`cordis.patch.yml` 的 `config`（一般不用改）：

| 字段 | 默认 | 含义 |
|---|---|---|
| `enabled` | `false` | 只开启自动收尾，不能授予发布权限 |
| `repo` | 空 | 可选覆盖：主检出绝对路径；空值走自动发现 |
| `intervalMinutes` | `1440` | 间隔（分钟），最小 1；面板保存的也是这个字段 |
| `intervalHours` | 无 | 旧字段，仍兼容；`intervalMinutes` 优先 |
| `python` | 空 | 可选覆盖：解释器命令；空值自动探测 |
| `runOnStart` | `true` | 仅自动收尾时是否在启动后立即运行。自动沉淀只在到期时补跑 |

改配置后重启 DSH 生效。面板里的「查询间隔」写到主检出
`postmortems/inbox/.groom/autoclose-config.json`，最多 30 秒被插件读到，不需要重启。

## 行为

- 每次运行调 `groom_sweep --repo <检出> --apply --fetch --source plugin --json`。
- `lastResultSummary` 分别统计 `completed` / `ready` / `pending` / `failed`，`lastResults` 保存逐稿 `draft` / `status` / `reason` / `merge` / `submission_id`。部分成功时摘要会同时显示已完成、待核对和失败数量，`lastFailure` 继续保留第一处失败供旧面板读取。
- 新契约的 `results` 与 `draft_results` 都是逐稿列表；旧的按 PR 分组 payload 仍可读取，不会把同组多份草稿猜成各自成功。没有 `sweep-log` 的失败（记录文件锁、Python、shell）由面板用状态文件兜底。
- shell 的权限档位取发现检出所用会话的档位（与面板的 `readPolicy(session)` 一致）：会话是完全权限就不走沙箱，工作区写档位下受沙箱限制；没有会话时退回部署默认。插件不硬编码 workspace-write。工作区写时写边界落在主检出上，部署默认根不覆盖检出时也能写 `.groom`。
- 结果由 sweep 自己写 `.groom/sweep-log.jsonl`；插件另写运行状态
  `.groom/autoclose-state.json`，面板读这两份。
- 连续失败 3 次自动暂停（`paused`），避免每天刷同一错误；恢复用 `resume` 或配置
  `resume: true`。
- 找不到检出或 Python 不算失败，状态里写原因；检出每 30 秒重找一次，解释器探测失败后逐次退避（最长 5 分钟）再试，发现后补跑。
- 有 `note`（如「无事可做」）时照常返回成功。

## 恢复暂停

连续失败 3 次会暂停，`paused: true` 写进状态文件
`postmortems/inbox/.groom/autoclose-state.json`。恢复方式：

- 面板「自动沉淀」的「恢复调度」写 `resume: true`，插件 30 秒内读到后清零暂停与失败计数，并按当前授权运行一次。
- 面板的「立即运行一次」：写 `runNow: true`，只强制跑这一轮，不改暂停状态，也不清零连续失败计数；清零走恢复调度；
- 配置里加 `resume: true` 并重启：启动时做同样的事；
- 调用插件返回的 `resume()`：同样清零并写回状态文件。

恢复和立即运行只生效一次。自动沉淀开启时，「仅运行一次收尾」不会额外启动整理或发布。

## 边界

- DSH 关闭时不跑；需要 7×24 得用系统计划任务，不在本插件范围。
- 原有 `enabled` 和首跑确认只授权收尾，周任务还要有面板保存的 `weekly` 授权。
- 不注册 tab、不 import Copilot、不改其他面板；面板读的是 sweep-log 与状态文件。
- 手动兜底始终在：Copilot 的「已合入 · 待收尾」指令与 groom 开场照旧。

## 自测

```
node test/host-smoke.mjs
```

# dsh-sleuth-autoclose

在 DSH 打开「Ascend Sleuth → 自动沉淀」。三个开关默认关闭，可以单独开启。

| 场景 | 操作 |
|---|---|
| 已有报告，还在等现场反馈 | 点「立即打包」或开启「每日自动打包」。只在本机生成 ZIP，不上传、不调用模型、不查 PR |
| 问题已解决，要写复盘 | 核对模型后点「立即沉淀」或开启「自动沉淀」。在 Copilot 的「沉淀」队列审核草稿 |
| 草稿已提交，等 PR 合入 | 开启「自动收尾」。首次先核对预览，再点「确认并执行」 |

按[安装说明](../README.md)一起更新 `dsh-sleuth-panels` 和 `dsh-sleuth-autoclose`，完全退出再重启 DSH。链接安装时，两个包应指向同一个检出。升级保留原收尾设置，不会自动开启打包。旧版周任务的 `weekly` 授权不用于收尾。

<details>
<summary>查看升级前后的面板（示例数据）</summary>

升级前只能设置自动收尾。

![原来的自动收尾页](../../docs/diagrams/automation-before.png)

升级后只开启每日打包，两条诊断共用一份附件。

![三个独立开关，只有每日自动打包开启](../../docs/diagrams/automation-after.png)

</details>

## 自动沉淀

首次扫描包含历史记录，请先确认页面显示的模型可以处理现场数据。之后每 24 小时检查一次。只有本轮已解决、尚未沉淀且没有同源草稿的诊断才会调用模型。更换模型、会话、工作区或权限后，请先关闭自动任务，核对设置再单次运行或重新开启。

每轮最多处理 5 条，每条默认限时 10 分钟。某条超时后会继续处理下一条，已保存的草稿保留。面板显示当前进度、已保存和剩余数量，失败时列出诊断编号和原因。剩余数量包含失败项。点「立即沉淀」可提前处理剩余诊断。

调用模型前，沉淀进程会试写草稿目录和诊断锁目录。在 Windows 工作区写权限下，还会检查旧诊断文件能否写入。若提示未授权，请按提示检查对应路径的低完整性标签和当前用户的写权限。

模型读取每份诊断和同名报告，在独立会话中调用保存工具。工具校验案例结构和来源版本，写入主检出 `postmortems/inbox/` 下的复盘与案例草稿，再将诊断标为 `submitted`（待审）。旧草稿不会被覆盖。原始附件不交给模型。生成结果需要人工检查，尤其是根因、修复建议和敏感信息。

此任务不运行 Groom，不提交 PR。只开启打包不会调用模型，只有收尾任务会查 PR。三项任务在同一个插件实例中串行执行。沉淀配置和结果分别保存在主检出的 `traces/drafting.json`、`traces/drafting-state.json`。关闭后停止后续处理，已生成的草稿保留。

## 自动收尾

插件默认每 24 小时调用 `scripts/groom_sweep.py`，核对 PR 合入情况和本地证据。首次只预览。点「确认并执行」后，首次只归档预览中已就绪且有提交记录的草稿，并清理对应评估和快照。清单为空时仅启用后续定时检查。已有 `lastRun` 且没有首次确认字段的旧状态按已确认迁移。

### 收尾前准备

- 解释器要有 PyYAML：`python -c "import yaml"` 能通过。插件探测解释器时会同时校验它。
- GitHub 状态查询走 `gh`：先 `gh auth login`，或让 DSH 进程环境里有 `GH_TOKEN`。

## 安装与升级

运行 `node scripts/panel_install.js --all` 可同时安装面板和本插件。使用插件页单独安装时，粘贴本目录的绝对路径 `<仓库>/dsh-plugins/dsh-sleuth-autoclose`。安装后重启 DSH。

### 单独换装（开发）

下面两条在单独换装或调试时用：

```
plugin_manager install_bundle(target: '<本目录绝对路径>')
```

或：

```
<安装目录>/runtime/cli/bin/dsh plugin --profile <profile> add "<本目录绝对路径>"
```

用 `dsh plugin add` 后检查 profile 的 `dependencies` 和 `dsh.profile.bundles`，两处都应有 `dsh-sleuth-autoclose`。缺少 bundle 登记时 DSH 启动不会加载该插件。
`plugin_manager install_bundle` 会同时完成依赖与 bundle 登记。

装完重启 DSH 生效。

卸：

```
plugin_manager remove_bundle(target: 'dsh-sleuth-autoclose')
```

卸载后重启 DSH；插件的 `ctx.effect` 清理函数会停掉定时器与 30 秒配置轮询。

## 自动收尾的运行方式

### 自动发现

| 项 | 规则 |
|---|---|
| 检出 | 依次看：当前会话的 `cwd`、插件自身所在检出（link 安装时就是仓库）、进程 `cwd`；每个候选先用 `git rev-parse --git-common-dir` 归到主检出，再找 `scripts/groom_sweep.py` |
| 解释器 | 依次探测 `python3`、`python`、`py -3`，只选能 `import yaml` 且版本为 3.x 的；宿主能跑但沙箱里跑不起来的候选会被跳过 |

启动时没找到检出的，30 秒后再找一次；用户打开一个检出后不需要重启 DSH。

### 配置

`cordis.patch.yml` 的 `config`（一般不用改）：

| 字段 | 默认 | 含义 |
|---|---|---|
| `enabled` | `false` | 自动收尾开关。关闭后不再定时收尾，手动流程及打包不受影响 |
| `repo` | 空 | 可选覆盖：主检出绝对路径；空值走自动发现 |
| `intervalMinutes` | `1440` | 间隔（分钟），最小 1；面板保存的也是这个字段 |
| `intervalHours` | 无 | 旧字段，仍兼容；`intervalMinutes` 优先 |
| `python` | 空 | 可选覆盖：解释器命令；空值自动探测 |
| `runOnStart` | `true` | DSH 启动后是否立即跑一次（补上关闭期间到期的检查） |

改配置后重启 DSH 生效。面板里的「收尾间隔」写到主检出
`postmortems/inbox/.groom/autoclose-config.json`，最多 30 秒被插件读到，不需要重启。

### 确认后的收尾行为

- 每次运行调 `groom_sweep --repo <检出> --apply --fetch --source plugin --json`。
- `lastResultSummary` 分别统计 `completed` / `ready` / `pending` / `failed`，`lastResults` 保存逐稿 `draft` / `status` / `reason` / `merge` / `submission_id`。部分成功时摘要会同时显示已完成、待核对和失败数量，`lastFailure` 继续保留第一处失败供旧面板读取。
- 新契约的 `results` 与 `draft_results` 都是逐稿列表；旧的按 PR 分组 payload 仍可读取，不会把同组多份草稿猜成各自成功。没有 `sweep-log` 的失败（记录文件锁、Python、shell）由面板用状态文件兜底。
- 自动收尾的 shell 权限档位取发现检出所用会话的档位（收尾任务另有策略，与打包、沉淀不同）：会话是完全权限就不走沙箱，工作区写档位下受沙箱限制；没有会话时退回部署默认。插件不硬编码 workspace-write。工作区写时写边界落在主检出上，部署默认根不覆盖检出时也能写 `.groom`。
- 结果由 sweep 自己写 `.groom/sweep-log.jsonl`；插件另写运行状态
  `.groom/autoclose-state.json`，面板读这两份。
- 连续失败 3 次自动暂停（`paused`），避免每天刷同一错误；恢复用 `resume` 或配置
  `resume: true`。
- 找不到检出或 Python 不算失败，状态里写原因；检出每 30 秒重找一次，解释器探测失败后逐次退避（最长 5 分钟）再试，发现后补跑。
- 有 `note`（如「无事可做」）时照常返回成功。

### 恢复暂停

连续失败 3 次会暂停，`paused: true` 写进状态文件
`postmortems/inbox/.groom/autoclose-state.json`。恢复方式：

- 面板「自动沉淀」页的「恢复调度」：写 `resume: true`，插件 30 秒内读到后清零暂停与失败计数，并立即跑一轮 sweep，不需要重启；
- 面板的「立即检查 PR」：写 `runNow: true`，只强制跑这一轮，不改暂停状态，也不清零连续失败计数；清零走恢复调度；
- 配置里加 `resume: true` 并重启：启动时做同样的事；
- 调用插件返回的 `resume()`：同样清零并写回状态文件。

`resume` 是一次性字段：插件读过就删掉，避免每 30 秒重复清零。

### 收尾范围

- DSH 关闭时不跑；需要 7×24 得用系统计划任务，不在本插件范围。
- 自动收尾只处理已经合入的 PR，不创建或合并 PR。
- 新 PR 在提交草稿的那份本地仓库收尾。脚本从 `.groom/pr-state.json` 读取登记记录，向平台查合入状态和提交号，再核对草稿、批准及合入的实际改动。新 PR 正文不需要评估标记。旧 PR 仍可读原标记。
- 同一 PR 里的草稿一起收尾。首次确认漏选、推送后未重新登记、合入内容有出入时，保留草稿待核对。
- 不注册 tab、不 import Copilot、不改其他面板；面板读的是 sweep-log 与状态文件。
- 手动兜底始终在：Copilot 的「已合入 · 待收尾」指令与 groom 开场照旧。

## 诊断打包

点击「立即打包」，再点「打开文件夹」即可找到主检出的 `traces/exports/traces.zip`。没有符合条件的诊断时不会新建空包。

有报告或沉淀候选就能打包，即使仍在排查或尚未收到现场反馈。脚本识别诊断中登记的报告和已有的同名报告，只读取同名报告。已定位、用户通过其他方法解决、已生成草稿、已入库或已归档为复盘的诊断也能打包。空白记录会跳过。

打包只收集材料，不核对知识库，不改诊断状态或现场反馈。自动沉淀仍按本轮解决情况生成草稿，是否入库由后续的 Groom 审核决定。

打开「每日自动打包」后会先运行一次，此后每 24 小时运行。插件每 30 秒读取一次请求。DSH 退出期间不运行，重启后补跑到期的任务。连续失败三次会暂停，修复后点「立即打包」重试。关闭每日开关后仍可单次打包。

### Windows 目录权限与打开文件夹

打包进程会在导出目录里独占创建一个临时文件，试写后立即删除。若提示「Windows 沙箱未授权该导出目录」，先检查当前用户的目录写权限和已有子目录的低完整性标签。更新 DSH 后完全退出再启动。打包和沉淀按请求时的会话档位保存授权：整页面板没有会话上下文时使用部署默认档位，切换其他会话的权限不会改变已保存的授权。修复目录权限后重试；临时打包可先关闭每日打包，再点「立即打包」。

「打开文件夹」请使用面板 0.11.48 或更高版本。点击后由桌面宿主定位 `traces.zip`，不改变打包权限。桌面不允许打开文件时，请按面板显示的路径手动打开。

在 Windows 上验证首次打包和沉淀时，运行 `node dsh-plugins/dsh-sleuth-autoclose/test/packing-windows-real.mjs <DSH依赖目录>`。测试需要可解析 Cordis、DSH PowerShell 执行器、子进程服务、Windows ACL、会话、工具注册和 Agent Loop 等宿主包的 Node 环境。测试使用临时 Git 仓库、合成诊断和离线模型，检查实际请求头只列出 `save_postmortem`。对未修复旧目录授权的宿主，追加 `--expect-denied` 验证在加锁前返回权限提示。

### 分享前请检查内容

ZIP 中的诊断副本会把本机待审状态 `submitted` 改成 `none`，清空草稿路径和案例编号，并移出沉淀历史 `sediment_history`，以便接收端重新起草。发送端原件和已入库、已归档状态不变。仍在导出目录的旧包会在下次增量打包时更新。

每份诊断包含 `<诊断编号>.yaml`、证据清单 `<诊断编号>.evidence.json` 和已有的同名 `<诊断编号>.report.md`。接收端可按清单里的 `member` 打开副本。自动沉淀仍只把诊断和报告交给模型。

「立即打包」「重新生成 ZIP」和每日打包都会附上本单引用的证据文件。未引用的文件不会自动打包。例如，诊断 `run-42` 引用了 `traces/evidence/run-42/device/worker.log`。如果没有脱敏副本，也没有内容相同的其他附件，可在 ZIP 的 `evidence/run-42/device/worker.log` 读到原件。

如果已准备 `traces/redacted/run-42/device/worker.log`，打包时会用这份副本替代原件。**移走副本后，下次打包会重新带上原件。** 升级后，已开启的每日打包也会按此规则更新旧包。脚本不自动脱敏，分享前请检查文件名、诊断、报告和附件。

例如，`run-1` 引用 `device/logs.zip`，`run-2` 引用 `renamed.zip`。两个文件内容相同时，ZIP 只存一份。两份清单的 `ref` 各自保留原路径，`member` 指向同一个 `shared/<SHA-256>/<文件名>`。单独生成的日志包也在包内去重。

面板显示 ZIP 中实际保存的附件数。原件与脱敏副本内容相同时，合并后按一份原件统计。未附文件数仍按各份清单中缺少附件的条目统计。

打包只查诊断中结构化的 `evidence.file`、`evidence.files` 和 `evidence.quotes[].file`，不跟随报告正文里的路径。清单的 `inline` 指出粘贴内容所在字段，`quoted` 表示诊断里有对应引文。文件状态如下。

| 状态 | 接收端能看到什么 |
|---|---|
| `redacted` | 发送人放入脱敏目录的副本，清单附 SHA-256 |
| `withheld` | 单独生成日志包时未点名的原件，旧版日常包也用此状态标记未附原件 |
| `missing` | 在发送端对应诊断目录下找不到文件 |
| `excluded` | 路径越界、经过链接或无法检查，未附文件 |
| `original` | 本单引用的原件或手动指定的日志 |

清单不判断材料能否支撑根因。只有引文时可先读诊断里的原句，需要核对上下文时再向发送人索取相关片段。

- 保留 ZIP 时，新诊断会加入原包，同一诊断只保留最新版本。重新打开后仍有报告或沉淀候选的诊断会保留。移走诊断或不再有符合条件的材料时，脚本会从当前包中移除该诊断。需要历史版本时请先另存。
- 移走 ZIP 后，下次只打包新增或有变化的诊断。只复制文件会保留原包。打包不代表已经上传，也不代表已有 PR。
- 误删 ZIP 后，展开「重新打包全部」，点击「重新生成 ZIP」。它会从仍在本机、仍符合条件的诊断重新生成。
- 输出目录中的 `.packed.json` 只保存诊断编号和内容指纹，并区分当前包成员与已转交的历史指纹。保留这个文件才能识别移走 ZIP 前已打包的内容。遇到同名的其他 ZIP 或坏包时，请先移走备份再重试。

### 设置与旧记录

打包需要工作区写权限。面板显示当前生效档位及来源；当前状态与开启任务时的授权不一致时会拦截并提示。设置与最近运行结果分别保存在主检出的 `traces/packing.json` 和 `traces/packing-state.json`，与自动收尾的开关、间隔和失败次数分开记录。

打包保留旧草稿、PR 记录和 `groom.zip`。手动 `/to-postmortem`、`/knowledge-groom` 仍可使用。手动核对旧 PR 时，先用 `python scripts/groom_sweep.py --fetch` 预览，确认后再加 `--apply`。详见[合入后收尾说明](../../docs/mechanism/agent-groom.md)。

### 命令行打包

在仓库根目录运行。需要 Git 和仓库已有的 Python 依赖 PyYAML。打包只在本机运行，不访问知识库远端，不调用模型，不修改原始诊断或草稿。

```bash
python scripts/pack_traces.py
python scripts/pack_traces.py --all
python scripts/pack_traces.py --out traces/exports/team
```

第一条增量更新，第二条重新打包全部，第三条指定独立的导出目录。目录必须在主检出内且被 Git 忽略。不同目录各自记录打包进度。只分享 ZIP 文件。

### 另打只含指定原件的日志包

确认允许分享原件后，在仓库根目录逐个指定相对 `traces/evidence/` 的文件名。以下命令为符合上述打包条件的 `run-42` 单独生成日志包。

```bash
python scripts/pack_traces.py --include-log run-42/device/worker.log
```

需要多个文件时重复传入 `--include-log`。每次重新生成 `traces/exports/traces-with-logs.zip`，其中指定文件用原件，其他引用只附已有的脱敏副本。文件缺失或诊断缺少可打包的材料时保留上一次的日志包。请核对本次命令是否成功再分享。这个选项不能和 `--all` 一起使用，面板和每日任务不会启用它，也不会更新或清理这份日志包。使用完毕后按现场要求保管或删除。

## 自测

```
node test/host-smoke.mjs
```

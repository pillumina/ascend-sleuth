# 验收矩阵（新手 UX 全天清单）

核对清单：[workbench-UX-全天验收清单.md](C:/Users/s30087108/Downloads/workbench-UX-全天验收清单.md)（144 个 ID）。

**这不是 144 项全部通过的结果。** 本轮集中治理了首次打开、范围/样本/预算的可理解性与启动前校验，并用真实浏览器 DOM 走了一段路径；真实 DSH 宿主、真实 Agent、真实模型、监控/归因/交付/正式验证大部分没有运行。下表以实际点过或实际跑过为限；同一 ID 的备注写明通过范围。

- 交付提交：`bce3277e`（已推送到 `stfdtj/rsi/workbench-ia`，提交链 `1b59cbbd` RRSI 接入 → `5079c562` 界面与 prep 修复 → `e8305f80` 测试/宿主支持 → `e90e106c` 文档与工件 → `745e2974` E08 重复提交修复 → `46201ba6` C09 参数来源与独立全局保存 → `c615f5e6` B04 目标、范围与算法变更说明 → `fa376f63` E07 启动后直接打开实验监控 → `08db4b8a` C05 搜索、配置与验证字段说明 → `98502188` J07 样本前置校验与草稿旧错清理 → `9b2d0126` C02/C03/C04 算法对照、基线与 LOO 说明和 GEPA 示例 → `521fafef` D04 样本列表紧凑显示与详情预览 → `4c235963` A05 实验导航收拢为两级 → `4d12bec8` A06 中文术语、首次解释与高级范围公开名 → `bce3277e` C06/C07/C08/E12/J03 参数与预算说明、默认来源和覆盖报告 → `94e8caa6` B12 超限提示与预览重算禁用 → `5124f868` B13 拒绝越界、绝对与不存在的范围种子路径 → `c1a016d8` B14 说明归因继承范围与锁定原因并提供两个出口 → `f8bf8786` B14 验收日志与测量 → `11008270`、`1ca2e2ed`、`e1a0fd92` B14 三张截图 → 其后的文档提交见 Git 记录。B11 只做现有行为的隔离浏览器验收，未改产品代码；验收时代码仍为 `4d21f8b4`，随后只追加证据与文档。）
- 状态计数：BLOCKED 8、FAIL 3（K01、K07、K08）、NOT IMPLEMENTED 1、NOT RUN 87、PASS 45
- 最后回归时间：2026-12-19 11:30 +08:00（B14 修复后浏览器验收完成，JSON `checkedAt` 为 03:27:11Z；提交 `c1a016d8` 后实跑 client 99、host 33、smoke 120 项均通过，本轮未重跑 Python；此前 10:30 的 B13 浏览器验收与 `test_rsi_prep` 148 项、09:15 的 B11 浏览器验收、08:19–08:25 的 B12 浏览器验收与完整回归、07:37–07:38 的 K09 干净 clone 三条核心路径（69 项检查全部通过），以及 A05、D04、C02/C03/C04、C05、E07、B04、C09、J07、A06 等结果保留；没有更新验收清单文件本身。
- 环境简称：`dev 宿主 8781` = `dsh-plugins/dsh-rsi-observatory/dev/serve.mjs --port 8781 --root D:\Record\wt-workbench-ux`，复用真实 `host/index.js` 与 Python 准备桥，但 `uiWorkspace.startSession` 是替身，没有真实 DSH 宿主/Agent/模型。`隔离 clone` = `D:\Record\ux-clean-d12`：K09 用当时 HEAD `d70bd582` 与 `dev 宿主 8782`，开始时 tracked 干净、运行时目录由空开始；B12 浏览器验收发生在提交 `94e8caa6` 之前，为验证待提交代码，把 worktree 的 `client.js` 与 `rsi_prep.py` 临时复制到该 clone（tracked 恰为这两个文件的修改），验收后从 Git 恢复 tracked clean，未提交 clone 中的改动，运行目录仍保留 K09 的两包，**B12 不是从已提交的 `94e8caa6` 重新 clone 后验收的**。B11 时把该 clone 检出到已验提交 `4d21f8b4`（tracked clean、无临时叠加），用 `dev 宿主 8781` 验收；运行时在原有 K09 两包之外新增四个 B11 包。B13 把修复后的 `scripts/rsi_prep.py`（与 `5124f868` 的提交内容同哈希）临时叠加到检出 `4d21f8b4` 的同一 clone，用 `dev 宿主 8781` 验收，clone 始终未提交临时改动；候选写入边界在 worktree 的未改 `evolve/candidate.py` 上用临时 Git 仓库实测。`Python 回归` = 六套 unittest，分两组跑（循环契约四套 189 项、观测与实验臂两套 110 项）；B11 本次只重跑 `test_rsi_prep` 与 client，B13 重跑 `test_rsi_prep` 与 `test_candidate`，B14 只重跑 client、host、workbench smoke。B14 验收时该 clone 已检出 `5124f868`、tracked clean、运行目录仍是原有 6 包；`dev 宿主 8781` 的 `/client.js` 每次从 worktree 读取当轮修复后的未提交 `client.js`，Python 后端与归因数据来自 clone，所以是未提交前端源码加已提交 clone 后端的组合，**不是从新提交重新 clone 后验收的**。B14 的归因数据由 clone 的 `evolve.workbench_attribution` `catalog()` 与 `analyze()` 对样例诊断 Trace `traces/d16-b14-plan.yaml` 生成，不是真实 Agent 或模型运行。`静态核对` = 只读了实现/文案，没有浏览器实点。

| ID | 优先级 | 结果 | 实际环境 | 观察与证据 | 修复 commit | 最后回归时间 |
|---|---|---|---|---|---|---|
| A01 | P0 | NOT RUN | 未执行 | dev 宿主显示 v0.30.0；真实 DSH 桌面 profile 仍指向主检出的 0.29.0，未切换、未重启核对真实安装路径。 | — | 2026-12-18 |
| A02 | P0 | PASS | dev 宿主 8781 + 新 Chromium 上下文 | 首屏默认在「实验 → 新建实验」，五个一级 Tab 可见；实验二级另含探索执行包、Trace 归因、新建验证、验证执行包、实验记录、实验对比、配置管理；仅核对了首屏结构，未逐个核对各 Tab 全部职责。 | 4c235963 | 2026-12-19 |
| A03 | P1 | NOT RUN | 未执行 | 未用全空数据根目录重走；本轮 dev 数据已有样本与区域。 | — | 2026-12-18 |
| A04 | P1 | PASS | dev 宿主 8781 | 高级范围、算法参数、数据位置默认折叠；范围预览替代了 JSON 原文。11 个文件的多文件预览仍默认展开。 | e8305f80 | 2026-12-18 |
| A05 | P1 | PASS | dev 宿主 8781 + 新 Chromium 上下文（1440×1000、1280×900） | 修复前三级同屏堆叠：实验 / 新建与探索 / 新建实验。修复后一级 5 项，实验二级 8 项（新建实验、探索执行包 N、Trace 归因、新建验证、验证执行包 N、实验记录 N、实验对比、配置管理），无第三层分区 tablist。实点配置管理后返回新建实验、探索执行包列表、Trace 归因、新建验证、验证执行包空状态、实验记录空状态、实验对比空记录视图与选中状态均正确；顶层分析只保留一级导航并显示对比。1440 与 1280 宽度下页面无横向溢出，13 个导航按钮全部可见且无重叠。见 `artifacts/d05-acceptance.json`（17 pass / 0 failed、console 0）、`d05-acceptance.log` 与 `d05-01` 至 `d05-07` 截图；client 90 pass / host 33 pass / smoke 120 passed / 0 failed。仅为隔离 dev 宿主与样例数据，不代表真实 DSH 宿主、Agent、模型或正式运行；其余条目状态不变。 | 4c235963 | 2026-12-19 |
| A06 | P1 | PASS | dev 宿主 8781 + 新 Chromium 上下文（1440×1000） | 默认中文与首次解释已补齐至本轮核对范围：首屏主导航后默认展开「常用术语」20 条；高级范围 10 个可改方面显示中文公开名与说明，可见文字无原始 Region 编号和英文内部术语，原始编号只留在悬停标题与提交值中；提案、验证、算法、配方、监控阶段等统一中文，未知值保留原样。原失败见 e8305f80。`a06-d10-acceptance.json` 11 pass / 0 failed（含实际点选取消一项后用中文公开名提示，以及在浏览器路由层截获的生成请求 `scopeRegions` 为 4 个后端原编号）；全页文本探针 13 个默认或展开视图 exit 0。client 94 pass / host 33 pass / smoke 120 passed / 0 failed。限定：只核对 dev 宿主样例数据的默认与展开视图，未覆盖所有详情或交互状态、真实运行与真实宿主；样本标题、路径、ID、命令、配置格式和实际评分值（如 case_hit、paired_binary、safety/fix/regression/test）保留原样，未逐项翻译。 | 4d12bec8 | 2026-12-19 |
| A07 | P1 | NOT RUN | 未执行 | 未覆盖慢接口、切换回聊天、长时间等待；生成执行包时有 busy，但没有真实长任务证据。 | — | 2026-12-18 |
| A08 | P1 | NOT RUN | 未执行 | 未从 Trace、提案详情、验证结果、资源等详情页逐页返回核对筛选/分页是否保留。 | — | 2026-12-18 |
| B01 | P0 | PASS | dev 宿主 8781 | 首次打开已默认勾选 Skills 的 5 个 diagnose 细项，无需逐项勾；预览 1 个文件 21.4 KiB。 | e8305f80 | 2026-12-18 |
| B02 | P0 | PASS | dev 宿主 8781 | 鼠标加选 Tooling、取消并重选 Skills、键盘聚焦 Tab 到 Tooling 后 Space 开关均通过；见 artifacts/06-after-tooling.json、07-only-tooling.json。 | e8305f80 | 2026-12-18 |
| B03 | P1 | PASS | dev 宿主 8781 | 取消 Skills 后只保留 Tooling 子项时，Skills 为 indeterminate；选择数以可改方面和文件数/大小分开显示。 | e8305f80 | 2026-12-18 |
| B04 | P0 | PASS | dev 宿主 8781 + 新浏览器上下文 | 修复前从 Tooling 只勾一个 diagnose 子项时优化对象静默变为 skill、手工种子被清空且没有说明。修复后切换优化对象下拉、取消/添加 Tooling、只勾 diagnose.routing_hints、切换配方或算法时，对象/范围卡片或算法卡片内出现可见的变更说明：写明旧/新对象与算法、范围增删的具体 ID 和数量、种子是否清空、配方旧新值、本次参数与预算覆盖是否清空、移出样本数与新算法角色要求。范围或对象改变不会静默改算法、配方或样本；仅当当前算法不支持新对象（ReAPO 下切 Tooling）时改用 GEPA/gepa-default，并说明原因与随之移出的样本。证据见 `artifacts/b04-acceptance.json`（30 checks passed / 0 failed）、`b04-acceptance.log`、`b04-01-partial-scope.jpg` 至 `b04-05-retarget-fallback.jpg`；仅隔离 dev 宿主，未验证真实宿主或运行。 | c615f5e6 | 2026-12-18 |
| B05 | P1 | NOT IMPLEMENTED | dev 宿主 8781 | 没有目录树或可搜索的路径列表；只有授权文件预览和手输 include/exclude 输入框。 | — | 2026-12-18 |
| B06 | P0 | PASS | dev 宿主 8781 | 后台 scope-preview 返回 7 个文件的路径、大小与限制；界面列出每个文件并说明只改这些文件和授权范围、不写评分/安全/范围外文件；Tooling 提示明确不含全部分析器。 | e8305f80 | 2026-12-18 |
| B07 | P0 | NOT RUN | 未执行 | 只在预览层确认了多文件授权；未让 GEPA 生成候选并核对实际收到的完整 files 映射。 | — | 2026-12-18 |
| B08 | P0 | BLOCKED | 无真实模型 | 没有真实 Agent/模型执行，无法核对多文件联合候选贯穿 Candidate、Diff、Proposal、验证。 | — | 2026-12-18 |
| B09 | P0 | PASS | dev 宿主 8781 | 多文件范围下切到 ReAPO 会提前提示只支持单文本候选，开始/生成按钮禁用，提供「改用 GEPA（支持多文件）」，并告知同屏改用方式；见 artifacts/15-switch-reapo-conflict.jpg。 | e8305f80 | 2026-12-18 |
| B10 | P0 | PASS | dev 宿主 8781 | 只点开始即可生成执行包，无需粘贴 SKILL；后端按固定基线准备 C0（仅验证到准备阶段，未真正运行）。 | e8305f80 | 2026-12-18 |
| B11 | P1 | PASS | 隔离 clone @ `4d21f8b4`（tracked clean）+ dev 宿主 8781 + 新 Chromium 上下文（1440×1000、zh-CN） | 仅重验现有行为，未改产品代码。初始 5 个可改方面映射到 `skills/diagnose/SKILL.md`，预览为 1 个文件 21.4 KiB；高级算法设置的文件选择器只列该文件（21898 B），未选文件时「使用该文件」禁用。实点后 `seed-slice` 成功，文本框为 11373 字符（UTF-8 21898 字节），逐字等于 clone 中该文件，状态显示“已读取种子文件；可在下面继续编辑。”。在基线后追加标记再生成 `D14-B11-file`：`seed_meta.source=manual`，`seed.txt` 为 11403 字符（21928 字节），SHA-256 `df33a99d0c55…` 与 manifest 实际一致，含手工标记且不同于基线。清空文本框（客户端旧 kind/path 仍保留，但正文为空）后生成 `D14-B11-restored`：后端按 `scope` 自动取回基线，`seed.txt` 逐字等于原文件，SHA-256 `c7909a16e6cf…` 与 manifest 一致，不含手工标记或旧文本。再次填入手工旧种子后取消勾选「路由与追问顺序」：输入框清空，页面明确显示“修改范围由 5 个可改方面改为 4 个：移除 1 个（路由与追问顺序）。原初始版本（种子）已清空；开始时会按固定 Git 基线重新建立 C0。”；生成 `D14-B11-newscope` 的范围为余下 4 个方面，`seed_meta.source=scope`，正文仍逐字等于当前固定基线、不含两个手工标记。空文本框自动生成的 `D14-B11-auto` 也核对为 `scope` + 原基线。四个包均独立；浏览器只有 `generate`×4、`seed-slice`×1，没有 run-start/run-session/run-monitor，console/失败请求为空、无页面横向溢出。`d14-b11-acceptance` **20 passed / 0 failed**；实跑 `test_rsi_prep` **136 tests OK**、client **98 pass / 0 fail**。证据：`artifacts/test-results/d14-b11-acceptance.json`、`.log`、`d14-b11-seed-loaded.jpg`、`d14-b11-seed-cleared.jpg`、`d14-b11-client-test.txt`、`d14-b11-prep-test.txt`。**限定**：只验初始 Skills 单文件与在其内部取消一方面的新范围，未切到不同文件/多文件对象；恢复自动通过清空文本框，没有单独的“恢复自动种子”按钮；手工是读入基线后追加标记，生成包 `seed_meta.path` 仍记录最初选择的文件，`sha256` 记实际手工正文；未重跑 host/smoke/其它 Python，未验真实 DSH/Agent/模型或运行执行包。 | —（仅重验） | 2026-12-19 |
| B12 | P0 | PASS | 隔离 clone @ `d70bd582`（提交前临时叠加本轮 client/prep 两文件）+ dev 宿主 8782 + 新 Chromium 上下文（1440×1000、zh-CN） | **修复前**：在“调度与停止控制”加选后，界面重算约 15 秒期间仍显示旧预览和“将授权…1 个文件”，开始仍可点；最终只报“434 个文件，超过上限100”，没有实际字节大小或 512 KiB 上限，还把只会增加文件的“额外指定文件”写成缩小办法。**修复后**：真实 `scope-preview` 返回 `ok:false`，错误同时给实际 434 个文件、5.93 MiB（6219011 字节）、两项上限（最多 100 个文件、512 KiB＝524288 字节）、取消方面或改选范围以及高级设置排除法等可操作方式，并说明额外指定只会增加文件。重算开始约 67 ms 时已清空旧预览、显示“正在计算将授权的文件数与大小…”，开始实验与生成执行包均禁用；超限后两按钮仍禁用且页面无“将授权”旧文案。按错误里的“高级设置 → 排除文件或目录”填写 `scripts`、`eval/bench`、`eval/golden`、`eval/flow`、`eval/issue-replay`、`eval/ask`、`eval/interaction` 后，预览恢复为 4 个文件 34.2 KiB（35005 字节），告警消失、两按钮恢复。初始默认范围为 1 文件 21.4 KiB，页面同时显示上述两项上限并注明“超出时不会生成或截断初始版本”。浏览器实际网络动作只有 `mount`、`scope-preview`、`explore-state`、`scope-preview`、`scope-preview`，没有 `generate`、`run-start`、`run-session`、`run-monitor`；clone 的 prep 目录前后都是原有的 `D12-budget-tooling` 与 `skill-routing-hints-gepa`，无新包、无截断假成功；UI console/网络错误为空，无页面横向溢出。`d13-b12-acceptance` **16 passed / 0 failed**；另实跑 `test_rsi_prep` **136 OK**、client **98 pass / 0 fail**、host **33 pass / 0 fail**、smoke **120 passed / 0 failed**。纯字节超限（2 文件 600000 字节、未超 100 文件）由 Python 单测覆盖，没有单独做浏览器场景。证据：`artifacts/test-results/d13-b12-acceptance.json`、`.log`、`d13-b12-limit.jpg`、`d13-b12-recovered.jpg` 及 `d13-b12-client-test.txt`、`d13-b12-prep-test.txt`、`d13-b12-host-test.txt`、`d13-b12-smoke-test.txt`。**限定**：通过的是超限反馈、禁用与排除后恢复；大范围重算本身仍耗时约 14.9 秒，未优化统计速度；仅隔离 dev 宿主、亮色 1440×1000，不代表真实 DSH/Agent/模型运行或已生成执行包。 | 94e8caa6 | 2026-12-19 |
| B13 | P0 | PASS | 隔离 clone @ `4d21f8b4`（临时叠加待提交的 `scripts/rsi_prep.py`，与 `5124f868` 同哈希）+ dev 宿主 8781 + 新 Chromium 上下文（1440×1000、zh-CN）；候选边界用 `5124f868` worktree 的 `evolve/candidate.py` 与隔离临时 Git 仓库 | **修复前**：浏览器普通表单输入额外路径 `../skills/diagnose/SKILL.md` 或 `/etc/passwd` 都返回 `scope-preview ok:true`、仍只是范围内的 1 个文件 21.4 KiB，无告警、开始实验仍可点；前者被剥成授权文件路径，后者被静默忽略，没有读取系统 `/etc/passwd`。直接写 `eval/holdout.yaml` 才被授权检查拒绝。Python 对真实 `action_generate` 传入显式 `seed_files` 的键 `scripts/src_fetch.py/../../eval/holdout.yaml`，修复前返回 `ok:true` 并生成包 `C15-B13-ATTACK`，越界键与未授权初始文本写入包内 `experiment.yaml`、`seed-files.json`、manifest；没有运行 candidate/apply，封存的 `eval/holdout.yaml` 等源文件哈希未变，不能把旧行为说成已改封存样本。**修复后**：额外路径的相对 `..`（正反斜杠与嵌套）、前导 `/`、UNC、盘符、不存在路径，以及排除路径的绝对/穿越写法都返回 `E_SCOPE` 与中文原因；普通表单的 API 文案和红色 UI 告警逐项一致，不显示“将授权”，开始实验与生成禁用；清空后恢复 1 文件预览。`skills\diagnose\SKILL.md` 这类合法反斜杠相对路径仍归一为 `skills/diagnose/SKILL.md` 并成功预览。同一越界 `action_generate` 探针现在 `ok:false`，文案指出“初始文件路径”包含 `..` 且只接受仓库内相对路径，未生成任何新包。显式多文件键也做同样归一与碰撞拒绝。候选层对 7 个穿越/绝对路径输入全部抛出 `CandidateError`；12 个封存样本、配置、评分/阶段代码与测试目标（harness、tooling、knowledge 三种入口）全部拒绝。真实目录 junction 把 fixture 的 `scripts` 指向仓库外后，`validate_candidate` 的词法检查虽通过，`apply_to_root` 在写入前抛出 `candidate file escapes the repository`，仓库外目标文件哈希前后相同。浏览器 `d15-b13-acceptance` **17 passed / 0 failed**、errors=0；只发 12 次 `scope-preview`，没有 generate/run-start/run-session/run-monitor/run-control，console/失败请求/横向溢出为空；clone 的 prep 目录前后仍只有原有 6 包，7 个封存或安全相关文件哈希不变。`test_rsi_prep` 在提交代码上 **148 tests OK**；`test_candidate` 24 项中 22 通过、1 项因当前 Windows 无创建文件 symlink 权限跳过、1 项因 fixture 的 `git diff --check` 报新增行 CRLF 尾随空白报错；后两项都是已知环境/测试缺口，不改判为通过。证据：`artifacts/test-results/d15-b13-before.json`、`.log`、`d15-b13-before-python.json`、`d15-b13-after-generate.log`、`d15-b13-acceptance.json`、`.log`、`d15-b13-boundary-probe.json`、`d15-b13-rsi-prep-tests.log`、`d15-b13-candidate-tests.log`、`d15-b13-traversal-rejected.jpg`、`d15-b13-safe-path-accepted.jpg`。**限定**：这是普通 prep 输入、候选写入和隔离 dev 宿主的定向验收，不是安全审计；文件 symlink 本身因权限未实际创建，目录 junction 已实攻拒绝，链接之外的硬链接、TOCTOU、其它调用路径未测；未运行真实 Agent/模型，也未把候选层英文报错扩展成已验收的界面提示（普通表单在生成前已有中文拒绝）。 | 5124f868 | 2026-12-19 |
| B14 | P1 | PASS | 隔离 clone @ `5124f868`（tracked clean，提供后端与归因数据）+ worktree 未提交 `client.js`（dev 宿主 8781 实时读取）+ 新 Chromium 上下文（1440×1000、720×900、zh-CN） | **修复前**：从 Trace 归因建议带入草稿后，banner 只说“目标与修改范围已按建议定位…”，没有列出继承的优化对象与可改方面，没有解释为何锁定，也没有解除绑定或另建空白实验的入口；实测 16 个范围控件禁用（优化对象下拉、3 个资产类别复选框、10 个可改方面复选框、include/exclude 两个文本框），优化目标、初始版本、算法、配方、样本与预算仍可用，页面无横向溢出。**修复后**：归因 banner 为 `role=region`、`aria-label=归因建议与继承范围`，明确写出「继承范围：优化对象『诊断说明与流程』；可改方面：路由与追问顺序（共 1 个可改方面）」；「锁定原因」说明优化对象、可改方面和额外包含/排除路径为对应这条归因而锁定，名称、目标、算法、配方、样本、预算和初始版本仍可改；并提供「解除绑定，保留当前设置」「新建空白实验」两个按钮，注明两者只影响当前表单，不改写已保存的归因、执行包或运行记录。归因态仍锁定上述 16 个控件，`goal`、真实读出的种子正文、算法、首个样本复选框可用、无 eval 样本时开始禁用；720×900 下横向溢出 0、两按钮都在 banner 内可用。实点「解除绑定」后 banner 消失、目标下拉启用、原 `routing_hints` 仍选中且启用、3 个类别与 10 个方面及额外路径解锁；目标、种子、名称与样本选择保留；notice 同时说明保留内容、后续生成的执行包不再关联、已有执行包不改写；再点「诊断技能」类别后范围由 1 个可改方面变为 5 个并显示新增的四项，预览成功。重新加载后点「新建空白实验」：无 banner 和锁定短语，目标启用，5 个 skill 可改方面勾选与普通初始态一致，推荐样本仍为 `13934`、`16446`、`cpu-cache-miss`，名称、目标、种子、include/exclude 为空，本次 `target_runs=9` 覆盖恢复为配方基础值 4，`targetScore=0.9` 清空，无 generate 调用。浏览器 `d16-b14-acceptance` **12 passed / 0 failed**、uiLogs 为空；RPC 只有 `mount`、`scope-preview`、`explore-state`、`traces`、`attributions`、`attribution-prepare`，没有 generate/run-start/run-session/run-monitor/run-control；clone 目录树、6 个 prep 包、HEAD 与 tracked 状态前后不变。提交后实跑 client **99 pass / 0 fail**、host **33 pass / 0 fail**、smoke **120 passed / 0 failed**；本轮未重跑 Python。证据：`artifacts/test-results/d16-b14-before-probe.log`、`d16-b14-attributed.jpg`、`d16-b14-blank.jpg`、`d16-b14-before.jpg`、`d16-b14-acceptance.json`/`.log`、`d16-b14-client-tests.log`、`d16-b14-host-tests.log`、`d16-b14-workbench-smoke.log`。**限定**：仅覆盖归因说明、绑定范围与两个出口的界面及生成载荷单测；未真实生成执行包、未启动独立探索或验证，未验证真实 DSH 宿主/Agent/模型；归因数据来自样例 Trace 的后端规则分析，不是真实运行。完整见 UX-25。 | c1a016d8 | 2026-12-19 |
| C01 | P0 | PASS | dev 宿主 8781 | 默认 GEPA、推荐配方 gepa-default，有「算法怎么改 / 配方是一套现成设置」和 5 词解释；只填目标或用默认均可走到生成执行包。 | e8305f80 | 2026-12-18 |
| C02 | P1 | PASS | dev 宿主 8781 + 新 Chromium 上下文（1440×1000） | 新建探索实验页在子页签之后、双列表单之前新增默认折叠的全宽「算法对照与 GEPA 示例（含基线、LOO）」卡。展开后列出注册表全部 6 个算法（baseline、gepa、loo、reapo、rrsi、skillopt），表头为算法、适合什么任务、如何产生候选、所需样本、循环自身何时停、多文件；每行有公开名、类型、固定角色和文件限制。样本列取注册表 roles，表下说明当前表单还会单独要求勾选 eval；停止列只写循环自身，并补充本次目标、预算、人工停止与探索分不等于正式验证。1440 视口下表格完整落在卡内，无页面或表格横向溢出；切换主算法为 ReAPO 后「当前」标记移动，表仍为 6 行。仅验收指南页面与文案，不是算法执行证据。见 `artifacts/c234-acceptance.json`、`c234-acceptance.log` 与 `c234-01-collapsed.jpg`、`c234-02-guide-open.jpg`、`c234-03-guide-table.jpg`、`c234-04-guide-full.jpg`。 | 9b2d0126 | 2026-12-19 |
| C03 | P1 | PASS | dev 宿主 8781 + 新 Chromium 上下文（1440×1000） | 同卡内的 GEPA 示例用 4 步说明假设的 S1、S2、S3 与 C0 分数 0/1/0：前两条各自因路由错误知识和缺少根因证据而失败，分别反思出候选 C1、C2，再在同一组 3 条样本重评；C1 提高 S1、C2 改善 S3 时各有所长并保留，被其他候选在每条样本上全面压过且至少一条更差的淘汰，从尚未反思的保留候选继续，直到预算、满分且无成本退化、候选数上限或无候选可反思。段首明确这是说明用法的示例，不是本次运行结果或真实评分；收尾说明最终仍需独立正式验证。只验收文案与呈现，未调用真实模型或生成候选。证据同 C02 的 JSON、日志与展开截图。 | 9b2d0126 | 2026-12-19 |
| C04 | P1 | PASS | dev 宿主 8781 + 新 Chromium 上下文（1440×1000） | 右侧搜索算法下拉仍只列 gepa、reapo、rrsi、skillopt 四个搜索循环，不含 baseline 与 LOO。指南单列「基线与 LOO：不是普通搜索算法」：baseline 只评当前版本 C0、不产生新候选，可在普通搜索的算法设置里勾选未改动基线对照臂（control），同组评估并增加消耗；高级算法设置实际展开后可见该复选框，悬停提示说明作用与消耗。LOO 对审计单元逐条去掉后比较同一组样本、不生成新改法，页面明确本页不提供其启动入口。仅验收说明和既有控件，未实际开启对照臂或运行 LOO。证据同 C02 的 JSON、日志与展开截图。 | 9b2d0126 | 2026-12-19 |
| C05 | P0 | PASS | dev 宿主 8781 + client 单测 | 真实引导下探索页 19 个带标签字段、4 个可选搜索算法及各自配方、已显示的参数（6/6/18/7）与预算字段、真实配置 44 个叶字段、验证页 12 个字段均有专属三段式说明（是什么/作用/修改影响），带默认与示例；配置别名、profile、动态范围/分层也有说明，不再出现「尚未登记专属说明」。浏览器 36 pass / 0 failed、console 0；client 81 pass / 0 fail。审计覆盖本 worktree 注册表全部 loop 参数与 5 个配方；search 实际只走查 gepa/reapo/rrsi/skillopt，未含 alphaevolve/reapo-retry，也未验证真实 DSH/Agent。 | 08db4b8a | 2026-12-19 |
| C06 | P1 | PASS | dev 宿主 8781 + 新 Chromium 上下文 | 实跑 119 项检查全通过，console/pageerror/requestfailed/HTTP 错误为空。四个可选搜索算法字段共 37 项加预算 5 项 = 42 个提示实际点击固定，正文完整、在视口内且位于最上层；另测悬停即时开、移出收起、键盘 Shift+Tab 聚焦、Esc 与点外部关闭。390×700 窄窗下 RRSI `components` 提示全文可读、无页面横向溢出，内部滚动从 0 到 48px，靠近底部会自动翻到上方。证据：`artifacts/test-results/d11-c07-acceptance.json`、`d11-c07-acceptance.log`、`d11-c07-desktop.jpg`、`d11-c06-narrow-components.jpg`、`d11-c06-narrow-components-end.jpg`。 | bce3277e | 2026-12-19 |
| C07 | P1 | PASS | dev 宿主 8781 + 新 Chromium 上下文 | 四个可选搜索算法 37 个参数逐项点开，正文包含是什么、作用、单位与取值、默认、示例、修改影响六段；枚举选项各有非空中文解释；配方提示区分推荐覆盖与“未覆盖”。注册表检查覆盖全部内置循环 40 个实参，其中 LOO 的 3 个实参在搜索表单不可选，只作 registry/`paramTip` 单测，未声称浏览器实点。证据：`artifacts/test-results/d11-c07-acceptance.json`、`d11-c07-acceptance.log`；`tests/self_evolution/test_loop_contract.py`。 | bce3277e | 2026-12-19 |
| C08 | P1 | PASS | dev 宿主 8781 + Python 注册表核对 | 已核对范围限于注册参数语义与预算元数据：40 个实参均有单位、默认值说明、示例、取值/影响与默认来源，预算字段说明单位、默认、覆盖方式及实际检查边界；Token 摘要能由 1000000 显示为“1000000 个（1M）”。Token 输框在 SkillOpt/LOO/baseline 可显示但不被检查的限制已有文案和单测。未跑真实算法，未验证真实 Token 消耗。证据：`artifacts/test-results/d11-c07-acceptance.json`、`d11-client.log`、`d11-python-selected.log`。 | bce3277e | 2026-12-19 |
| C09 | P0 | PASS | dev 宿主 8781 + 新浏览器上下文 | 修复前只显示参数值，没有逐项来源与优先级。修复后默认 population 4 来自「算法注册默认 4 → 配方 gepa-default 4」，target_runs 12 来自配方；在上下文 A 把本次 population 改为 2、target_runs 改为 3，逐项来源切为「本次实验覆盖」并显示被覆盖的链。generate 请求的 override 精确为 `{params:{population:2},budget:{target_runs:3}}`；执行包磁盘 `effective-config.json` 与 experiment spec 生效值为 2/3、来源为本次实验覆盖。全新上下文 B 回到 4/12，对照包磁盘同为 4/12。配置管理页实际加载 `sleuth.config.yaml`，有唯一独立「保存全局配置」按钮及影响范围说明；未点击保存。全程全局配置与 gepa-default 配方文件的 sha256、字节数和 mtimeMs 前后一致。显式配方与算法注册默认的叠加链在页面和单测中核对；未选配方时的全局策略叠加只有纯函数单测，未用真实 policy 值在浏览器实测。证据见 `artifacts/c09-acceptance.json`、`artifacts/c09-01-default-algorithm.jpg` 至 `artifacts/c09-07-config-management.jpg` 共 7 张截图、`artifacts/before/c09-probe.json` 与测试日志。 | 46201ba6 | 2026-12-18 |
| C10 | P1 | PASS | dev 宿主 8781 | 开始/生成旁的「恢复推荐值」可重置本次参数、预算、目标与种子；切换算法/配方时会重置并提示。仅实测切换提示，未点击恢复按钮。 | e8305f80 | 2026-12-18 |
| C11 | P0 | PASS | dev 宿主 8781 | target_runs 填 -1 显示大于 0 错误；填 2.5 显示整数错误；开始/生成均禁用。其他字段未逐项覆盖。 | e8305f80 | 2026-12-18 |
| C12 | P1 | NOT RUN | 未执行 | 未逐项核对切换算法后有效参数、预算、样本要求同时更新的一览；页面有推荐值恢复但没有单一有效配置摘要。 | — | 2026-12-18 |
| C13 | P1 | NOT RUN | 未执行 | 未验证多组对照/顺序链的展开、主组与独立复评说明。 | — | 2026-12-18 |
| C14 | P1 | NOT RUN | 未执行 | 5 词说明已可见；是否让初次使用者能不看文档复述，需要人工可理解性测试，不能由自动化断言。 | — | 2026-12-18 |
| D01 | P0 | PASS | dev 宿主 8781 | 搜索样本选择器不再列出 test/holdout；切到固定 train 角色算法时移除 regression 并提示重新确认角色。界面仍总是显示 eval 角色（后台要求），train/eval 均注明所需样本。 | e8305f80 | 2026-12-18 |
| D02 | P1 | PASS | dev 宿主 8781 | 搜索 cpu、按用途筛选、分页、跨页保留已选数、清空已选均可用；见 artifacts/09-search-cpu.json、10-page2.json、11-filter-regression.jpg。 | e8305f80 | 2026-12-18 |
| D03 | P1 | PASS | dev 宿主 8781 | GEPA 自动推荐 3 条已启用的可用回归样本，可取消/改选；当前样例池没有 eval/dev/test 可选样本，因此推荐全是 regression 并明确警告不代表独立正式验证。 | e8305f80 | 2026-12-18 |
| D04 | P1 | PASS | dev 宿主 8781 + 新 Chromium 上下文（1440×1000）+ client 单测 | 样本列表改为紧凑两行：首行编号与最多 32 字短标题，次行用途/状态，完整标题仅留在悬停属性；6 行复选框左缘同为 157、行高 40–41，独立详情按钮不挤压选择框。最长真实标题 166 字符，行内只显示短标题并带省略号；1440 视口无页面级横向溢出。实际点击 `cpu-cache-miss` 的「查看详情」只发一次 `read(kind=sample)`，列表下方详情卡按序显示样本 ID、来源、类型、用途/状态、适用对象、版本、路径、输入预览、期望字段；输入 JSON 与后端 `sample.input` 完全一致，版本「未记录」、路径 `eval/samples/cpu-cache-miss.yaml`。详情不显示答案、rubric 或摘要；查看与关闭不改任何复选框及已选数。读取失败、迟到响应不覆盖后选样本、重试有 client 单测；探索与验证表单均把 `prep` 传入样本列表，探索页真实点击已证实接线。证据：`artifacts/d04-acceptance.json`（18 pass / 0 failed、console 0）、`d04-acceptance.log`、`d04-01` 至 `d04-04` 截图、`artifacts/test-results/d04-*.txt`（client 89 pass / host 33 pass / smoke 120 passed / 0 failed）。只验隔离 dev 宿主与样例池公开 regression 样本，未验真实 DSH/Agent/模型，也不是 D06 的泄漏演练。 | 521fafef | 2026-12-19 |
| D05 | P0 | NOT RUN | 仅实测缺失样本 | 无样本启动出现错误；但未启用、角色不兼容、哈希变化等条件没有逐项在页面验证。 | — | 2026-12-18 |
| D06 | P0 | PASS | dev 宿主 8781 | 修复后用途筛选只剩「回归」，测试用途的 6 条样本不再出现在搜索可选项；后台用途隔离检查仍在。真实 Agent 从未运行，因此不等于完成了真实泄漏演练。 | e8305f80 | 2026-12-18 |
| D07 | P1 | NOT RUN | 未执行 | 未在资源页实际点击样本/算法接入入口生成任务并恢复失败。 | — | 2026-12-18 |
| D08 | P1 | NOT RUN | 未执行 | 未实测执行包搜索、恢复、复用流程。 | — | 2026-12-18 |
| D09 | P0 | NOT RUN | 未执行 | 未恢复历史执行包并核对字段、范围和运行身份。 | — | 2026-12-18 |
| E01 | P0 | PASS | dev 宿主 8781 | 不填目标/名称也能用默认值；实点一次「开始实验」生成执行包。只到生成阶段，未真正启动 Agent 搜索，不能算完整旅程通过。 | e8305f80 | 2026-12-18 |
| E02 | P0 | BLOCKED | dev 宿主替身 | dev uiWorkspace.startSession 是页面内替身，只显示指令，不创建真实会话；真实 DSH 宿主未验。 | — | 2026-12-18 |
| E03 | P0 | BLOCKED | 真实宿主/模型 | 没有让真实 Agent 接到指令并执行动作的证据。 | — | 2026-12-18 |
| E04 | P0 | PASS | dev 宿主 8781 | 生成后显示完整指令并提示检查后按 Enter 发送；不会显示真实运行。但同一提示声称已新建对话 Session，dev 替身里并未创建，属文案与替身不一致。 | e8305f80 | 2026-12-18 |
| E05 | P1 | PASS | dev 宿主 8781 | 默认半自动，开始按钮在表单底部；运行方式选项有说明，全自动标为暂未开放。 | e8305f80 | 2026-12-18 |
| E06 | P0 | PASS | dev 宿主 8781 | 全自动选项禁用并显示「暂未开放」，没有伪造调度。 | — | 2026-12-18 |
| E07 | P0 | PASS | dev 宿主 8781 + 全新 Chromium 上下文（仅 dev 默认半自动 fallback） | 修复前半自动启动走到 `run-session` 的 `E_NO_SESSION` 分支时只显示提示，仍停留新建页。修复后在首次启动与修复会话关联重试这两条 `E_NO_SESSION` fallback 后都调用 `onOpenMonitor(prepId)`。全新上下文实际点「开始实验」后，由探索页切到「实验监控」，运行选择框自动选中本次创建的 `prep-703cb7e890d3` 而非列表首项，浏览器发出对应 `run-monitor`，页面显示该实验名与运行记录，右下 dev 输入框收到完整启动指令；返回探索页改目标为复验名再启动，自动选中新的 `prep-f01f3fa44bca` 并再次进入监控，无错误提示或异常日志。证据：`artifacts/e07-acceptance.json`（10 passed / 0 failed）、`e07-acceptance.log`、`e07-01-monitor-direct.jpg`、`e07-02-second-launch.jpg`；另加 2 条客户端单测覆盖两条 fallback 均把同一指令交给工作区并打开监控。**未在真实 DSH `uiWorkspace.startSession` 成功路径或真实 Agent 上复验**；dev `startSession` 是显示指令的替身。 | fa376f63 | 2026-12-18 |
| E08 | P0 | PASS | dev 宿主 8781 | 修复前，真实鼠标双击只提交 1 次，但同一任务内 3 次 DOM 点击在 React 重渲染前发出 3 次 generate、3 次 run-start；新包只建出 1 个目录，随后 2 次 run-start 报 `state exists (use --overwrite)`。修复后，在 5 秒延迟的 generate 上，真实鼠标双击和同任务三连点都只发出 1 次 generate、1 次 run-start，新包 1 个，无错误；慢请求期间开始/生成按钮均禁用并显示正在启动/正在生成。只覆盖 dev 替身的客户端重入，不等于真实宿主多标签页、并发实例或重复会话审计。证据见 `artifacts/e08-before-fix-triple-click.json`、`e08-after-fix-triple-click.json`、`e08-double-submit.json`。 | 745e2974 | 2026-12-18 |
| E09 | P0 | NOT RUN | 未执行 | 没有在浏览器里分阶段注入保存包、建运行、建会话、提交、保存关联失败并恢复；仅有单元测试覆盖部分失败路径。 | — | 2026-12-18 |
| E10 | P0 | BLOCKED | 无真实模型 | 没有真实 next→execute→apply 持续推进记录。 | — | 2026-12-18 |
| E11 | P0 | BLOCKED | 无真实模型 | 没有真实多轮候选/评估，无法验证任何停止条件或用量口径。 | — | 2026-12-18 |
| E12 | P1 | PASS | dev 宿主 8781 + 新 Chromium 上下文 | 预算摘要始终显示 5 项，未设置项标出来源；时长 2 小时显示“最长 2 小时”，Token 1000000 显示“1000000 个（1M）”。提示明确写出 GEPA/ReAPO/RRSI 检查的运行次数、Worker 动作和 Token 上限，SkillOpt 检查运行次数与 Worker 动作但不检查 Token，LOO/baseline 只检查运行次数、LOO 无 Worker 且不支持目标分数；时长只限制派发、不中断在途请求，Token 在动作返回后记账、可能超限，均为口径说明而非真实消耗验收。切 SkillOpt 重新填入 Token 后实见“显示但不检查”说明。未验证真实消耗或硬中断。证据：`artifacts/test-results/d11-c07-acceptance.json`、`d11-c07-acceptance.log`、`d11-client.log`。 | bce3277e | 2026-12-19 |
| E13 | P0 | NOT RUN | 未执行 | 未验证真实停止/暂停/恢复、重复评估和迟到结果不覆盖终止状态。 | — | 2026-12-18 |
| E14 | P0 | NOT RUN | 未执行 | 未验证真实 Agent 崩溃、网络超时、缺工具、超长评估、心跳延迟等状态。 | — | 2026-12-18 |
| E15 | P0 | NOT RUN | 未执行 | 未在真实宿主刷新/重启后核对运行关联；仅有已有轮询/恢复的单测，本轮未重验。 | — | 2026-12-18 |
| E16 | P0 | NOT RUN | 未执行 | 没有两个并行实验核对状态、Candidate、文件、会话互不串扰。 | — | 2026-12-18 |
| E17 | P0 | BLOCKED | 无真实模型 | 没有真实结束事件、停止原因、最优候选和目标结论可核对。 | — | 2026-12-18 |
| E18 | P1 | PASS | dev 宿主 8781 | 界面明确说明探索分数不等于正式验证，GEPA 推荐 regression 不代表独立验证；真实 Proposal/PR 状态联动未验。 | e8305f80 | 2026-12-18 |
| F01 | P0 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F02 | P0 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F03 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F04 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F05 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F06 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F07 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F08 | P0 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F09 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F10 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F11 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F12 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F13 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F14 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F15 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F16 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F17 | P0 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F18 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F19 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F20 | P0 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F21 | P0 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F22 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F23 | P0 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F24 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F25 | P0 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F26 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| F27 | P1 | NOT RUN | 未执行 | 本轮没有真实 Agent 写入搜索事件，也没有构造隔离的历史/监控数据；未对监控页逐项点击、读图或核对图表数字。 | — | 2026-12-18 |
| G01 | P1 | NOT RUN | 未执行 | 本轮没有从 Trace 页面实际完成选择、生成归因任务、导入和新建实验的 DOM 路径；已有单测不等于通过。 | — | 2026-12-18 |
| G02 | P0 | NOT RUN | 未执行 | 本轮没有从 Trace 页面实际完成选择、生成归因任务、导入和新建实验的 DOM 路径；已有单测不等于通过。 | — | 2026-12-18 |
| G03 | P0 | NOT RUN | 未执行 | 本轮没有从 Trace 页面实际完成选择、生成归因任务、导入和新建实验的 DOM 路径；已有单测不等于通过。 | — | 2026-12-18 |
| G04 | P1 | NOT RUN | 未执行 | 本轮没有从 Trace 页面实际完成选择、生成归因任务、导入和新建实验的 DOM 路径；已有单测不等于通过。 | — | 2026-12-18 |
| G05 | P0 | NOT RUN | 未执行 | 本轮没有从 Trace 页面实际完成选择、生成归因任务、导入和新建实验的 DOM 路径；已有单测不等于通过。 | — | 2026-12-18 |
| G06 | P0 | NOT RUN | 未执行 | 本轮没有从 Trace 页面实际完成选择、生成归因任务、导入和新建实验的 DOM 路径；已有单测不等于通过。 | — | 2026-12-18 |
| G07 | P0 | NOT RUN | 未执行 | 本轮没有从 Trace 页面实际完成选择、生成归因任务、导入和新建实验的 DOM 路径；已有单测不等于通过。 | — | 2026-12-18 |
| G08 | P1 | NOT RUN | 未执行 | 本轮没有从 Trace 页面实际完成选择、生成归因任务、导入和新建实验的 DOM 路径；已有单测不等于通过。 | — | 2026-12-18 |
| H01 | P0 | NOT RUN | 未执行 | 没有真实候选，未从监控/候选直接生成提案。 | — | 2026-12-18 |
| H02 | P0 | NOT RUN | 未执行 | 未让隔离工作树执行任务并核对完整补丁；真实模型阻塞。 | — | 2026-12-18 |
| H03 | P1 | NOT RUN | 未执行 | 未打开有真实中文摘要/风险/回滚/验证状态的提案页。 | — | 2026-12-18 |
| H04 | P1 | NOT RUN | 未执行 | 未在浏览器用真实多文件 Diff 核对重命名、新文件、行号和长行。 | — | 2026-12-18 |
| H05 | P0 | NOT RUN | 未执行 | 未切换 baseline/main/上游/其它提案核对检出不变。 | — | 2026-12-18 |
| H06 | P0 | NOT RUN | 未执行 | 未核对父子版本、派生和不可变身份。 | — | 2026-12-18 |
| H07 | P0 | NOT RUN | 未执行 | 未验证固定版本组合、重复补丁与冲突定位。 | — | 2026-12-18 |
| H08 | P0 | NOT RUN | 未执行 | 未验证组合正式验证与单独验证的区分。 | — | 2026-12-18 |
| H09 | P1 | NOT RUN | 未执行 | 未核对 Proposal/Candidate/Trace/验证入口互通。 | — | 2026-12-18 |
| H10 | P0 | NOT RUN | 未执行 | 没有真实宿主 Agent 执行 PR 任务；未提交任何业务 PR。 | — | 2026-12-18 |
| H11 | P0 | NOT RUN | 未执行 | 未验证 PR 创建失败、已有 PR、鉴权、冲突基线等重试/派生。 | — | 2026-12-18 |
| H12 | P1 | NOT RUN | 未执行 | 未打开真实 PR 列表/详情核对 Draft/Review/CI 与上次已知值。 | — | 2026-12-18 |
| H13 | P0 | NOT RUN | 未执行 | 未用真实 merged/CI passed PR 核对与实验验证、多个 Proposal 的关系。 | — | 2026-12-18 |
| H14 | P1 | NOT RUN | 未执行 | 未走普通路径并统计人工确认/搬运次数；本轮没有真实交付。 | — | 2026-12-18 |
| I01 | P0 | NOT RUN | 未执行 | 未从有候选的 Proposal 进入验证页核对预选版本/样本。 | — | 2026-12-18 |
| I02 | P1 | NOT RUN | 未执行 | 未逐项核对 Runner、Judge、模型、重复次数、环境提示。 | — | 2026-12-18 |
| I03 | P0 | NOT RUN | 未执行 | 未验证缺真实 Runner/Judge/模型时提前阻止，不能把单测/smoke 当正式运行。 | — | 2026-12-18 |
| I04 | P0 | NOT RUN | 未执行 | 未做正式验证挂到固定版本、重复实验独立记录。 | — | 2026-12-18 |
| I05 | P0 | NOT RUN | 未执行 | 未实际隔离运行 baseline/candidate 并核对执行中被改后拒绝旧结论。 | — | 2026-12-18 |
| I06 | P1 | NOT RUN | 未执行 | 没有真实正式结果可核对首屏判定、图表和样本量。 | — | 2026-12-18 |
| I07 | P1 | NOT RUN | 未执行 | 未对比真实实验条件相同/不同项。 | — | 2026-12-18 |
| I08 | P1 | NOT RUN | 未执行 | 未核对逐样本表/热力图、b/c/n 解释。 | — | 2026-12-18 |
| I09 | P0 | NOT RUN | 未执行 | 未核对探索记录不混入正式验证帕累托。 | — | 2026-12-18 |
| I10 | P1 | NOT RUN | 未执行 | 未查看真实帕累托图的点名、单位、方向、前沿与点击。 | — | 2026-12-18 |
| I11 | P0 | NOT RUN | 未执行 | 未构造结果摘要不同导致误排除的场景。 | — | 2026-12-18 |
| I12 | P1 | NOT RUN | 未执行 | 未追溯打分器/样本/判定文件版本和来源。 | — | 2026-12-18 |
| I13 | P1 | NOT RUN | 未执行 | 未验证在线评估与远端样本池没有假入口；仅在文案/数据层看到已知限制，正式验收未做。 | — | 2026-12-18 |
| J01 | P0 | NOT RUN | 未执行 | 未修改本次实验参数后核对全局文件不变或其他运行不受影响；单测存在但不是本轮浏览器证据。 | — | 2026-12-18 |
| J02 | P1 | NOT RUN | 未执行 | 未切换全局表单/YAML 原文、保存、并发拒绝与备份恢复。 | — | 2026-12-18 |
| J03 | P1 | PASS | Python/浏览器 | 注册表 `param_help_gaps` 逐项检查全部内置循环 40 个实参的单位、示例、默认值与枚举解释，缺口非空时导入即报错；前端 `paramHelpCoverage`/`configHelpCoverage` 从注册表实参与默认值计算字段覆盖缺口。浏览器四个可选算法共 37 项实际有专属提示并逐项点击；LOO 3 项仅在注册表单测覆盖，不能算作浏览器覆盖。证据：`tests/self_evolution/test_loop_contract.py`、`dsh-plugins/dsh-rsi-observatory/test/client.test.mjs`、`artifacts/test-results/d11-client.log`、`d11-c07-acceptance.json`。 | bce3277e | 2026-12-19 |
| J04 | P1 | NOT RUN | 未执行 | 只看了 1440×1000 默认缩放亮色页；未测暗色、窄窗、125%/150%、长英文路径溢出。 | — | 2026-12-18 |
| J05 | P1 | PASS | dev 宿主 8781 | 开始实验在主表单底部，生成/恢复等其他动作在次要行或折叠中；首屏主按钮层级清楚。 | e8305f80 | 2026-12-18 |
| J06 | P1 | PASS | dev 宿主 8781 | 样本有名称复选框，类别点击与键盘聚焦后 Space 开关、半选状态有效；未做全页 Tab/Enter 顺序验收，只算部分通过。 | e8305f80 | 2026-12-18 |
| J07 | P1 | PASS | dev 宿主 8781 + client 单测 | 只算新建探索实验页及样本/预算前置错误范围。样本前置错误已合并为一条白话原因与下一步，位于角色样本区之后、高级算法设置之前；缺样本或切 ReAPO 后无可用 train/eval 时立即禁用开始/生成，程序触发禁用按钮也不发 generate，重选后才恢复；修正草稿会清掉旧校验错误。真实后端“多文件手填种子”错误有中文原因与下一步；延迟 generate 时按钮显示“正在启动…”/“正在生成…”，完成后显示执行包已生成与恢复入口；全自动明确标“暂未开放”，空池显示“没有可用样本”。浏览器 22/0、console 0，client 新增 3 条单测，见 artifacts/j07-acceptance.json 与 j07-01 至 j07-04 截图。局限：一般提交错误仍在操作区底部，未逐字段定位；已保存执行包的 launchIssue 按恢复入口保留；未逐页核对其他 Tab 的错误态，也未验真实宿主/Agent/模型。 | 98502188 | 2026-12-19 |
| J08 | P1 | NOT RUN | 未执行 | 未在多页面/弹窗返回后核对滚动、选择、草稿和未保存提示。 | — | 2026-12-18 |
| J09 | P2 | NOT RUN | 未执行 | 样本分页与每页 6 条已见；未做长列表、重复操作积累、定时器/DOM 性能验收。 | — | 2026-12-18 |
| K01 | P0 | FAIL | 仅 dev 部分 | 已用 Playwright 在隔离 dev 宿主真实 DOM 点击 A–E 若干路径；未在真实 DSH 宿主做 E/F 核心路径，也不是完整 A→I。 | — | 2026-12-18 |
| K02 | P0 | BLOCKED | 无真实模型 | 没有真实小预算多文件 GEPA 或更长预算多轮实验。 | — | 2026-12-18 |
| K03 | P0 | BLOCKED | 无真实模型 | 没有真实端点、执行记录、用量、耗时或诊断改善证据。 | — | 2026-12-18 |
| K04 | P1 | NOT RUN | 未执行 | 没有 100+ 候选/1000+ 事件压力数据或监控压力测试。 | — | 2026-12-18 |
| K05 | P1 | NOT RUN | 未执行 | 只做了短时手工走查，没有 1h/4h/8h 响应、内存、请求频率、DOM 测量。 | — | 2026-12-18 |
| K06 | P0 | NOT RUN | 仅慢请求与重复点击 | 本轮注入了 5 秒 generate 延迟，并验证同任务重复点击只提交一次（E08）；未注入断网、进程退出、页面重启、无效日志或其它竞争/重复事件，不能算 K06 通过。 | 745e2974 | 2026-12-18 |
| K07 | P0 | FAIL | 本地日志 | 记录了隔离 worktree、命令、测试输出与缺陷；没有真实模型预算、真实权限边界和全过程运行记录。 | — | 2026-12-18 |
| K08 | P0 | FAIL | 全部已跑测试 | 本轮实跑 client 97、host 33、smoke 120；Python 分两组实跑 189 + 110。新增参数提示六段与枚举解释、配方覆盖与未覆盖、预算摘要与口径边界、全部 40 个实参覆盖缺口、默认来源、提示键盘/悬停/点击固定/关闭状态、Tip 在异步 React updater 中读已清空 `currentTarget` 的回归、BUDGET_CHECKS 的 `skillopt` 标识、预算输入框缺失与段落在卡外的回归单测。仍 FAIL：自动推荐、scope-preview、预算校验、冲突按钮、半选等未各自补齐纯函数专项；真实宿主会话成功/失败路径没有端到端单测。日志：`artifacts/test-results/d11-client.log`、`d11-host.log`、`d11-workbench-smoke.txt`、`d11-python-selected.log`、`d11-python-observatory-arms.log`。 | bce3277e；此前 98502188、9b2d0126、521fafef、4c235963、4d12bec8 | 2026-12-19 |
| K09 | P1 | PASS | K09 干净 clone @ `d70bd582` + dev 宿主 8782 + 三个全新 Chromium 上下文（1440×1000、zh-CN） | 旧证据复用已有 prep，故本轮另建不含进度的干净 clone。首个动作前 `.s2-replay` 与 prep 目录均不存在。三条路径分用三个全新上下文，均不继承前一条的样本或草稿：① 不输入，点一次「开始实验」，自动进监控并选中 `skill-routing-hints-gepa`，发出 `generate`、`run-start`、`run-session`、`run-monitor`，落盘 1 包（8 个声明文件），manifest root 为本 clone、head 为 `d70bd582`，effective 有效且为 GEPA/gepa-default、population 4、target_runs 12，日志全空。② 实测鼠标加选与键盘 Space 开关 Tooling、取消单个可改方面后的半选与恢复、样本搜索/用途筛选/翻页/清空时跨页保留已选 4 条（含 `cpu-thread-switch`），清空后开始禁用并报白话缺样本原因；`target_runs` 为 -1、2.5 时就地报错并禁用，改为 8 后报错消失；填实验名称与独立优化目标后开始，自动进监控并选中 `D12-budget-tooling`，第二包 manifest.goal 与改后的 4 条样本、7 个可改方面均保留，effective target_runs 8 来源为「本次实验覆盖」，两包各 8 个声明文件。③ 全新上下文直切 ReAPO，3 条 regression 被移出，配方为 reapo-default，界面说明新算法需要 train 且开始禁用、无旧后端错误；重置并加选 Tooling 得 7 个文件 89.1 KiB，再切 ReAPO 出现「只支持单文本候选」冲突说明与「改用 GEPA（支持多文件）」按钮且开始禁用；点击后回 gepa/gepa-default、7 文件范围保留、冲突消失，但**不会自动恢复已移出的样本**（UX-04/06 已知残余），同页重选 1 条后开始恢复可用。三条路径后磁盘恰好 2 包，第三路径未生成包。证据：`artifacts/test-results/d12-k09-acceptance.json`、`d12-k09-acceptance.log`、`d12-k09-path1-monitor.jpg`、`d12-k09-path2-form.jpg`、`d12-k09-path3-conflict.jpg`、`d12-k09-path3-recovered.jpg`。**通过范围仅限 dev 替身在这三条路径上的表现**，不表示完整 A→I、真实 DSH 宿主/Agent/模型、压力、恢复或 1h 观察通过；K01 仍 FAIL、K07 仍 FAIL、K08 仍 FAIL。 | —（仅重验） | 2026-12-19 |
| K10 | P0 | PASS | Git | 只提交代码/测试/脱敏范围内的验收报告与工件；未提交执行包运行数据、凭据，也未碰主检出里的 alphaevolve 未提交工作。 | e8305f80 | 2026-12-18 |

## 环境和证据限制

- 浏览器走查覆盖新建实验页、导航和若干默认或展开视图；A06 另核对了 13 个默认或展开视图的可见文字与术语映射，但没有进入真实运行中的监控做读图验收，也没有覆盖所有详情或交互状态。真实运行相关 ID 的 NOT RUN 或 BLOCKED 仍是事实，不代表对应功能都不存在。
- 样例池当前只有 30 条搜索可用 regression 记录和若干 test/holdout 记录；没有真实 eval/dev/train 正式搜索样本。新手的「零配置可启动」是用回归样本走通的，界面明确标了警告，不能当作正式评测或改进收益。
- 工件在 [artifacts/](artifacts/)：截图为 Chrome headless 1440×1000 的整页截图；JSON 是从 DOM 读出的状态快照；两个 trace zip 是 Playwright trace；console 文件是实际浏览器日志。没有对截图逐张做 OCR 或脱敏处理，样本标题来自仓库 `eval/samples` 的公开 issue 记录。
- host/client/Python/smoke 测试通过不等于真实宿主、真实模型或清单逐项通过；测试计数见 Sunday-summary。

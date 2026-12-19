# 工作台新手路径验收小结

2026-12-18–19。结论是：新手现在可以不填配置、只点一次开始就生成执行包，也能在开始前看清要改哪些文件、样本为什么被移出、预算哪里不合法、多文件范围为什么会冲突；所选范围超过自动初始版本上限时，启动前会看到实际文件数与总大小、两项上限和可操作的缩小范围方法，重算期间不再沿用旧预览或允许开始；生成或建立运行状态还没返回时，连点只提交一次；修改本次实验参数时，也能逐项看清来源与叠加链，并与保存全局默认值分开；在没有真实会话接口的默认半自动路径上，点「开始实验」后自动进入本次实验的监控，不用回列表找；算法、配方、参数、已显示的预算、全局配置与验证字段也都有专属三段式说明，可选算法和配方会逐项列出，不再用「尚未登记专属说明」兜底。这个结论只覆盖隔离开发宿主里的界面和本地准备逻辑；真实宿主、真实 Agent、真实模型以及运行中的监控没有验收。

## 交付了什么

交付分支是 `stfdtj/rsi/workbench-ia`，没有 force push，没有改 main，也没有动主检出里未提交的 alphaevolve 工作。

- `1b59cbbd`：接入 RRSI 搜索循环与配方，并带上参数帮助及样本固定角色字段。
- `5079c562`：新手默认范围与样本、后端范围预览、预算校验、样本角色过滤、多文件算法冲突提示，及相关准备逻辑。
- `e8305f80`：补齐 Dev 宿主 favicon、测试与冒烟用例。
- `e90e106c`：加入本小结、验收矩阵、缺陷说明和 `artifacts/`。
- `745e2974`：修复开始、建立运行状态和重试的重复提交窗口，并补一条慢请求连点单测；E08 的修复前后证据见 `artifacts/e08-*`。
- `46201ba6`：逐项显示算法参数与预算的生效来源，说明注册默认、配方/全局策略与本次覆盖的顺序，并把「保存全局配置」作为独立动作写清；补两条客户端单测与插件 README，C09 的证据见 `artifacts/c09-*`。
- `c615f5e6`：切换优化对象、范围、运行配方或搜索算法时，在对应卡片内逐项说明对象、可改方面、种子、配方、算法、样本与本次参数预算会怎样变；当前算法不支持新对象时改用可用算法并说明原因。补两条客户端单测，B04 的证据见 `artifacts/b04-*`。
- `fa376f63`：首次启动和修复会话关联重试遇到 `E_NO_SESSION` 时，在把指令交给工作区后直接切到「实验监控」并选中本次实验；补两条客户端单测，E07 的证据见 `artifacts/e07-*`。没有修改真实会话接口，也没有把 E04 的 dev 文案不一致算作修好。
- `08db4b8a`：补齐归一化配置与预算的专属说明，按 profile、审批范围和样本分层生成带上下文的提示，把旧配置别名映射到新键说明；算法与配方选择器改为枚举当前全部选项并修正配方标签，预算不再落到通用兜底；充实验证页与探索页字段说明。补 3 条客户端单测，用真实引导、真实配置文件核对每个叶路径，并用浏览器走查 4 个 search 算法、5 个配方、44 个配置叶字段和 12 个验证字段，C05 的证据见 `artifacts/c05-*`。
- 其后的界面、测试与文档提交见 Git 记录；本轮最新为 `94e8caa6`（B12）：后端超限错误同时报告实际文件数、可读与精确字节大小、100 文件/512 KiB 两项上限，并指向可用的排除入口；前端重算时清空旧预览、标明正在计算并禁用开始与生成，成功预览明示上限且不截断。新增 2 条 Python 与 1 条客户端单测，B12 的证据见 `artifacts/test-results/d13-b12-*`。

交付按任务范围挑选了 RRSI 和 UX 修复相关文件。本地 main 上另有 300 余份知识与参考材料、项目记忆和运行状态快照，它们没有进入 fork；因此本地原测试树的完整树哈希不是交付哈希。交付后的代码文件与已验证版本一致。

## 实际点过的路径

在 Chromium 1440×1000、中文界面、隔离 dev 宿主 `http://127.0.0.1:8781` 上走了三段核心脚本、两组重复提交探针、C09 参数来源、B04 变更说明与 C05 提示覆盖验收，均正常退出；B04、E07 与 C05 另用全新浏览器上下文走查。K09 的 69 项与 B12 的 16 项分别在 `http://127.0.0.1:8782` 上完成，见第 9、10 条：

1. **第一次打开并开始（修复前走查，保留作为对照）**：首屏默认选中 Skills 的 5 个可改方面，推荐 3 条回归样本，范围预览显示 1 个文件 `skills/diagnose/SKILL.md · 21.4 KiB`。不填目标或名称，点一次「开始实验」，页面生成执行包并显示指令，当时仍停在新建页。没有启动真实 Agent；E07 修复后的同一默认路径见第 7 条。
2. **看范围、改样本、试错预算**：鼠标和键盘都能开关类别；Tooling 预览列出 7 个文件、合计 89.1 KiB；部分选中时 Skills 显示半选。搜索、用途筛选、翻页、跨页保留已选数、清空都可用。清空样本后开始按钮立即禁用，并就地说明缺少「评估样本」，不再出现旧后端串接错误。预算填 `-1` 或 `2.5` 会就地指出错误并禁用开始/生成；改回合法值后前端报错消失。
3. **换算法冲突与样本角色**：多文件 Tooling 范围下切到 ReAPO，出现“只支持单文本候选”的冲突说明，开始/生成禁用，并提供「改用 GEPA（支持多文件）」。点击后回到 GEPA/gepa-default，7 个文件的修改范围保留，冲突说明和按钮消失；但切 ReAPO 时已把 3 条 regression 移出，不会自动恢复，开始仍禁用；在同页重选至少 1 条样本后才恢复可用（保留 UX-04/06 的已知残余）。直接切到 ReAPO 时，原先勾选的 3 条 regression 被移出，界面说明移出了 3 条以及新算法需要 train 角色，没有旧的后端错误提示。
4. **慢请求与重复提交**：把生成执行包的请求延迟 5 秒后，真实鼠标双击「开始实验」只发出 1 次生成、1 次建立运行状态，只新建 1 个执行包。同一任务内连续触发 3 次点击在修复前会发出 3 次生成、3 次建立运行状态，导致 2 次 `state exists (use --overwrite)`；修复后同样只发出 1 次生成和 1 次建立运行状态，无报错。等待期间开始/生成按钮都已禁用。
5. **单次参数来源与全局保存边界**：修复前算法参数没有来源文字，预算提示含混。修复后默认 `population=4` 展开为「算法注册默认 4 → 配方 gepa-default 4」，`target_runs=12` 来自配方；在本次实验把两项改为 2、3 后，逐项来源切为「本次实验覆盖」，`generate` 请求只带这两项 override，执行包磁盘与 experiment spec 生效值都是 2/3。全新浏览器上下文回到 4/12，对照包也是默认值。配置管理页实际加载 `sleuth.config.yaml`，有唯一独立「保存全局配置」按钮和影响范围说明；没有点击保存，全程全局配置与配方文件的 sha256、字节数、mtimeMs 不变。显式配方与注册默认的链在页面与单测中都核对；未选配方时叠加全局策略只由纯函数单测覆盖，没有真实 policy 值走浏览器。
6. **选择变更逐项说明**：取消 Skills、只勾 Tooling、只勾一个 `diagnose.routing_hints`、直接切换优化对象时，对象/范围卡片内都会列出旧/新对象、范围增删的具体可改方面和数量、手工种子被清空，并在视口内停留可见。只勾 Tooling 不再改变算法、配方或已选样本；只勾一个 diagnose 子项时对象切回 skill，对象与范围的改变写在同一处。把本次 population 从 4 改为 2 后切到「不指定配方」，提示说明改用算法注册默认并叠加全局策略、本次覆盖清空，population 回到 4，样本不变；切回 gepa-default 再切 ReAPO，提示算法与配方旧新值、覆盖清空、移出 3 条样本和 train 角色要求。ReAPO 下再切到 Tooling 时改用 GEPA/gepa-default，说明不支持的原因、范围替换与种子清空。B04 的 30 项检查全部通过。
7. **启动后直接进入本次实验的监控**：全新上下文在探索页点「开始实验」，dev 宿主默认半自动路径的 `run-session` 返回 `E_NO_SESSION`，客户端照旧把指令交给 dev 工作区，同时自动切到「实验监控」。运行选择框选中新创建的 `prep-703cb7e890d3`，页面显示其目标名与新运行记录，实际发出同一 prepId 的 `run-monitor`；右下 dev 输入框收到 4290 字符的完整指令。再回探索页用另一目标名启动，自动选中新的 `prep-f01f3fa44bca` 并再次进入监控；两次都没有 alert、console error/warning、pageerror 或 requestfailed。这里只验证了 dev 的 fallback，没有真实 DSH 会话或 Agent 执行；E04 的 dev 会话文案仍未修。E07 的 10 项检查全部通过。
8. **逐项查看提示与选择器枚举**：探索页 19 个带标签字段都有专属三段式提示，20 项聚焦读取的浮层文本与字段提示一致，没有「尚未登记专属说明」。逐个切到 gepa、reapo、rrsi、skillopt，算法提示均枚举当前 4 个可选算法及名称，配方提示按当前 loop 列出注册配方、适用场景与推荐预算，不再出现 `[object Object]`；四次参数数量为 6、6、18、7，页面实际显示的预算字段为 1、2、2、2 个，均有默认/单位说明。配置管理页真实加载的 `sleuth.config.yaml` 有 44 个叶字段，全部有专属说明；抽查 schema、部署名、成本上涨比例、latency profile 覆盖与默认审批档位，聚焦后内容正确。验证设置页 12 个字段无缺，版本、重复次数、验收说明与执行包 id 的浮层均可读取，重复次数与表单显示一致为默认 1。C05 的 36 项检查全部通过，console 0、无失败请求。这里的 search 实际只走了 4 个算法，未验证真实 DSH/Agent。
9. **干净 clone 走三条核心路径（K09）**：另建只含已验提交 `d70bd582` 的 clone `D:\Record\ux-clean-d12`，在 `dev 宿主 8782` 上启动；首个动作前确认 `.s2-replay` 与 prep 目录都不存在。用三个全新 Chromium 上下文（1440×1000、zh-CN）重走前三条路径：① 不输入、只点一次开始，生成 `skill-routing-hints-gepa` 并自动进入该实验的监控；② 实点范围、半选、搜索/筛选/翻页/清空样本与预算校验后，以名称 `D12-budget-tooling`、独立目标、4 条样本和 `target_runs=8` 生成第二包；③ ReAPO 移出 3 条 regression，多文件冲突与改用 GEPA 的全程符合上述行为，重选 1 条后开始可用。最终 **69 passed / 0 failed**，两包各 8 个声明文件、manifest.root/head 指回该 clone 与 `d70bd582`，第一包 effective population 4、target_runs 12，第二包 target_runs 8 的来源为「本次实验覆盖」；三上下文日志与失败请求均为空，磁盘恰好 2 包。证据见 `artifacts/test-results/d12-k09-acceptance.json`、`d12-k09-acceptance.log` 及 `d12-k09-path1-monitor.jpg`、`d12-k09-path2-form.jpg`、`d12-k09-path3-conflict.jpg`、`d12-k09-path3-recovered.jpg`。只重验 dev 替身三路径，不等于完整 A→I 或真实宿主/模型运行。
10. **初始版本大范围超限的提示与恢复（B12）**：在提交 `94e8caa6` 之前，把 worktree 待提交的 `client.js` 与 `rsi_prep.py` 临时叠加到隔离 clone `D:\Record\ux-clean-d12`（HEAD `d70bd582`），继续用 `dev 宿主 8782` 和全新 Chromium 上下文（1440×1000、zh-CN）验收；验收后恢复 clone tracked clean。默认范围 1 文件 21.4 KiB，页面写明上限最多 100 文件、512 KiB，超出不生成也不截断。加选「调度与停止控制」后约 67 ms，界面已清空旧预览并显示“正在计算将授权的文件数与大小…”，「开始实验」与「生成执行包」均禁用；约 14.9 秒后真实返回超限，错误同时列出实际 434 个文件、5.93 MiB（6219011 字节）、两项上限（100 个文件、512 KiB＝524288 字节）和可用办法：取消部分可改方面、改选更少的范围，或在「高级设置 → 排除文件或目录」排除文件或子目录；并说明「额外指定文件或目录」只会增加文件，不能缩小范围。按提示排除 `scripts`、`eval/bench`、`eval/golden`、`eval/flow`、`eval/issue-replay`、`eval/ask`、`eval/interaction` 后，预览恢复为 4 个文件 34.2 KiB（35005 字节），告警消失，两按钮恢复可用。浏览器只发出 `mount`、`scope-preview`、`explore-state` 与预览重算请求，没有生成、建运行或开会话；clone 的 prep 前后仍只有 K09 两包，console 与失败请求为空。最终 **16 passed / 0 failed、errors=0**；证据见 `artifacts/test-results/d13-b12-acceptance.json`、`d13-b12-acceptance.log`、`d13-b12-limit.jpg`、`d13-b12-recovered.jpg`。只验超限反馈、禁用与恢复，不是性能验收：预览本身仍需约 15 秒；纯字节超限边界由 Python 单测 mock 覆盖，没有另跑浏览器，也不代表真实宿主/模型执行或生成了执行包。

结果：默认路径必填项 0，点开始 1 次，手工重复输入 0；多文件冲突有同屏改用入口；预算错误不会带病提交；慢请求期间连点不重复提交；C09 的 30 项浏览器检查全部通过，单次覆盖不会带回新上下文或写回全局配置；B04 的 30 项浏览器检查全部通过，切换对象、范围、配方与算法时都会在对应卡片内说明变化；E07 的 10 项浏览器检查全部通过，在 dev 默认半自动 fallback 上启动后直接选中本次实验监控；C05 的 36 项浏览器检查全部通过，当前可选算法/配方与配置、预算、验证字段都有专属说明；K09 的 69 项浏览器检查在无历史 prep 的干净 clone 上全部通过，两包与隔离结果见上；B12 的 16 项浏览器检查全部通过，超限前显示实际大小与两项上限、重算不沿用旧预览、按提示排除后恢复。没有真实任务运行、真实监控进度或收益数字。

## 还有哪里不好用

- **没有完成真实链路**：真实 DSH 宿主、真实 Runner/Judge 或模型、运行中的监控、归因闭环、正式验证都未验收；全自动仍明确标为暂未开放。执行包生成不等于运行成功。
- **操作仍有几处会误导**：切换优化对象或类别仍会替换范围并清空手工种子，现在会逐项说明，但没有「保留原选择」的阻止分支；从 GEPA 切 ReAPO 会移出 regression，再点「改用 GEPA」或直接切回 GEPA 都不会自动恢复，需要重选（UX-04/06 残余）；单独点「生成执行包」仍留新建页，E07 修好的是点「开始实验」后的默认半自动 fallback 路径，没有独立的运行详情页；提示里说已新建对话 Session，与 dev 替身的实际行为不一致（E04 未修）。
- **界面还不完整**：导航各入口之间的跳转没有逐项验；目录树未实现；只有回归样本可推荐，当前样例池没有 eval/dev/train 正式用途样本，ReAPO/RRSI 在此根目录仍没有可用 train 样本；较长样本标题仍是内部或公开 issue 描述；部分高级字段仍保留英文键名，但已有专属中文解释。清单里仍有大量条目没有运行，不能把本轮打开的这些路径读成全部通过。
- **大范围预览仍慢**：B12 已修好超限时的误导、可读性和禁用，但统计本身实测仍需约 15 秒；这次没有优化读取性能、增加取消或做并发改范围压力。纯字节超限边界只用 Python 单测覆盖。知识条目类别为何未显示更多文件也仍未定性。
- **测试缺口**：自动推荐、预算、半选、冲突等仍有部分只靠既有回归和浏览器走查，没有全部补成专项单元测试；C05 用真实引导与配置做了覆盖审计，但说明表仍需随新字段或新 loop 维护。重复提交目前只补了客户端守卫单测，多标签页、并发实例与真实宿主会话去重未验。K09 的干净 clone 短路径重验与 B12 的隔离 clone 验收已完成，但压力、故障注入、低性能设备、长时观察和真实数据量未验证。

完整状态见 `acceptance-matrix.md`：144 个 ID 中 **42 PASS、3 FAIL（K01、K07、K08）、1 NOT IMPLEMENTED、8 BLOCKED、90 NOT RUN**。PASS 都限于表中写明的环境，不能读成 144 项或整个产品通过。细节和复现命令见 `ux-defects.md`。

## 跑了哪些测试

以下以最新提交 `94e8caa6` 为准；较早轮次保留的结果会注明对象，不把旧数字算作本轮重跑。

- 浏览器走查脚本 `step1`–`step3`、`acceptance-step4.mjs`、`e08-unique-probe.mjs`、`c09-acceptance.mjs`、`b04-acceptance.mjs`、`e07-acceptance.mjs`、`c05-acceptance.mjs`、`c12-k09-acceptance.mjs` 与 `c13-b12-acceptance.mjs` 均退出码 0；C09 是 **30 checks passed / 0 failed**，B04 也是 **30 checks passed / 0 failed**，E07 是 **10 passed / 0 failed**，C05 是 **36 passed / 0 failed**，K09 是 **69 passed / 0 failed**，B12 是 **16 passed / 0 failed、errors=0**。截图、状态 JSON、日志见 `artifacts/` 与 `artifacts/test-results/`。B12 的浏览器验收在提交前用隔离 clone 叠加待提交的 `client.js`/`rsi_prep.py`，提交内容与验收内容一致。
- 插件客户端：**98 pass / 0 fail**；宿主：**33 pass / 0 fail**（`94e8caa6` 的 B12 回归实跑，日志见 `artifacts/test-results/d13-b12-client-test.txt`、`d13-b12-host-test.txt`；更早的 c05 等日志仍保留）。
- 工作台冒烟入口：**120 passed / 0 failed**（经 `workbench-smoke-run.mjs` 准备临时检出，在 B12 代码上实跑，日志见 `artifacts/test-results/d13-b12-smoke-test.txt`）。
- Python：`python -m unittest tests.self_evolution.test_rsi_prep -v` 在 B12 代码上实跑 **Ran 136 tests… OK**，含新增的 2 条超限边界与恢复单测；日志见 `artifacts/test-results/d13-b12-prep-test.txt`。本轮未重跑其它 Python 套件或全仓 discover，此前 214 项等结果是旧的准备脚本版本，不拿来代表本次改动后的总数。
- 这些都是不同粒度的检查，不能相加说成验收清单通过数。真实宿主、模型、线上监控验证为 0。

## 复验与工件

在交付分支的 worktree 里启动 `node dsh-plugins/dsh-rsi-observatory/dev/serve.mjs --root D:\Record\wt-workbench-ux --port 8781`，浏览器打开 `http://127.0.0.1:8781`。自动化脚本在本机 `D:\Record\ux-playwright\acceptance-step1.mjs`、`step2.mjs`、`step3.mjs`、`acceptance-step4.mjs`、`e08-unique-probe.mjs`、`c09-probe.mjs`、`c09-acceptance.mjs`、`b04-acceptance.mjs`、`e07-acceptance.mjs`、`c05-acceptance.mjs`、`c12-k09-acceptance.mjs` 与 `c13-b12-acceptance.mjs`，运行时设置 `NODE_PATH=D:\Record\ux-playwright\node_modules`。`acceptance-step4.mjs` 会把 `generate` 请求延迟 5 秒后分别模拟鼠标双击和同任务三连点；`e08-unique-probe.mjs` 使用唯一包名复现修复前的并发建立状态失败；`c09-probe.mjs` 采集修复前参数与来源，`c09-acceptance.mjs` 用两个全新浏览器上下文核对本次覆盖、默认对照、执行包落盘与独立全局保存入口。C09 脚本未点击保存全局配置。`e07-acceptance.mjs` 用中文时间戳生成唯一目标名，两次启动都核对自动选中的 prepId、监控页面、run-monitor 与 dev 输入框指令；它不启动真实 Agent。`c05-acceptance.mjs` 先滚动字段并等待其稳定再聚焦读取浮层，逐项核对探索字段、4 个算法、配方、参数、已显示预算、44 个配置叶字段与 12 个验证字段；它不保存全局配置，也不执行真实实验。K09 重验用 `c12-k09-acceptance.mjs` 对干净 clone `D:\Record\ux-clean-d12` 启动 `dev/serve.mjs --port 8782 --root D:\Record\ux-clean-d12`；脚本用三个全新 Chromium 上下文实际点击，核对页面、网络载荷与落盘包，不改 clone 的 tracked 文件。复跑前只清该 clone 的 `.s2-replay`，不把旧 prep 算作本次结果。B12 用 `c13-b12-acceptance.mjs`（脚本固定连接 8782）：本轮验收时 clone 仍是 HEAD `d70bd582`，只在验收前把 worktree 待提交的 `client.js`/`rsi_prep.py` 复制进去，结束后已恢复 clone tracked clean；脚本只改预览范围和排除输入，不点击开始或生成。提交后若要从源码复跑，应在该隔离 clone 检出 `94e8caa6`（或另建提交 `94e8caa6` 的 clone）再启动 8782；恢复成 `d70bd582` 的原代码不会出现 B12 的新提示。

截图和状态在 `artifacts/`；运行时控制台输出、测试日志和旧版对照截图（`artifacts/before/11-filter-test.jpg`）一并保留。较早的交付截图从 1440×1000 原始 PNG 转码为 1200×833 JPEG 以控制仓库体积；C09 的 7 张是 1440×1000、质量 50 的 JPEG，由本机原始 JPEG 转码以控制入库与上传体积。原始 PNG、C09 原始 JPEG、原始 Playwright trace 压缩包和录制数据留在本机验收目录，没有入库。E08 的 `e08-before-fix-triple-click.json` 与 `e08-after-fix-triple-click.json` 是唯一包名探针修复前后的实际输出，`e08-double-submit.json` 是修复后的双击/三连点对照。C09 的 7 张截图、`c09-acceptance.json`（30 项检查明细）和 `c09-acceptance.log` 在 `artifacts/c09-*`；修复前探针在 `artifacts/before/c09-probe.json` 与 `c09-probe.log`；交付代码上的客户端、宿主和冒烟日志在 `artifacts/test-results/c09-*.txt`。验收使用包名 `c09-override-20261218-140129` 与 `c09-control-20261218-140129`，只在隔离 worktree 的运行目录生成，不入库。E07 的 `e07-01-monitor-direct.jpg` 与 `e07-02-second-launch.jpg` 是两次点击启动后直接进入所选实验监控的页面，`e07-acceptance.json` 与 `e07-acceptance.log` 记录 10 项检查全部通过，`e07-rpc.json` 与 dev 输入的原始长指令留在本机验收目录、不入库；对应交付日志在 `artifacts/test-results/e07-*.txt`。截图没有做脱敏裁切，样本标题来自仓库已有公开样本；工件没有包含凭据或凭据日志。监控截图只展示已进入实验、尚无真实运行的初始状态与 dev 指令替身，不是真实 Agent 运行画面；收益图表没有做，也不以示意图代替。

C05 的 4 张截图 `c05-01-algorithm-enum.jpg` 至 `c05-04-validation.jpg` 是 1440×1000、质量 50 的直接 JPEG，分别展示 RRSI 算法枚举、配方枚举、真实全局配置成本字段与验证设置字段的专属提示。`c05-acceptance.json` 与 `c05-acceptance.log` 记录 36 项检查全部通过；交付代码上的客户端 81、宿主 33、冒烟 120 项通过日志在 `artifacts/test-results/c05-*.txt`。生成过程中的失败截图没有入库。

B12 的页面证据是 `artifacts/test-results/d13-b12-limit.jpg`（超限红色告警、实际 434 个文件/5.93 MiB、两项上限及高级设置排除输入区）与 `d13-b12-recovered.jpg`（按提示排除后 4 文件 34.2 KiB 预览、没有告警、两按钮恢复可用），都是 Chromium 1440×1000 的直接 JPEG，未裁切或二次压缩。`d13-b12-acceptance.json` 与 `d13-b12-acceptance.log` 记录 16 passed / 0 failed、errors=0，以及初始预览、重算加载、超限、排除后恢复、实际网络动作、clone 前后两包和日志空的结果；`d13-b12-client-test.txt`、`d13-b12-prep-test.txt`、`d13-b12-host-test.txt`、`d13-b12-smoke-test.txt` 是提交 `94e8caa6` 上的回归日志。原始探针与较长输出留在 `D:\Record\ux-playwright\`，不入库；验收后 clone 已恢复 tracked clean，运行目录未新增 prep，也未入库任何运行数据或凭据。

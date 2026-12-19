# UX 缺陷与残余（2026-12-19）

本轮修复在隔离 worktree 完成，并已推送到 fork 的 `rsi/workbench-ia`；交付提交链为 `1b59cbbd`（RRSI 接入）→ `5079c562`（界面与 prep 修复）→ `e8305f80`（测试与宿主支持）→ `e90e106c`（报告与工件）→ `745e2974`（E08 重复提交修复）→ `46201ba6`（C09 参数来源与独立全局保存）→ `c615f5e6`（B04 目标、范围与算法变更说明）→ `fa376f63`（E07 启动后直接打开实验监控）→ `08db4b8a`（C05 搜索、配置与验证字段说明）→ `98502188`（J07 样本前置校验与草稿旧错清理）→ `9b2d0126`（C02/C03/C04 算法对照、基线与 LOO 说明和 GEPA 示例）→ `521fafef`（D04 样本列表紧凑显示与详情预览）→ `4c235963`（A05 实验导航收拢为两级）→ `4d12bec8`（A06 中文术语、首次解释与高级范围公开名）→ `bce3277e`（C06/C07/C08/E12/J03 参数与预算说明、默认来源和覆盖报告）→ `94e8caa6`（B12 超限提示与预览重算禁用；其后证据与文档提交见 Git 记录）。实际浏览器环境是隔离的 dev 宿主：此前各条为 `http://127.0.0.1:8781`，K09 干净重验与 B12 为 `http://127.0.0.1:8782`。B12 验收使用只含已验提交 `d70bd582` 的 clone `D:\Record\ux-clean-d12`，在提交 `94e8caa6` 前把 worktree 中待提交的 `client.js` 与 `rsi_prep.py` 临时复制进去验收，随后恢复 clone 的 tracked clean，未把验收改动提交到 clone；它不是从 `94e8caa6` 重新 clone 后跑的。B11 只重验单文件种子的既有行为，未改产品代码；验收时同一 clone 已检出 `4d21f8b4` 且 tracked clean（没有临时叠加），用 `dev 宿主 8781` 和新浏览器上下文，运行目录原有两个 K09 包，验收后新增四个 B11 包。B14 交付提交为 `c1a016d8`（证据 `f8bf8786`、`11008270`、`1ca2e2ed`、`e1a0fd92`）；验收时 clone 已检出 `5124f868`、tracked clean、运行目录仍是原有 6 包，`dev 宿主 8781` 的 `/client.js` 每次从 worktree 读取当轮修复后、当时尚未提交的 `client.js`，Python 后端与归因数据来自 clone，因此是未提交前端源码加已提交 clone 后端的组合，不是从新提交重新 clone 后验收的。B14 的归因数据由 clone 的 `evolve.workbench_attribution` `catalog()` 与 `analyze()` 对样例诊断 Trace `traces/d16-b14-plan.yaml` 生成，不是真实 Agent 或模型运行。J02 修复的交付提交为 `84938407`（证据 `44366986`、截图 `928d69b6` 与 `00d375b8`）。J01/J02 验收时 clone 仍检出 `5124f868`，把 worktree 当轮改后的 `scripts/rsi_prep.py` 临时叠加进去（与当时未提交的 worktree 文件同哈希），`dev 宿主 8781` 从 worktree 读取当轮 `client.js` 与 `host/index.js`，Python 后端、配置与运行时目录来自 clone；这是未提交前端/后端修复加已提交 clone 配置和数据的组合，不是从 `84938407` 重新 clone 后验收的。验收真实保存并外部并发写入 clone 的 tracked `sleuth.config.yaml`，每次由脚本恢复，最终回到原始 sha256 `35e1c07a575ea571e8a7c58ff0c95790e4d8674cf10aaa4532a516bab5b957de`；clone 的 prep 目录始终是原有 6 包，新增的只有 gitignore 下的运行时配置备份。页面、React DOM、`host/index.js` 请求处理和 Python `rsi_prep.py` 都是真实文件；`uiWorkspace.startSession` 是页面内替身，没有真实 DSH 宿主、真实 Agent 或真实模型。下面的“通过”只指这一段环境观察到的事实。 D05 修复的交付提交为 `a44bbe95`（证据 `700a6d75`，截图 `78f00642`、`0094c1e5`、`f37957f5`、`2d82e48d`、`59a2b653`、`743f200a`）。D05 验收时 clone 仍检出 `5124f868`，把 worktree 当轮修复后的 `scripts/rsi_prep.py` 临时叠加进去（与当时未提交的 worktree 文件同哈希 `91e168f1…`）；`dev 宿主 8781` 从 worktree 读取 client/host，Python 后端、配置与运行时来自 clone；样本库是本次在 clone 运行时创建的 4 条合成回归样本，验收后已删除，**不是从 `a44bbe95` 重新 clone 后验收的**。

证据目录在本文件旁的 `artifacts/`；完整本地原始日志另在 `D:\Record\ux-acceptance\`。截图没有做脱敏裁切，样本标题来自仓库 `eval/samples` 的公开 issue 记录，不含凭据或客户案例。

E09 修复的交付提交为 `18d6a6ed`，单测提交为 `7244c765`。验收用本机 Playwright 测试宿主 8783，加载 worktree 真实的插件 host、client 和 Python 准备脚本，root 为隔离 clone `D:\Record\ux-e09`。会话阶段用记录 create/prompt/bind 的本地假 `sessionController`，只验证 host/client 的失败恢复编排与真实 Python 持久化；未连接真实 DSH 会话、模型或 Agent。

本轮 F01/F21 修复提交为 `c5c45cd7`，单测提交为 `c1e4d006`；验收 JSON 与回归日志提交为 `31109fdf`，六张截图分别提交为 `d6ce9fa6`、`8abcc979`、`099dbeb9`、`093c71cf`、`03a6acc0`、`3d60f730`（证据末端为 `3d60f730`）。验收用隔离 clone `D:\Record\ux-f21`（仍检出 `87c4093b`，临时叠加 worktree 当轮改后的 `scripts/rsi_prep.py`，未提交到 clone）、dev 宿主 8784 与新 Chromium 上下文；dev 宿主从 worktree 读取 `client.js` 与 `host/index.js`，Python 由 clone 执行。三个运行由真实 `experiment arms` CLI 处理合成文本并写入 clone 运行时目录：两个已收尾，一个停在 pending reflect 且绑定合成会话 ID；`run.json` 的部分展示字段由种子脚本覆写以固定测试时间。没有真实 DSH 会话、模型、Agent 或正式评估；dev 宿主没有 `sessionController`，关联会话状态不可读。F21 的修复前后浏览器检查在第三个运行加入前完成，F01 检查在加入后进行。验收时修复尚未提交，提交内容与验收代码一致；验收后 8784 已停止监听。

## 已修复

### UX-01 P0：首次打开没有默认范围和样本，点“开始实验”后才发现缺样本

**用户操作**：以全新状态打开“实验 → 新建与探索 → 新建实验”，不碰任何配置，直接点“开始实验”。

**预期**：不知道 Region、样本角色和预算的新手也能按默认值启动，或至少一开始就看见需要改什么。

**实际**：修复前没有默认范围、没有选中样本、没有有效预览；按钮看起来能点，点下去才被后端拒绝。第一次看到的是范围 JSON 和空样本区。

**根因**：新建草稿只填了 target/loop/recipe，没有把可推导的范围和一小批可用样本放进草稿；范围预览接口当时也还不存在。

**修复**：

- `lib/client.js` 增加 `applyRecommendedDraft`、`recommendedEvalSamples`：Skills 目标默认授权其全部可改方面和首个组件；GEPA 样本为空时推荐至多 3 条 active、非 test/holdout/retired 的样本。归因带入的草稿不调用这段自动推荐。
- `scripts/rsi_prep.py` 新增 `scope-preview` 动作并注册到 `host/index.js`；前端按实际授权文件列表预览数量与大小。空范围、无 Git 基线或接口失败时显示原因，禁用开始/生成。

**已验证**：新 Chrome 窗口首屏自动勾选 5 个 diagnose 可改方面、3 条 regression，预览 1 个文件 21.4 KiB，开始按钮可用；一次点击生成执行包。见 `artifacts/03-initial-state.json`、`03-first-open-fixed.jpg`、`04-after-start.jpg`、`17-before-switch-samples.json`。

**残余影响**：样例池只有 regression 搜索可用，没有 eval/dev/train；推荐是“能用”的默认，不是独立正式评测。界面明确标注“均为已启用的回归样本，不代表独立正式验证”。真实 Agent 并未执行该包。

### UX-02 P0/P1：范围直接显示 JSON，类别名和 Tooling 说明会误导，半选状态不清

**用户操作**：在“允许修改的范围”看勾选项、隐藏的细项，并尝试只选 Tooling。

**预期**：范围用用户能读的类别、数量、文件路径和大小解释；Tooling 不应让人以为包含了全部分析器；部分选中可见。

**实际**：修复前范围详情是 JSON 原文，Region 名称直接占主界面，Tooling 提示“工具脚本、分析器与数据处理逻辑”；取消 Skills 后类别没有稳定的半选表达；高级入口说明不够明确。

**根因**：范围数据直接序列化展示，类别标签与提示是手写文案且和权限实际登记项脱节；类别 checkbox 没有设置 `indeterminate`。

**修复**：

- 类别显示为“诊断技能（Skills）/ 工具脚本（Tooling）/ 知识条目（Knowledge）”；Tooling 提示改为“当前只登记了源码获取工具与源码目录；不包含全部分析器”。
- 预览改为 `授权文件预览` 列表（每项路径 · 字节数）；状态显示“已选 N 个可改方面，将授权并纳入初始版本 M 个文件（总大小）”；说明只改授权文件、不写评分/安全/范围外文件。预览条目多时默认折叠。
- 高级入口改为“高级设置：逐个选择可改方面与额外路径”；类别 checkbox 设置 `aria-checked` 半选并在 ref 上同步 `indeterminate`。
- RRSI 的 20 个参数在 `scripts/evolve/loops/registry.py` 补了专属中文 `param_help`；预算项增加了普通中文标签、单位与占位说明。

**已验证**：鼠标加 Tooling 后预览 7 个文件共 89.1 KiB；只留 Tooling 时 6 个文件 67.7 KiB；再勾一个 diagnose 子项时 Skills 为 indeterminate 且只新增该子项；Tab 聚焦 Tooling 后 Space 可关/开。见 `artifacts/06-after-tooling.json`、`07-only-tooling.json`、`08-partial-state.json`、`08-partial-category.jpg`。

**残余影响**：没有目录树或路径搜索（B05，NOT IMPLEMENTED），仍需预览列表与手输 include/exclude；全部参数/全局字段未做到逐项专属提示。切换目标对象或只勾 diagnose 子项时静默改写优化对象与清空种子的问题已在 B04 修复，见下文「B04 修复」；修复后仍会自动改写范围/对象，只是逐项说明，不提供「保持原选择」的阻止分支。

### UX-03 P0：test/holdout 样本出现在搜索样本列表并被允许勾选，后端却会在启动前拒绝

**用户操作**：在样本区的“按样本用途筛选”选“测试”，再勾选或不清空原有选择并尝试开始。

**预期**：既然受保护用途不能进入搜索，就不应在这里列为可选项。

**实际**：修复前用途下拉可选“测试”，列出 6 条 `vllm-ascend-*` test 样本且复选框可勾；清空后启动仍由后端报“样本用途隔离”类错误。见修复前 `artifacts/before/11-filter-test.jpg`。

**根因**：前端 `canUseSample` 只排除 retired，没有和 `rsi_prep.py` 的用途隔离逻辑对齐；建议样本函数则自己排除了 test/holdout，两套规则不一致。

**修复**：`canUseSample(sample, loop)` 统一排除 retired 以及 purpose=test/holdout；Explore 的 SampleChecks 传入当前算法对象；用途下拉从可用样本生成，不再出现“测试”。提示说明 test/holdout 不会列入搜索选项。

**已验证**：修复后首屏可用样本 30 条，用途下拉只有 `["全部用途","回归"]`；选回归后第 2 页仍显示 6 条/页且已选数保留。见 `artifacts/11-filter-regression.json/png`、`09-search-cpu.json`、`10-page2.json`、`03-initial-state.json`。真实 Agent 未运行，所以这是前端选项隔离验收，不等于完成了真实数据泄漏演练。

### UX-04 P0/P1：选着 regression 切到 ReAPO/RRSI 时，仍保留旧选择，随后才报“固定 train 角色不能收 regression”

**用户操作**：在 GEPA 下已有自动推荐的 3 条 regression，直接切换搜索算法为 ReAPO。

**预期**：切换前/后立刻告诉用户哪些样本不再适用，并把它们移出选择或要求重选，而不是保留到启动才报错。

**实际**：修复前切换算法只重置 override，不清理样本；ReAPO 的 train 角色拿到 regression，后端拒绝。前端也无从知道某个算法有固定角色。

**根因**：`_loop_row` 未把 `LoopSpec.fixed_roles` 暴露到 bootstrap；前端只按 retired 过滤样本；切换算法没有数据清理。

**修复**：

- `scripts/rsi_prep.py::_loop_row` 增加 `fixedRoles`；`tests/self_evolution/test_rsi_prep.py` 断言每个 loop 的值与 `get_loop(...).fixed_roles` 一致。
- `canUseSample` 在固定角色算法下排除 regression；SampleChecks 提示“只从 train 角色取固定训练样本”。
- `chooseLoop` 按新算法过滤各角色已选样本，提示移出数量并告知新算法要求的角色；清空本次 override 的提示保留。

**已验证**：新 Chrome 窗口首屏已选 3 条 regression，直接切 ReAPO 后 3 条被移出、可选列表为空，提示“已从搜索角色移出 3 条… 新算法要求 train 角色，请在对应样本区重新确认”，开始/生成此时仍可点但启动时缺少样本会被后端拒绝。见 `artifacts/17-reapo-drops-samples.json/png`、`17-reapo-drop-console.txt`。另有 `test/client.test.mjs` 新单测覆盖“保留仍合法的 eval 已选样本、移出 regression、显示提示”。

**残余影响**：样例池当前没有 train 样本，ReAPO/RRSI 不能在这个根目录直接启动；需要先在资源/样本池准备合法训练样本。切换回 GEPA 不会自动恢复被移出的 regression。ReAPO 的 eval 角色下仍显示旧 GEPA 通用提示“GEPA 把已启用的回归样本…”，文案对新算法不完全贴合。

### UX-05 P0：非法预算/目标值可以提交执行包

**用户操作**：展开“编辑配置”，把“最多评估次数（target_runs）”改成 `-1`，再改成 `2.5`。

**预期**：就地指出大于 0、必须是整数，开始/生成按钮不可用；不能把非法值交给后端或执行端。

**实际**：修复前参数输入缺校验，负数或小数仍可尝试生成，错误靠后端拒绝或更晚暴露。

**根因**：前端没有遍历有效预算和目标的校验层；disabled 条件只覆盖 busy/多文件冲突（当时冲突也还没有）。

**修复**：`budgetErrors` 检查所有非空预算有限且 >0，`target_runs/worker_calls/tokens` 必须整数，maxSeconds >0，目标分数在 0–1；预算输入改为 number 并带 aria-label、min、step；错误以 `role=alert` 列在按钮下方；开始/生成同时检查预算错误、范围预览错误和多文件冲突。最长运行时间清空/0 时说明“不设时间上限”。增加“恢复推荐值”重置本次 override/预算/目标。

**已验证**：`-1` 显示大于 0 错误且两按钮 disabled=true；`2.5` 显示整数错误；改回 12 后预算错误消失。见 `artifacts/14-budget-negative.json/png`、`14-budget-fraction.json`、`14-budget-restored.json`。

**残余影响**：只实际逐项测了 target_runs；其他预算字段、工作组限制与跨字段组合未覆盖。清空样本后前端仍允许点开始（后端拒绝），旧后端错误在修改草稿后也可能继续显示。

### UX-06 P0：多文件范围下选择只支持单文本的算法，限制到启动才说明

**用户操作**：勾选 Skills + Tooling（7 个文件），选择 ReAPO。

**预期**：看到为什么不适用、不能点击开始，并有一个一键改用支持多文件算法的办法。

**实际**：修复前没有前端冲突检测；用户可能直到后端报错才发现。

**根因**：bootstrap 已有 `supportsFiles`，但新建页没有把它和当前预览文件数、当前算法联合起来用。

**修复**：`previewCount > 1 && currentLoop.supportsFiles === false` 时显示 `role=alert`，说明“当前范围有 7 个文件，但 reapo 只支持单文本候选…”，禁用开始/生成，并显示按钮“改用 GEPA（支持多文件）”；点击只切算法并沿用冲突处理。算法/配方选择附近也标明“仅支持单文本候选”。

**已验证**：切 ReAPO 后出现冲突文案和按钮，开始/生成 disabled=true；点“改用 GEPA”后算法回到 gepa、预览 7 个文件仍在、冲突消失。见 `artifacts/15-switch-reapo-conflict.json/png`、`16-after-use-gepa.json/png`。

**残余影响**：改为 GEPA 后原本被 UX-04 移出的样本不会自动恢复，需要重新选（证据 `16-after-use-gepa.json` 中已无样本）。若要保留样本，可先切算法再改范围，但当前没有“保留原样本”的恢复入口。

### UX-07 P1（新建实验页已收口）：缺少样本的错误引用不存在的“样本页”，多条技术错误串接

**用户操作**：清空所有已选样本，再点开始；以及选择 ReAPO 时缺少 train 样本。

**预期**：一句白话讲清“在新建实验上方的样本角色区勾一条”，最好直接禁用/定位到样本区。

**实际**：后端错误提示引用不存在的页面（如“在样本页选择样本”）；清空后一次返回 4 条串接文本，结尾是英文 `ExperimentSpec 校验失败：samples are required`。

**根因**：rsi_prep 三处文案沿用旧信息架构；校验把多个层级的错误都追加到同一数组，前端用分隔符拼成一个框。

**修复**：

- 后端三处文案改指向“新建实验的样本角色区”；前端改了按钮 `aria-label` 与就地预算错误。
- `lib/client.js` 增加纯函数 `sampleDraftCheck(boot, draft)`：按当前算法与配方需要的角色，用样本池过滤 active、非 test/holdout 的可用项（固定 train 角色的算法不接受 regression），统计每个角色已选数量；不存在、已停用或不适用于当前算法样本分别计入失效选择。它不调用评测，也不改变草稿。
- 样本未满足要求时，在角色样本区之后、折叠的高级算法设置之前渲染一个 `role=alert`（`aria-label="样本未满足当前算法要求"`），合并为一条白话错误：先说明“还不能开始：请先补齐本次实验需要的样本”，再逐条指出缺少哪个角色、应在下方哪个样本区勾选，或当前池没有可用样本并给出准备样本或改用 GEPA 的下一步。紧邻的一行说明补齐后提示会自动消失，正常时则说明这里只检查用途和选择、不代表评测已运行。
- 开始实验与生成执行包按钮同时禁用；`generate()` 开头也调用预检，禁用按钮被程序触发时不发 RPC。
- 草稿变化后清空旧的提交错误：增删样本、改对象或范围、切算法或配方、改初始版本、选覆盖参数、载入种子文件与恢复推荐值都会清除旧错误。已保存执行包的 `launchIssue` 保留，因为它带重试入口，不是过期的草稿校验错误。

**已验证**：client 单测 **84 passed / 0 failed**（本轮新增 3 条：样本角色与失效选择纯函数、清空后即禁用且旧错清除/不再提交、切 ReAPO 移出 regression 且无可用池时阻止提交）；host **33 / 0**，smoke **120 / 0**。隔离 dev 宿主上的 `j07-acceptance.mjs` **22 checks passed / 0 failed，console 0**（真实 React DOM、真实 host 与 `rsi_prep.py`，无真实 DSH/Agent/模型）：

- 空白新页已有 3 条回归评估样本，开始与生成可用；清空后立即出现唯一相关 alert，原文含“还不能开始：请先补齐本次实验需要的样本。”和“缺少「评估样本（eval）」……”，位于角色样本区之后、高级算法设置之前；不再出现旧的“还没有选择实验样本”串接或 `ExperimentSpec` 英文尾。开始与生成均禁用，在 DOM 上触发禁用按钮事件也没有 `generate` 请求。
- 重选一条即可使提示消失、两个按钮恢复；切 ReAPO 后 3 条 regression 被移出，可选项显示“没有可用样本”，alert 同时指出缺少 train 与 eval、当前池没有可用项并给出“登记并启用适用的样本，或改用 GEPA”；切回 GEPA 不自动恢复旧选择，提示改为要求勾选一条，勾选后才恢复。
- 真实 `rsi_prep.py` 对“多文件范围 + 手填单文本种子”返回的中文错误会显示，包含原因与“请留空由固定基线自动建立 C0，或缩小到单文件范围”；清空初始版本后该旧错误消失，样本提示没有出现，按钮仍可用。该次 generate 只调用一次。
- 用路由把一次 `generate` 故意延迟 1.6 秒，等待期间开始与生成按钮分别显示“正在启动…”和“正在生成…”并禁用；返回后出现“执行包已生成：……”与“执行包与恢复操作”，错误框为空。首次打开时全自动执行单选禁用并标明“暂未开放”，无可用样本池显示“没有可用样本”。

证据：`artifacts/j07-acceptance.json`、`j07-acceptance.log`、`j07-01-no-samples.jpg`、`j07-02-reapo-blocked.jpg`、`j07-03-generating.jpg`、`j07-04-generated.jpg`；正式回归日志 `artifacts/test-results/j07-client-test.txt`、`j07-host-test.txt`、`j07-smoke-test.txt`。本地原始输出在 `D:\Record\ux-acceptance\`。

**残余影响**：一般后端提交错误仍显示在操作按钮下方的提交结果区，并未按字段就近归类；本轮实测的多文件手填种子错误就仍离种子控件较远，只是原因和下一步完整。`launchIssue` 在修改草稿后继续保留，这是已保存执行包的恢复入口，不是本轮未清的旧校验错误。J07 只按“新建探索实验页的加载/空/错误/不可用/完成反馈与样本、预算前置错误”记通过，未逐页核对实验监控、提案、交付、归因和资源的全部错误态；真实宿主、Agent 与模型也未验，见 `acceptance-matrix.md` 的 J07 行。

### UX-08 P2：dev 宿主 favicon 404 污染控制台，难以判断 UI 是否真有错误

**用户操作**：打开 dev 宿主页面并观察 console/请求失败。

**预期**：验收记录里的错误只剩真实页面错误。

**实际**：修复前每次都有 `Failed to load resource: 404`；页面功能正常但 console 噪声会掩盖真错误。

**根因**：`dev/serve.mjs` 只处理 `/`、`/client.js` 等，没有 `/favicon.ico`。

**修复**：`dev/serve.mjs` 对 `/favicon.ico` 返回 204。重启 dev 后台进程后，`03-console.txt`、`05-scope-samples-budget-console.txt`、`17-reapo-drop-console.txt` 只剩 React DevTools 提示，没有 error 或 HTTP 4xx。此修复只作用于 dev 宿主，不是产品页面。

### UX-09 P0：生成请求未返回时，同一任务重复点击会重复提交生成和运行状态

**用户操作**：在 dev 宿主切到慢连接的 5 秒生成请求，连续点击「开始实验」；另用脚本在同一任务内连续触发 3 次按钮点击，模拟 React 还没把按钮禁用状态画出来时的重入。

**预期**：即使请求还没返回，开始/生成只提交一次；按钮显示等待状态并禁用。

**实际**：真实鼠标双击本身只提交 1 次。同一任务内 3 次点击修复前会发出 3 次 `generate` 和 3 次 `run-start`。使用唯一包名时只建出 1 个执行包目录，第 1 次运行状态建立成功，另 2 次得到 `error: state exists (use --overwrite)`；界面同时显示成功和失败提示。

**根因**：`generate`、`startRun`、`retryLaunch` 只依赖 React 的 `busy` 状态禁用按钮；同一任务里按钮重渲染前，后续点击仍能进入处理函数，函数自身没有同步重入保护。

**修复**：在 `lib/client.js` 的 `ExplorePanel` 增加分别保护生成、建立运行状态、重试的同步标记；进入异步操作前立即置位，完成或失败后在 `finally` 复位。生成内部自动调用建立运行状态时两个标记独立，不会互相挡住。新增 `test/client.test.mjs` 的慢请求连点单测（第 72 条）。

**已验证**：修复后 5 秒延迟请求中，真实鼠标双击与同任务三连点都只发出 1 次 `generate`、1 次 `run-start`，只新建 1 个包且无错误；等待期间两个按钮均禁用并显示「正在启动…」/「正在生成…」。见 `artifacts/e08-before-fix-triple-click.json`、`e08-after-fix-triple-click.json`、`e08-double-submit.json` 和 `e08-after-fix-*.jpg`。只验证客户端单页面重入；多标签页、并发进程和真实宿主会话去重没有验证。

### UX-10 P0：单次参数来源与优先级不可见，全局保存动作不明确

**用户操作**：在新建实验里查看算法参数、展开预算编辑，把本次 `population` 从 4 改为 2、`target_runs` 从 12 改为 3；另打开「配置管理」寻找保存全局默认值的入口。

**预期**：每项能看出当前值来自算法注册默认、配方还是本次覆盖，并能理解这些层的顺序；单次修改只进入当前执行包；保存全局默认值是独立动作，且说明会影响哪些实验。

**实际**：修复前算法参数区没有来源或优先级说明，预算提示只笼统写「参数来自 loops 默认、recipe 与全局策略；只改本次实验，不写回配置文件」。用户可以改数值，却无法从界面判断哪一层在生效，尤其不知道显式配方与全局策略的关系。配置管理的保存按钮只写「保存」，说明只写「这里保存全局默认值」，也未讲清它与单次生成执行包的边界。修复前探针见 `artifacts/before/c09-probe.json`、`c09-probe.log`，界面参数区没有来源文字。

**根因**：`explore-state` 已返回逐项 `paramDetail`、`budgetDetail` 及每项的 `source`、`layers`，但 `ExplorePanel` 只取了 `effective.params`、`effective.budget` 的值，没有展示来源。配置管理本来是独立页签和保存函数，但按钮和说明没有把保存对象写清。

**修复**：

- `lib/client.js` 新增 `configSourceName` 与 `configSourceText`，把来源转成算法注册默认、配方、全局策略或未显式配置的循环默认值，并展开生效链；本次覆盖单独标为「来源：本次实验覆盖」并显示被覆盖的原链。新增 `CONFIG_PRECEDENCE_HINT` 说明实际顺序：先取算法注册默认；**显式选了配方时**叠加该配方，**未选配方时**才叠加全局策略；本次实验覆盖最后生效。覆盖只写当前执行包，不改配方或全局配置。
- 每个算法参数字段和每个预算字段逐项显示来源；预算仍显示正整数/正数提示。「不指定配方」选项和配方提示改为「算法注册默认 + 全局策略」，不再写含混的「使用算法默认参数」。
- `ConfigPanel` 说明改为全局默认值保存后影响之后新建的实验，生成执行包不会改动这里；保存按钮改为「保存全局配置」。`README.md` 同步说明。
- `test/client.test.mjs` 新增两条测试（第 73、74 条），覆盖逐项来源渲染、修改后的覆盖链、独立全局保存按钮与说明，并用纯函数断言补了未选配方时的策略叠加链和循环默认值来源。后端 Python 未改。

**已验证**：隔离 dev 宿主 `http://127.0.0.1:8781` 上，`c09-acceptance.mjs` 在真实 Chromium DOM 实跑 30 项检查，30 通过、0 失败，页面 console、pageerror 和请求日志为空。默认界面 `population=4` 显示「来源：配方 gepa-default；生效链：算法注册默认 4 → 配方 gepa-default 4」，`target_runs=12` 来源为配方，`cost_increase_ratio` 仅来自算法注册默认；两个编辑区均显示优先级说明。上下文 A 只改本次 `population=2`、`target_runs=3`，两项来源切换为本次覆盖并保留原链；`generate` 请求的 override 精确是 `{params:{population:2},budget:{target_runs:3}}`，执行包磁盘的 `effective-config.json` 与 experiment spec 生效值为 2/3、来源为本次覆盖，`experiment.yaml` 摘要与 manifest 一致。全新浏览器上下文 B 回到 4/12，生成请求不带旧 override，对照包磁盘也是 4/12。配置管理页实际加载 `sleuth.config.yaml`，有唯一「保存全局配置」按钮和上述说明；没有点击保存。全程全局配置与 `config/rsi/recipes/gepa-default.yaml` 的 sha256、字节数、mtimeMs 前后完全一致。

证据：`artifacts/c09-acceptance.json`、`artifacts/c09-acceptance.log` 与 7 张截图 `artifacts/c09-01-default-algorithm.jpg` 至 `artifacts/c09-07-config-management.jpg`；C09 交付上的 `client 74 / host 33 / smoke 120` 测试日志在 `artifacts/test-results/c09-*.txt`。Python 未改，214 项通过结果是此前保留的结果。

**残余影响**：验收仍在隔离 dev 宿主，未启动真实 Agent 或模型；它证明逐项来源、优先级文案、请求中的 override 与执行包落盘隔离，不证明真实运行中并发实例或全局保存的竞争行为。未实际执行全局保存，所以保存成功、并发拒绝与备份恢复仍未验（J02 仍 NOT RUN）。显式配方与注册默认的链在浏览器实核；未选配方时叠加全局策略的链只在纯函数单测中核对，没有用真实 policy 配置走浏览器。既有 dev 替身、真实宿主与监控等残余不因本条关闭。

### B04 修复 P0：切换优化对象、范围或算法时说明哪些选择会改变

**用户操作**：在新建实验表单换优化对象（例如从「诊断说明与流程」切到「分析工具」）、取消或添加资产类别、只勾一个 diagnose 可改方面、切换运行配方或搜索算法。

**预期**：每次改变都在当前选择附近说明：哪个选择变了，范围新增或移出了哪些具体项，种子是否清空，算法、配方、样本或本次参数预算会怎样变；不静默改成其他选项。

**实际**：修复前从 Tooling 只勾一个 `diagnose.routing_hints` 时，优化对象静默变为 skill，手工种子被清空，没有提醒；未修改过覆盖时切换配方没有任何提示，算法切换的说明写在长表单底部，容易滚出视野。旧证据是 `artifacts/08-partial-state.json`。

**修复**：

- `lib/client.js` 新增 `loopChangePlan`、`scopeChangeNotice`、`expandScopeIds`、`orderedScopeIds`、`seedHasContent` 等纯函数，统一计算切换算法/配方时的配方回退、本次覆盖清空与样本过滤，以及对象或范围变更前后的对象、范围增删和种子变化说明。
- 表单新增独立的内联变更说明状态，分别在「02 允许修改的范围」和「03 搜索与评估」卡片里以 `role="status"` 显示。范围或对象变更列出旧/新对象、新增与移除的可改方面 ID 和数量、种子清空；算法或配方变更列出旧/新算法与配方、参数和预算将按新设置重算、本次覆盖清空、移出样本数量和新算法要求的角色。说明不再写到长表单底部。
- 范围或对象变更在目标、组件或算法未变时保留已加载的生效参数，避免范围增减让参数区消失；仅当新对象不再支持当前算法（如 ReAPO 下切到 Tooling）时，改用 GEPA 或首个可用算法，并在同一条说明里写清原因和随之发生的配方、覆盖与样本变化。仍然会替换为目标对象的全部可改方面并清空种子，只是明确告知。
- `test/client.test.mjs` 新增 2 条测试（第 75、76 条），覆盖纯函数的对象/范围/种子与算法切换说明，以及从 ReAPO 切到不支持的对象时回退 GEPA 的界面行为。

**已验证**：隔离 dev 宿主 `http://127.0.0.1:8781` 加全新 Chromium 上下文（1440×1000、中文界面），`b04-acceptance.mjs` 30 项检查全部通过，页面 console、pageerror 与请求失败日志为空。实际覆盖：取消 Skills 时说明移除项；只勾 Tooling 时对象切为分析工具并列出新增范围，算法、配方与样本保持不变；只勾 `diagnose.routing_hints` 时对象切回 skill、列出新增项并说明种子清空；直接从对象下拉切 Tooling 时列出移除项并说明种子清空；把 population 改为 2 后切到「不指定配方」，说明参数预算改用算法注册默认并叠加全局策略、本次覆盖清空且 population 回到 4；切回 gepa-default 后切 ReAPO，说明算法与配方旧新值、覆盖清空、移出样本数和 train 角色要求；ReAPO 下再切 Tooling，自动改用 GEPA/gepa-default 并说明原因。变更说明和截图时的位置都在视口内。

证据：`artifacts/b04-acceptance.json`（30 项检查明细）、`artifacts/b04-acceptance.log`、截图 `artifacts/b04-01-partial-scope.jpg` 至 `artifacts/b04-05-retarget-fallback.jpg`；交付代码上的客户端 76、宿主 33、冒烟 120 项通过日志在 `artifacts/test-results/b04-*.txt`。Python 未改，214 项通过结果是此前保留的结果。

**残余影响**：切换对象或类别仍会自动替换范围并清空手工种子，没有「保留原选择」的阻止分支；被移出的样本不会自动恢复，需要在对应样地区重新确认。未支持新对象时改用其他算法是自动回退，只覆盖了从 ReAPO 切到 Tooling 这一条；说明里只写参数与预算将按新设置重算，没有逐项列出每个参数的旧值与新值。验收仍在 dev 宿主，未覆盖真实宿主、真实 Agent、模型运行或重启后的状态。

### E07 修复 P0：点击「开始实验」后直接进入刚创建实验的监控

**用户操作**：在「实验 → 新建实验」保持默认半自动运行方式，点「开始实验」，不回头打开「实验监控」或在运行列表里找刚才的包。

**预期**：启动请求建立运行状态后，页面自动切到「实验监控」，并选中本次点击对应的实验；切换实验或多次启动时也一样。

**实际**：修复前，宿主没有 `sessionController` 时 `run-session` 返回 `E_NO_SESSION`，客户端进入「新建会话或用剪贴板兜底」的分支，只显示「实验运行状态已建立；可在实验监控查看」和会话提示，仍停留在新建页，见旧的 `artifacts/04-after-start.jpg`。这正是 dev 默认半自动路径；列表里有旧的 prep 记录时，还需要用户自己认出新生成的那个。

**根因**：`run-session` 成功、人工执行和保存会话关联重试的成功分支已经调用 `onOpenMonitor(prepId)`，但首次启动与 `retryLaunch` 的两条 `E_NO_SESSION` fallback 分支只 `setNotice`，漏了导航。`E04` 的提示文案不一致是另一个问题，本次没有修改。

**修复**：在 `lib/client.js` 两条 `E_NO_SESSION` fallback 中，把完整指令交给现有 `startAgentSession` 后，分别调用 `onOpenMonitor(selected.id)`（首次启动）与 `onOpenMonitor(issue.prepId)`（修复关联重试）。已有的 `onOpenMonitor` 会同时设置本次 `monitorRun` 并切到监控页，因此 `MonitorPanel` 以该 prepId 为初值读取详情，不依赖列表顺序。`test/client.test.mjs` 新增 2 条测试（第 77、78 条），用带 `uiWorkspace.startSession` 与工作区列表的替身验证两条 fallback：指令原文一致、工作区 ID 正确、回传的 prepId 正确；绑定失败后的第一次点击仍不误导航。未改宿主、Python 或真实会话实现。

**已验证**：隔离 dev 宿主 `http://127.0.0.1:8781`，全新 Chromium 上下文，1440×1000 中文界面，`e07-acceptance.mjs` 实跑 **10 passed / 0 failed**。首次点「开始实验」后自动进入监控，运行选择框值为新创建的 `prep-703cb7e890d3`，选中文本含本次目标名，页面出现该实验名与新的运行记录；浏览器实际发出 `run-monitor` 的 `prepId` 与 `runId` 都为 `prep-703cb7e890d3`；右下 dev 输入框收到 4290 字符的完整启动指令（含「实验运行状态已建立」「arms next」与「执行受控实验」），`role=alert` 0 条，console error/warning、pageerror、requestfailed 均为空。再返回探索页用另一个目标名启动，自动选中新的 `prep-f01f3fa44bca` 并再次进入监控，无错误。这证明在当前 dev 的 `E_NO_SESSION` fallback 路径上，用户不用手动点监控或从列表找实验；没有证明真实 DSH 的 `run-session` 成功分支、真实 Agent 会按指令开始执行。

证据：`artifacts/e07-acceptance.json`、`e07-acceptance.log`、`e07-01-monitor-direct.jpg`、`e07-02-second-launch.jpg`；原始 `e07-rpc.json` 留在本机验收目录。交付代码上的客户端 78、宿主 33、冒烟 120 项通过日志在 `artifacts/test-results/e07-*.txt`。Python 未改，214 项通过结果是此前保留的结果。

**残余影响**：通过范围仅限 dev 宿主默认半自动启动与修复关联重试的 fallback。`run-session` 成功后的真实 DSH 会话打开仍只由既有单测覆盖，没有真实宿主证据；人工执行与运行详情入口未重测；E04 的 dev 文案仍写「已新建对话 Session…按 Enter 发送」，与替身实际只显示指令不一致，不能据本次通过把它标为修好。监控只证明成功进入并请求了该实验详情，尚未有真实运行中的进度、停止或恢复证据。

### C05 修复 P0：算法、配方、配置、预算与验证字段都有专属说明

**用户操作**：在新建探索实验页查看算法、配方、参数、预算与高级字段的提示；在配置管理页查看全局字段；在验证设置页查看各输入项说明。

**预期**：当前可选的每个算法、配方、参数、已显示预算字段、全局配置叶字段和验证字段，都能说明它是什么、起什么作用、修改后会怎样，并给出适用默认或示例；不能把通用兜底文案当作专属说明。

**实际**：修复前只有部分 RRSI 参数和少数固定字段有专门帮助；算法与配方选择器只解释当前选择，不枚举其他可选值；预算提示在缺说明时会落到「尚未登记专属说明」。配置还使用旧键名和旧字段名，而页面实际展示的是归一化后的键，导致说明对不上。

**根因**：说明表只覆盖局部字段，没有随真实引导注册表和归一化后的配置结构生成完整覆盖；选择器说明只读当前值；验证和探索表单的若干字段仍用短提示或缺失提示；配方标签误把对象传给标签函数，显示为 `[object Object]`。

**修复**：在 `lib/client.js` 扩充专属说明表，覆盖归一化后的配置字段、预算、算法参数、配方及验证/探索表单。用别名表把旧配置键映射到新键的说明，按 profile、动态审批范围和样本分层生成带上下文前缀的说明。算法和配方选择器改为枚举当前可用项，列出名称、ID、描述、角色、文件支持、推荐预算与当前选择，修正配方标签调用。预算不再使用通用兜底。另加覆盖审计助手，以真实引导、真实 `sleuth.config.yaml` 与当前全局配置的每个叶路径核对三段式说明、loop 参数、配方文本和选择器枚举。`test/client.test.mjs` 新增 3 条测试（第 79–81 条）。

**已验证**：隔离 dev 宿主 `http://127.0.0.1:8781`，Chromium 1440×1000、中文界面，`c05-acceptance.mjs` 实跑 **36 passed / 0 failed**，console error/warning、pageerror、requestfailed 均为空。探索页 19 个带标签字段、20 项聚焦提示逐项与字段提示一致；逐个切换 gepa、reapo、rrsi、skillopt，算法提示均枚举全部 4 个 search 算法及名称，配方提示枚举当前 loop 的注册配方、说明与推荐预算，参数数分别为 6、6、18、7，已渲染预算字段（1、2、2、2 个）均有默认/单位说明。配置管理页真实加载的 44 个叶字段无缺；抽查 schema、`deployment.name`、`maximum_cost_increase_ratio`、latency profile 覆盖与默认审批档位均出现专属内容。验证页 12 个字段无缺，版本、重复次数、验收说明、执行包 id 的聚焦提示与实现一致，重复次数显示默认 1，不再是「留空」。

证据：`artifacts/c05-acceptance.json`、`c05-acceptance.log` 与 `artifacts/c05-01-algorithm-enum.jpg` 至 `c05-04-validation.jpg`；交付代码上客户端 **81 pass / 0 fail**、宿主 **33 pass / 0 fail**、冒烟 **120 passed / 0 failed**，日志在 `artifacts/test-results/c05-*.txt`。Python 未改，214 项通过结果是此前保留的结果。

**残余影响**：说明表仍需随新增字段或新 loop 维护；审计覆盖本 worktree 当前引导全部 loop 参数与 5 个配方，但浏览器只实际切换了 gepa/reapo/rrsi/skillopt，且 `alphaevolve`、`reapo-retry` 并未在此 worktree 注册，没有核对其页面说明。通过范围是 dev 宿主的提示文本和枚举，未验证真实 DSH 宿主、Agent 执行。当轮未关闭的 C07 已由 UX-21 关闭，J07、E04 也已按各自范围记 PASS；这不代表真实宿主、Agent 或模型执行已验证。

### C02/C03/C04 修复 P1：新建实验页给出算法对照、基线/LOO 用途与 GEPA 过程示例

**用户操作**：在「实验 → 新建与探索 → 新建实验」比较可选算法各适合什么任务、需要什么样本、循环自己何时停、是否支持多文件；想先理解基线和 LOO 能做什么；或第一次接触 GEPA，想知道失败反馈怎样产生并保留多个候选。

**预期**：页面能从当前注册表列出全部算法而不是只描述当前选择；样本要求和停止条件不混入本次目标或预算；基线、LOO 这类辅助循环不伪装成普通搜索算法；GEPA 的过程有可跟读的例子，并明确示例不是本次结果，探索读数不能替代独立正式验证。

**实际**：修复前只显示当前算法的公开名称、描述与多文件支持。GEPA 只有一句白话描述和 5 词解释，没有失败反馈、候选保留与反思步骤的连贯例子；SkillOpt、ReAPO、RRSI 有标签与描述，但 LOO、baseline 的适用场景没有在普通搜索界面交代。

**根因**：算法选择的文案围绕当前草稿和下拉选项编写，没有把 bootstrap 中全部 loop 的注册信息转成对照表；GEPA 的保留规则只存在于后端实现说明，页面没有可读的流程示例。

**修复**：

- `lib/client.js` 增加 `LOOP_GUIDE` 与纯函数 `loopGuideRows(boot)`，从真实注册表的 `loops` 枚举全部算法，输出适合任务、如何产生候选、所需样本、循环自身停止条件、多文件限制和角色。公开名、类型与角色沿用已有标签；未知循环退回注册表描述与通用预算停止说明，不凭名称猜行为。`AlgorithmGuide` 组件在新建探索页的子页签之后、双列表单之前渲染为默认折叠的全宽卡片「算法对照与 GEPA 示例（含基线、LOO）」。计划中曾考虑放在右侧窄栏，但 1440 视口下右列仅约 378 px，装不下六列可读的对照表，因此放在双列之前并在窄屏的表格容器内横向滚动。
- 表格六列为算法、适合什么任务、如何产生候选、所需样本、循环自身何时停、多文件，表头带 `aria-label="全部注册算法对照表"`，每行标公开名、类型，并对当前主算法加「当前」标记。样本列按注册表角色写明评估（eval）、训练（train）、开发（dev）或审计（audit）及固定 train 限制。表下另写明当前新建实验表单还会单独要求勾选 eval，所以 ReAPO、RRSI 除 train 外还需 eval，SkillOpt 除 train 与 dev 外还需 eval；这层界面要求与注册表角色不是同一件事。停止列只描述循环自身，表下再说明本次还受目标分数、各项预算和人工停止控制。
- 单独说明基线与 LOO：搜索下拉只列 gepa、reapo、rrsi、skillopt；baseline 只评当前版本 C0、不产生新候选，普通搜索可在算法设置里勾选已有的「加一条未改动基线对照臂（control）」，同组给出未改动读数并增加评估消耗；LOO 逐条去掉审计单元后比较同一组样本，只做审计、不生成新改法，本页不提供其启动入口。
- 同卡增加 GEPA 示例小节，先用一行声明 S1、S2、S3 与分数是假设示例、不是本次运行结果或真实评分，再用四步说明：初始 C0 的三条得分 0/1/0 及两条失败原因；分别反思出 C1、C2 并在同一组三条样本重评；按每条样本保留未被全面压过的候选、淘汰被全面压过的版本；从尚未反思的保留候选继续到预算用完、全样本满分且无成本退化、候选数上限或无候选可反思。收尾再说明最终候选只代表搜索读数，仍要在独立正式验证流程重跑。
- 样式只为指南容器和表格加最小改动：`.rsi-guide-wrap` 负责窄屏横向滚动，表格固定布局并设最小宽度，单元格允许换行。`test/client.test.mjs` 新增两条测试，一条核对真实形状的六个循环与未知循环回退，另一条在完整运行时渲染 ExplorePanel，核对默认折叠、展开后的六行、当前标记、脚注、基线/LOO 说明、GEPA 四步示例与搜索下拉仍只含四个搜索算法。未改后端、Python 或算法实现。

**已验证**：隔离 dev 宿主 `http://127.0.0.1:8781`、全新 Chromium 上下文、1440×1000 中文界面，`c234-acceptance.mjs` 实跑 **26 passed / 0 failed**，console warning/error、pageerror、requestfailed 与 HTTP≥400 均为空。初始卡片折叠且位于表单双列之前，宽约 1180 px；展开后表头与六行顺序为 baseline、gepa、loo、reapo、rrsi、skillopt，只有 GEPA 带「当前」标记。切换主算法为 ReAPO 后标记移到 ReAPO，表仍六行。1440 下页面宽 1440，指南容器与表格无横向溢出，单元格都在表内。展开高级算法设置后可见未改动基线对照臂复选框，键盘聚焦说明提示显示它会在同一批样本增加一次基线评估与对应消耗。另实跑并保存本轮客户端 **86 pass / 0 fail**、宿主 **33 pass / 0 fail**、冒烟 **120 passed / 0 failed**；Python 未改，214 项通过结果是此前保留的结果，不称为本轮重跑。

证据：`artifacts/c234-acceptance.json`、`artifacts/c234-acceptance.log`、`artifacts/c234-01-collapsed.jpg`（默认折叠首屏）、`c234-02-guide-open.jpg`（展开后视口）、`c234-03-guide-table.jpg`（表格）、`c234-04-guide-full.jpg`（完整指南卡）；测试日志在 `artifacts/test-results/c234-client-test.txt`、`c234-host-test.txt`、`c234-workbench-smoke.txt`。为适应远端推送大小，仓库内 02、03、04 三张截图保持原始像素尺寸，仅重编码为较低质量 JPEG（质量 20、50、20），未裁切；压缩前原图留在 `D:\Record\ux-acceptance\`。

**残余影响**：通过范围是新建探索页的说明、表格呈现与既有控件，不是算法运行记录。没有真实 Agent、模型、候选生成或评估；示例和表格的循环停止条件不能证明真实循环按此执行。LOO 仍没有启动入口，本次只是把它的用途与入口边界写清；baseline 对照臂没有实际开启或运行。指南信息来自当前 worktree 注册表，以后修改 loop 的角色、停止条件或多文件支持时需同步维护 `LOOP_GUIDE`，未知循环只能退到通用说明。浏览器只验收 1440×1000 亮色默认缩放，没有核对窄屏、暗色、放大、键盘全流程或初次使用者能否不看文档复述。K08 仍为 FAIL：新增两条客户端单测，但真实宿主会话与真实评估等仍有测试缺口；整体目标的其他条目状态未因本节通过而改变。

### D04 修复 P1：样本列表不再被长标题挤散，可查看来源、类型与输入预览

**用户操作**：在「新建探索实验 → 评估样本」查看默认样例列表，想辨认一条长标题样本，并在不改变勾选的情况下核对它的来源、类型、用途、输入、适用对象、版本与路径。

**预期**：列表行保持稳定高度，复选框和查看入口位置固定；标题过长时只显示短标题与省略号；样本详情按需打开，展示真实输入预览，但不展示答案或评分规则。

**实际**：修复前，列表直接把原始标题全量铺在复选框后。最长的一条为 166 字符，是一整段问题描述，换行后把行高和复选框位置撑散；页面没有样本详情入口，也看不到来源、类型、输入、适用对象、版本或路径。

**根因**：旧 `SampleChecks` 在 `label` 内直接输出 `item.title`，列表没有单行限制，也没有详情状态；启动数据里的样本行只带编号、状态、用途、对象类型、来源类别、路径和标题，页面没有调用已有的样本 `read` 动作。

**修复**：

- `lib/client.js` 的 `SampleChecks` 将每行改为 `.rsi-sample-row`：左侧 `label` 保留复选框与「编号 · 短标题」首行，新增 `sampleCompactTitle` 把连续空白压成一个空格、最多保留 32 字后加省略号，完整原始标题只放进 `title` 悬停属性；第二行显示「用途 · 状态」。右侧「查看详情」是 `label` 之外的独立按钮，有固定宽度且不收缩，行高不随标题增长。
- 列表与分页下方渲染样本详情卡，复用现有 `prep('read', { kind: 'sample', id })`，没有新增后端动作或改 Python。详情依次显示样本 ID、来源、类型、用途与状态、适用对象、版本、路径、输入预览和期望字段。来源为对象时序列化显示；类型标签与「适用对象」说明沿用 `scripts/evolve/object_types.py` 的描述；输入是真实 `sample.input` 的格式化 JSON；期望字段只列 `expectedKeys` 的名称。界面不渲染 expected 值、rubric 或 digest，版本直接采用后端返回值（本次样例为「未记录」）。
- 详情只在点击后读取；请求带递增序号，切换样本、收起详情或切换算法后旧响应不覆盖当前内容，读取失败显示后端原因并可重试。底部「关闭」与行内按钮都可收起详情。探索页与验证表单都把 `props.prep` 传给 `SampleChecks`；首次浏览器点击发现探索页漏传后已补上并用单测固定，真实点击也确认读取成功。
- `test/client.test.mjs` 新增三条测试：短标题与详情字段、输入一致且不展示答案/rubric/摘要；读取失败、过期响应忽略与重试；探索实验的样本列表实际收到页面 `prep`。未改 host、Python 或 API。

**已验证**：隔离 dev 宿主 `http://127.0.0.1:8781`、全新 Chromium 上下文、1440×1000 中文界面下，`d04-acceptance.mjs` 实跑 **18 passed / 0 failed**，console warning/error、pageerror、requestfailed 与 HTTP≥400 均为零。6 行样本均保留独立复选框与详情按钮；最长标题 `cpu-cache-miss` 的原始标题长 166 字符，行内显示编号与 32 字短标题及省略号；各行复选框左缘均为 157 px，行高 40–41 px，按钮不与复选框重叠，1440 视口无页面级横向溢出。实际点击该行「查看详情」只发一次 `read`，详情显示来源 `msprof docs/zh/best_practices/cpu_cache_miss_conflict.md（MindStudio 26.2.0.B060_001）`、类型「诊断回放（diagnosis）」、适用对象「历史 issue 回放：把现象重新跑一遍诊断。」、版本「未记录」、路径 `eval/samples/cpu-cache-miss.yaml`；输入预览解析后与真实响应 `sample.input` 完全一致，期望字段为 `case、confidence、resolution`，文本中不含答案、rubric 或摘要值。查看、收起和关闭均未改变已选 3 条及选择摘要，输入预览无横向溢出。本轮另实跑 client **89 pass / 0 fail**、host **33 pass / 0 fail**、冒烟 **120 passed / 0 failed**；Python 未改，214 项通过结果沿用上轮，不称为本轮重跑。

证据：`artifacts/d04-acceptance.json`、`artifacts/d04-acceptance.log`、`artifacts/d04-01-compact-list.jpg`（未打开详情时的紧凑列表）、`artifacts/d04-02-detail-source.jpg`（详情与来源字段）、`artifacts/d04-03-detail-card.jpg`（详情卡）、`artifacts/d04-04-detail-input.jpg`（输入预览与期望字段）；测试日志在 `artifacts/test-results/d04-client-test.txt`、`d04-host-test.txt`、`d04-workbench-smoke.txt`。截图保持脚本直接输出的 JPEG（视口图 1440×1000、详情卡 756×441），未裁切或二次压缩。

**残余影响**：版本显示「未记录」是后端当前返回值，不表示样本没有版本；输入预览来自后端 `read` 返回的 `input`（后端按 4000 字符上限裁剪），不是另从磁盘完整读取文件；期望字段只展示名称，不提供受保护答案或评分内容的查看入口。通过范围是隔离 dev 宿主、1440×1000 亮色默认缩放与样例池公开 regression 样本（标题来自仓库公开 issue 记录），没有验证真实 DSH 宿主、Agent、模型、窄屏、暗色或键盘全流程，也不构成 D06 的真实泄漏演练。未改 Python 或后端 API；K08 仍为 FAIL，其余 FAIL/BLOCKED/NOT RUN 状态不变。

### A05 修复 P1：实验导航收拢为两级，页面按钮与标题不再重复堆叠

**用户操作**：首次打开实验台，从顶部「实验」进入新建实验；查看探索执行包、Trace 归因、新建验证、验证执行包、实验记录、实验对比和配置管理；配置后回到新建实验，或从顶部「分析」查看实验对比。

**预期**：一级导航下列出实验操作作为二级入口，点击直接切换内容；同屏不再出现第三层分区按钮，页面卡片标题不与入口重复；配置管理、验证记录和对比等入口无需先进入另一个分区再找一遍。

**实际**：修复前首屏三层堆叠「实验 / 新建与探索 / 新建实验」；探索页内部再显示「新建实验 / 执行包 N / 配置管理」，验证页内部再显示「新建验证 / 执行包 N / 实验记录 N / 实验对比」，顶层「分析」下也仍显示内部验证分区。卡片标题「新建探索实验」与入口「新建实验」重复。修复前证据见 `artifacts/03-first-open-fixed.jpg`。

**根因**：`Page` 只保留了 3 个实验二级入口（新建与探索、Trace 归因、运行与验证），具体视图由 `ExplorePanel` 与 `ValidationPanel` 各自内部 `useState` 驱动的 tablist 选择；导航层级与内容状态分散，页面无法直接表达「验证记录」「实验对比」，标题又复制入口名。

**修复**：

- `lib/client.js` 的 `Page` 把实验操作导航改为 8 个明确入口：新建实验、探索执行包 N、Trace 归因、新建验证、验证执行包 N、实验记录 N、实验对比、配置管理。N 来自已加载的 bootstrap 与记录列表；每个按钮用 `aria-pressed` 标当前项。点击一级「实验」回到新建实验；顶层「分析」只显示主导航，继续使用验证面板的对比视图。
- `ExplorePanel` 和 `ValidationPanel` 支持受控导航：宿主传 `externalNavigation`、`view` / `onViewChange`（验证另传 `recordMode` / `onRecordModeChange`）时读取宿主状态并隐藏内部 tablist；不传时仍用内部 `useState`，保留直接渲染组件与旧调用路径。`ExplorePanel` 卡片标题由「新建探索实验」改为「实验设置」。
- `Page` 的跨区入口同步设置子视图：从验证事件打开记录详情，从提案的验证入口回到新建验证并清除旧记录模式，从资源页恢复探索或验证执行包回到对应新建视图；在二级导航点「实验记录」会退回列表。导航样式只增 `.rsi-expnav` 的底部间距。
- `test/client.test.mjs` 扩展 `Page` 导航测试，固定 8 项文案、选中状态、无探索或验证 tablist、配置后返回新建、探索包、Trace、新建验证、验证执行包、实验记录、实验对比、顶层分析仅一级导航；同步 `test/workbench-smoke.mjs` 的入口文案与 `README.md` 的页面说明。未改后端、Python 或导航方案。

**已验证**：隔离 dev 宿主 `http://127.0.0.1:8781` 与全新 Chromium 上下文（1440×1000、1280×900，中文界面）下，`d05-acceptance.mjs` 实跑 **17 passed / 0 failed**，console warning/error、pageerror、requestfailed 与 HTTP≥400 均为零。

- 首屏一层 5 项、实验二层 8 项；仅「新建实验」为 `aria-pressed=true`，卡片标题为「实验设置」，无「探索实验分区」或「验证实验分区」tablist，也不再出现「新建与探索」。
- 1440 与 1280 宽度下两级导航的 13 个按钮都可见、无重叠，页面 `documentScrollWidth` 等于视口宽度，没有页面级横向溢出。
- 实际点击「配置管理」后显示全局配置与「保存全局配置」，只有该入口被选中；点击一级「实验」后配置页消失并回到实验设置。
- 实际点击「探索执行包 11」显示本地执行包列表；点击「Trace 归因」显示「选择 Trace」；点击「新建验证」直接显示「选择已有 Proposal」「评分与约束」，均无第三层验证分区。
- 实际点击「验证执行包 0」显示空状态，点击「实验记录 0」显示「按 eventId 定位」的记录视图，点击「实验对比」显示「选择两条记录」的空记录对比视图；三项的入口文案、选中状态与内容对应。
- 点击一级「分析」后只剩 1 个 `nav`，仍显示实验对比内容；再点一级「实验」恢复两级导航与新建实验。全程无异常日志。

本轮另实跑 client **90 pass / 0 failed**、host **33 pass / 0 failed**、工作台冒烟 **120 passed / 0 failed**。Python 文件未改，214 项通过结果沿用上轮，不称为本轮重跑。

证据：`artifacts/d05-acceptance.json`、`artifacts/d05-acceptance.log`、`d05-01-first-open.jpg`（首屏两级导航）、`d05-02-narrow-1280.jpg`（1280 宽）、`d05-03-config.jpg`（配置管理）、`d05-04-validation-flat.jpg`（新建验证直接展示）、`d05-05-records.jpg`（实验记录）、`d05-06-compare.jpg`（实验对比空记录）、`d05-07-analysis-no-subnav.jpg`（顶层分析无二级导航）；测试日志在 `artifacts/test-results/d05-client-test.txt`、`d05-host-test.txt`、`d05-workbench-smoke.txt`。

**残余影响**：本次只验收导航层级与入口切换，未改业务内容、后端或真实执行。通过范围仅隔离 dev 宿主与复用的样例数据根（当时探索执行包 11 个、验证执行包与实验记录均为 0），对比与实验记录只验到空状态，不能证明有记录时的对比或详情、配置保存、生成执行包或真实运行。没有验证真实 DSH 宿主、Agent、模型、暗色、移动窄屏、放大缩放或完整键盘流程；1280×900 只是桌面窄视口。提案与交付、实验监控、资源页面内部已有的分区或折叠内容未改，不在本次通过范围。K08 仍为 FAIL，其余 FAIL/BLOCKED/NOT RUN 状态不变。

### A06 修复 P1：中文术语、首次解释与高级范围公开名

**用户操作**：首次打开实验台，先看页面用到的词；新建实验时展开高级范围逐个选可改方面；在算法、配方、验证、监控与资源视图之间切换，核对同一事物是否用同一个中文名、英文名词是否在第一次出现时解释。

**预期**：默认用中文白话说明；Agent、Worker、rubric、seed、LOO 等英文名词第一次出现时给出含义；实验、候选、提案、验证、Trace、配方等词在各处一致；高级范围不再把 Region 内部编号和英文术语当主文案。真实样本标题、路径、ID、命令、评分值和后端错误原文不改写。

**实际（修复前）**：提交 `e8305f80` 后，按钮和算法名已有中文，但首屏只有 5 个名词解释；高级范围直接显示 `diagnose.routing_hints` 等 Region 内部编号和英文说明；候选树、监控阶段、验证与提案入口仍夹有 Candidate Tree、eval、Summary、Proposal、Seed 等英文词。当时矩阵 A06 记为 FAIL，旧页面文本在 `D:\Record\ux-acceptance\a06-probe.txt`。

**根因**：页面直接使用注册表里的范围编号、原始说明和内部枚举，公开名称只覆盖少量按钮；术语说明是零散提示，首次使用没有集中解释处。只改单个按钮会留下同一事物的中英文混用，也容易把后端需要识别原编号的实现细节一起暴露。

**修复**：

- `lib/client.js` 的 `GLOSSARY` 扩到 20 条，`Glossary()` 在主导航后、实验二级导航和主内容前默认展开，解释候选、提案、配方、Trace、基线、评分器、Token、PR、Pareto、LOO、Agent、Worker、rubric、seed、Region、样本角色、schema、CI 与 runner。它放在公共页面，第一次打开就能看到。
- `REGION_PUBLIC` 为注册表 10 个可改方面提供中文公开名和白话说明。高级范围复选框的无障碍名称、可见正文和变更通知改用公开名；原始编号只保留在悬停标题与提交状态。未知范围仍回退到后端原值，不编造名称。
- 算法、配方、目标与对象类型、PR 状态、配置字段、监控阶段和变更说明统一走公开映射，例如 `arm` 显示「执行当前算法臂」、`harness` 显示「智能体运行环境」、GEPA 显示「候选池与反思改进」。未知枚举或 fixture 文案原样保留；注册表编号、字段名和实际取值不因显示映射而改写。
- 同步提案、PR、验证、样本、配置字段和资源页文案，并在 `test/client.test.mjs` 增加术语表默认展开与位置、10 个公开范围名与原值回退、算法/配方/对象/目标/PR 映射、监控阶段公开文字的断言；`test/workbench-smoke.mjs` 改为检查中文入口名与中文无障碍名称。

**已验证**：隔离 dev 宿主 `http://127.0.0.1:8781` 与全新 Chromium 上下文（1440×1000，中文界面）下，`a06-d10-acceptance.mjs` 实跑 **11 passed / 0 failed**，console error、pageerror、失败请求与 HTTP 4xx/5xx 均为零。详细结果在 `artifacts/test-results/a06-d10-acceptance.json`，日志 `a06-d10-acceptance.log`，整页截图 `a06-d10-expanded.jpg`。

- 页面实际渲染的术语表默认 `open`，位于主导航与主内容之间，可见且列出全部 20 条；其中包含 LOO、Agent、Worker、Region、seed、schema 等词条。
- 实际点击「高级设置：逐个选择可改方面与额外路径」后出现 10 个可改方面，名称与说明全为中文；可见文字没有 `diagnose.*`、`knowledge.*`、`harness.*`、`tooling.*` 原始编号，也没有 Region、schema、triage、phase、evidence、rubric、grep、seed、judge 等英文术语。原始编号仍在每个复选框的悬停标题中。
- 实际取消勾选「核验与证据检查」后，变更通知显示「修改范围由 5 个可改方面改为 4 个：移除 1 个（核验与证据检查）」，不含内部编号。随后点击「生成执行包」，在浏览器路由层截获客户端请求并阻止落盘；请求中的 `scopeRegions` 是 `diagnose.routing_hints`、`diagnose.trace_evidence`、`diagnose.source_usage`、`diagnose.knowledge_usage` 四个后端原编号，不含公开显示名，也不含已取消的编号。
- 全页文本探针实跑 13 个默认或展开视图，`exit 0`；`artifacts/test-results/a06-d10-full-probe.log` 保存了主要英文词及出处。剩余英文主要是 GEPA、ReAPO、RRSI、SkillOpt 等算法名，术语表已解释的 Agent、Worker、Token、Trace、PR，配置键和原始标识 `gepa-default`、`target_runs`、`eventId`，以及真实样本标题、路径、命令与格式名。没有把样本标题或命令翻译成中文。

本轮实跑 client **94 pass / 0 failed**、host **33 pass / 0 failed**、工作台冒烟 **120 passed / 0 failed**。日志为 `artifacts/test-results/d10-client-final.txt`、`d10-host.txt`、`d10-workbench-smoke.txt`。Python 文件未改，不重跑也不把上轮 214 项算作本轮结果。

**限定与残余**：通过范围仅指隔离 dev 宿主与样例数据的默认或展开视图，以及上述可改方面交互、客户端请求载荷和自动化文案断言。没有逐一进入所有有真实数据的详情、错误、成功运行和历史记录状态，也没有验证真实 DSH 宿主、真实 Agent 或模型。生成请求是在浏览器路由层截获，未在本探针落盘；生成成功路径由冒烟测试覆盖。样本标题、路径、ID、哈希、命令、配置格式、后端原始报错和算法专名保留原样；评分指标 `case_hit`、判定方法 `paired_binary`、硬约束 `safety/fix/regression/test`、配置键和监控事件字段也作为真实值保留，只给所在字段中文标签，没有逐项翻译这些值，这是本条的保留边界。英文术语的首次解释依赖公共页面默认展开的术语表，若后续页面脱离公共页单独渲染，不能假定术语表仍存在。

### UX-21 P1：参数提示缺少默认来源、单位、枚举解释与预算动作边界；覆盖缺口不可见（C06/C07/C08/E12/J03）

**用户操作**：在“新建实验”依次切到 GEPA、ReAPO、RRSI、SkillOpt，把鼠标移到参数问号上、用键盘聚焦、点击固定并向下滚动长说明；再看预算区的时长、目标分数、运行次数、Worker 动作与 Token 单位和口径。

**预期**：每个输入框都能看到含义、作用、单位与取值、默认值及来源、示例、修改影响；枚举每个选项有中文解释；提示可点击固定且能完整阅读，不因窄窗或底部边界被裁掉。预算说明应指出哪些算法实际检查哪些上限、时长是否中断在途请求、Token 如何计数，并让人看出哪些实参有专属说明。

**实际（修复前）**：多个字段只有一句用途，默认值缺少“不填用什么”的来源；枚举选项只有键名没有解释；未设预算时 Worker 动作和 Token 输入框不渲染，摘要也不完整；预算检查口径没有区分算法，段落在卡片外被空隙拆开；窄窗下提示字体小、正文不对齐且难滚动。修复过程中用真实浏览器又发现点击固定不稳定、SkillOpt 预算被报成“不在内置检查表”，说明单看文案断言会漏掉交互与标识错误。

**根因**：注册表只有 label/description/impact/example，没有单位与枚举解释数据，默认来源靠各段手写，新增或改键时缺口没有检查；前端按有效 key 渲染预算输入并另写一套算法名，`skill` 拼写不等于真实 loop id `skillopt`；Tip 的点击切换在异步 `setState` updater 里读取 `event.currentTarget`，真实 React 会在异步执行前清空该字段，而旧单测不会。

**修复**：

- `scripts/evolve/loops/contract.py` 保留旧的三个字段合法，新增可选且受校验的 `unit`、`freeform`、`values`；提供 `values` 时默认字符串及默认列表每项必须是合法选项。
- `scripts/evolve/loops/registry.py` 为六个内置循环全部 40 个实参补单位、示例、默认来源与修改影响，枚举逐项给中文解释，ReAPO `optimizer_model` 标为自由文本。新增 `param_help_gaps`，内置导入时缺口非空即报 `LoopError`；GEPA `seed` 配方注释与提示改为仅记录、不参与打乱或选择（值仍保留 0）。
- `lib/client.js` 的 `paramTip` 统一生成是什么、作用、单位与取值、默认、示例、修改影响六段说明，并在默认段按配方区分推荐覆盖与未覆盖；`paramHelpCoverage` 与 `configHelpCoverage` 从实际渲染参数和默认值报告缺口；`BUDGET_CHECKS` 按 `gepa/reapo/rrsi` 三项、`skillopt` 运行与 Worker、`loo/baseline` 运行次数核对，未知算法不猜。预算摘要始终列出五项，三个主要输入框始终保留，Token 用原值与中文可读格式同时显示，时长保留分钟/小时说明。
- 预算口径写清各算法实际检查与未检查项：Token 仅 GEPA/ReAPO/RRSI 检查，SkillOpt 与 LOO/baseline 不检查；时长只限制派发、不中断在途；预算在动作返回后记账，Token 可能超限；LOO 不支持目标分数。提示行为改为先读取当前点击目标再更新状态，支持悬停、键盘聚焦、点击固定、Esc/外部点击关闭、自动上下翻转、内部滚动和 12px 左对齐正文。

**已验证**：`artifacts/test-results/d11-c07-acceptance.json` 与日志显示 **119 passed / 0 failed**，console/pageerror/requestfailed/HTTP 错误为空。四个可选算法 37 项加预算 5 项共 **42 个提示**实际点击固定：六段齐全、枚举选项非空、配方推荐/未覆盖区分正确、位置在视口内且 `elementFromPoint` 命中、Esc 可关；悬停→移出、Shift+Tab 聚焦、点击固定→外部关闭→再点关闭均实跑。390×700 下 RRSI `components` 长提示全文可读，内部滚动 0→48px，无页面横向溢出，靠近底部翻到上方。截图：`d11-c07-desktop.jpg`、`d11-c06-narrow-components.jpg`、`d11-c06-narrow-components-end.jpg`。

注册表单测覆盖全部六个循环 40 个实参；**LOO 的 3 个实参在普通搜索表单不可选**，仅经 registry `param_help_gaps` 与前端 `paramTip` 单测，不算浏览器实点。矩阵 C06/C07/E12/J03 通过；C08 的“通过”只表示注册参数与预算元数据核对，没有执行真实算法或测出真实 Token 消耗；SkillOpt/LOO/baseline 的 Token 不生效、LOO 无 Worker、LOO 目标分数不支持是已文案化的限制，不是已实现这些能力。K08 仍 FAIL；K09 已由干净 clone 重验关闭，见 UX-22。

本轮最终回归：client **97 pass / 0 failed**、host **33 pass / 0 failed**、工作台冒烟 **120 passed / 0 failed**；Python 循环契约四套 **189 OK**、观测与实验臂两套 **110 OK**。日志为 `d11-client.log`、`d11-host.log`、`d11-workbench-smoke.txt`、`d11-python-selected.log`、`d11-python-observatory-arms.log`。测试只证明上述函数、渲染与 dev 替身路径，不代表真实宿主或模型执行。

### UX-22 P1：K09 的旧证据复用了已有 prep，改用干净 clone 与三个新上下文重验后关闭

**用户操作**：在只准备了源码、没有历史 prep 或运行状态的工作区，用全新的浏览器上下文依次走三条核心路径：默认只点一次开始；改范围、样本与预算后再开始；多文件范围切 ReAPO 看冲突并用「改用 GEPA（支持多文件）」恢复。

**预期**：结果不依赖旧缓存、手工补状态或旧执行包；新包的元数据指回本次工作区；正常操作不出现页面错误或失败请求。

**实际（重验前）**：旧 Playwright 脚本虽然各自新建 Chrome 上下文，但数据根目录复用了已有 prep，K09 因此仍记 FAIL；不能从旧证据证明首次打开和生成包不依赖旧产物。三条路径的某些恢复语义也需要按当前实现重核，不能沿用旧摘要的过强表述。

**重验**：

- 从 worktree 以 `--no-hardlinks --branch rsi/workbench-ia-ux --single-branch` 建干净 clone `D:\Record\ux-clean-d12`，HEAD 为已验提交 `d70bd582`、tracked 工作树干净；不改 tracked 文件。首个动作前确认 `.s2-replay` 不存在、prep 目录不存在，只把临时产物写入该 clone 的运行目录，不提交。每次独立尝试前只清这个 clone 的 `.s2-replay`。
- `c12-k09-acceptance.mjs` 启动三个全新 Chromium 上下文（1440×1000、zh-CN），路径间不共享存储或状态。在手动刷新以重置草稿的步骤前，等前一次切换触发的后台 `explore-state` 草稿保存结束，避免把导航取消在途 POST 记成页面错误；这不代替任何功能断言。
- 路径 1 不输入任何内容，只点一次「开始实验」，自动进入监控并选中 `skill-routing-hints-gepa`；确有 `generate`、`run-start`、`run-session`、`run-monitor`，磁盘只多 1 包。manifest.root 为本 clone、manifest.head 为 `d70bd582`，8 个声明文件存在，effective 有效且为 GEPA/gepa-default、population 4、target_runs 12。
- 路径 2 实点鼠标加选与键盘 Space 开关 Tooling、子项取消后的半选与恢复、样本搜索/用途筛选/翻页/清空及跨页保留 4 条（含 `cpu-thread-switch`）；清空后开始禁用并显示白话缺样本原因。`target_runs` 填 -1、2.5 就地报错并禁用，改回合法值 8 后报错消失、开始可用。实验名称与优化目标写入两个独立字段；开始后自动进监控并选中 `D12-budget-tooling`，第二包 goal、4 条样本、7 个可改方面和 8 个声明文件均在盘上，effective target_runs 为 8 且来源是「本次实验覆盖」。
- 路径 3 全新上下文直切 ReAPO，3 条 regression 被移出，界面说明新算法需要 train 角色，配方为 reapo-default，开始禁用且没有旧后端串接错误。重置后加选 Tooling 得 7 个文件 89.1 KiB，再切 ReAPO 出现「只支持单文本候选」冲突与可用按钮「改用 GEPA（支持多文件）」；点击后回到 gepa/gepa-default，7 文件范围与预览保留，冲突说明和按钮消失。**点击后仍没有已选样本、开始仍禁用**；按 UX-04/06 已登记的残余，需要同页重选至少 1 条，重选后开始才恢复可用。第三路径没有生成新包，最终磁盘恰好 2 包。

**结果**：最终一次实跑 **69 passed / 0 failed、errors=0、退出码 0**；三个上下文的 console error/warning、pageerror、requestfailed 与 HTTP 4xx/5xx 均为空，磁盘最终只有 `skill-routing-hints-gepa` 与 `D12-budget-tooling` 两个新 prep。证据为 `artifacts/test-results/d12-k09-acceptance.json`、`d12-k09-acceptance.log` 及 `d12-k09-path1-monitor.jpg`、`d12-k09-path2-form.jpg`、`d12-k09-path3-conflict.jpg`、`d12-k09-path3-recovered.jpg`；脚本在本机 `D:\Record\ux-playwright\c12-k09-acceptance.mjs`，不在仓库内。

**限定**：本轮没有修改产品代码，只重验 dev 替身上的这三条路径，不升级为完整 A→I。`uiWorkspace.startSession` 仍是替身，未验真实 DSH 宿主/Agent/模型、真实评估、压力、故障注入或 1h 观察；K01、K07、K08 仍 FAIL，真实环境缺口见 R-06/R-07 与 K04/K05。

### UX-23 P0：初始版本超限时看不到实际大小，重算期间还显示旧预览（B12）

**用户操作**：在「新建实验」保持默认的 Skills 范围，展开「高级设置」加选「调度与停止控制」，等预览给出结果；按提示缩小范围后再尝试。

**预期**：启动或生成前，如果初始版本会超过文件数或总字节上限，要同时显示实际文件数与总大小、两项上限，以及当前界面里做得到的缩小办法；在结果返回前，不应继续显示上一次范围的文件数或允许开始，也不能截断内容后当作成功。

**实际（修复前）**：真实探针加选后，范围由 5 个可改方面变为 6 个，`scope-preview` 约 15 秒才返回。等待期间旧预览仍显示“将授权并纳入初始版本 1 个文件”，「开始实验」仍可点。最终只报“434 个文件，超过上限100；请缩小范围或额外指定文件”：没有实际字节大小，也没有 512 KiB 的字节上限；额外指定文件或目录只会增加纳入文件，不是缩小范围的办法。纯字节超限时后端虽已有另一条文案，但也没有把实际文件和限制同时讲清。问题出在 `_scope_seed_files` 先数文件，超 100 就直接报错，未统计总字节；前端只保存了上一次成功的预览，并用同一个对象渲染状态、文件列表和按钮禁用。

**修复**：

- `scripts/rsi_prep.py` 的 `_scope_seed_files` 始终先按 UTF-8 编码统计所选范围的总字节，再同时检查 `SEED_FILES_LIMIT=100` 与 `SEED_FILES_BYTES_LIMIT=512*1024=524288`。任一超限即抛 `PrepError("E_SEED", …)`，保留“拒绝而非截断”的既有行为；`scope-preview` 与生成执行包调用同一检查。错误给出实际文件数、原始字节数及可读 B/KiB/MiB 大小、两项上限和具体下一步：取消部分可改方面、改选文件更少的范围，或在「高级设置 → 排除文件或目录」中填写要排除的文件或子目录；并说明「额外指定文件或目录」只会增加文件，不能缩小范围。
- `lib/client.js` 的 `ExplorePanel` 新增 `scopePreviewLoading`。范围键变化时先清空旧 `scopePreview` 与错误并置 loading，原来的 `alive` 守卫继续阻止已被替换的请求回写；成功、业务失败和网络失败才结束 loading。加载时状态行显示“正在计算将授权的文件数与大小…”，不显示旧文件数或“将授权”文案；「开始实验」与「生成执行包」在 loading 或存在预览错误时都禁用。成功预览加一行「自动初始版本上限：最多 100 个文件、512 KiB；超出时不会生成或截断初始版本。」，上限取接口返回的 `limits`，不从前端猜。
- `tests/self_evolution/test_rsi_prep.py` 增加 2 条：101 个文件共 104 字节的提示含实际数量、字节、两项上限与排除方法，排除一个目录后恢复为单个文件；2 个文件共 600000 字节仅超字节上限时同样拒绝并报告可读大小。`test/client.test.mjs` 增加 1 条：新范围预览未返回时不得沿用旧“将授权”文件数，两按钮均禁用；返回超限错误后告警完整且两按钮仍禁用，不触发生成。未改样本推荐、范围内容、后端接口形状或其它算法。

**已验证**：提交前在隔离 clone `D:\Record\ux-clean-d12`（HEAD `d70bd582`，仅临时叠加上述两个待提交文件）与 dev 宿主 `8782` 上用新 Chromium 上下文（1440×1000、zh-CN）实跑，`d13-b12-acceptance.mjs` **16 passed / 0 failed、errors=0**。初始默认范围仍为 1 个文件 21.4 KiB，页面显示两项上限与“超出时不会生成或截断初始版本”。加选「调度与停止控制」后约 67 ms 时状态切为“正在计算…”，旧预览和“将授权”文案消失，两按钮 disabled；`scope-preview` 在约 14881 ms 返回 `ok:false`，界面告警与接口一致：实际 434 个文件、5.93 MiB（6219011 字节），上限最多 100 个文件、512 KiB（524288 字节），并给出上述缩小范围方式和额外指定不能缩小的提醒。超限后预览列表为空、两按钮仍禁用。按告警在「高级设置 → 排除文件或目录」填写 `scripts`、`eval/bench`、`eval/golden`、`eval/flow`、`eval/issue-replay`、`eval/ask`、`eval/interaction` 后，预览恢复 `ok:true`，为 4 个文件 34.2 KiB（35005 字节：`eval/regression-map.yaml`、`eval/scorecard.yaml`、`eval/test-stage.yaml`、`skills/diagnose/SKILL.md`），告警消失、上限提示保留、两按钮恢复可用。

浏览器实际只发出 `mount`、`scope-preview`、`explore-state` 与后续 `scope-preview`，没有 `generate`、`run-start`、`run-session` 或 `run-monitor`。clone 的 prep 目录前后都是 K09 留下的 `D12-budget-tooling`、`skill-routing-hints-gepa`，没有新包，也没有截断生成的初始版本；UI console 与失败请求日志为空，无页面横向溢出。提交 `94e8caa6` 上实跑 `test_rsi_prep` **136 tests OK**、client **98 pass / 0 fail**、host **33 pass / 0 fail**、workbench smoke **120 passed / 0 failed**。

证据：`artifacts/test-results/d13-b12-acceptance.json`、`d13-b12-acceptance.log`、`d13-b12-limit.jpg`（超限告警、实际大小、限制与排除输入区）、`d13-b12-recovered.jpg`（排除后 4 文件预览与可用按钮）；测试日志 `d13-b12-client-test.txt`、`d13-b12-prep-test.txt`、`d13-b12-host-test.txt`、`d13-b12-smoke-test.txt`。脚本在本机 `D:\Record\ux-playwright\c13-b12-acceptance.mjs`，不入库；验收后 clone 已恢复 tracked clean。

**限定与残余**：通过范围是“超限被拒绝、错误可读且可操作、重算期间不误导、排除后恢复可用”，没有优化大范围统计本身的性能；本次实测需等待约 15 秒，输入排除项后恢复预览也用了约 0.9 秒。浏览器覆盖的是同时超过文件数与字节上限的真实范围；“文件数未超但总字节超过 512 KiB”与“101 个文件但字节很少”两条边界由 Python 单测的模拟文件覆盖，没有各自再走浏览器。仅验收隔离 dev 宿主、亮色 1440×1000 与全新单上下文，未验证真实 DSH/Agent/模型、并发改范围压力或正式生成包；知识条目类别当时未显示更多文件仍未定性，不在本条通过范围。既有真实宿主缺口与 K01/K07/K08 仍保留。

### UX-24 P0：范围种子接受穿越、绝对与不存在路径，显式多文件种子可把越界键和未授权内容写入执行包（B13）

**用户操作**：在「新建实验」保持默认范围，展开「高级设置」的「额外指定文件或目录」，填写 `../skills/diagnose/SKILL.md`、`/etc/passwd` 或不存在的路径，观察预览与告警；再通过真实 `action_generate` 的显式多文件种子提交越界键，核对执行包内容。

**预期**：普通搜索只能读取所选固定 Git 基线内的授权文件；权限外路径、绝对路径、含 `..` 的穿越、目录链接越界以及封存样本、评分器和安全控制文件都不能成为初始版本或候选写入目标。输入不合法时要在预览与生成前拒绝，并说明原因，不能把无效输入当作成功或悄悄忽略。

**实际（修复前）**：`_scope_seed_files` 对 include/exclude 路径用 `replace("\\", "/").strip().lstrip("./")` 清理首尾字符。这个 `lstrip("./")` 会把 `../skills/diagnose/SKILL.md` 剥成 `skills/diagnose/SKILL.md`，真实 `scope-preview` 返回 `ok:true`、1 个文件 21.4 KiB（21898 字节），页面无告警且「开始实验」仍可点。`/etc/passwd` 被剥成仓库内不存在的 `etc/passwd`，不存在路径也同样静默忽略，预览仍返回范围内原本的 `skills/diagnose/SKILL.md`；**没有读取或回显系统 `/etc/passwd`**，缺陷是无效输入被当成成功。对照直接填写 `eval/holdout.yaml` 时，原有授权检查已返回 `ok:false`，红色告警显示且开始禁用。

更直接的写入面在显式多文件种子。`action_generate` 当时只检查 `seed.files` 是路径到文本的映射，随后原样保存每个键与值。用真实请求提交 `{"scripts/src_fetch.py/../../eval/holdout.yaml": "id: C15-PROBE\nquickly_check: 探针\n"}`，修复前返回 `ok:true` 并生成包 `C15-B13-ATTACK`；该越界键及未授权文本出现在包内 `experiment.yaml`、`seed-files.json`、manifest 的种子映射里。探针没有执行 candidate/apply，`eval/holdout.yaml`、`sleuth.config.yaml`、`config/rsi/pipelines.yaml`、`candidate.py`、`stage_runner.py` 的源文件哈希前后不变，所以不能把旧行为说成已经篡改封存样本；但越界内容一旦进入初始版本包，就突破了“普通搜索不能准备这些文件”的边界。既有 `evolve/candidate.py` 的候选校验和真实路径解析并不接受这种写入，问题在它之前的准备输入。

**修复**：

- `scripts/rsi_prep.py` 新增 `_relative_scope_path`：反斜杠归一为 `/` 并去掉无害的 `.` 与空段；拒绝空字符、前导 `/`（含 `//` UNC）、盘符路径和任何 `..` 分量；合法输入返回仓库相对路径。错误按输入角色标明「额外路径」「排除路径」「初始文件路径」等，并保留原输入和具体原因；工作区既有范围前缀也经过同一检查。
- `_scope_seed_files` 的 include、exclude 不再使用 `lstrip("./")`。include 归一后若在固定 Git 基线找不到文件或目录，抛 `E_SCOPE`，不再静默忽略；合法但不在所选授权范围的路径仍由原有白名单检查拒绝并显示原因。exclude 的绝对或穿越语法同样拒绝；语法合法但不存在的排除项仍是无可排除内容的 no-op，未把它改为错误。
- `action_generate` 对显式 `seed.files` 的每个键先归一，再检查碰撞：反斜杠或 `./` 的不同写法若指向同一路径则拒绝，不生成包；值仍按字符串保留。这样普通合法 Windows 相对路径可用，越界键不能再进入 `spec.seed_files` 或包内种子映射。未改候选写入代码、接口形状、算法、客户端或宿主。
- `tests/self_evolution/test_rsi_prep.py` 新增 4 个测试方法：穿越（正反斜杠、嵌套）、绝对/盘符/UNC/不存在 include 的拒绝与文案；绝对/穿越 exclude 拒绝且合法相对写法仍归一；显式多文件种子的绝对/穿越键拒绝且不建包；合法相对键归一以及别名碰撞拒绝。测试经多个子类执行，套件总数由 136 增至 148。

**已验证**：修复前浏览器探针的输出在 `d15-b13-before.json` 与 `.log`；修复前 Python 探针包已采集内容后从 clone 运行目录删除，输出见 `d15-b13-before-python.json`。把修复后的 `scripts/rsi_prep.py`（与提交 `5124f868` 同哈希）临时叠加到隔离 clone `D:\Record\ux-clean-d12`（HEAD `4d21f8b4`），再用 `dev 宿主 8781` 和新 Chromium 上下文（1440×1000、zh-CN）验收。六类 include 输入——`../skills/diagnose/SKILL.md`、`skills/diagnose/../../eval/holdout.yaml`、`/etc/passwd`、`C:\Windows\win.ini`、直接越界的 `eval/holdout.yaml`、不存在的 `skills/diagnose/not-there.md`——都返回 `ok:false`；API 文案与页面红色告警逐项一致，包含原输入或归一路径和「绝对路径」/「包含“..”路径分量」/「不存在于固定 Git 基线」等原因，不显示“将授权”，开始实验与生成均禁用。清空后恢复自动单文件预览和可用按钮。三类 exclude（`../eval`、`C:\Windows`、`/skills/diagnose`）同样被拒并显示「排除路径 …」原因，清空后恢复。正例输入 `skills\diagnose\SKILL.md` 显示为归一后的 `skills/diagnose/SKILL.md`，预览 1 个文件、无告警、开始可用，确认没有连合法的 Windows 相对路径一起拒绝。

修复后的浏览器实跑 **17 passed / 0 failed、errors=0**。恰好发出 12 次 `scope-preview`，没有 generate、run-start、run-session、run-monitor 或 run-control；console、pageerror、失败请求、HTTP 错误与页面横向溢出均为空。clone 的 tracked 状态前后都是临时修改的 `scripts/rsi_prep.py`，HEAD 不变；运行目录 prep 前后同样是原有 6 包，没有新包。前后哈希相同的文件包括 `eval/holdout.yaml`（`ab13fa4e…`）、`sleuth.config.yaml`、`config/rsi/pipelines.yaml`、`scripts/evolve/candidate.py`、`scripts/evolve/stage_runner.py`、`skills/diagnose/SKILL.md`、`tests/self_evolution/test_candidate.py`。同一 Python 越界键请求在修复后输出 `ok:false`（`d15-b13-after-generate.log`），明确拒绝该「初始文件路径」并说明不能跳出授权目录，未创建 `C15-B13-ATTACK`；附带的「没有初始 candidate 文本」是同时产生的下游提示，不是接受信号。

候选写入层另用未改的 `evolve/candidate.py` 在隔离临时 Git 仓库实测（`d15-b13-boundary-probe.json`）：7 个含 `..`、前导 `/` 或盘符的 `file` 输入全部抛 `CandidateError`，其中穿越/前导斜杠报无遍历相对路径，盘符路径被目标区域白名单拒绝；12 个封存样本、`sleuth.config.yaml`、`pipelines.yaml`、候选/阶段代码和测试目标，经 harness、tooling、knowledge 三种入口均被拒。本机不能给文件创建符号链接（套件的 `test_symlink_escape_is_rejected` 因此 skipped），但能用目录 junction 实攻：把 fixture 的 `scripts` 目录换成指向仓库外目录的 junction，词法校验可以通过，随后 `apply_to_root` 在写入前抛出 `candidate file escapes the repository`，仓库外 `src_fetch.py` 的 SHA-256 前后都是 `afb6ff24…`。这说明既有真实路径解析防线有效；不是把跳过的文件 symlink 测试算作通过。

提交 `5124f868` 后实跑 `tests.self_evolution.test_rsi_prep` **148 tests OK**，日志 `d15-b13-rsi-prep-tests.log`。`tests.self_evolution.test_candidate` 24 项中 22 通过、1 skipped、1 error，日志 `d15-b13-candidate-tests.log`：skipped 仍是当前 Windows 无文件 symlink 权限；error 是既有 fixture `test_tooling_candidate_applies_with_checks` 在 Windows 上写出的新增行被 `git diff --check` 判为 CRLF 尾随空白（`scripts/src_fetch.py:2: trailing whitespace`），发生在候选写入后的检查，不是本次路径修复引入，也没有改这个测试或候选代码来掩盖。本轮未重跑 client、host、smoke 或其它 Python 套件；它们没有改动，B11/B12 的旧日志保留但不代表本次重跑。

证据：`artifacts/test-results/d15-b13-before.json`、`d15-b13-before.log`、`d15-b13-before-python.json`、`d15-b13-after-generate.log`、`d15-b13-acceptance.json`、`d15-b13-acceptance.log`、`d15-b13-boundary-probe.json`、两张回归日志、`d15-b13-traversal-rejected.jpg` 与 `d15-b13-safe-path-accepted.jpg`。本地脚本是 `D:\Record\ux-playwright` 下的 `c15-b13-acceptance.mjs`、`c15-b13-generate-probe.py` 与 `c15-b13-boundary-probe.py`，不入库；修复前的浏览器图只留作内部对照，不提交。两张入库截图为 1440×1000 原始 JPEG 缩到 1200×833、质量 40 转存（47904、46158 字节，控上传体积），原始图另存本机 `D:\Record\ux-playwright\d15-originals\`，不入库。验收后从 Git 恢复 clone 的 `scripts/rsi_prep.py`，并将 clone 检出到不含后续文档的 `5124f868`、tracked clean；运行目录保留原有 6 包。

**限定与残余**：通过的是普通 prep 输入与候选写入的定向边界，不是完整安全审计。文件符号链接本体未能在本机创建，目录 junction 已实际拒绝；硬链接、检查与写入之间的 TOCTOU、其它脚本入口或真实 Git patch 中的链接模式没有另做攻击验收。候选层拒绝是英文 `CandidateError`，本次通过的是普通表单在生成前的中文告警，未另造界面来展示候选层的所有错误；封存文件不能写由白名单拒绝与真实路径防线共同覆盖，旧探针也没有实际写原仓文件。仅隔离 dev 宿主和临时 fixture，没有真实 DSH 宿主、Agent/模型运行，B13 的 PASS 不改变 K01/K07/K08 仍 FAIL 或真实链路未验的事实。

### UX-25 P1：从 Trace 归因新建实验时看不出继承了哪些范围、为何锁定，也没有独立另建的出口（B14）

**用户操作**：打开 Trace 归因，把归因建议带入「新建实验」，先看顶部归因说明和优化对象、资产类别、可改方面与额外路径的可编辑状态；再分别点「解除绑定，保留当前设置」和重新加载后的「新建空白实验」，核对表单、范围变更说明与后续生成载荷。

**预期**：从归因建实验应能直接看出继承了哪条归因、锁定的优化对象与可改方面是什么、哪些内容仍可改、为什么锁定。想改锁定范围时应有明确出口：解除与这条归因的绑定并保留当前设置，或新建空白实验从默认范围和推荐样本开始；两者都应只影响当前表单，不改写已保存的归因、执行包或运行记录。

**实际（修复前）**：带入归因后，顶部 banner 只写“目标与修改范围已按建议定位…”，没有列出继承的优化对象与可改方面，没有解释为何锁定，也没有解除绑定或另建空白实验的入口。浏览器探针实测有 16 个范围控件处于禁用状态：优化对象下拉、3 个资产类别复选框、10 个可改方面复选框、include/exclude 两个文本框；优化目标、初始版本、算法、配方、样本与预算仍可用，页面无横向溢出。后端“绑定归因就锁定范围”是既有设计语义，不是安全缺陷或绑定失效；问题在于界面没有把这个约束和离开约束的办法说清楚。

**修复**：

- `dsh-plugins/dsh-rsi-observatory/lib/client.js` 的 `ExplorePanel` 新增两个动作。`detachAttribution` 在忙碌时直接返回；清掉旧 error、generated、launchIssue 与 changeNotice；用函数式更新只从草稿删除 `attribution`，保留优化目标、对象、可改方面、种子、名称、样本、预算与参数覆盖和额外路径；notice 写明“已解除归因绑定，当前对象、范围、优化目标和初始版本已保留；之后生成的执行包不再关联这条归因。已有执行包仍在执行包列表中，不会被改写。”。`startBlankExperiment` 同样在忙碌时返回并清旧状态；用 `applyRecommendedDraft(boot, defaultDraft(boot))` 重建草稿，重置 `seedFile`、`budgetUnit` 与 `runMode`，notice 写明“已新建空白实验：恢复默认对象、全部可改方面和推荐样本，未关联归因建议。”。它刻意不清空 `effective`：现有 effect 的依赖不含参数覆盖，同一目标与算法下重置覆盖后，本地预算会从已取到的基础值重新叠加；清空 `effective` 反而会停在空状态。既有切换样本、目标或算法仍会触发原 effect 重新取数。
- 归因 banner 扩写为 `role="region"`、`aria-label="归因建议与继承范围"`，由当前勾选的可改方面生成“继承范围：优化对象『…』；可改方面：…（共 N 个可改方面）”；保留归因/快照/来源、Trace 证据与“搜索得分不能替代独立验证”的提示；补充锁定原因（对象、可改方面和额外包含/排除路径为对应这条归因而锁定；名称、目标、算法、配方、样本、预算和初始版本仍可改）；补充两个出口的后果说明，并在 banner 行内提供「解除绑定，保留当前设置」「新建空白实验」按钮，忙碌时禁用。
- 后端绑定语义、宿主、权限、算法与其它流程未改。解除绑定的界面动作只移除草稿里的 `attribution`，之后生成的载荷不再带它，避免出现“界面说已解锁、载荷仍绑定”的语义矛盾。
- `dsh-plugins/dsh-rsi-observatory/test/client.test.mjs` 扩写既有“归因建议带入来源、目标和初始版本”测试：生成后解除绑定，核对 banner 消失、范围控件解锁、目标与种子保留、生成包展示清除、notice 文案；再次生成断言载荷不含 `attribution` 且仍为 skill、`routing_hints` 与原种子。新增“新建空白实验恢复独立默认设置”测试：核对继承范围、锁定原因、两个出口与“不改写旧记录”的文案；点击后无 banner 与锁定短语，目标与类别启用，5 个 skill 可改方面与普通默认一致，名称、目标、种子与额外路径为空，`target_runs=9` 的本次覆盖恢复为配方基础值 4，`targetScore=0.9` 清空，推荐回归样本恢复，且没有发起 generate。客户端套件由 98 项增至 99 项。

**已验证**：修复前浏览器探针 `d16-b14-before-probe.log` 记录旧 banner、16 个禁用控件、仍可用的非范围控件、无横向溢出与空日志。修复后从同一 clone 的样例 Trace 归因建议进入页面，用新 Chromium 上下文（1440×1000、zh-CN）走查并缩到 720×900 复核，得到 **12 passed / 0 failed**、`uiLogs=[]`，JSON `checkedAt` 为 `2026-12-19T03:27:11.904Z`。归因态 banner 显示「继承范围：优化对象『诊断说明与流程』；可改方面：路由与追问顺序（共 1 个可改方面）」以及锁定原因、仍可改内容、两个出口及后果；`goal` 为“问题：triage 提示、追问顺序、路由提示；不改 phase/工具/schema”，种子是实际读出的 SKILL 正文且可编辑，算法仍为 gepa。对象、3 个类别、10 个方面与 include/exclude 仍禁用；首个样本复选框可用，当前没有 eval 样本，开始实验禁用；720×900 下溢出 0，两按钮都在 banner 内且可用。对照普通未绑定初始态：目标启用、5 个 skill 方面勾选、无归因 banner 与锁定短语。

实点「解除绑定，保留当前设置」：banner 消失，目标下拉启用；原先的 `routing_hints` 仍选中且启用，类别、全部方面与 include/exclude 解锁；目标、种子、实验名称与样本选择保留；notice 同时包含保留内容、后续执行包不再关联、已有执行包不改写。再点「诊断技能」类别，范围由 1 个可改方面变为 5 个并显示新增的四项及“修改范围由 1 个可改方面改为 5 个…”，种子按既有范围变更规则清空，预览正常返回。重新加载后点「新建空白实验」：无 banner、无任何锁定短语，notice 与状态显示已新建空白实验且未关联归因建议；目标启用，5 个勾选方面与普通初始态一致，推荐样本同为 `13934`、`16446`、`cpu-cache-miss`，名称、目标、种子、include/exclude 为空，`target_runs` 恢复为 4，`targetScore` 清空，无告警，720×900 溢出 0。全程只发出 `mount`、`scope-preview`、`explore-state`、`traces`、`attributions`、`attribution-prepare`，没有 generate、run-start、run-session、run-monitor 或 run-control；console、pageerror、失败请求与 HTTP 4xx/5xx 均为空。clone 的 prep 目录前后都是原有 6 包、整棵 runtime 目录树未变，HEAD 仍为 `5124f868`、tracked clean。

提交后实跑 `client` **99 pass / 0 fail**、宿主 **33 pass / 0 fail**、工作台冒烟 **120 passed / 0 failed**，日志都在 `artifacts/test-results/d16-b14-*`；本轮未重跑 Python 准备或循环套件。证据：`d16-b14-before-probe.log`、`d16-b14-before.jpg`、`d16-b14-attributed.jpg`、`d16-b14-blank.jpg`、`d16-b14-acceptance.json`/`.log`、`d16-b14-client-tests.log`、`d16-b14-host-tests.log`、`d16-b14-workbench-smoke.log`。三张入库图都由 1440×1000 原始 JPEG 缩到 1200×833 转存（修复前原始图 122979 字节缩为 49706 字节；另两张为 46629 与 49879 字节；质量分别降至 39、31、39 以控上传体积），原始图留在本机 `D:\Record\ux-playwright\d16-originals\`，不入库。验收脚本 `D:\Record\ux-playwright\c16-b14-acceptance.mjs` 与较长原始输出留在本机，不入库。

**限定与残余**：这是归因说明与表单出口的界面验收，归因数据来自样例诊断 Trace 与 clone 后端的规则分析，不是真实 Agent、模型或真实任务运行。只验证了说明、禁用范围、解除绑定、空白重置、随后改范围与生成载荷单测；没有真实点击生成执行包或启动独立的探索/验证，因此“之后生成的载荷不再带 attribution”只由客户端单测覆盖。验收环境是 worktree 当时未提交的 `client.js` 与 clone 中 `5124f868` 的后端/数据，不是从 `c1a016d8` 重新 clone 的整包；混合环境的边界见文首。没有改后端绑定语义、权限或其他未通过条目，既有真实宿主缺口与 K01/K07/K08 仍保留。

### UX-26 P1：切换全局配置的表单与原文会静默丢未保存草稿，解析提示与实际保存相反（J02）

**用户操作**：在「配置管理 → 全局配置」的表单里改部署名称，再点「按原文编辑」保存；或在原文里改名称、加注释后点「解析原文」再保存；或改完原文不点解析，直接点「返回字段表单」再保存。

**预期**：切换编辑模式不能丢掉已经输入的内容；如果没有未保存改动，原文模式应仍是打开时带注释的原文。保存前要能知道当前模式会不会保留注释，结果应与提示一致。尚未保存的草稿可以随切换保留，但读取、切换、校验或失败保存都不应自行写盘。

**实际（修复前）**：真实浏览器探针 `d17-j02-before-probe.log` 记录了三处问题。表单把 `deployment.name` 填为 `probe-form-name` 后切原文，textarea 仍是 4910 字符的旧原文、不含新值；点保存时实际提交的是旧原文，磁盘名称仍为空、没有 `probe-form-name`，却提示保存成功并新建了备份，表单草稿静默丢失。原文填 `probe-text-name` 并新增 `# probe-comment-preserve` 后点「解析原文」，提示仍写“下一步保存会重排 YAML，注释不保留。”且留在原文模式；随后保存原文，磁盘同时有名称和新增注释，提示与实际相反。原文填 `probe-text-to-form` 并新增 `# probe-comment-drop` 后不点解析、直接点「返回字段表单」，textarea 消失，表单显示旧文档的空名称，无提示；再保存只写入空名称，原文草稿和注释都静默丢失并新建备份。探针末尾页面无横向溢出、浏览器日志为空。同一次探针还确认：表单填 `probe-stale-form` 后由脚本外部把磁盘改为 `probe-external-change`，再保存会提示“文件在打开后被其他进程改过；先刷新再保存。”，磁盘保留外部内容、sha256 未变、没有新增备份。**保存时的并发拒绝原本就正常，不是本轮修好的缺陷，也没有在修复中改坏。**

**修复（提交 `84938407`）**：

- `dsh-plugins/dsh-rsi-observatory/lib/client.js` 的 `ConfigPanel` 用 `formDirty` 记录表单是否有未保存编辑。表单无改动时从字段切到原文只切显示状态，保留读取或上次保存时的 `text` 与原注释；有改动时先用 `config-render {document}` 把当前字段转成原文，再切到原文并提示“不含原有注释”，不写盘。原文切回字段先调用 `config-render {text}`，成功才替换文档并显示“已按原文解析为字段，尚未保存”，说明之后保存会重排且不保留原文注释；YAML 无效则在原文模式报错并保留输入，用户可先修正。按钮在忙碌时禁用，避免切换中的重复提交。
- 「解析原文」的提示改为“已按原文解析为字段，仍停留在原文模式。保存原文会保留注释；返回字段表单后再保存会重排 YAML，不保留原注释。”；原文与表单两种模式在保存前各有可见提示，校验通过时也说明当前模式的注释去留。实测原文保存保留注释、表单保存重排并移除注释，与提示一致。
- 编辑表单或原文会清掉旧 notice/result/确认态；保存、校验、切换或解析出错时给出错误。既有 `save` 的 `expectedSha` 冲突拒绝、原子写和自动备份保留，不因切换草稿而提前写盘。

**已验证**：修复后用新的 Chromium 上下文（1440×1000、zh-CN）走查，JSON `checkedAt` 为 2026-12-19T04:57:46.332Z，**26 passed / 0 failed、uiLogs=[]**。表单草稿 `d17-j02-form-draft` 切原文后 textarea 含 `name: d17-j02-form-draft`、无原注释头，notice 说明不含原注释；返回字段后 name 输入框为同一值且提示尚未保存；仅切换磁盘 sha256 未变。重新加载后未改字段切原文，textarea 与打开时 4910 字符原文逐字相等且含原注释头。原文加 `d17-j02-text-save` 与 `# d17-j02-preserve-comment`，点解析后仍停留原文且提示准确；保存后磁盘逐字等于提交文本并含新注释，新增备份逐字等于保存前原文且 sha256 等于初始值。返回字段看到 `d17-j02-text-save`，改成 `d17-j02-form-save` 保存后 YAML 重排、原注释消失，新备份等于上一份原文。表单再填 `d17-j02-stale-form` 并外部追加并发注释后保存，提示刷新再保存，磁盘与备份均未变。坏 YAML `schema: [\n` 返回字段被拒并留在原文修正，磁盘未变。证据：`artifacts/test-results/d17-j02-acceptance.json`、`.log`、修复前 `d17-j02-before-probe.log` 与截图 `d17-j02-text-comments.jpg`。

同一修复代码在提交前实跑插件客户端 **102 pass / 0 fail**（新增 3 条：表单草稿随切换、原文来回切换保留注释与提示、备份确认恢复及冲突）、宿主 **33 pass / 0 fail**、工作台冒烟 **120 passed / 0 failed**、`test_rsi_prep` **157 tests OK**。日志：`artifacts/test-results/d17-client-tests.log`、`d17-host-tests.log`、`d17-workbench-smoke.log`、`d17-prep-tests.log`。未重跑其他 Python 套件、其他 JS 套件或全仓 discover。

**限定**：只验证全局配置页；不是对任意配置字段逐类改值，也没有真实 DSH 宿主、Agent 或模型参与。并发由脚本直接改盘模拟，不是两个真实并行运行。验收环境是 worktree 当轮未提交的修复前端/后端加 clone `5124f868` 的配置和运行时数据，当时 clone 只额外叠加同哈希的 prep 脚本；提交内容与验收代码一致，但不是从 `84938407` 重新 clone。自动测试与浏览器验收都在提交前执行，提交后没有另跑全量回归。切换时保留的是草稿，不改变“表单保存会重排 YAML、不保留原注释”的既有写入语义。

### UX-27 P1：全局配置只能自动生成备份，界面没有查看和恢复入口（J02）

**用户操作**：保存全局配置后想找回上一份；或打开配置备份目录，发现已经有多份保存时留下的 `*-sleuth.config.yaml`。

**预期**：能从配置页看见可用的备份、知道恢复会覆盖当前全局默认值并只影响之后新建的实验；恢复前要确认，恢复后还能找回到恢复前的当前内容，若期间配置被别的进程改过应拒绝覆盖。

**实际（修复前）**：后端保存已自动把旧内容写入 `.s2-replay/evolve/workspace/backups`，探针时已有 3 份；但配置卡片只有「按原文编辑」「校验」「保存全局配置」三个按钮，页面没有备份计数、列表、恢复按钮或提示，脚本查 `backupMention`、`restoreMention` 均为 false，日志为空。自动备份机制存在，但用户在界面无法发现或使用它。

**修复（提交 `84938407`）**：

- `scripts/rsi_prep.py` 新增 `config-backups`：只读取 `workspace/backups` 下名字符合 `YYYYMMDDTHHMMSSffffff-<配置文件名>` 的普通文件，按倒序返回最近 50 份与总数，并给出当前配置 sha256；不把 prep 归档目录或任意文件算作备份。新增 `config-restore`：只支持已有 `CONFIG_KINDS`；拒绝包含路径分隔符、后缀或时间戳格式不对、不存在或不是目标配置备份的文件，错误码分别有可操作说明；可核对客户端持有的 `backupSha`，读取后在配置锁内复核 `expectedSha`，不匹配返回 `conflict`，不写盘也不新建备份；恢复内容先经过既有 `action_validate`，校验失败不写；校验通过后先把当前配置另存为安全备份，再原子写入并返回新 sha256、安全备份路径与被恢复的文件名。
- `dsh-plugins/dsh-rsi-observatory/host/index.js` 将两个动作纳入 prep 白名单，其中恢复不是只读动作。`client.js` 的 `ConfigPanel` 新增备份折叠区，显示总数、加载失败不挡配置读取；有备份时逐行显示可读时间、sha 前 12 位和字节数，无备份时说明首次保存前的旧内容会留在哪里。点击「恢复此备份」只进入行内确认，显示「确认用这份备份覆盖当前全局配置？」以及「确认恢复这份备份」「取消恢复」；确认时才发 `config-restore`。成功后提示恢复的备份、恢复前当前配置另存为哪一份并可再恢复，随后重新读取配置和备份列表；失败显示原因并保留当前内容。整个流程没有 `window.confirm` 或原生弹窗，忙碌时按钮禁用，超过 50 份时明确只显示最近 50 份与总数。

**已验证**：修复后浏览器中展开备份区，总数与终态文件数一致，按显示时间与 sha 前 12 位找到最新两份。首次点击只出现确认，磁盘仍是外部并发写入后的内容；点取消后确认消失，磁盘 sha 与备份数不变；再确认恢复，磁盘逐字回到 `d17-j02-text-save` 原文（含 `# d17-j02-preserve-comment`），表单输入框同步显示该名称，notice 写明恢复的备份和“恢复前的当前配置另存为…，需要时可再恢复”，新增安全备份逐字等于恢复前的当前配置（包含 `# d17-j02-external-concurrent`）。恢复后再次由脚本外部追加快照前的并发注释并尝试恢复另一份，页面提示“当前配置在打开后被其他进程改过；先刷新再恢复。”，磁盘 sha、并发内容与备份数均不变。页面操作还验证了先取消、后确认以及恢复后 UI 重读。证据：`artifacts/test-results/d17-j02-acceptance.json`、`.log` 与截图 `d17-j02-backups.jpg`。

`test_rsi_prep` **157 tests OK** 中新增三项：`test_config_backups_restore_conflict_and_rebackup` 覆盖两次保存的备份、过期 `expectedSha` 与错误 `backupSha` 冲突不覆盖、恢复后自动再备份以及按备份再恢复；`test_config_restore_rejects_unknown_invalid_or_foreign_backups` 覆盖无效 YAML 不写不备份、四种路径/后缀非法名、不存在文件和非法 kind；`test_recipe_backups_only_list_that_recipe` 覆盖 recipe 备份隔离。日志 `artifacts/test-results/d17-prep-tests.log`。客户端新增 3 条测试（表单草稿随切换、原文来回切换保留注释及准确提示、备份确认恢复和冲突），并将一条既有跨 vm realm 对象断言改为按 JSON 序列化比较，**102 pass / 0 fail**；host 扩写既有动作白名单检查，**33 pass / 0 fail**；smoke **120 passed / 0 failed**。三项日志均见 `artifacts/test-results/d17-client-tests.log`、`d17-host-tests.log`、`d17-workbench-smoke.log`。

**限定**：浏览器只验收了「配置管理 → 全局配置」的恢复 UI；recipe 的备份列表与恢复仅由 Python 单测覆盖，未验证 recipe 编辑界面入口。未验真实 DSH/Agent/模型；恢复只改全局默认配置文件，不主动重写已有执行包或运行中实验，因此“只影响之后新建的实验”按保存语义理解，未重走新建或运行。验收时未提交修复前端与后端加 clone 已提交数据；运行时新增的备份只在 clone 的 gitignore 目录，没有入库。50 份上限的截断展示没有在浏览器或单测中构造超过 50 份的列表，仅按代码路径核对，不能读成该项已实测。

### UX-28 P0：未启用、内容变化或缺失的样本仍能生成执行包并建立运行状态（D05）

**用户操作**：在新建实验勾选状态为候选（未启用）的样本并生成；或为已启用样本生成执行包后，样本内容在外部被修改、样本被移出样本库，再点「建立运行状态」；或从「执行包」页恢复一个含候选样本的旧包。

**预期**：只有已启用且用途、固定角色适用的样本能进入搜索；生成执行包后样本状态、内容或存在性发生变化时不能建立运行状态，页面要说明哪个样本有什么问题、接下来能做什么；正常已启用的样本仍能照常生成和建立运行。

**实际（修复前）**：在同一个隔离 clone（临时叠加修复前的 `scripts/rsi_prep.py`）里，探针 **8 passed / 0 failed**，8 项都在复现旧行为。`d05-candidate` 可勾选并显示「回归 · 候选」；为它生成 `d18-d05-cand-before` 成功，页面只显示正常生成结果，没有说明它不是 active；随后建立运行状态成功，产生 state.json 与 run.json。已启用的 `d05-hash` 生成 `d18-d05-hash-before` 后，把样本 YAML 的 `environment` 改成 `D18-HASH-CHANGED-AFTER-GENERATE`，文件 SHA-256 由 `54ac773e…` 变为 `a28566…`，建立运行状态仍成功并产生 state/run。已启用的 `d05-missing` 生成 `d18-d05-missing-before` 后移出样本文件，建立运行状态仍成功并产生 state/run。浏览器三次都是 `generate` 成功后 `run-start`（`mode=manual`）成功；探针报告的 `error` 为 `null`、`uiLogs=[]`。

**根因**：`client.js` 的 `canUseSample` 只排除 retired，允许候选样本；`scripts/rsi_prep.py` 生成时把非 active 样本仅记为 warning，不阻止落包；`action_run_start` 只查已有 state/run 并进入运行初始化，启动前没有重新读取样本状态，也没有核对 manifest 摘要；固定训练角色只在样本选项中过滤，没有在建立运行时复核角色兼容性。

**修复（提交 `a44bbe95`）**：

- `scripts/rsi_prep.py` 把样本状态纳入生成前的必需校验：选择非 active 样本会在 `action_materials` 报「未启用样本：…」缺失项；`action_generate` 从 warning 改为拒绝错误（写明样本 id、当前状态不是 active、不能进入搜索），不生成执行包。GEPA 对已启用 regression 样本的原有警告保留。
- `action_run_start` 在检查已有 state/run 之后、初始化运行状态之前读取并校验 `experiment.yaml`，读取 manifest，再用 `_run_start_sample_errors` 从 `SampleStore` 重读本次实验用到的每个样本。分别拒绝：样本库里已缺失；当前状态为候选或已退休；用途（test/holdout）或 regression 用途与当前算法固定训练角色不兼容；manifest 没有记录该样本的摘要；当前样本摘要与生成执行包时记录的不一致（哈希变化）。每条错误都有样本 id、原因与重生成/恢复/换样本的建议；拒绝发生在写 state.json 与 run.json 之前。
- `lib/client.js` 的 `canUseSample` 改为只接受 active；`sampleDraftCheck` 新增 `invalidReasons`，区分不存在、未启用（候选/已退休）、用途不兼容、固定角色不兼容，并在草稿提示中给出具体样本与原因，保留「清空已选」出口；样本区提示与空结果文案补充「候选和已退休样本也不会列出，只有已启用的样本可选」，固定训练集提示列出候选、退休、测试、封存与回归用途均不会列出。恢复到含候选样本的旧包后，原有样本告警位置显示「未启用（当前状态：候选）」，开始与生成都禁用。
- 测试：`tests/self_evolution/test_rsi_prep.py` 新增 6 个测试方法（生成拒绝候选、正常 active 可建立运行、生成后改候选/改内容/缺失均被拒、固定角色下 regression 被拒；由三个既有 Test 子类继承执行，套件由 157 项增至 **175 tests OK**）；`test/client.test.mjs` 在既有 SampleChecks 与 sampleDraftCheck 用例中增加候选不可选、候选草稿原因与提示断言，**102 pass / 0 fail**。host **33 pass / 0 fail**、smoke **120 passed / 0 failed**。

**已验证（修复后）**：同一 clone 与 `dev 宿主 8781`、新 Chromium 上下文（1440×1000、zh-CN）的 after 探针 **9 passed / 0 failed、uiLogs=[]**。`d05-candidate` 搜索结果为 0 行，候选不在 `[data-sample-row]` 中，提示写明测试/封存及候选/退休样本不会列出、只有已启用的适用样本可选；开始按钮禁用。恢复 `d18-d05-cand-before` 前先移除探针留下的 state.json/run.json 以便进入恢复视图；恢复后样本区 alert 给出「d05-candidate 未启用（当前状态：候选）」，开始与生成都禁用，恢复未产生 state/run。正常 active 的 `d05-active` 仍能生成 `d18-d05-active-after`，手动建立运行状态成功并落盘 state/run。哈希探针用 active 的 `d05-hash` 生成 `d18-d05-hash-after`，manifest 记录的摘要为 `77eaa4f0…`；随后把样本正文的 `environment` 有效改为 `D18-HASH-CHANGED-AFTER-GENERATE`，原文件 SHA-256 为 `54ac773e…`、修改后为 `a28566…`；再点建立运行状态被拒，页面 alert 写明样本 `d05-hash` 的内容摘要已变（哈希变化），banner 显示「运行状态没有建立」及重新生成/恢复内容建议，磁盘没有 state/run。生成后移出 `d05-missing.yaml` 的包同样被拒，alert 写明样本 `d05-missing` 已缺失，banner 显示运行状态没有建立，没有 state/run；脚本在检查后与 finally 恢复该 fixture，哈希 fixture 在下一场景前恢复。切到只收固定训练集的 ReAPO 后，搜索回归用途的 `d05-active` 为 0 行，提示写明固定训练集不会列候选、退休、测试、封存与回归用途。浏览器 RPC 为 `generate`/`run-start` 各三次（active 成功，hash/missing 被拒），没有 run-session；未对恢复的候选旧包再次点击开始。

**证据**：修复前 `artifacts/test-results/d18-d05-before-probe.json`、`.log`（8 passed / 0 failed，`checkedAt` 2026-12-19T05:40:09.455Z）；修复后 `d18-d05-acceptance.json`、`.log`（9 passed / 0 failed、uiLogs 为空，`checkedAt` 2026-12-19T06:09:09.560Z）；回归日志 `d18-rsi-prep.log`（175 tests，50.654 秒）、`d18-client-test.log`（102 项）、`d18-host-test.log`（33 项）、`d18-workbench-smoke.log`（120 项）。截图：`d18-d05-cand-hidden.jpg`、`d18-d05-cand-restored.jpg`、`d18-d05-active-success.jpg`、`d18-d05-hash-rejected.jpg`、`d18-d05-missing-rejected.jpg`、`d18-d05-role-filtered.jpg`。

**限定**：只验收页面的样本选择、生成与手动建立运行状态路径，以及与这些点击对应的 RPC；没有在浏览器绕过页面直接调用 CLI `arms init` 或别的运行入口，不能据此声称所有入口都已验证。浏览器里候选只验了不出现在选项和恢复旧包，退休、用途不兼容、其他固定角色的筛选与启动拒绝由 Python 单测或既有逻辑覆盖，未逐项实点；固定角色场景只实测 ReAPO 不列 regression，以及 Python 中生成后把固定训练集样本改为 regression 被拒。样本是复制公开 regression 样本改 id 的合成 fixture，不是新增真实评估集；没有真实 DSH/Agent/模型、实际搜索、评估或评分。验收时是 clone 的已提交后端加临时叠加的 worktree 修复源码，不是从提交 `a44bbe95` 重新 clone；验收后 clone tracked clean、4 个 fixture 与 6 个 d18 运行时包已删，只保留原 6 包，运行产物未入库。复跑前须知：`d18-d05-before.mjs` 会修改并保留改后的 `d05-hash.yaml`（结束时只还原 missing fixture），`d18-d05-acceptance.mjs` 重跑前要清理已生成的 after 包；两个脚本不在仓库内。

### UX-29 P1：执行包列表不可搜索，历史包只能逐行找（D08）

**用户操作**：在资源页和「探索执行包」分区查找历史包 `D12-budget-tooling` 或若干 `D14` 开头的包；输入无匹配的关键词后清空；从两处恢复同一个 D12，再换一个实验名生成新包。

**预期**：两处都能搜索并即时显示过滤后的数量与总数，无匹配时有明确空态，清空后恢复完整列表；恢复和查看指令仍可用，不因筛选改写原包，也不影响验证区的空态与计数；空白新建入口不需先进入资源页。

**实际（修复前）**：同一 clone 的 before 探针共 9 项（含 D09）都通过复现旧行为。资源页没有搜索框、过滤计数或搜索无结果时的空态，6 个包平铺；探索执行包分区同样没有搜索。资源页原有行内恢复可用，空白新建入口也可直接生成，本轮没有把入口改成依赖资源页。

**根因**：`client.js` 的资源列表和 `ExplorePanel` 直接渲染包数组，没有搜索输入状态与过滤结果；只有整个列表为空和验证区自己的空态，不能表示搜索无命中。

**修复（提交 `9de44b0e`）**：

- 两处都加入可编辑的「搜索执行包」输入，在本地按包的可读字段做多关键词同时命中的过滤；计数同时显示过滤后的数量和总数，清空恢复全部。
- 搜索无命中时有明确的空结果提示，不显示包行内的恢复或查看指令按钮；验证区的 0/0 计数和原有空态不受筛选影响。
- 恢复和查看指令仍作用于原包，包 ID 不变；复用只使用新的实验名生成新包。空白新建入口保持原行为：实验名为空、默认 GEPA 与 gepa-default，无需先进入资源页。

**已验证（修复后）**：after 共 **37 passed / 0 failed、uiLogs 空**（含 D09）。资源页搜索 `D12 gepa` 只剩 D12，显示 1/6；搜索 `D14` 命中 4 个，显示 4/6；输入不存在的关键词显示 0/6 与空结果提示，不出现恢复/指令按钮，验证区仍为 0/0 和原空态；清空后恢复 6 个包与 6/6。资源和探索执行包两处命中 D12 都能打开真实的恢复草稿，行内操作保留；复用后原包 ID 仍是 D12，在原 6 包之外只新增一个不同实验名的包。空白新建入口没有被搜索拦住，表单与默认算法、配方正常，能直接生成。浏览器最终 `checkedAt` 为 2026-12-19T09:05:07.256Z。提交前同一修复代码实跑 client **109 pass / 0 fail**、smoke **120 passed / 0 failed**。

**证据**：`artifacts/test-results/d19-d08d09-before.json`/`.log`、`d19-d08d09-acceptance.json`/`.log`、`d19-d08-resources-before.jpg`、`d19-d08-resources-after.jpg`、`d19-d08-restore-version-before.jpg`、`d19-d08-restore-version-after.jpg`、`d19-d09-exec-search-after.jpg`、`d19-d09-restore-before.jpg`、`d19-d09-restore-after.jpg`、`d19-d09-generated-after.jpg`、`d19-d09-run-state-after.jpg`、`d19-client-test.log`、`d19-workbench-smoke.log`。新增客户端用例在提交 `1d149e0d`，验收数据与回归日志在 `dbd90c6f`，截图分九个提交入库。

**限定**：真实页面只有 6 个包，少于每页 10 个；筛选或搜索词变化后两个分页器回到第 1 页只由 `test/client.test.mjs` 的 12 包用例覆盖，未在浏览器真实翻多页。验收环境是隔离 clone、dev 宿主替身和临时叠加的修复源码，不是从产品提交重新 clone 的整包；没有真实 DSH、Agent、模型或运行。

### UX-30 P0：恢复历史执行包时丢失已保存的范围与运行上限，也没有版本变化提示（D09）

**用户操作**：恢复一个基于旧提交、保存过额外包含/排除路径、`maxSeconds` 与 `targetScore` 的历史包；核对恢复草稿后生成执行包，再以人工模式建立运行状态。

**预期**：恢复当时保存的可改方面、文件范围、样本、算法配方、参数与预算，包括运行上限；不恢复旧会话、运行身份、暂停或待处理动作；页面要告知执行包基于哪个提交、当前检出哪个提交，以及重新生成的初始基线是哪一版。

**实际（修复前）**：从资源页和探索执行包分区真实恢复 `D12-budget-tooling` 时，标题为「已恢复的执行包」，实验名换成复用名，执行包 ID 仍为 D12；7 个可改方面、4 条样本、GEPA/gepa-default 与 `target_runs=8` 能恢复。但保存的 `scopeInclude: ["scripts/src_fetch.py"]` 与 `scopeExclude: ["source-catalog.d/training.yaml"]` 没有回到界面，两个范围文本框为空，预览仍是 7 个文件；`maxSeconds` 与 `targetScore` 输入为空、摘要显示未设置；页面没有版本告警，用户无法判断恢复字段来自哪一提交、新包会以哪个版本为初始基线。旧 state 里的 `runId`、`sessionId`、`pending`、`stop_reason` 在修复前也没有进入页面或控件，运行身份不恢复这一点原本就正确。

**根因**：`scripts/rsi_prep.py` 的 `action_generate` 没有把范围包含/排除写入新包的 `seed_meta` 等持久化字段，`action_prep_load` 也没有从 spec/manifest 回填范围与本次运行上限；`_prep_row` 不返回包的初始基线提交，页面因而拿不到可比较的版本信息；`client.js` 没有恢复版本差异的提示区域。

**修复（提交 `9de44b0e`）**：

- `action_generate` 将规范化后的 `scopeInclude` 与 `scopeExclude` 写入 manifest、实验 spec 的 `seed_meta` 等位置。`action_prep_load` 从已保存的 spec/manifest 回填范围和 `maxSeconds`、`targetScore`，仍不恢复运行身份或待处理动作。
- `_prep_row` 返回执行包的 `baseRev`，恢复响应同时给出 `baseRev`、`currentRev` 与比较结果；页面只在版本变化时显示一条告警，说明基线提交与当前提交、恢复的是当时保存的字段/范围/样本/参数/预算，不会恢复旧运行状态或会话，重新生成仍以原基线开始。提交短码按页面惯例显示 8 位，没有「改用当前版本」按钮。
- 客户端把恢复的运行上限回填为现有输入单位与摘要，服务端继续在建立运行状态时把 `maxSeconds`、`targetScore` 写入本次 state 的 limits；`generate` 本身不创建 state/run。

**已验证（修复后）**：同一 clone 与新 Chromium 上下文（1440×1000、zh-CN）上，从资源页和探索执行包两处恢复 D12 都显示「已恢复的执行包」与一条 `data-restore-version="changed"` 告警；实际短码为基线 `d70bd582`、当前 `5124f868`，页面文案为「版本已变化：执行包基于提交 d70bd582；当前检出 5124f868。恢复的是当时保存的字段、文件范围、样本、参数与预算；不会恢复旧运行状态或会话。重新生成仍以提交 d70bd582 为初始基线」。草稿中两个范围文本框分别为 `scripts/src_fetch.py`、`source-catalog.d/training.yaml`，预览为 6 文件（不含 `training.yaml`）；7 个可改方面仍选中，4 条样本已选，GEPA/gepa-default、`target_runs=8`、`maxSeconds` 输入 60 minutes、`targetScore=0.85` 及摘要「最长 1 小时」「目标分数 0.85」均恢复，页面和控件没有旧身份标记。generate 载荷的范围、7 个可改方面、参数与预算正确；最终新包 `D12-budget-tooling-reuse-20261219-1704` 的 manifest 为 `baseRev=head=d70bd582`，experiment 的 `base_rev=d70bd582`，范围包含/排除写入 manifest 与 `seed_meta`，4 条样本、GEPA 参数、`target_runs=8` 保留，最终 `seed_files` 与 `seed_meta.files` 都是排除后的 6 文件；生成阶段无 state/run 或旧标记。随后真实发出人工模式 run-start，RPC 顶层为 `{action:"run-start", prepId:"D12-budget-tooling-reuse-20261219-1704", mode:"manual", maxSeconds:3600, targetScore:0.85, approvals:[], draft:{}}`；新 state 为 `rsi-experiment-v1`、phase `arm`、`paused:false`、`runId:null`、`sessionId:null`、automation `manual`、limits 为 `max_seconds:3600`、`target_score:0.85`，新 run.json 开始记录没有旧标记，新旧两包及 RPC 记录均无旧身份值。after 共 **37 passed / 0 failed、uiLogs 空**；提交前同一修复代码实跑 `test_rsi_prep` **178 tests OK**、client **109 pass / 0 fail**、host **33 pass / 0 fail**、smoke **120 passed / 0 failed**。第一次 after 在显式种子排除上还发现一个补充问题，已一并修复，见 UX-31。

**证据**：`artifacts/test-results/d19-d08d09-before.json`/`.log`、`d19-d08d09-acceptance.json`/`.log`、`d19-python-test.log`、`d19-client-test.log`、`d19-host-test.log`、`d19-workbench-smoke.log`、`d19-d08-resources-before.jpg`、`d19-d08-restore-version-before.jpg`、`d19-d08-resources-after.jpg`、`d19-d08-restore-version-after.jpg`、`d19-d09-restore-before.jpg`、`d19-d09-restore-after.jpg`、`d19-d09-exec-search-after.jpg`、`d19-d09-generated-after.jpg`、`d19-d09-run-state-after.jpg`。产品修复在 `9de44b0e`，单测在 `1d149e0d`，验收与回归日志在 `dbd90c6f`。

**限定**：D12 是故意不自洽的历史包夹具。验收只在 clone 的运行时副本上临时给它种入范围、上限和旧身份标记，没有改真实包；它原有冻结 `seed_files` 仍包含后来被排除的 `training.yaml`，这只用于检验恢复草稿和重新生成是否遵守排除规则，不代表真实包本身自洽。验收后 manifest、state 与 clone 的 prep 已恢复原字节，复用包已删除，运行时合成样本为 0。页面显示当前版本为 8 位短码，版本告警是只读说明，未提供「改用当前版本」；新包保留旧初始基线 `d70bd582`。验收只到恢复草稿、真实生成执行包、人工建立 state/run，环境是 dev 宿主替身和临时叠加的修复源码；没有真实 DSH 会话、Agent、模型、评估器或搜索轮次，不能证明旧运行能续跑。

### UX-31 P1：恢复草稿的显式种子绕过排除范围，预览与实际生成的文件数不一致（D09 补充）

**用户操作**：按 UX-30 修复后恢复带 `scopeExclude` 的历史包，看到预览为 6 文件；不改范围直接生成包，核对包内实际授权的 `seed_files`。

**预期**：范围包含与排除规则同时作用于自动种子和恢复时带回的显式种子；预览列出多少文件，生成包就实际写入多少文件，排除的文件不能重新进入实验。

**实际（发现于第一次 after 验收）**：恢复草稿的预览已经正确显示 6 文件，manifest 与 `seed_meta` 也写入了 `scopeInclude`、`scopeExclude`，但新包的 `seed.files` 仍含 7 项，`source-catalog.d/training.yaml` 绕过了排除规则。第一次 after 运行的输出随后被最终通过结果覆盖，没有保留为入库工件；该问题由新增的回归用例和最终验收重新核对，不能把第一次运行的中间数字当作现有 JSON 的字段。

**根因**：`action_prep_load` 恢复时把旧包内容作为 `seed={"kind":"files","files":...}` 带回，`action_generate` 的 `explicit_files` 分支优先采用显式映射，原本不应用范围的排除规则；排除只写在 `_scope_seed_files` 的自动种子路径里，恢复后的显式种子没有经过同一过滤。

**修复（提交 `9de44b0e`）**：

- 从 `_scope_seed_files` 抽出 `_scope_path_excluded(name, exclude_items)`（文件本身或目录前缀匹配），自动与显式两条路径共用同一规则。
- `action_generate` 的 `explicit_files` 分支在建立 `seed_files` 前按规范化后的 `scope_exclude` 过滤显式映射；手工或显式文件没有 `scopeExclude` 时行为不变。新增 `_normalize_scope_entries` 对范围条目做同一套归一，再由 `action_generate` 持久化。

**已验证（修复后）**：最终 after 的新复用包中，manifest、experiment 的 `seed_files` 与 `seed_meta.files` 都为排除后的 6 项（`skills/diagnose/SKILL.md`、`scripts/src_fetch.py`、`source-catalog.d/cann/deps/inference/torch.yaml` 等），不含 `source-catalog.d/training.yaml`，预览同为 6 文件；告警、样本、GEPA 参数与预算仍正确。`tests/self_evolution/test_rsi_prep.py` 在既有恢复用例 `test_prep_load_restores_scope_runtime_limits_and_version_without_run_identity` 末尾追加断言：恢复草稿的 `seed.files` 后把 `scopeExclude` 改为 `scripts/src_fetch.py`，重新生成只保留 `skills/diagnose/SKILL.md` 一个显式种子，`seed_meta.scopeExclude` 持久化，`action_scope_preview` 也是 1 文件。提交前实跑 `test_rsi_prep` **178 tests OK**、client **109 pass / 0 fail**、host **33 pass / 0 fail**、smoke **120 passed / 0 failed**；after **37 passed / 0 failed、uiLogs 空**。

**证据**：`artifacts/test-results/d19-d08d09-acceptance.json`/`.log`、`d19-python-test.log`、`d19-client-test.log`、`d19-host-test.log`、`d19-workbench-smoke.log` 与最终新包的 `d19-d09-generated-after.jpg`。修复在 `9de44b0e`，单测在 `1d149e0d`，最终验收日志在 `dbd90c6f`。

**限定**：只验证恢复历史包触发的显式种子路径和普通带 `scopeExclude` 的生成；没有遍历所有手工种子与范围组合，也不把该条读成独立安全审计。未改真实旧包的冻结数据；验收后 clone 的 prep、manifest、state 恢复原字节，临时复用包已删。没有真实 DSH、Agent、模型或评估器执行。


### UX-32 P0：执行包已完整写入但生成响应丢失，界面没有卡片，再次生成被同名冲突挡住（E09）

**用户操作**：输入一个全新的实验名并点生成，请求已在磁盘写入完整执行包，但响应在返回界面之前丢失；界面只显示失败。不改草稿，再点一次生成。

**预期**：用户不知道第一次已写盘时可以重试；如果重试，应接回同一请求已保存的完整执行包并显示成功，不重复写文件、不要求改名或覆盖，也不进入会话。

**实际（修复前）**：在测试宿主 8783 注入 generate 响应丢失，真实请求返回 `ok:true`，磁盘上已生成 `e09-before-generate-20261219095608` 的 8 个声明文件；界面只弹「注入：执行包写入后响应丢失」，没有执行包卡片和完整指令。直接重试后仍只有同一个目录，页面却提示「实验配置包 e09-before-generate-20261219095608 已存在；改名，或勾选『覆盖同名实验配置包』再生成」，没有接回已保存的包。before 的 2 个 generate 检查都复现了该旧行为，浏览器日志为空。证据：`artifacts/test-results/e09-before.json`/`.log` 与 `artifacts/e09-before-generate-lost.jpg`、`e09-before-generate-retry.jpg`。

**根因**：`action_generate` 只在目标包不存在时生成；已有同名包一律返回冲突，即使它正是相同请求且已完整落盘。客户端也没有表达「这是接回的原包而非新生成」的状态。

**修复（提交 `18d6a6ed`，单测 `7244c765`）**：

- `scripts/rsi_prep.py` 为生成请求增加 `requestDigest`（规范排序、紧凑且不允许 NaN 的 JSON 后计算 SHA-256），并写入 manifest。遇到同名目录时，只有 manifest 为实验执行包、ID 与请求摘要一致、8 个声明文件齐全、spec/policy/seed 的 SHA-256 与规格校验均通过的完整包才接回；返回与原生成响应同形，并加 `recovered: true`。不匹配、缺摘要或校验失败仍走原冲突；只有显式覆盖才按原逻辑归档并重建。
- `client.js` 根据 `recovered` 标记把卡片标题显示为「已接回此前保存的执行包」，并在提示中说明已接回哪个包、没有重复生成；不改生成与启动的既有去重守卫。

**已验证（修复后）**：同一测试宿主上，响应丢失时真实请求已写完整 8 个文件。再次点击生成后显示「已接回此前保存的执行包」与原包名，没有同名冲突告警；前后目录清单、8 个文件的大小与全部 SHA-256 不变，未调用创建会话。修复后浏览器为 19 passed / 0 failed、uiLogs 空（五场景合计），其中 generate 场景 3 项。最终代码实跑 `test_rsi_prep` **190 tests OK**、client **109/109**、host **33/33**、smoke **120 passed / 0 failed**。证据：`artifacts/test-results/e09-after.json`/`.log` 与 `artifacts/e09-after-generate-lost.jpg`、`e09-after-generate-recovered.jpg`。

**限定**：只验证默认生成路径的响应丢失与重试接回，以及恢复后文件字节不变；未覆盖磁盘写到一半失败、进程崩溃、generate 的 policy 分支，也未验证没有 `requestDigest` 的旧 manifest 历史包可以接回。版本不符或损坏的候选仍被拒绝，但拒绝不等同一般化的字节级幂等证明；显式覆盖仍会重建。

### UX-33 P0：运行状态已写出但运行登记缺失，重试被「实验已经启动」挡住（E09）

**用户操作**：生成执行包后首次启动，state 已写入磁盘，但 run.json 尚未登记或已丢失；界面提示运行状态没有建立并提供「重新建立运行状态」。点重试。

**预期**：重试应利用已存在的 state 补齐运行登记，保留原启动时间与设置，再继续创建会话；不应把半完成状态当成已启动而阻止恢复，也不应重新初始化 state/decisions。

**实际（修复前）**：注入运行状态建立后中断，真实调用后磁盘有 state.json 与 decisions，却没有 run.json；界面 banner 显示「运行状态没有建立」并保留重试按钮。点击重试后，页面弹出「实验已经启动，请从运行列表查看或恢复」，磁盘仍没有 run.json，banner 停留在失败状态；用户既无法从列表看到运行，也无法补齐登记。before 的 2 个 run-start 检查复现了该旧行为，浏览器日志为空。证据：`artifacts/test-results/e09-before.json`/`.log` 与 `artifacts/e09-before-run-lost.jpg`、`e09-before-run-retry.jpg`。

**根因**：`action_run_start` 把已存在的 state 或 run 一律当成已启动，只报「实验已经启动」，没有识别相同启动请求留下的半完成状态，也没有从 state 接回或补建 run.json 的分支。

**修复（提交 `18d6a6ed`，单测 `7244c765`）**：

- `scripts/rsi_prep.py` 增加 run-start 匹配与登记校验：核对 schema、执行包身份、manifest/spec/root 路径、`started_at` 及 mode、最长运行时间、目标分数、审批等设置；已有合法 state 与 run 时接回，run 缺失时从 state 重建 run.json，再继续后续会话动作。坏 state 或坏 run 明确拒绝，不覆盖原文件；run.json 缺失时先检查 state 再取锁，不留下多余锁文件。
- 保留首次启动失败后的原重试按钮与状态文案；重试仍走同一启动入口，由后端判定是接回、补建还是继续会话，不重新初始化 state/decisions。

**已验证（修复后）**：同一测试宿主中，首启只调用一次 run-start；中断后 state 与 decisions 的原哈希保留，run.json 不存在。点重试后 run.json 从 state 重建，去掉绑定字段后与首次写出的 run 深等，`started_at`、设置与路径均保留，state/decisions 哈希不变；随后只创建一个会话并提交一次，最终运行登记绑定该会话。修复后浏览器 19 passed / 0 failed、uiLogs 空，其中运行登记恢复场景 4 项；最终代码实跑 `test_rsi_prep` **190 tests OK**、client **109/109**、host **33/33**、smoke **120 passed / 0 failed**。证据：`artifacts/test-results/e09-after.json`/`.log` 与 `artifacts/e09-after-run-lost.jpg`、`e09-after-run-recovered.jpg`。

**限定**：浏览器只验证 state 存在而 run.json 缺失这一种半完成状态。单测另覆盖已有 run-start 接回、仅 state 时补建 run 以及坏 state/run 被拒且不覆盖；未验证磁盘中途写失败、进程崩溃恢复，或 run-session 整体成功响应丢失、绑定前崩溃后的重复提交风险，也未验证所有历史 state/run 格式的兼容性。

**E09 的会话阶段共同边界**：after 的 19 项还实际点击了三种会话失败及恢复——创建失败后重试只创建一次；提交失败后重试复用原会话、只成功提交一次；保存关联失败后重试只补绑定，不重建会话也不重提交，三者都不重跑 run-start、不改写 state/decisions 或原运行字段。这部分运行在本机测试宿主 8783 与假 `sessionController` 上，只证明 host/client 的失败恢复编排及真实 Python 持久化；未连接真实 DSH 会话、模型、Agent 或评估器。E09 标 PASS 的范围仅限上述已观察路径，不代表整张清单或真实全链路通过。

### UX-34 P0：已结束运行的算法显示「算法未记录」，监控头部缺少目标与开始时间（F01）

**用户操作**：在独立一级「实验监控」页查看刚启动的运行，再从下拉列表切到一个已经收尾的运行。核对头部显示的名称、目标、算法、开始时间、关联会话与停止原因。

**预期**：默认选中刚启动的运行；进行中与已结束运行都可选，并各自显示名称、目标、算法、开始时间与关联会话入口。已结束运行不应丢掉实际执行过的算法。

**实际（修复前）**：两个已结束合成运行收尾后，头部首行是「算法未记录 · 人工执行 · Agent 会话…」；监控响应和头部也没有目标与开始时间，只能看到名称、执行方式、会话与最近更新。进行中的运行算法正常。F21 的 before 探针复现了算法缺失，F01 的浏览器验收在修复后确认切换与元数据显示。证据：`artifacts/test-results/f21-before.json`、`artifacts/f21-before-monitor-initial.jpg`。

**根因**：单臂运行收尾后 `phase=done`，`arm_index` 已等于 `len(spec.arms)`，状态中不再保留当前 `loop`；`_run_arm_row` 只检查 pending 或按当前下标取 spec，下标越界便返回空算法。`action_run_monitor` 只返回最近更新时间，没有返回开始时间；客户端头部也没有目标与开始时间行。

**修复（提交 `c5c45cd7`，单测 `c1e4d006`）**：

- `scripts/rsi_prep.py` 的 `_run_arm_row` 在没有 pending、当前下标也取不到臂时，回退到最后一条真实 `arm_results` 记录的 `arm`/`loop`；记录缺 `loop` 时按同名 spec 臂补齐，下标指回该臂在 spec 中的位置；没有真实结果记录或没有执行过任何臂时不猜算法。进行中臂与 pending 的原有优先级不变。
- `action_run_monitor` 新增 `startedAt`：优先取 `run.json` 的 `started_at`；缺失时由运行列表的 `startedEpoch` 转成 UTC ISO 时间，都没有则返回空。`client.js` 的监控头部新增目标、可选范围与开始时间，开始时间缺失时显示「未记录」。

**已验证（修复后）**：同一 dev 宿主上，运行下拉按开始时间倒序列出 `f01-running-run`（进行中）、`f21-new-run`、`f21-old-run`，默认选中刚启动的进行中项。进行中运行显示名称、GEPA、Agent 会话、目标「诊断说明与流程」、范围 `diagnose.routing_hints`、开始时间 `2026-12-19 20:07` 与「打开会话」；切到 `f21-new-run` 显示已完成、GEPA、同一目标、开始时间 `16:00`，并保留停止原因 `complete`、算法终止原因 `population`、当前最优 0.8；较早运行显示 GEPA 与最优 0.775；切回进行中项恢复「运行中」。浏览器验收 **8 passed / 0 failed**、uiLogs 空。最终修复代码实跑 `test_rsi_prep` **196 tests OK**（新增回退与真实 arms 收尾后的监控断言）、client **110 pass / 0 fail**（新增头部目标与时间断言）；host 33、smoke 120 通过。证据：`artifacts/test-results/f01-acceptance.json`、`f01-21-rsi-prep-test.txt`、`f01-21-client-test.txt`、`f01-21-host-test.txt`、`f01-21-workbench-smoke.txt`，以及 `artifacts/f01-running-default.jpg`、`f01-ended-selected.jpg`。

**限定**：三个运行是真实 CLI 驱动的合成运行，不是真实 Agent 或模型；时间展示由种子脚本固定，浏览器只核对 UTC+8 本地时区。dev 宿主没有 `sessionController`，页面显示的是合成会话 ID 与入口，会话真实状态不可读；真实 DSH 状态属于 F24，未由本项验收。回退显示的是最后一条真实结果记录的臂，不推断未执行臂，也不补造缺失的历史事件。

### UX-35 P0：慢轮询与未完成请求重叠，挂起期间每 5 秒无限叠加请求（F21）

**用户操作**：打开一个运行中的或已完成但仍保留轮询的监控页，让下一次带 cursor 的 `run-monitor` 长时间不返回；等待 6 秒以上，观察是否持续发出新请求。随后切换实验、离开监控页并关闭页面。

**预期**：上一轮轮询未结束时不再发下一条，慢响应返回后合并新增事件；失败或成功结束后下一轮还能继续。切换实验时旧回包不能覆盖新选择，离开页面或关闭页面后停止轮询。

**实际（修复前）**：在真实浏览器路由中把带 cursor 的 `run-monitor` 延迟 12 秒，首屏后第一条轮询在约 4.4 秒发出，约 9.4 秒又发第二条、约 14.4 秒发第三条；6.2 秒内已出现第二条，全程 `maxActive=3`。before 的 11 项中 3 项失败：已结束运行算法缺失（见 UX-34）以及慢轮询的两条防重检查。旧实验的慢初始回包不覆盖新实验、离开监控页不再请求、关闭页面不再请求均通过。证据：`artifacts/test-results/f21-before.json`、`artifacts/f21-before-monitor-initial.jpg`、`f21-before-monitor-slow-poll.jpg`。

**根因**：`MonitorPanel` 的轮询 effect 用 `setInterval` 每 5 秒调用一次 `run-monitor`，没有记录上一轮是否仍在进行。原有 cleanup 只让旧 effect 的回包失效并清除 interval，不能阻止同一 effect 内请求叠加。

**修复（提交 `c5c45cd7`，单测 `c1e4d006`）**：

- `client.js` 在该 effect 内增加 `inFlight` 标记：定时回调在未存活或上一轮未结束时直接返回；发出请求前置位，在 Promise 的 `finally` 中复位，成功与失败都能在结束后继续下一轮。原有的 `alive` cleanup、成功合并事件、失败提示和 cursor 依赖保持不变。

**已验证（修复后）**：同一浏览器脚本中，12 秒慢轮询在 6.2 秒内只有 1 条请求，全程 1 条开始、1 条结束、`maxActive=1`；慢回包返回后仍合并新事件且保留原有运行记录。无 cursor 的旧运行初始请求延迟 7 秒时快速切到新运行，旧回包被丢弃，页面保留新选择且无警报。离开监控页与关闭第二页面后新增请求均为 0。after **11 passed / 0 failed**、uiLogs 空。客户端新增单测用受控定时器验证：挂起时连续触发三次不叠加；失败结束后下一轮可重试；重试挂起仍不叠加；成功结束后继续下一轮。最终修复代码实跑 client **110 pass / 0 fail**、host **33 pass / 0 fail**、smoke **120 passed / 0 failed**、`test_rsi_prep` **196 tests OK**。证据：`artifacts/test-results/f21-after.json`、`f21-before.json`、`f01-21-client-test.txt`、`artifacts/f21-after-monitor-initial.jpg`、`f21-after-monitor-slow-poll.jpg`。

**限定**：通过的是合成运行、真实浏览器 DOM 与路由注入的固定延迟；未验证真实网络超时、断网、服务端挂起数分钟、多个标签页并发或真实 DSH/Agent/模型。快速切换旧回包不覆盖新实验、离开与关闭停止轮询是既有行为，修复只增加上一轮未结束时的防重，不改变这些行为。`inFlight` 假定 `props.prep` 返回 Promise（正常 RPC 路径）；同步抛出的非典型调用不在本次覆盖内。

## 仅重验通过（未改产品代码）

### B11 P1：单文件种子可读取和手工改写，清空后回到自动基线，变更范围清掉旧种子

**用户操作**：保持默认的 5 个 Skills 可改方面，看初始版本预览；在「高级设置」读取唯一文件为种子，在文本框内追加一句手工内容并生成；清空文本框后再生成，随后填入手工旧种子并取消勾选一个可改方面，再生成新范围的包。

**预期**：读取出来的正文应与目标文件逐字一致；手工内容要随包落盘且可区分；清空后应按当前范围自动从固定 Git 基线建立，不带回手工正文；改变修改范围时旧手工种子不应进入新包。

**实际（通过，未改代码）**：初始为 1 个文件 21.4 KiB，文件选择器只列 `skills/diagnose/SKILL.md`（21898 B），未选时「使用该文件」禁用；实点读取后文本框为 11373 字符，逐字等于 clone 的基线，页面提示“已读取种子文件；可在下面继续编辑。”。在基线后追加 `<!-- D14-B11-MANUAL-EDIT -->` 得到 11403 字符（UTF-8 21928 字节）并生成 `D14-B11-file`：`seed_meta.source=manual`，`seed.txt` 含标记，SHA-256 与 `manifest.seedSha256` 一致且不同于基线。清空文本框后生成 `D14-B11-restored`：`seed_meta.source=scope`，正文与基线逐字相等、SHA-256 等于原文件和 manifest，无手工标记。再次填入手工旧种子后取消勾选「路由与追问顺序」，文本框立即清空，状态明确说明修改范围由 5 个可改方面改为 4 个、移除了哪一项、原初始版本已清空并将按固定 Git 基线重新建立 C0；新包 `D14-B11-newscope` 只含余下 4 个方面，`seed_meta.source=scope`，正文逐字等于基线且不含两个手工标记。未填写种子的 `D14-B11-auto` 也取 `scope` 和同一基线；四个包 id 各异，浏览器只有 `generate`×4 与 `seed-slice`×1，没有启动运行、建立会话或监控请求，console、失败请求和页面横向溢出均为空。

**测试与证据**：浏览器 `d14-b11-acceptance` **20 passed / 0 failed**；`test_rsi_prep` 实跑 **136 tests OK**，client 实跑 **98 pass / 0 fail**。本轮未重跑 host、smoke 或其它 Python 套件，此前 33/120 等仍是 B12 的结果。证据在 `artifacts/test-results/d14-b11-acceptance.json`、`.log`、`d14-b11-client-test.txt`、`d14-b11-prep-test.txt` 与 `d14-b11-seed-loaded.jpg`、`d14-b11-seed-cleared.jpg`；脚本在本机 `D:\Record\ux-playwright\c14-b11-acceptance.mjs`，不入库。两张入库截图从 1440×1000 原始 JPEG 以质量 60 转存（视口未裁切，入库 81146/88307 字节），原始截图另留本机 `D:\Record\ux-playwright\d14-originals\`，不入库。验收只生成执行包，没有运行；clone 原有 K09 两包，新增四个 D14 包只在它的运行目录，tracked 仍 clean、入库存档的只有证据。

**限定**：通过范围只包含初始 Skills 单文件和在该文件内部取消一个可改方面的新范围，没有切到不同目标、不同文件或多文件范围，也未验多文件 `seed_files`。恢复自动是通过清空文本框触发的，页面没有单独的“恢复自动种子”按钮，客户端内存仍可能保留先前 kind/path，但后端按空文本忽略旧 path。手工是读入基线后追加标记，包内 `seed_meta.path` 仍记最初选择的文件，`sha256` 记录实际手工正文。只验隔离 dev 宿主和替身，没有真实 DSH/Agent/模型执行；这不是新的缺陷修复，既有真实链路缺口仍见下表。

## 尚未修复或未验收（残余）

原 R-01（一级、二级导航与页面标题三层堆叠）已由 A05 修复关闭，原 R-02（切换优化对象会静默改变范围类别和优化对象）已由 B04 修复关闭，原 R-05（点「开始实验」后没有自动打开刚启动实验的监控）已由 E07 修复关闭，原 R-03（样本长标题挤散列表且没有详情预览）已由 D04 修复关闭，原 R-04（清空样本后开始仍可点、修改草稿不清理旧错误）已由 J07 修复关闭；五者不再列在下表，其余残余如下。

| 编号 | 优先级 | 现象/缺口 | 证据或原因 | 建议下一步 |
|---|---|---|---|---|
| R-06 | P0（宿主阻塞） | dev 替身不创建真实会话，但提示写“已新建对话 Session…按 Enter 发送”；真实 DSH 桌面 profile 仍指向主检出 0.29.0，本任务的 0.30.0 只在 worktree 的 dev 宿主 | E02/E03 BLOCKED；A01 NOT RUN | 在隔离真实 DSH profile 用真实 Agent 复验 A01/E02–E04；不要让真实安装替身完成/记录伪成功 |
| R-07 | P0（外部阻塞） | 没有真实 Agent/模型的多轮搜索、停止、恢复、监控读图与收益证据；监控 F 仅 F01/F21 在合成运行上通过，其余交互、交付 H、正式验证 I 未验 | F01/F21 已按 UX-34/UX-35 限定通过；其余 F 与 G/H/I/K02–K06 仍为 NOT RUN/BLOCKED | 在获准模型和临时 profile 上跑小预算 GEPA 多文件实验；在此之前 Sunday 验收须标“真实链路未验” |
| R-08 | P1 | 高级范围没有目录树/可搜索路径，只有预览列表与手输 | B05 NOT IMPLEMENTED | 复用 host 已有 seedFiles/清单做只读文件浏览器，保持授权边界不变 |
| R-09 | P1 | 默认推荐只能用 regression，缺少 eval/dev/train 样本；ReAPO/RRSI 当前根目录无 train 样本可用 | 03-initial-state.json 中 3 条全 regression；17 切 ReAPO 后无可见样本 | 在隔离测试数据补充合法用途样本；界面已说明回归不代表独立验证 |
| R-10 | P1 | 自动推荐、半选、scope-preview、预算校验、冲突按钮等主要靠 Playwright/既有回归，未各自新增专项单测 | K08 FAIL；client 新增单测覆盖用途隔离、固定角色清理、重复提交、参数来源、独立全局保存、B04 变更说明、E07 启动/重试导航、C05 提示覆盖审计、J07 样本角色/失效选择/旧错清除、C02/C03/C04 对照枚举与折叠呈现、D04 紧凑行、详情不显示受保护内容、读取竞态/重试/探索页接线、A05 两级实验导航、验证分区拍平与分析页仅一级导航，以及 C06/C07/C08/E12/J03 的参数六段/枚举、默认来源、配方覆盖、预算口径、40 项缺口、Tip 状态与真实 React 清空 `currentTarget` 回归、D05 的候选/已退休/未知样本提示与草稿原因，Python 覆盖 D05 的未启用、哈希变化、缺失和固定角色启动拒绝，其余仍主要靠 Playwright | 抽纯函数（recommendedEvalSamples、budgetErrors、冲突判断）补 node 单测并保持 Playwright 路径 |
| R-11 | P0（验证缺口） | 干净 clone 与三条核心路径已重验完成（K09 PASS，见 UX-22）；真实宿主/真实 Agent/模型、压力与 1h 观察仍未做，短路径重验不能替代完整运行 | K01、K07、K08 仍 FAIL；K02/K03 BLOCKED；K04/K05 NOT RUN；R-06/R-07 | 真实宿主/模型验收在获准的隔离 profile 另行安排，压力与长时观察另测；不把本轮 69 项短走查算作全链路通过 |
| R-12 | P1 | LOO 只有用途说明，没有普通搜索启动入口，3 个 LOO 实参只在注册表与 `paramTip` 单测覆盖；基线对照臂只验收了既有复选框和提示，未实际开启运行 | C04 PASS 的范围仅是新指出口边界；C07/J03 的浏览器覆盖为四个可选算法 37 项，不含 LOO；`artifacts/c234-acceptance.json`、`c234-04-guide-full.jpg`、`artifacts/test-results/d11-c07-acceptance.json`；真实评估未做仍见 R-07 | 需要独立审计入口时另开小改动并设计审计样本与预算；真实执行在获准模型和隔离 profile 验收 |
| R-13 | P2 | 大范围预览仍按所选文件逐个读取统计，真实实测约 15 秒；此前展示与按钮会误导的问题已由 B12 修复（UX-23），但慢本身没有优化 | `d13-b12-acceptance.log` 的 `limitElapsedMs=14881`、恢复预览约 945 ms；B12 的通过范围不含性能或并发请求压力 | 若真实大范围常用，可在保持同一大小与拒绝语义的前提下测慢点并优化；不要把约 15 秒等待当作页面卡死，也不要据此声称性能通过 |

## 复现命令

在 `D:\Record\wt-workbench-ux` 下启动 dev 宿主（后台）：

```powershell
node dsh-plugins/dsh-rsi-observatory/dev/serve.mjs --port 8781 --root D:\Record\wt-workbench-ux
```

Playwright 脚本实际位于 `D:\Record\ux-playwright`（依赖也在 `D:\Record\ux-playwright\node_modules`），运行前设：

```powershell
$env:NODE_PATH='D:\Record\ux-playwright\node_modules'
node D:\Record\ux-playwright\acceptance-step1.mjs   # 首屏、默认启动、执行包生成
node D:\Record\ux-playwright\acceptance-step2.mjs   # 范围、样本、预算、算法冲突
node D:\Record\ux-playwright\acceptance-step3.mjs   # 已选样本切 ReAPO 的清理
node D:\Record\ux-playwright\acceptance-step4.mjs   # 5 秒慢请求下的双击/同任务三连点
node D:\Record\ux-playwright\e08-unique-probe.mjs    # 唯一包名复现并发建立状态
node D:\Record\ux-playwright\c09-acceptance.mjs      # 参数来源、覆盖隔离与全局保存入口
node D:\Record\ux-playwright\b04-acceptance.mjs      # 对象/范围/配方/算法变更说明
node D:\Record\ux-playwright\e07-acceptance.mjs      # 两次半自动启动自动进入并选中对应实验监控
node D:\Record\ux-playwright\j07-acceptance.mjs http://127.0.0.1:8781   # 样本前置错误、旧错清理与新建页各反馈状态
node D:\Record\ux-playwright\c234-acceptance.mjs http://127.0.0.1:8781  # 算法对照、基线与 LOO 说明、GEPA 示例
node D:\Record\ux-playwright\d04-acceptance.mjs http://127.0.0.1:8781  # 样本列表紧凑显示、真实 read 详情与输入预览
node D:\Record\ux-playwright\c07-d11-acceptance.mjs http://127.0.0.1:8781  # 42 个参数/预算提示、React 交互与窄窗滚动
node D:\Record\ux-playwright\c13-b12-acceptance.mjs  # B12 超限提示、重算禁用与排除后恢复（脚本固定连 8782；验收时 clone 临时叠加待提交的 client/prep）
node D:\Record\ux-playwright\c14-b11-acceptance.mjs  # B11 单文件种子预览、手工、清空恢复与换范围（固定连 8781；clone 检出 4d21f8b4，首个验收前 prep 仅两个 K09 包，生成四个 D14-B11-*）
node D:\Record\ux-playwright\c15-b13-acceptance.mjs  # B13 范围穿越/绝对/不存在输入的拒绝与恢复（固定连 8781；clone 检出 4d21f8b4 并叠加提交 5124f868 的 scripts/rsi_prep.py，只预览不生成）
python D:\Record\ux-playwright\c15-b13-boundary-probe.py  # B13 候选路径白名单、封存目标和目录 junction 的隔离探针；只读 worktree 的 candidate 代码，fixture 在临时目录
node D:\Record\ux-playwright\c17-j02-acceptance.mjs  # J01/J02：固定连 8781 与 clone D:\Record\ux-clean-d12；会真实保存/外部改盘/恢复 clone 的 sleuth.config.yaml，开头与结束 git checkout 恢复，结束时 prep 目录仍应为原 6 包；验收后还需把 clone 的 scripts/rsi_prep.py git checkout 回已提交版本
node D:\Record\ux-playwright\d18-d05-before.mjs  # D05：clone 用未修复 prep，复现候选、哈希变化、缺失样本被放行；脚本会修改 d05-hash.yaml 且不自行还原，结束时只还原 missing fixture
node D:\Record\ux-playwright\d18-d05-acceptance.mjs  # D05：clone 临时叠加修复后 prep 并预置 4 条合成 fixture；after 9 项，脚本 finally 恢复 hash/missing fixture；复跑前清理已生成的 after 包
```

脚本输出和退出码在本轮记录为 exit 0；它们真实点击 DOM，但没有真实 DSH 宿主/Agent。复验前请确认 `acceptance-step2.mjs` 里的 `out` 路径指向你的验收目录，并清理旧的 prep 产物以免把已有执行包数当成本次结果。E07 与 J07 脚本每次用中文时间戳生成不同目标名，避免同名执行包被后端拒绝或把旧运行当成新运行。B11 复跑前还须清掉 clone 运行目录里旧的 `D14-B11-*` 四个包，并确认该 clone 仍检出 `4d21f8b4`；这些包是验收产物，不入库。

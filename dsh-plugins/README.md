# dsh-plugins —— 面板共通约定

本目录下是 DSH 会话里加载的可视化面板（诊断 / 指标 / 自演进 / 知识库），以及两个独立包：诊断状态条交互层
（`dsh-sleuth-copilot`，占输入区与浮层，不占面板的 tab）与诊断画布整页（`dsh-sleuth-canvas`，左侧栏
图标 + 主区整页，离线渲染 `traces/`）。**每个包的 README 讲它自己的信息架构；
本文件讲面板之间必须一致的约定**——色语、排版、文案。放着不统一的后果是实测过的：同一界面里两个
面板风格不同，读起来像两个产品。状态条与诊断画布只共享色语与文案规范，不参与面板 token 体系与
渲染检查。

一次改一个面板时也请读这里：这些约定是**跨面板契约**，改动要走两个面板一起改 + 回归闸门。

| 契约 | 权威实现 | 机械检查 |
|---|---|---|
| 颜色角色 | 两面板都必须有 `--c-*`（文字，需过 WCAG AA）与 `--acc-*`（装饰，逐色同值）；`--d-*`（文字深档）与 `--btn-*`（实心按钮）当前只在诊断面板用，ev-panel 另有自己的 `--fill-*`（实心徽标底）。新增角色先改 `scripts/check_panel_tokens.py` 的 ROLES | `python3 scripts/check_panel_tokens.py` |
| 字号与行高 | 8 档 `--t-md2 10.5` → `--t-2xl 18`（基准 `--t-base` 14.5）；行高只留 `--lh-tight/base/prose`（中文 ≥1.6）。**内联字号只许写 `var(--t-*)`**，不写裸数字 | `node scripts/panel_render_check.js`（断言：声明 8 档、内联只用 token、最小档 ≥10、基准档 ≥14、两面板同值域） |
| 圆角与间距 | 圆角只用 `--r-xs 5 / r-sm 7 / r-md 9 / r-lg 12 / r-pill`；间距集中在 4 / 6 / 8 / 10 / 12 这几档，不新增零散值 | 人审（渲染检查无几何断言） |
| 动效 | 三档时长 `--m-fast 120 / m-base 160 / m-slow 220` + 一条 `--e-out`；过渡优先 `transform / opacity / 背景色 / 边框色 / 阴影`，数据编码（柱高、进度条宽度）允许动 `height / width`；禁止 `transition: all`；reduced-motion 下时长归零且清 delay | `node scripts/panel_render_check.js`（断言：无 `transition: all`、reduced-motion 选择器收在面板根内、三档时长声明存在） |
| 结果复用窗口 | 每个 `panel-host.js` 的窗口常量（`VERDICT_TTL_MS` / `CACHE_TTL_MS`），client 的刷新说明照它写 | `node scripts/panel_render_check.js`（断言：窗口内复用不重跑脚本、`refresh: true` 绕过窗口、失败也能强制重跑、首屏那次不强制、两面板窗口同值且与 client 说明一致） |
| 面板文案 | 共用条目见 `docs/spec/writing-norms.md`（判定口径的权威）；面板特有的见下方「面板文案的定制条款」 | 同上（行文只有"无字面 Markdown 星号"一条可机械判） |
| 可展开块 | 统一用 `.sleu-fold`（标题条 + 箭头 + 可选提示），不裸用 `<details>` 或 chip 暗示；动作组在触发按钮所在行**下方**展开，两组常驻 DOM 用 `display` 切换，不挤动兄弟元素 | 人审（渲染检查无几何断言） |
| 响应式 | 面板跑在可变宽度的 tab 里：按**容器宽度**降级（容器查询），窄时收列、展开态单列；不假设全宽、也不让整页横向滚动 | 人审（渲染检查只断言容器查询存在） |
| 只读边界 | 面板是可视化 + 指令生成器 + **白名单内的写**：只允许经脚本写 `traces/` 的运行时件（状态转移、沉淀进度、交接包导出、本机明细重建），以及面板自己的列表索引缓存 `<主检出>/traces/.panel-index.json`（派生物，只读会话不写）；知识库页的「安装/更新 DSH 插件」经 `scripts/plugins_sync.py` 写当前 DSH profile 的插件登记（只限本仓 `dsh-plugins/` 七个默认包）与待重启标记 `<主检出>/.local/dsh-plugins-restart-pending.json`。禁止写 `knowledge/`、`postmortems/`。状态转移一律走 `scripts/trace_transition.py`（校验 + 事件），面板不自己拼 YAML | 人审（`skills/preload-panel/SKILL.md`） |
| 注册席位 | 两个 `conversation.view` tab（诊断 / 指标）+ 侧栏页脚「诊断记录」入口（`sidebar.footer.action`）+ 「诊断记录」面板（`shell.overlay`）。后两个是附加席位：新 id 落在自带项旁边，不替换任何自带组件 | `node scripts/panel_render_check.js`（钉四个注册与各自 id） |
| 依赖缺失时的退化 | 拿不到数据时给一行说明 + 可行的下一步，不占位、不拿别处的数据冒充 | `node scripts/panel_render_check.js`（退化路径一节，含 5 个缺件用例） |
| copilot 浏览器半产物 | `dsh-sleuth-copilot/client-src/*.js` 是唯一真源，`lib/client.js` 是生成物 | `node dsh-plugins/dsh-sleuth-copilot/build.mjs --check` |
| 面板包产物 | 面板源码（`dsh-plugins/<面板>/panel-host.js`、`panel-client.js`，以及整页的 `dsh-plugins/sleuth-console/console-client.js`）是唯一真源，`dsh-plugins/dsh-sleuth-panels/lib/` 是生成物 | `node scripts/build_panel_bundle.js --check` |
| 面板包版本 | `package.json` 的 `version` 是安装器的判新旧依据：**改源码后必须递增，并重跑生成器**（版本号在构建时注入 `lib/client.js` 的 `PANEL_VERSION`，只改一处会不一致）。不递增，`panel_install` 会判"已是最新"不换装（实测踩过）；忘了 bump 时用 `--force` 强制换装 | 人审（`--check` 看不出内容是否变了） |
| 面板包可加载性 | 常驻插件包适配层的 host 四样（`harness.handle` → prefix 路由、信封格式、`harness.defineTool` 的 parameters 归一化、`shell.run` → `execute` + `result()`）+ client 的 `host.call` 映射（诊断 tab、Ascend Sleuth的指标子页、自演进子页各验一条 RPC）+ 三个注册面的 id 对齐（`conversation.view` / `main` 的 key / `sidebar.panellist` 的 id）+ 三处名字对齐（`package.json` / `cordis.patch.yml` / 产物 export） | `node scripts/check_panel_bundle.js` |
| 状态列颜色例外 | 状态列的颜色表达「这单在哪一步」，不表达「该不该你做事」：进行中蓝 / 已定位绿（反向回报时降灰）/ 已转交他人灰 / 不再跟进灰 / 未记录空心灰；「待回报」用空心琥珀环。绿色**不表示** fix 已验证（已验证由徽标承担）。颜色与形状全部由 `_trace_state.display_tone` 给，面板不判 | `node scripts/panel_render_check.js`（状态列渲染文本与 aria） |
| 颜色按**角色**分（不按状态分） | 五类：**欠账**=琥珀（有人要做事：待回报 / 待复核 / 未收尾·待升格 / 返工 / 缺材料 / 部分生效）｜**风险**=红（先停或会中断：数据风险·先停 / 读数越界）｜**可复用**=紫（库里有东西：已沉淀 / 已交草稿 / 沉淀建议 / 新形态）｜**缺信息/常态**=灰（没数据或不需要动作：小样本 / 不可解读 / 自报 / 代理 / 未给 fix / 等上游 / 空记录）｜**正向**=绿（已验证 / 库中已有：已给 fix / fix 已验证 / 命中且在库里）。例外：`外来` 用蓝——它标的是**来源**（别机接手），不是这件事该做什么 | 人审（`check_panel_tokens` 只核对色值角色，不核对语义） |
| 客户端注入清单 | `lib/client.js` 的 `exports.inject` 必须有 `sessions`：cordis 只对声明过的服务名建键，`ctx.get('sessions')` 在未声明时返回 undefined——面板的「打开会话」「诊断记录」都靠它切会话，缺了就只剩一句"没有提供打开会话的接口" | `node scripts/check_panel_bundle.js`（断言 inject 含 `sessions`） |
| 面板包可加载性 | 常驻插件包适配层的 host 四样（`harness.handle` → prefix 路由、信封格式、`harness.defineTool` 的 parameters 归一化、`shell.run` → `execute` + `result()`）+ client 的 `host.call` 映射（渲染三个 tab 的首屏各验一条 RPC）+ 三处名字对齐（`package.json` / `cordis.patch.yml` / 产物 export） | `node scripts/check_panel_bundle.js` |
| 面板包外部契约 | 已安装 DSH 的五条接缝：`webServer.register(route)` 含 prefix、`connection.requestRejection`、client 沙箱的 `styles.insert`、页面产物格式 `__ModuleLoader__.load`、shell 的 `resolve` + `execute` | 同上（末段 DSH 探针；`--selftest-dsh` 自测） |
| 诊断状态条（独立包） | `dsh-sleuth-copilot` 的浏览器半源码是 `client-src/*.js`（`build.mjs` 拼成 `lib/client.js`），host 半是 `lib/index.js`；席位是 `conversation.input.dock`、`conversation.input.right`、`shell.overlay`；只读 `traces/`、`postmortems/inbox/` 与 `.groom` 评估状态；状态修改仅在用户表单确认后走 `scripts/trace_transition.py`；查合入与提 PR 目标写本地 `.groom/pr-state.json`（走 `scripts/pr_status.py`，带 CAS）；知识库提醒检查只走 `scripts/kb_sync.py --check`（只 fetch、不受「自动检查更新」开关拦；默认以完全权限运行、工作区根指主检出，面板可关掉改跟部署默认档），开关与间隔在知识库页设置，去重记录写主检出 `.local/kb-sync-notify.json`；提 PR / 收尾只生成 prompt | `node dsh-plugins/dsh-sleuth-copilot/test/render-smoke.mjs`（浏览器半逻辑）、`node dsh-plugins/dsh-sleuth-copilot/test/host-smoke.mjs`（真实取数与临时副本写入）；真机渲染仍要人看 |
| 诊断画布（独立包） | `dsh-sleuth-canvas`：`client-src/*.js` 由 `build.mjs` 拼成生成物 `lib/client.js`，host 半是 `host/index.js`（ESM）；注册 `main` key `sleuth-canvas` + `sidebar.panellist` 同 id（order 40）；只读 `traces/`，不联网、不写仓库 | `node dsh-plugins/dsh-sleuth-canvas/build.mjs --check`、`node dsh-plugins/dsh-sleuth-canvas/test/{host,engine,ui,artifact}.test.mjs`；真机渲染仍要人看 |
| 自动收尾插件（独立包，单独装） | `dsh-sleuth-autoclose` 只调 `scripts/groom_sweep.py`，不自己判断合入、不写 trace、不改知识；配置、运行状态与轮次日志在主检出的 `.groom/`（`autoclose-config.json`、`autoclose-state.json`、`sweep-log.jsonl`）；默认关，开关在面板「自动收尾」页，连续失败 3 次自动暂停，首轮只出预览 | `node dsh-plugins/dsh-sleuth-autoclose/test/host-smoke.mjs`、`node dsh-plugins/dsh-sleuth-panels/test/autoclose-failure-smoke.mjs` |
| 回填指令 | 面板生成并填入输入框的文本：只带界面知道的事实与边界，流程与字段形状指向 skill / reference / 脚本；写入口存在的动作直接写，不生成指令 | `python3 scripts/check_instruction_prompts.py`（dsh-plugins 源码里无 `/skill:`、点名的 skill / 文档路径 / 小节与脚本存在） |

**结果复用窗口**（两个面板同一条约定）：面板取数要起 Python 子进程，而切走 tab 再切回会重新挂载
组件、重新发起同一条 RPC，所以结果按短窗口复用（切回不必等进程）。三条约束一起成立才算守住：
①窗口内复用不重跑脚本；②读者有显式出口——client 的刷新入口必须带 `refresh: true` 绕过窗口；
③**失败结果同样按窗口复用、但同样能被强制重跑**（把"体检不可用"缓存住又不给重试，读者只能干等过期）。
窗口数值只写在 host（机器侧），client 的说明与本节都以它为准；数值漂了由机械检查拦下。
复用不等于实时：界面上的时间戳照旧是脚本生成时刻，不会因为复用被刷成"现在"。

**回填指令**（面板生成、填进输入框的那段文本）同时给两个人读：人要在发送前判断该不该发，agent 要照着执行。
写这类文本按四条判据：

1. 只有界面知道的事实才内联：单号、trace 路径、批次名单、目标远端 / 平台、人的决定、CAS 指纹、字段值。
2. 执行路径上别处会读到的内容不重复，只留指针。指针要能被读到：点名会加载的 skill，或一条会报出下一步的脚本命令。
3. 删掉会静默做过头的边界留一句（不改 status、不自行合入、不手删草稿）；脚本能拦的不写。
4. 人话进预览层（一句「会做什么」），不进指令正文。

写入口已经存在的动作不生成指令：现场回报走 `trace_transition.py --field report`，面板直接写；
写不进文件时才给一条可粘贴的命令。skill 名一律用 `/name`，不用旧的 `/skill:name`。
能机械判的部分（没有旧前缀、点名的 skill 与脚本存在）由 `scripts/check_instruction_prompts.py` 守，判断性的部分在评审里看。

## 两块界面：会话里一个 tab，全库读数在整页「Ascend Sleuth」

**会话里只留「诊断」一个 tab**（`conversation.view` id `ascend-diagnose`）：它读这一单的轨迹、证据与成本，属于会话。

**指标与自演进读的是全库**（`metrics/`、`proposals/`、`knowledge/`），与当前会话无关，所以常驻包里它们搬到
整页「Ascend Sleuth」（`sleuth-console/`）：`main` 的 keyed 条目 `ascend-sleuth-console` + 侧栏图标
（`sidebar.panellist` 同一个 id）。没有会话也能打开；每个会话不再各记一份"停在哪个全局页"。

三个源文件共用一张视图登记表 `SLEUTH_VIEWS`（生成器在包里建）：两个面板 apply 时把视图写进去，整页自己也登记知识库视图，整页按
id 取来渲染。**动态热加载路径没有这个对象**，面板因此退回三个 `conversation.view` tab（该路径保持旧形态，
见 `skills/preload-panel/SKILL.md`）。

**侧栏还有一处：会话行的「待回报」标记**。它读 `traces/` 里的 `feedback.outcome: pending`，只标欠回报的
会话；没有轨迹的会话（普通问答、其他 skill）不显示，这是设计。**行号按轨迹的 `harness_session` 匹配**
（轨迹自己的 `session_id` 是诊断名，与侧栏会话号是两套）；没写这一项的轨迹定位不到行，因此不标。
两个座位：行首空心点（DSH 只在空闲且已读的行渲染这个位置，运行中/未读会让位给它的状态点）与悬停卡
一行（欠几天、命中哪个 case）。数据来自一条瘦 RPC `ascend-session-marks`，侧栏所有行共用一次取数
（30 秒窗口），不逐行发请求。

## 目录里还有四个非面板包

### 诊断状态条：`dsh-sleuth-copilot`

把「现在到哪一步、下一步做什么」放进对话本身：输入框上方一条可收起的状态条、输入区工具条上的入口、
以及全库浮层「诊断工作台」。它读 `traces/` 的状态投影，生成续接 / 查上游 / 产出报告 / 交接包 / 回报结果的
指令填进输入框；收尾、重开、沉淀状态经确认表单写回。它是独立 bundle，单独装卸，不占
`conversation.view` 的 tab，也不进整页外壳。装法、交互与写入边界见 `dsh-sleuth-copilot/README.md`。

### 诊断画布：`dsh-sleuth-canvas`

把 `traces/` 里的诊断过程渲染成一张可漫游的旅程画布：左侧栏一个「诊断画布」图标，主区一整页，
列是阶段、卡片是事件、边是顺序与并行，点开节点看输出、理由与证据。它是独立 bundle，不占
`conversation.view` 的 tab。源码 `client-src/*.js`（纯脚本函数体，文件之间只通过 `SC` 这个共用命名空间通信）拼成生成物
`lib/client.js`；host 半在 `host/index.js`，读 `traces/` 并注册 `/sleuth-canvas` 的 prefix RPC 路由。
构建与校验：`node dsh-plugins/dsh-sleuth-canvas/build.mjs`、`--check`；与 `scripts/build_panel_bundle.js`
是两套产物。只读 `traces/`，不联网、不起子进程、不写仓库。版本串在页面右下脚注（`v<version>`）。
装法与版本迭代见 `skills/preload-panel/SKILL.md`；接口契约见 `dsh-sleuth-canvas/docs/CONTRACT.md`。

### vllm-kb 接入插件

vllm-kb 接入插件，两行：`vllm-kb-tools`（三个 `vllm_kb_*` 工具，默认关）与 `vllm-kb-ocr`（截图转文字，默认关）与 `vllm-kb-settings`（Ascend Sleuth 设置页的 vllm-kb 能力项配置与探测，默认开）。它不是可视化面板，也不占 `conversation.view` 的 tab——配置注册在设置页（`settings.section`）。单独安装、没有统一设置页时仍会注册左侧栏的「vllm-kb」入口。装法、配置字段与联调清单见 `dsh-sleuth-vllm-kb/README.md`。

### Async Trace 插件：`dsh-sleuth-trace-offload`

主代理用 `trace_note` 记录当场判断，后台从会话日志确定性生成 trace；全路收尾后后台生成报告，轻量档可关闭报告。它不是面板，不占 `conversation.view` 的 tab；设置页有 Ascend Sleuth 的 Async Trace 能力项（单独安装时仍是左侧栏的 Async Trace 一项），默认关闭。配置在仓库根目录 `.local/settings.json` 的 `trace_offload` 段。装法、报告档位与兼容范围见 `dsh-sleuth-trace-offload/README.md`。

## 四条装载路（面板源码一份）

面板源码是动态插件方言的函数体，四条路读同一份，按本机 DSH 给模型哪些工具选：

| 路 | 适用 | 怎么装 | 生效范围 |
|---|---|---|---|
| 热加载 | DSH 有 `cordis_define` / `cordis_run` | 用 `dsh-plugins/loader/` 装出 `panel_from_file`，再发两个路径 | 本会话，随进程消失 |
| 常驻插件包 | DSH 没有这两件工具（新版把模型侧的动态定义入口删了），但有 `plugin_manager` | `plugin_manager install_bundle` 装 `dsh-plugins/dsh-sleuth-panels/` | 本 profile 每个会话，重启不丢 |
| 脚本安装 | 三件工具都没有（DSH Desktop 默认如此） | `node scripts/panel_install.js` 经 `/api` 通路调同一个插件管理器 | 同上；装的是同一个包 |
| 插件页安装 | 脚本安装拿不到地址与 token，或 `/api` 没有认领端点 | 在侧栏「插件」页粘贴 `dsh-plugins/dsh-sleuth-panels/` 的绝对路径 | 同上 |

B、C、D 三条路用的是同一个插件管理器，差别只在谁去调它：模型的工具、脚本经 `/api` 通路，
或用户在界面上点。三条路装完落在 profile 的状态相同（`dependencies` 与 `dsh.profile.bundles`
各一条、各一个 generation）；A 路是会话内的动态定义，不落 profile。

**默认装七个包**：面板包、自动收尾插件、vllm-kb 接入插件、诊断状态条、诊断画布、实验台、trace 外置插件。
`panel_install.js --all` 与 `skills/preload-panel` 的常驻安装路都按七个包走；七个包分开登记，
装面板不会带上另外六个。

只更新仓库或重启 DSH 不会把新增的默认插件写进已有 profile。旧环境升级后，Ascend Sleuth
设置页仍会列出 vllm-kb 与 Async Trace 等已知能力；缺少插件的那一行显示「未安装」和补装指引，
不渲染开关，也不标成「未启用」。在设置页顶部或知识库页的「DSH 插件」块点「安装/更新 DSH 插件」
补装后，刷新或重启加载即可恢复配置；Async Trace 默认仍为关闭。

自动收尾 `dsh-sleuth-autoclose` 单独登记 bundle，面板包不再代插它的行：代插会让这一行按面板包的
`node_modules` 解析，而面板包以 `link:` 装进 profile 时那里是空的，行会停在「启用但未激活」。
面板页的开关只启停后台任务。

常驻包的两个产物由 `node scripts/build_panel_bundle.js` 把面板源码原文嵌进适配层生成，
不要手改；源文件改了要重跑生成器。适配层补的是动态沙箱当年自带、常驻包没有的五项：

- `harness.handle` → 一条 **webServer 的 prefix 路由**（`/ascend-sleuth-panels`），信封与客户端的
  `connection.rpc.call` 对齐：`POST <channel>/<endpoint>`（body 是页面发的那份
  `{type:'client-request', rpcId, method, payload}`），应答 `{type:'server-response', rpcId, result}`，
  `result` 是 `{ok, value}` 或 `{ok:false, error}`（失败分支的 `error` 要带 `code`/`message`/`details`，
  客户端会逐个校验）。
  不用 `connection.rpc.handle`：它把 owner 绑到 connection 服务自己的 ctx，注册时读
  `owner.webServer` 就会抛（in-app 的 dsh-ppt 也把这一步包在 try/catch 里，真正干活的是它自己注册的路由）。
- `host.call` → 调同一个 channel；失败抛错（面板各处的 `.catch` 就是照这个写的）。
  它只在组件挂载时才发生，所以靠**渲染**来验：`check_panel_bundle.js` 用 mock React（effect 同步跑、
  `createElement` 递归调用函数组件）把三个界面的首屏各渲染一次——诊断 tab、Ascend Sleuth 的指标子页（按
  `props.view` 选）、自演进子页（知识库子页由插件自带冒烟覆盖）——断言它们分别真的发出了 `ascend-traces-list` /
  `ascend-metrics-verdict` / `ev-board-load`，且渲染期无异常；真机那一次
  仍归 `panel_rpc_probe.js`（同一条线协议）。
- `styles.insert` → 自建 style 标签（client 沙箱给每个包注入的那个）。
- `harness.defineTool` 的 `parameters` → dsh 自带的 `defineTool` 只认 DSL
  （`{ 字段: schema, required: true }`），动态沙箱则会把面板用的 JSON-Schema 包装
  （`type` / `properties` / `required`）归一化掉。漏了这一步会在面板自身的 try/catch 之外抛，
  整个 host 半挂不上、RPC 一个都不注册。
- `shell.run(spec)` → dsh 的 shell 服务只有 `execute(spec) → ShellExecution`（句柄），完成信息在
  `await execution.result()` 上（`ShellRunResult`：`exitCode` / `timedOut` / `aborted` / `stdout.text`）。
  面板源码用的是前者、并直接读 `exitCode` 与 `stdout.text`，两边形状不同；面板那段又把异常吞成
  「未找到可用的 Python 3 解释器」，所以在传给面板的 ctx 上补一层：真服务已有 `run` 就原样透传
  （旧 DSH 行为不变），没有就映射到 `execute` + `result()`。这条不补，指标与自演进两个 tab 的
  Python 取数会一律退化成"体检不可用"。

装载流程见 `skills/preload-panel/SKILL.md`。适配层依赖的是已安装 DSH 的五个外部契约，所以有了判据：

- `node scripts/check_panel_bundle.js` —— 判本机 DSH 走哪条装载路，并逐条核对那五个契约
  （`webServer` 的 prefix 路由声明、`connection.requestRejection`、client 沙箱的 `styles.insert`、
  页面产物格式 `__ModuleLoader__.load`、shell 的 `resolve` + `execute`）；找不到 DSH 时只按本地桩
  校验工具定义，第 2 行打印「这一项强度较弱」。
  `--selftest-dsh` 用临时假 DSH 自测这条判据（含两条"去掉某个契约必报红"的用例）；
  `--dsh-root <目录>` 指到别的安装处。
- `node scripts/panel_rpc_probe.js` —— 不经 GUI，按页面的线协议打一条面板 RPC，直接看 host 半挂没挂、
  会话工作区解析得出、数据取到几条。退出码 2 = 拿不到地址，或路由没在服务**或未授权**（装了还没重启时是「路由没在服务」那一项）。
  它证明不了 React 那层的渲染，那一层只能看页面。
- `node scripts/panel_install.js` —— 装、查、卸常驻包，走的是界面那条 HTTP 通路：先
  `GET <base>/?token=<token>` 换会话 cookie，再 `POST <base>/api/pluginManager/<方法>`
  （信封 `{type:'client-request', rpcId, method, payload:{args:{…}}}`）。默认装并使能，
  `--check` 查状态（只对能定到包名的目标给判断，定不到包名或没装都退 1），`--remove` 卸载，
  `--spec` 换目标，`--selftest` 跑 10 个桩用例。退出码与 `panel_rpc_probe.js` 相同，
  只是 0 表示操作完成：`application` 仍可能是 `restart-required`，那要重启 DSH Desktop 才加载。

## 面板文案的定制条款

行文规范的**共用条目**与**必须保留的原值**（枚举、路径、命令、证据原值）写在
[`docs/spec/writing-norms.md`](../docs/spec/writing-norms.md)——那是唯一权威，本文件不复制。
**不复写条数**：那份文件的条目会被增补（实测从八条涨到二十二条），手写的数字只会过期。

面板额外要守的是下面五条，它们都由同一个事实决定：**面板的读者只看界面，不看正文。**

1. **内部标识符不上屏**：`state: ok`、`capability_readout`、枚举名 `metrics_compare` 都要换成中文名；
   正文里也不拿 `soft_cap`、`routed_accuracy` 当普通词用。
2. **命令与路径原样给出，其余一律中文**：`scripts/metrics_health.py`、`python3 scripts/...` 照抄，可复制即其价值。
3. **判据的标题与解释是数据**（`proposals/gates.yaml`、`metrics/gates.yaml`），改文案不必动代码；
   带数值的读数模板留在脚本里（格式化贴着维度定义）。
4. **文案改了要同步改钉它的断言**：`panel_render_check` 大量断言直接匹配文案，只改一边的后果是要么闸门红、
   要么断言悄悄失去意义（假绿）。实测一次措辞重写牵连 18 条断言。
5. **"没数据"与"读数是 0"必须长得不一样**：没有数据的格子写「本次没记」，缺分母的读数写「不可解读」，
   读端算不出来的读数归「不可解读」而不是「本次没记」。面板有大量 0 是真实的（计数、排除数），
   所以两句话不能混用；「本次没记」时若要交代原因，写在紧随其后的一行里，不折进数值格。
   「不可解读」的徽标与说明已经说明"这不是 0"，正文不再重复一句"不是 0"。同理，读不到生成物时
   只报缺哪个文件与重建命令，不拿别的数据顶上——用别的口径算出的数会把缺件读成正常。

专有名词用术语而非修辞：说"零否决记录""外部验证停滞""引用路径失效"，不说"从未说过不""自证过多"
"依据已消失"——后者读着顺口，但没法当判据名引用，也容易被读成价值判断。

**哪些规则能硬化**：见 `docs/spec/writing-norms.md` 的「哪些能硬化」一节。面板侧实测的结论是：全部条目里只有
"无字面 Markdown 星号"一条合格，其余留人审——不为"AI 味"造强制检查（原则六）。

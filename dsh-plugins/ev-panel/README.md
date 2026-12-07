# ev-panel —— 自演进看板（DSH 插件）

> **跨面板契约不在本文件维护**：颜色角色、字号行高、文案规范、只读边界与依赖缺失时的退化口径，
> 统一见 [../README.md](../README.md)（`dsh-plugins/README.md`）。本文件只写本面板的信息架构与历史。

自演进看板，常驻包里是整页「Ascend Sleuth」的第二个子页（`dsh-plugins/sleuth-console/`）：把演进闭环的
**判决**与状态变化端到人眼前，让"看到系统在自演进"成为可能。动态热加载路径没有整页容器，仍退回
`conversation.view` 的「自演进」tab。

## 设计取向（二次重做：从"卡墙"到"判决先行"）

第一轮重做把 EV 卡当**实时看板**画（9 个状态分组 + 卡片平铺），实测失效：

1. **状态词表过期**：分组用的是 v1 词表（`candidate/proposed/pending_merge/adopted/rolled_back`），
   而 schema v5（`scripts/verify_proposals.py` 的 `VALID_STATUS`）只有
   `in_experiment / validated / rejected / superseded`——9 个状态里 5 个永不会出现，
   `rejected/superseded` 反而漏渲染。
2. **数据被丢**：host 只取 14 个字段，`hypothesis / validation / gate / cost / 决策链全文` 全没传；
   client 再把仅剩的 `decisions` 截成「最后一条前 70 字」。实测每张卡平均 4 条 decision、
   conclusion 合计约 840 字（最长 698 字）——面板展示约 0.5%。

第一轮把 ② ③ 层补上之后（决策流全文 + 进度量 + 执行现场 + 容量 + 归因），
**第二轮的实测结论是：问题不在视觉，在"上屏的是什么"**：

3. **只增不减的墙**：56/57 张卡落在 `validated`、`rejected`/`superseded` 各 **0** 张、
   `authorization` 里 `auto` 用了 **0** 次 → 状态分布是一条柱、采纳率恒为 100%，
   任何聚合读数都是**常数**，人读不出信息也不再读。
4. **读数比卡墙更贵**：人审的单位是**批**（`pipeline` §6.3a：审整个自演进过程是否 solid，
   不是逐卡）；一批几十张卡的决策链合计约 4.8 万字，而审批预算是约 1 人·小时/周。
   **几十张已在预算外，几百张在结构上不可能。**
5. **判据层缺失**：指标侧早有 `metrics/gates.yaml` + `metrics_health.py`（判据落成数据、
   三态退出码、只报要动作的），演进侧一直没有同构的一层——于是面板只能画数据，不能下判决。

**现在的分工**（判决上屏、卡按需）：

| 块 | 回答的问题 | 数据源 |
|---|---|---|
| 结论条 | 本期**结论可用吗**（三态）、几条要处理、判据评估覆盖几条 | `evolution_health.py --json` |
| ① 要处理的 | 现在该动什么手（只列触发判据，每条带读数 + 下一步动作） | `proposals/gates.yaml` → `evolution_health.py` |
| ② 这批补在哪一层 | 这批改动落在机器的哪一层（确定性派生的触及面 + 依据强度 + 信号集中度） | `ev_board_data.py` 的 `by_surface` |
| ③ 现场（exec-log） | **每次内容流程收尾，evolve-check 到底跑没跑** | `metrics/skill-exec-log.yaml`（主检出共享） |
| ④ 卡片（默认收起） | diff 日志：决策链全文、验证与门控、触发信号 | `proposals/ideas/` |

**为什么 ① 比卡墙有用**：卡是"我们做了什么"（只增），判据是"我们现在处于什么状态"（可比较、
可动作）。前者随库增长而贬值，后者不随库增长。

**归档折叠**：已采纳且无缺口的卡默认收进「归档 N 张」，卡片抽屉本身也默认收起。
**诚实退化**：归因/S2/判决任何一块无数据时只留一行说明，不占位、不拿另一块的数据冒充
（判决 RPC 失败时**不渲染结论条**，而不是把卡数当成"没有越界"）。

## 文案规范

**规范本体在 [../README.md](../README.md)「文案规范」节**（两个面板共用的唯一权威处，条目与反例
都在那边，条数不在这里复写）。本面板是那套规范的主要来源：它原先的文案以叙述散文为主，AI 味与读不懂都从那里来，
所以规范里多数反例取自本面板的早期版本。

本面板相关的两条补充：

- **判据标题与口径是数据**（`proposals/gates.yaml` 的 `title` / `meaning` / `action`），
  带数值的读数模板在 `scripts/evolution_health.py`。改文案不必动代码；但改了要同步改
  `panel_render_check` 里钉它的断言（实测一次措辞重写牵连 18 条断言）。
- **内部状态码不上屏**：实测踩过把 `state: ok` 当人话打印成"记录：ok"，现映射为中文
  （见 `LEDGER_LABEL`）。同类还有枚举名与 metric id。


**④ 为什么必须有**（2026-09-10 审计）：exec-log 此前只被 evolve-check 第 1 步读，面板与 metrics
都不看它，且 evolve-check 自己不落记录 → "收尾跑了但无演进信号"与"根本没跑"在数据上完全不可区分，
机制是否在运作无法证伪。现在内容流程（含 groom）与 evolve-check 各自收尾都落一条（无信号也落），
面板把这份现场端到人眼前；一次都没跑时给琥珀色提示而不是空白。

**④ 的第二个前提（同日修正）**：光"落记录"还不够——exec-log 原先写在**各 worktree 的检出内**，
而本仓库强制每个 agent 在独立 worktree 干活，于是**代理落的记录这份面板读不到**（面板读用户会话
的 cwd = 主检出），worktree 一清记录还跟着消失。现改为**主检出共享件**（`scripts/exec_log_path.py`
解析；所有 worktree 共写共读，写侧持 flock），面板才真正看得见"系统在跑收尾"。

### 卡自审（`gaps`）

面板按 `docs/mechanism/records.md` §3.1「改进项卡」的完整性规则自审每张卡，报出机制缺口：

| gap | 判据 |
|---|---|
| `no_decision` | 终态卡无 `decision` 记录（审计缺口） |
| `no_cost` | `validated` 卡 `actual_cost.tokens` 为空（成本审计缺口） |
| `status_lag` | 已记 `decision` 但状态仍 `in_experiment`（状态未推进） |
| `stale` | `in_experiment` 超过 `STALE_DAYS`（14 天）未闭合 |

**注意**：这些缺口该由**机制推进**修，不是等人逐卡审批——EV 卡是 agent 决策档案，
人审发生在聚合 PR 上（审整个自演进过程是否 solid）。

**与 CI 同口径**（2026-09-10）：上表判据与 `scripts/verify_proposals.py`（kb-checks 的
`proposal-audit` job）**逐条对齐**——面板报的缺口和 CI 拦的错是同一件事，不允许"CI 绿但面板
报缺口"（此前 CI 只校验终态卡、且根本不在 CI 里跑；面板比它严，两者长期各说各话）。
面板是提示面，CI 是强制检查；口径一份。


## 视觉层（精密仪器感，2026-09）

信息架构不动，视觉与交互全部重做。样式走 `styles.insert(css)` 的 class 体系——内联 style
做不到 hover / focus / 过渡，这是旧版"看起来平"的根因。

**修掉的三个结构性视觉缺陷**（都是实测发现的，不是审美偏好）：

| 缺陷 | 实测 | 修法 |
|---|---|---|
| 亮色下表面零分层 | `bg-layer-1` 与 `-2` 是同一个白（design-platform.css），卡片与页面同色 | 引入 `--surf` 叠加层（`background-image` 叠在底色上），暗色置空 |
| 发丝线不可见 | 亮色 `border-l1` 只有 4% 黑 | 引入 `--hair = color-mix(tx 9%)`，暗色回落到 `border-l1` |
| 多处对比度不达 WCAG AA | 白字实心徽标 3.68:1、聚焦大数字 2.15:1、判断标签 3.29:1 | 颜色按角色分层：`--c-*` 文字色取深档、`--acc-*` 装饰色、`--fill-*` 实心底；暗色反相为亮而饱和的色值 |

**主题判定**跟随 DSH 的 `body[data-ds-dark-theme]`，**不用** `prefers-color-scheme`——
系统主题与 DSH 主题可以不一致（实测本机就是暗系统 + 亮 DSH）。

**动效**：120–260ms `cubic-bezier(.22,1,.36,1)`（ease-out-quart 族）——卡片 hover 抬升
1px、展开用 `grid-template-rows` 过渡（不动画 height，避免 layout 抖动）、chevron 旋转、
首屏六段依次浮现；`prefers-reduced-motion` 下全部关闭。键盘可达：卡头是 `<button>`，
带 `aria-expanded` 与 `:focus-visible` 环。


### 配色与性能（2026-09 二轮）

**配色不发暗沉**：旧做法是"品牌色混黑"来满足对比度——混黑把饱和度一起压掉了。
改为**手选色值**（逐色算过 WCAG）：亮色文字色 `#1d4ed8 / #15803d / #7c3aed / #92400e / #b91c1c / #64748b`，
暗色反相为 `#7db3fc / #5cd68f / #b39bfb / #fbbf24 / #fb8a8a / #a8b0bd`；
实心徽标底独立为 `--fill-*`（原色配白字只有 3.68:1）；徽标底色浓度独立成 `--tint`（9%）。

**展开不卡**：用真 React 预览实测帧间隔，修复前首开有 **49.9ms 尖峰**（平均 22.8ms，掉出 60fps）。
三个原因与修法：

| 原因 | 修法 |
|---|---|
| 父级 setState 让 36 张卡全部重渲染（319 个 DOM 节点重算） | `React.memo` 包 `IdeaCard`（带兜底：`React.memo` 不在 Builtin 声明里） |
| 异步 detail 到达时插入整块内容，高度在动画中途二次跳 | 加载期先渲染骨架占位（`--surf` 微光条），高度目标稳定 |
| 首帧才发起 RPC，点开后要等一轮 | **悬停/聚焦即预取**（`onPointerEnter` / `onFocus`），点开时数据已就绪 |

修复后：全部轮次稳定 **16.67ms**，0 个超 20ms 帧。展开时长 0.26s → 0.2s，内容淡入 0.16s 与高度过渡错开。


### 面板统一色语（2026-09 三轮）

同一界面里的面板必须是同一种风格，所以颜色按**角色**统一，不各写各的：

| 角色 | 用途 | 取值 |
|---|---|---|
| `--c-*` | 文字色（需过 WCAG AA） | 深一档同色相：亮 `#1d4ed8/#15803d/#7c3aed/#92400e/#b91c1c/#64748b` |
| `--acc-*` | 装饰色：点 / 条 / 边框 / 渐变（大块面，非文字） | **两面板逐色同值**：`#3b82f6/#22c55e/#8b5cf6/#f59e0b/#ef4444/#9ca3af` |
| `--fill-*` | 实心徽标底（白字或深字需过 AA） | 比 `--c-*` 再深一档 |
| `--btn-*` | 渐变按钮端色 | 与诊断面板同一组（压深一档过 AA） |

**为什么文字色不与装饰色同值**：诊断面板原先直接把亮色当文字用（绿 2.28:1、琥珀 2.15:1，
都不达 AA）。统一风格的正确做法是统一**角色**——同一角色同一色相、装饰色逐色一致，
文字色各自取能过 AA 的深档。

**标题色标**与诊断面板同渐变 `linear-gradient(180deg, var(--acc-blue), var(--acc-purple))`。

校验：`python3 scripts/check_panel_tokens.py` —— 断言两面板角色集合一致、装饰色同值。

## 回归校验

`scripts/panel_render_check.js`（Node，无浏览器依赖）用 mock React + 真实数据跑两个面板客户端，
断言关键信息确实渲染出来（决策链全文未被截断、v5 词表、变化对照、归档折叠、配色角色契约等）：

```
node scripts/panel_render_check.js      # 全绿退出码 0
PANEL_DEBUG=1 node scripts/panel_render_check.js   # 打印渲染片段
```

它是"渲染逻辑 + 数据契约"的离线闸门，不替代浏览器验证。视觉类指标（对比度、帧间隔、
像素分布）在改样式时用浏览器实测过一次即可，不留常驻脚本——真正需要机械兜住的是
"渲染没坏、配色角色没漂"，那两件事由本脚本 + `check_panel_tokens.py` 负责。

**结果复用窗口**：本面板两条 RPC 各要起一次 Python（`ev_board_data.py` / `evolution_health.py`），
而切走 tab 再切回会重新挂载组件、重新发起同一条 RPC。所以结果按 30 秒窗口复用，两个 RPC 各自
一份缓存（不串台）；顶栏「刷新」按钮带 `refresh: true` 绕过窗口立即重跑。窗口数值只写在
`panel-host.js`（`CACHE_TTL_MS`），client 的说明照它写。表头的「数据 <时间>」是脚本生成时刻，
复用不会把它刷成"现在"——读者看到的时间就是这份数据的真实生成时刻。

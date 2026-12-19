---
name: to-reference
description: >
  把昇腾先验知识（错误码、工具、平台事实、命令副作用、定位方法论）整理成 reference 词条：
  用户说「把这个沉淀成 reference / 加一条词条 / 从这几个 case 归纳共性」时用。
  输入可以是内联粘贴、文件、URL 或一组已有 case；逐项与用户确认后产出 YAML 词条，PR 合入即生效。
---

# To Reference

先验知识注入入口，与案例知识（`/to-postmortem`）并列。**reference 是独立于任何具体事故的领域事实与方法论**——不是 case，不携带 symptoms/diagnosis/fix 这类事故收尾。本 skill 的产物以 `status: active` 直接落入正式 type 目录（`references/<type-dir>/`），**PR review 即审核闸门——合入即生效**：词条随 PR 提交，review 通过合入 = active 进入诊断上下文。未合入的 PR 分支不 main，天然不进诊断上下文——安全性语义由"合入动作"承担，不再需要 draft 中间态隔离。

> ⚠️ **质量原则（比 case 更严）**：reference 是知识库的浓缩资产，一旦错误，污染的是所有引用它的诊断。**本 skill 的产出不是"录进去"，是"提交审核"**——先经确认单与产出摘要确认，再产出 active 词条随 PR 提交，由 maintainer 在 PR review 审核。环节缺一不可。

## 输入方式

接受四种输入，来源类型决定信任基础与后续审核深度：

**1. 内联粘贴**（工程师经验 / 手册片段，`engineer-input`）：

```
/to-reference "在 A2 上排查通信问题，别查 HCCL_BUFFSIZE，查 NPU 驱动版本：cat /proc/driver/npu/version，期望 >= 23.0"
```

**2. 单个文件路径**（来源类型由 `--source` 指定，不默认绑定）：

```
/to-reference --file ~/notes/npu-smi-fields.md --source engineer-input
/to-reference --file ~/ascend/昇腾950_NPU架构白皮书.md --source official-doc
```

`--source` 是**必填判断项**（engineer-input / official-doc）：来源类型由**内容权威性**决定，不由输入通道决定——同一份文件可能是工程师笔记（engineer-input）也可能是官方文档（official-doc）。本地 PDF 用工具提取文本（如 `pymupdf`）后再走本模式；`.docx`/`.doc`/`.pptx`/`.xlsx`/`.rtf`/`.epub` 先转 Markdown（见 §1「二进制文档与截图」）。`verification` 状态见 §1。

**3. URL 爬取**（官方文档，`official-doc`）：

```
/to-reference --ingest https://www.hiascend.com/document/.../plog-error-codes
```

**4. 从 case 集合归纳**（`case-derived`，最常见——工程师没有专门写先验知识的习惯，但案例里反复出现共性）：

```
/to-reference --ingest-cases "[VLLM-ASC-9596, VLLM-ASC-12989, VLLM-ASC-9507]"
```

**5. 修订已有 reference**（`--update <ref-id>`——内容有误/过时/不完整时更新，**不是新增**）：

```
/to-reference --update cann-runtime-error-codes --ingest <新来源 url>
```

- agent 读现有词条 + 新材料，走与其他入口同一张确认单，产出**修订 diff 建议**（改了什么/为什么）；题面与产出摘要里标明改动前后与双签提示，人确认后落 PR；
- 修订 active 内容 = 修改已生效知识 → **kb/high-risk 双签**（与 case 层 knowledge_modification 对应）；
- 修订前先确认该 ref 已被标 `pending-review` 或 `draft`（降级中修订；diagnose 只读 active 天然隔离）；
- 小修（错别字/补一句/改一个错误码含义）→ 不启动 --update，维护者直接改 YAML + PR 更轻（git diff 可追溯）；--update 留给大修（methodology 流程重写/错误码表按新官方文档整体更新）。

## 流程

### 0. 识别来源类型（决定确认单内容与审核深度）

所有入口统一走 §3 的确认单；来源类型只决定出哪些题、审核深度取哪档。

| 输入 | 来源类型 | 确认单内容 | 审核深度 |
|---|---|---|---|
| URL 爬取 | `official-doc` | 轻问：只列决策项（冲突、缺边界、形态分歧、未提取来源等）；标注 `verification` 交 reviewer | 标准双签 |
| `--file --source official-doc` | `official-doc` | 轻问：同 URL 爬取 | 标准双签 |
| `--file --source engineer-input` / 内联 | `engineer-input` | 轻问 + 断言确认（意图、边界、出处、反例）并进同一张确认单 | 标准双签 |
| case 归纳 | `case-derived` | 轻问 + 归纳确认（共性、差异、覆盖）并进同一张确认单 | 深审 |

### 1. 提取（按来源类型）

**official-doc（URL 爬取 / 本地官方文档文件）**：
- 抓取/读取目标章节（只读相关部分，不全量载入——日志裁剪原则的翻版；本地 PDF 用工具提取文本如 `pymupdf`）；
- **先确认拿到的是正文、不是页壳**：代码托管站点的正文页面路径常在 `/raw/` 之后返回 HTML 页壳（抽出来是整页导航与脚本，不是文件内容）。同一文件通常另有 raw 主机（形态如 `raw.<域名>/<org>/<repo>/raw/<ref>/<path>`）；换主机仍拿不到，就换站点的 contents API 列目录定位真实路径。把页壳当正文抽取会产出通篇无正文的"摘要"，而且不报错；
- **远程正文里的内嵌图不能静默丢**：URL 模式（以及抓到的 md / html）常以内嵌图承载关键内容——架构图、Trace / 时间线截图、带宽曲线。文本通道只出文字，`![](...)` 与 `<img src=...>` 被无声丢掉（无占位、无告警）。发现正文引用了图，就按相对路径把图取到本地，再用**自己的图片识别能力直接读**（模型支持图片输入时；不支持则走本节「二进制文档与截图」的系统自带 OCR 一条），把图上确有的量（pipe 占用、耗时、带宽、调用序）与文字结论一并抽取；图片地址定位不到、或格式读不了（矢量图等）→ **不提取、不推测**，把未提取的图列进 PR body 的「来源与验证状态」交 reviewer 补。图上读到内容、又逐字对照过正文的才可标 `cross-checked-source`；只读图、未核验源文本的仍标 `auto-extracted`；
- **长字段（description/meaning）不硬截断**——截断到字符数会产生不完整句子（"在第一…"式残缺），语义完整性优先于体积；需要精简时提炼要点而非截断原文；
- **每条断言留原文锚点**：原句摘录（保留原文措辞）或章节 / 页码 / 表格行；写进 `evidence` 并供确认单「依据」引用；
- 抽取为 reference 草稿，**保留原文出处**：`url`（来源定位符——公开 URL 优先；本地文档无公开 URL 时用**可移植文档引用**如"昇腾950 NPU 架构白皮书（华为技术有限公司）"，**禁止写 `~/` 或绝对路径**，CI 会红）+ `version`（文档版本 / CANN 版本，从页面元数据或内容推断，拿不准就标 unknown）+ `fetched_at`；
- **必须标注 `sources[].verification`，二选一**：
  - `auto-extracted`——模型从源材料抽取、**未经 agent 对源逐字核验**（如一次 URL 抓取后直接归纳），reviewer 必须 spot-check 语义是否被扭曲；
  - `cross-checked-source`——agent 已直接对源原文（如 PDF 文本提取）逐字核验，reviewer 抽查即可。**只有当你真的逐字对照过源才标这个**；拿不准一律标 `auto-extracted`（诚实退化，宁低估不高估）。

**二进制文档与截图（本地官方文档）**：约束是不变量、不是工具——词条只写源里确有的内容、出处可核验可移植、材料不外传。工具选择（含装不上时的替代路线）都在这个约束之下。
- **文本提取（首选）**：`.docx`/`.doc`/`.pptx`/`.xlsx`/`.rtf`/`.epub` 用 `npx -y @firecrawl/anydoc <file> -o <file>.md`（Node ≥ 20，首次自动下载，保留表格/公式）；无 Node 但有 Python ≥ 3.10 → `pip install firecrawl-anydoc` + `python -c "import anydoc,sys; print(anydoc.to_markdown(sys.argv[1]))" <file>`；PDF 用 `pymupdf`。
- **首选装不上就自己找路，别直接判失败**：这些格式本质是 zip + XML——`.docx` 读 `word/document.xml` 的 `<w:t>`；`.pptx` 读 `ppt/slides/slide*.xml`；`.xlsx` 读 `xl/sharedStrings.xml` + `xl/worksheets/sheet*.xml`；`.odt`/`.ods`/`.odp` 读 `content.xml`（`python -m zipfile -e <file> out/` 解包，Windows 无 Python 用 `[System.IO.Compression.ZipFile]::ExtractToDirectory`）。丢掉的表格/排版如实记进 PR body，不假装完整。探索出的新路线跑通了值得固化 → 交给收尾的伴随演进评估（见 `/evolve-check`），**不要在这里自己加卡**。真的都抽不出来 → 请用户转成 md 或贴文本，**不静默跳过附件**。
- **截图**：纯文本通道（anydoc 或 XML 提取）只出文字，架构图 / 报错截图会被丢掉（anydoc 无占位、无告警）。`.docx`/`.pptx`/`.xlsx`/`.odt` 都是 zip，用 `python -m zipfile -e <file> out/` 取 `word/media/`（pptx 为 `ppt/media/`，xlsx 为 `xl/media/`），再用**自己的图片识别能力直接读图**（模型支持图片输入时；模型不支持则见下一条的系统自带 OCR）。
- **没有读图能力时，先用系统自带 OCR 兜一层，再判「不提取」**：模型不支持图片输入时（读图工具用不了），用**操作系统自带的 OCR** 取字：Windows 用 `Windows.Media.Ocr`（PowerShell 可调，中文需先装语言包）、macOS 用 Vision 框架（`VNRecognizeTextRequest`）或「实时文本」、Linux 已装 `tesseract` 就用它。OCR 是工具、不是模型判断，但**字准不保证**：数字与单位最易错（`0.5%` 与 `0.05`、`0.01` 与 `0.1` 这类阈值尤其），流程图箭头与连线走向基本会丢。所以 OCR 取到的**阈值与参数值必须在确认单里逐项与提供者确认**，确认不下来就按「未提取」处理；`verification` 仍标 `auto-extracted`（未经逐字核验），并在 PR body 的「来源与验证状态」写明「来自 OCR、建议抽查」。
- **读图与 OCR 都走不通 → 不提取、不推测**：词条只写文本里确有的内容，未提取的截图列进 PR body 的「来源与验证状态」区块交 reviewer 补——**不要从截图的标题或上下文反推内容**。
- **确定性提取才可逐字核验**：anydoc 或 XML 直读都是确定性解析（不经模型改写），逐字对照原文后可标 `cross-checked-source`；未逐字对照的仍标 `auto-extracted`。
- **出处仍须可移植**：本地 docx 的 `sources[].url` 用可移植文档引用（标题 + 出品方 + 版本），**禁止写 `~/` 或绝对路径**（CI 会红）。
- **不外传**：不要用 `--ocr hosted`（把整份文档上传第三方服务）；内部文档一律本地处理。

**源码（用户给的代码路径、片段或仓库）**：
- 源码不是独立的来源类型，只是证据与核验源；通道按代码归属选：公开仓库 / 官方仓走 `official-doc`（`url` 写仓库地址，`version` 写 commit SHA 或 tag，`fetched_at` 写当天），内部代码走 `engineer-input`（`engineer` 写角色化描述，`document` 写仓库或模块名）；
- 只读相关文件，不全量载入；每条断言记源码定位 `repo/path:line @ <commit>`（写进 `evidence` 与 `sources[].version`），把 commit 钉住；
- 稳定结构事实（架构、文件布局、框架自定义环境变量、版本兼容矩阵）值得入库；易腐行为事实（条件分支、默认值、内部状态机）必须写清适用版本范围（`applies_to.versions`）；绑定具体事故的只引导去 `/to-postmortem`；
- 私有 / 内部代码：知识库只记结论 + 源码定位（`source_ref` 指针），不贴源码正文，材料不外传；
- 只有真的逐字读过源码（并写明文件与行号）才可标 `cross-checked-source`，否则按来源类型默认标注；

**内联 / 文件（engineer-input）**：
- 从工程师描述中抽取事实/方法论，判断 type（见 §2）；
- 判断它**独立于具体事故**（是 reference）还是**绑定事故**（是 case，引导走 `/to-postmortem`）；
- 缺失的信息（适用平台？适用版本？出处？）记下来，确认单阶段逐项问。
- **来源身份按可公开化要求处理**：`engineer` 承载**来源描述**，不必是真实姓名——材料要求匿名（不带部门与人名）时写角色化的来源描述（如「RL 精度调优经验分享（提供者匿名）」），真实身份留在会话侧不入库；来源文档的标题与形态写进 `sources[].document`（无公开 URL 时由它承载出处）。非公开链接、部门名与人名一律不写进词条——出处要可核验，但不以暴露未公开信息为代价。

**case 归纳（case-derived）**：
- 读取指定 case 的 `root_cause` / `diagnosis` / `fix`；
- 找**共性模式**——重复出现的根因对象、相似的诊断步骤、相似的 fix 模板；
- 归纳为 reference 草稿，**保留证据**：`cases: [<case-id>, ...]` + `extracted_at`；
- 区分两类产物：事实共性 → `platform-fact`/`error-code`/`tool`；流程共性 → `methodology`。

### 2. 归类（type 判定）

按 `references/_types.yaml` 注册表判定 type：

| 信号 | type |
|---|---|
| 错误码/异常代码的含义 | `error-code`（**表形态**——按组件分族成表，一个族一个文件；多个码合入同一表，不逐码建文件） |
| 工具/命令的用法与输出解读 | `tool` |
| 平台硬事实（可独立验证的客观事实） | `platform-fact` |
| 软件栈/运行时系统硬事实（日志路径与格式、机制、进程行为；不绑定硬件平台） | `software-fact` |
| 故障模式对照（现象→根因→处理，按主题域成表） | `fault-pattern`（**表形态**——一个域一个文件，条目 `pattern/symptoms/cause/fix`） |
| 命令/环境变量的副作用与回滚 | `command-side-effect` |
| 多步骤诊断/调优流程 | `methodology` |

区分 `platform-fact` 与 `software-fact`：绑定具体硬件平台/芯片规格（如 "A5 HBM 64GB"）→ `platform-fact`；CANN 软件栈或运行时系统的可验证事实（如日志路径、格式、机制，跨平台成立）→ `software-fact`。

**fault-pattern 表形态（组织单元 = 验证单元）**：官方手册的"现象→根因→处理"排障条目（非多步流程、非事故收尾）→ 按主题域成表（如 `references/fault-patterns/dvpp-decode.yaml` 承载 VDEC/JPEGD 解码故障）。`symptoms` 是可直接 grep 的日志签名/错误码（诊断时按签名命中根因），`cause`/`fix` 提炼自来源。

**error-code 表形态（组织单元 = 验证单元）**：错误码天然成族（CANN Runtime 507xxx / HCCL / aicpu / Driver），同族同源同验证——**一个族一个文件**（如 `references/errors/cann-runtime.yaml` 承载 507903/507018/507057……），表级共享 sources/status/applies_to，不逐码建文件。case 提炼的条目逐条验证 → 条目带可选 `source_cases`。检索时 agent 按族定位文件，表内 grep code 一次命中。**数据集类的 `applies_to` 平台/版本应从来源的结构化字段映射（如官方文档的 models/support 字段），不靠 agent 猜测**——来源没声明的平台不写。

**tool 组织单元 = 一个「诊断用途面」**（不是「一个可执行文件」，也不是「一个子命令」）——先查 `references/tools/` 是否已有同用途面条目，有则**追加到该条目的 `content.commands`，不新建文件**。判据三问的实质：**它们是不是一次动作的三个面（配置/执行/输出）**——是则合，是两个独立动作则拆。三问：①**同验证**（同版本 pin + 同次 `last_verified`，可以是同一份文档，也可以是一份能力的配置面+执行面文档）；②**同诊断**（一次诊断会同时需要它们——同 category、同阶段）；③**同动作**（同一动作的三个面，各有自己的命令与输出面即为两个动作）。反例：一个产品有 20 个子命令 ≠ 20 个词条——按用途面归并（msprobe 的 dump+config.json 是「采集」这一次动作的配置面与执行面 → 合；compare 与 graph_visualize 是两个独立动作、两套输出语义 → 拆）。**检索键前置**：工具名 / 子命令名必须出现在 `title` / `summary` 开头——`tool` 走 summary 层（`_summary-index.yaml`）且该层会截断，键写在后面等于检索不到。

拿不准 type → 按最贴近的登记 type 落草稿，并在草稿里标注 `type_uncertain: true` 交 maintainer 定夺。**不要自行发明未登记 type**（CI 会红；登记是 maintainer 的动作，见 `_types.yaml`）。

**形态推荐（先于写 YAML，不新增 type/schema）**：按内容形态推荐落法，只用已登记的 type 与字段；多字段对照等新形态真的复发时才由 maintainer 登记新 type。

| 内容形态 | 推荐落法 |
|---|---|
| 单条断言只适用一个平台/版本 | 一条对应 type 的词条（平台/芯片规格用 `platform-fact`，软件栈事实用 `software-fact`），`applies_to` 写一个范围 |
| 一条共性断言适用多个平台 | 一条对应 type 的词条，`applies_to` 列多个平台 |
| 同一属性的值按平台不同（如 A3-910C 是 X、A5-950 是 Y） | 拆成两条断言、共享同一主题键（对象 + 属性，见 §4）、`applies_to` 各写各的，`related_references` 互链；**不建"差异词条"**（一条"差异"塞进两条断言，范围读起来两边都适用，后续改一边就半对半错） |
| 多字段 × 多平台/版本 | 表格形态（如已有 `compat-matrix`），每格带来源 |
| 多个错误码 / 故障模式 | 按组件或主题域的 `error-code` / `fault-pattern` 表族，追加不新建 |
| 多步骤流程 | `methodology` 的 `flow[]` |
| 版本缺陷 / 已知问题（某个版本有问题、影响什么） | 默认 `software-fact`（`claim` 写版本 + 问题 + 影响，`applies_to.versions` 写受影响范围）；来源已给出"现象→根因→处理"时落 `fault-pattern`；只涉及版本兼容组合时用 `compat-matrix` |
| 现有词条已覆盖、或没有独立可验证的断言 | 并入现有词条，或不产出 |

版本缺陷 / 已知问题没有独立登记 type，不默认套 `platform-fact`：默认 `software-fact`（`claim` 写"版本 + 问题 + 影响"，`applies_to.versions` 写受影响范围，`evidence` 给来源或复现锚点）；有"现象→根因→处理"时按 `fault-pattern` 追加主题域表；只涉及版本兼容组合才用 `compat-matrix`。这类短结论在确认单或产出摘要里必须写出推荐理由。

形态只在"用户口述形态与推荐不一致"或"存在多种合理形态"时出题放进确认单；其余在产出摘要里注明推荐理由即可。

**产出前的自查建议项（agent 主动查，写进确认单或产出摘要，默认方案交用户确认）**：

- **加载可达性**：`tool` 词条必须能被 `skills/diagnose/references/collect-gates.yaml` 的闸门绑定（闸门是它进诊断上下文的唯一入口，未绑定等于永不加载）——先读这份表，在确认单里给出具体 gate id 与要加的 refs 分支位置（或明确的新增 gate 方案，不写"某 gate"泛称），默认方案为同一 PR 一并修改 `collect-gates.yaml`，不绑则阻断该条（漏绑 CI 红）；`methodology` 的 `category` 同样要先查流程选择器的合法类别再给出具体默认值，不让用户猜类别名；找不到触达点的条目在确认单里问是否还要入库。
- **检索键与摘要**：`summary` 是 ≤160 字符的路由句（生成器按 160 截断），写清"这条是什么 + 什么时候看"，判据放 `content`；`tool` 的标题/摘要开头必须出现工具名或子命令名；超过 200 字符时建议把判据挪进 `content`。
- **易腐事实与证据强度**：阈值、超时、上限、命令副作用这类随版本变化的断言必须给版本 pin；单次经验要问反例并在置信度上标低；`command-side-effect` 要补 `rollback`；`compat-matrix` 要写明 `layer` 与 `component`。
- **入库准入**：说明这条在诊断哪一步被谁加载、会改变哪个判断；答不上来，或只适合留在案例/文档里，就不产出。
- **互链与去重**：层级关系两边 `related_references` 互指；变体合并或拆范围后写明适用条件。

### 3. 确认单（关键——一个回合答完所有要用户决定的事）

所有入口都先出一张确认单，类似 grill-me：列问题 + 给建议方案 + 问同意或修改。只把**需要用户决策**的事提出来，不逐条复述事实。

**对用户说话的语言**：确认单、产出摘要和结果报告里的说明文字用日常说法，不把内部字段名、type 名、状态枚举、文件名直接丢给用户；确需让用户知道内部名时，先用一句人话说清它是什么，再在括号里补内部名。内部标识符只用在给维护者看的 PR body 与词条 YAML 里。

| 内部说法 | 对用户说 |
|---|---|
| `software-fact` / `platform-fact` / `methodology` / `tool` / `fault-pattern` 等 type | 「某版本的软件行为事实」「平台规格」「排查步骤」「工具用法」「故障现象与处理」，需要时括注内部名 |
| `applies_to`、`category` | 「适用平台、版本、问题类别」；问题类别直接写精度 / 性能 / 中断等具体值，不说 `category` |
| `auto-extracted` / `cross-checked-source` | 「还没逐字核对原文」/「已逐字核对原文」 |
| `collect-gates.yaml`、gate 绑定 | 「诊断缺数据时会问工程师要不要用这个命令采集」；说出具体入口名（如"采集入口 precision-data"）和要加的位置 |
| 阻断该条 / 降级继续 | 「不答：这条先不收入」/「不答：按建议收录，但标低可信度」 |
| `--update`、`pending-review` / `draft`、双签 | 「修订已有条目」「先标为待复核（诊断暂时不用它）」「需要两位维护者批准」 |
| 词条、互链、产出摘要 | 「这一条先验知识」「两边互相引用」「收录预览」；标题也不写“产出摘要”这类流程名 |

**出题来源**：

- **冲突**：新断言与现有词条或 `skills/` 指令同范围不同值（来自 §4 的断言级冲突扫描）——并排列双方说法 + 建议（拆范围 / 取新 / 待裁决）；
- **边界缺失**：适用平台、版本、类别无法从来源确定；
- **形态选择**：用户口述形态与推荐形态不一致，或存在多种合理形态；
- **出处与核验**：来源不明、未逐字核验、OCR 阈值等待确认项；本地文档未提取的图按原规则列进 PR body 交 reviewer 补；
- **engineer-input 追加**：意图（复述核心事实/方法论请用户确认）、出处、反例（"这条在什么情况下不成立"）；表述含糊、来源不明、边界不清时逐项展开，不用一轮敷衍过去；
- **case-derived 追加**：共性（共同点 X 归纳为 Y 对不对）、差异（有没有根因不同但现象相似的特例）、覆盖（是否盖全了要沉淀的东西）。

**开头先给一句预览**：用一句话说清"打算把什么收成什么、大概怎么放"，再列题。

**每个问题的固定格式**（宿主有结构化问卷工具时可映射为该工具，没有就按文本跑）：

```
Q<n>｜<标题>
问题：<要用户决定的一句话，用日常说法>
建议：<默认做法，说清会怎么收录、有什么影响>
依据：<原文位置，或库里的哪一条>｜可信度：高 / 中 / 低
不回答会怎样：这条先不收入 / 按建议收录，但标低可信度
```

末尾说明答复方式：可以回"都按建议来"（或"全部同意"），或只改其中某几题。

**一题一个决策轴**：同类同轴合并只指多条同轴的问题（如整批共用一个 `applies_to` 问题、只列例外）；不要把同一条目的边界、出处、反例塞进同一题——阻断轴（冲突、范围、形态）与降级轴（出处细节、反例、核验方式）混在一题会让整题只能二选一，也会把可降级的题标成阻断。

**用户说不确定时**：用一句日常话说清两个选项的实际差别（各会改哪里、以后怎么维护），仍不确定就按"先不收入"处理，不反复追问同一题。

**题量与收敛**：每轮最多 5 题；同类同轴合并（如整批共用一个 `applies_to` 问题，只列例外）。阻塞项（冲突未裁、适用范围定不了、口述形态与推荐不符）不因上限被静默丢弃——合并后仍超过 5 个就分下一轮继续问，直到每个阻塞项有答复或用户明确放弃。可降级项不占题，直接走保守默认并进逐条置信度表（高 / 中 / 低 + 原因）。收敛条件是本轮没有待答阻塞项且没有未裁冲突，此时才出产出摘要。题干和表里的置信度只出现在确认单与 PR 审核简报，**不写进词条、不改 schema**。

**置信度三档**：按来源类型、来源定位与核验方式、适用范围是否齐全、有无冲突、是否单条经验判定；拿不准往低一档标（宁可低估）。

**不回答的后果分两类**：

- **阻断该条**：冲突未裁、适用平台/版本确定不了、口述形态与推荐不符——该条不产出 active，同批其余条目照常继续；
- **降级继续**：其余未回答项（出处细节、核验方式、非关键叙述）——仍可产出 active，置信度标低，`sources[].verification` 按现有词表诚实填（official-doc 未核验只能 `auto-extracted`）。

**official-doc 轻问**：不逐条问事实，只出上述决策项；没有任何决策项时就是 0 题，仍输出一行摘要（"无可决策项，已按默认产出 N 条，置信度分布……"）等用户确认后才落词条和开 PR，不静默产出。

确认单是**人审的第一道过滤**——用户放弃或否认的条目直接丢弃。宁可少而准，不要多而疑。

### 4. 去重、冲突扫描与聚类归属检查（进正式目录前）

**断言级扫描**：先从新内容拆出断言——每条给「主题键（对象 + 属性）+ 适用范围 + 取值」，再对下面的来源做关键词检索加阅读比对：active 的 `references/` 与 `skills/` 正文。`docs/` 暂不扫（给人看的说明，诊断不加载，重复问题以后有需要再评估）；`knowledge/` 的 case（事故记录不是断言库）和 `postmortems/inbox/` 草稿也不扫。断言清单只出现在确认单与审核简报里，不新增词条字段。

扫 `references/` 现有词条，分这几种关系：

- **完全覆盖**（现有词条已含本条全部内容）→ **不产草稿**，告诉用户"这条已被 `<ref-id>` 覆盖"，列出比对；`skills/` 正文已有同一断言也按完全覆盖处理，不重复产词条；
- **变体**（同主题不同平台/版本）→ 提示用户："现有 `<ref-id>` 覆盖 A3，你这条是 A5 场景——是要并进现有词条的 applies_to，还是独立词条？"按用户回答处理；
- **层级**（现有词条是总览、本条是细节，或反之——如现有 `a5-l2-cache` 总览 vs 本条 `a5-l2-cache-detail`）→ 提示用户："现有 `<ref-id>` 是总览，你这条是同一主题的细节——建议独立词条并在两边 `related_references` 互指；或并进现有词条。哪种？"按用户回答处理。层级关系本身是**合法结构**（不是重复），但要显式互链，避免检索时只见其一；
- **冲突**（同范围内说法不同）→ 作为确认单问题并排给出双方说法与建议（拆范围 / 取新 / 待裁决）。**只拦下冲突的那条断言**：不产出 active、不用 `pending-review` 留档、不按来源新旧自动选边；裁决后重跑 to-reference。同批其余条目与同一批里未冲突的断言照常产出；两份新来源互相冲突且都未裁时，两条都不进 active；
- 查不到 → 新词条，继续。

**聚类归属（追加不新建）**——数据集类（error-code）在去重之外还要判定族归属：

- 提炼到错误码 → **先查 `references/errors/` 现有文件**，按组件判定归属（族划分跟随来源——CANN 错误码参考怎么分章，文件就怎么建）；
- 归属已有族（如 507xxx 进 `cann-runtime.yaml`）→ **追加到该表 `errors` 列表**，标新 `source_cases`——**不新建文件**；
- 仅无对应族文件时才新建（如第一个 HCCL 错误码 → 建 `references/errors/hccl.yaml`）；
- 独立词条类：查 `tags` / `related_references` 是否可关联现有词条，**不合并**（关联不合并——主题聚合由标签承担，不是文件合并）。

### 5. 产出摘要确认 → 产出词条（`references/<type-dir>/`，active，无 _inbox）

**落盘前先出产出摘要，等用户确认**：确认单答完后、写任何词条文件前，固定输出：

```
收录预览（确认后写入）
会收录：<这一条先验知识的名字>（放进哪里 / 怎么收 / 可信度）
会修改：<词条名>（改动前后一句 + 需要两位维护者批准，仅修订）
不收录：<内容>（原因：已有 <ref-id> 覆盖 / 说法有冲突还没定 / 怎么收还没定 / 用户放弃）
可信度：高 <n> / 中 <n> / 低 <n>（低的原因）
被拦下的：<条目 / 原因>（没有写"无"）
还没定的：<待裁决冲突或待补信息>（没有写"无"）
```

用户确认后才写文件；用户否掉或要求修改就按答复调整，不静默落盘。产出后仍按 §7 报告位置。

> ⚠️ **词条零注释（硬规则）**：下面模板中的 `#` 注释是**给作者看的写作指引**，产出 YAML 时必须**删除全部注释行**——词条是给 agent 消费的数据，不是带元说明的文档；重复注释是 token 浪费（23 条 × 同一注释的教训）。语义解释（url 定位符规则、verification 含义、status 规则、字段含义）只存在于 SKILL.md / references/README.md 文档层，**不进词条**。值自解释就不加注释。

按 reference schema 产出完整 YAML（字段定义见 `references/_types.yaml` 与 `references/README.md`；基础元信息 + content 全部填齐，CI 强校验——词条必须 schema 完整，这是与 to-postmortem 草稿可残缺的差异）：

**写词条时的行文**：reference 词条是给人检索、给 agent 载入的文本，按 `docs/spec/writing-norms.md` 写（可选论证层，不影响本 skill 执行）；本面的定制条款见该文件 §3 的「case / reference 词条」一行——症状句要能直接当 grep 判据（保留报错原文与算子名），事实与结论直接写，不写推理过程。

```yaml
id: <kebab-case-slug>              # 唯一；如 plog-error-507903、a3-hccl-buffsize-check
type: <registered-type>            # 见 references/_types.yaml
title: <short>
summary: <one-liner>

sources:
  - type: <official-doc | engineer-input | case-derived>
    # official-doc: url + version + fetched_at [+ verification]
    # engineer-input: engineer + input_session + confirmed_at [+ document]
    # case-derived: cases + extracted_at
    # verification（official-doc 必填，其余可选）:
    #   auto-extracted | cross-checked-source

applies_to:                        # 能确定就填，确定不了留待确认单后补
  platforms: [...]                 # A2-910B | A3-910C | A5-950 | cross
  frameworks: [...]
  versions: {...}
  categories: [...]                # methodology 必填

status: active                      # 产出即 active——PR review 即审核环节，合入即生效
last_verified: <今天>              # 人确认的日期（确认单答复即视为一次人核）
# 观测字段（可选；产出时**不填**，由 groom 在 reference 观测回写时有数据才填）：
#   hits: <int>                    # 被引用次数（trace.reference_lookup 计数）
#   last_hit: <date>               # 最后引用时间

content:
  # 按 type 的 schema_required 字段（见 _types.yaml / references/README.md）
  # error-code 是表形态：content.errors 列表，一个族一个文件，不逐码建文件
  #   errors:
  #     - code: "507903"
  #       meaning: "..."
  #       related_signatures: [...]
  #       source_cases: [<case-id>]   # case 提炼的证据（可选）
```

- `status` **写 `active`**——产出即 active，PR review 即审核环节，合入即生效；**深审条件在产出时就满足**（case-derived + methodology 需 ≥3 条 case 引用，CI 强校验，产出时不达标 PR 直接红——不允许以 active 提交未达深审门槛的词条）。未合入的 PR 分支不 main，天然不进诊断上下文；合入动作即审核通过；
- **每条断言的 `evidence` 必须带原文锚点**：原句摘录（保留原文措辞）或章节 / 页码 / 表格行（源码写 `path:line @ commit`）；只写整份文档 url 不算锚点，reviewer 要能按锚点直接回查，不必从头翻文档；图上或 OCR 来的写清来源图与位置并标 `auto-extracted`；
- 置信度按 §3 三档（高 / 中 / 低）写进确认单与 PR 审核简报，不写进词条（词条零注释）；`references/README.md`「来源类型」的初始档位是定级输入之一，不另记一份；
- PR body 用 `.github/PULL_REQUEST_TEMPLATE/reference.md`，其中 `## 审核简报` 节由本会话填写：逐条初判（可合 / 需改 / 待裁决）、阻断项、待裁决冲突（双方说法 + 建议）、置信度分布、形态推荐理由；「Agent 预核意见」留给另一会话的独立预核，不代填；
- **`sources[].cases` / `content.*.source_cases` 只引用已升格的 case id**（在 `knowledge/` 里，含 `_archive/`）：草稿还在 `postmortems/inbox/` 时**不得**归纳——`verify_references.py` 会红（引用了不存在的 case），且草稿被 groom 拒掉后来源永久指空。升格后再提炼，或由 groom 的 R8 在本轮执行；
- `last_verified` 填今天——确认单阶段用户认可即视为一次人工确认，但**这不替代 maintainer 审核**；
- **产出前检查：词条文件里不得有任何 `#` 注释行**（上模板中的注释全部删掉）——`grep -c "#" <file>` 应为 0。

**确认后的提交（与落盘同一次摘要确认授权）**：产出摘要的确认选项给"确认并提交 PR" / "只写入本地不提交" / 逐项改。用户选提交后，中间动作静默完成，成功后只报一句结果（分支名、PR 链接、变更条目数）；失败或降级才展开原因。

1. **分支与工作区**：在 main 或主检出时自动建 worktree + 分支 `kb/<短主题>`；当前已在 `kb/*` 工作分支就复用，一分支一 PR；同分支已有未合入 PR 时更新同一个 PR，不再开第二个。提交只暂存本次产出或修改的文件（`references/...`，以及确认单同意改的 `skills/diagnose/references/collect-gates.yaml` 等），不 `git add -A`；有无关未提交改动时不动它们，并如实提示。
2. **目标远端与基线分支**：复用主检出 `.local/settings.json` 的 `target.remote` / `target.base`，与 groom 同一套推荐顺序（已保存目标 → 归属仓 → 分支上游 → 唯一远端）；未配置时列出短候选让用户选一次，并用 `python3 scripts/pr_status.py --set-target --remote <远端名> --base <分支名>` 写回；对话里显式指定的目标优先于配置。推送优先推到 target 对应远端；该远端不可写（如 fork 反提上游）或多个远端有歧义时列出候选让用户选一次，不默认 `origin`。平时结果行只带一行"PR 目标：<remote>/<base>"。
3. **提交前校验**：跑与本次改动相关的检查——`verify_references.py --check`、改了 `collect-gates.yaml` 时的对应校验、生成物不随 PR 提交（`check_generated_untouched.py` 或确认 diff 不含生成物）、对生成的 PR body 跑 `verify_pr_body.py`；任一不过就停，不开 PR，本地文件保留。本地要验证索引新鲜度用 `python3 scripts/rebuild_generated.py --check`（会先重建再校验），不要单跑 `build_procedure_index.py --check` 把没重建误判成过期。
4. **PR body**：按 `.github/PULL_REQUEST_TEMPLATE/reference.md` 自动起草全部区块（背景与动机从确认单与产出摘要拼，词条清单、来源与验证状态、审核简报、查重与归类、完整性），交用户过目确认后经临时 body 文件创建（临时文件不入 git）。`--update` 涉及 active 修订时勾选修订、写明双签要求并按需加 `kb/high-risk` 标签。
5. **平台命令与降级**：用 `scripts/platforms/` 对应平台的提示创建 PR（GitHub 为 `gh pr create --repo <repo> --base <base> --body-file <body>`；GitLab / GitCode 用各自适配提示；无对应平台适配器时只产出可复制命令）。推送无权限、远端不可达、环境无 git 或没有对应平台适配器时，词条保留在本地并如实说明"词条已写入，PR 未创建（原因）"，给出可直接复制的下一步命令；不假装已提交，也不整体回滚本地写入。

### 6. 回写来源 trace（从诊断候选产出时）

如果这次输入是某条诊断的 `sediment_candidates`（面板指令里带 `来源：traces/<session>.yaml`），**只在 PR 成功创建后**把那条候选标成 `produced` 并写 `ref_id`：

`python3 scripts/trace_transition.py <来源 session> --field candidate --candidate-summary "<候选摘要>" --ref-id <ref-id> --by agent --source agent`

用户选了只写本地不提交、或 PR 创建失败/降级时，**先不回写**，等 PR 真正创建后再回写。PR 之后被关闭、拒绝或被撤回时，用撤销命令把候选还原为 `proposed` 并清掉 `ref_id`：

`python3 scripts/trace_transition.py <来源 session> --field candidate --candidate-summary "<候选摘要>" --revert-candidate --by agent --source agent`

`<来源 session>` 是 `traces/<session>.yaml` 去掉目录与 `.yaml` 后缀；脚本自己把 `traces/` 解析到主检出，在 worktree 里跑也写同一份。

- 摘要先按逐字匹配；对不上时按唯一包含匹配定位，仍不唯一就用 `--candidate-index`，再不行停下来问，不猜是哪条；
- 只标 `kind: reference` 的候选；case 候选的沉淀状态由 to-postmortem / groom 回写，这里不动；
- 来源 trace 不在本机、候选已被标过、或这轮输入根本不是诊断候选：如实说明「未回写」与原因，不要为了回写去改别的单；
- 这单的先验候选都标成 produced 后，面板显示「已产出先验词条 N 条」，不再挂在「待复核」；`sediment_batch.py` 也不再把它列进「可沉淀」。

### 7. 报告位置（生成后必须明确告知）

```
词条路径：references/<type-dir>/<ref-id>.yaml（状态 active）
来源：<官方文档 / 工程师口述 / 从已有案例归纳>
说明：<日常话：已整理 N 条先验知识，随 PR 提交等待审核，合入后诊断时可用；按来源类型给出审核建议>
来源 trace：<session>（候选已标 produced）/ 未回写（原因）
PR：<链接> / 未提交（原因）
```

别让用户去找自己的产出——报出具体路径，用日常话说清"已提交审核，合入后诊断时能用"；说明文字按 §3 的语言规则写，内部状态值只放在核对行里。

### 8. 收尾 evolve-check（伴随演进评估，默认执行）

**先落执行记录**（evolve-check 读它作现场）：
`python3 scripts/log_skill_exec.py --skill to-reference --products "<ref-id>(active),..." --reason "<一句话：归纳 N case / 新增家族>" --source <来源> --tokens <估算>`

词条产出、出最终报告前，执行一次伴随演进评估（`read skills/evolve-check/SKILL.md`
遵循）：本轮发现新错误码家族首次入表需扩覆盖、或提取与归类环节有流程摩擦时，只记录信号。
跨词条归纳的共性由 `knowledge-groom` 每轮扫，不记。无信号则报告加一行"evolve-check：无演进
信号"。演进评估与流程报告一并给出。

## 产出位置

- `references/<type-dir>/<ref-id>.yaml`——词条（status: active；PR review 即审核环节，合入即生效，无中间 draft 态）
- PR review：reject → 不合并（分支废弃，词条不进 main）；request changes → 修改后重新提交；approve + 合入 → active 生效
- 遗留 draft（历史旧态，修订 3 前产出）：由 `/knowledge-groom` R1 按需清理或补审

**与 to-postmortem 的分工**：案例（事故收尾）→ `/to-postmortem` → `knowledge/`；先验知识（独立事实/方法论）→ `/to-reference` → `references/`。两条入口不互相覆盖——to-postmortem 不自动产 reference，to-reference 不反向产 case。

## 为什么先验知识要专门入口

案例沉淀（to-postmortem）解决"同类问题下次直接命中"；但工程师的**通用经验**（怎么查 plog、哪个命令看什么、这个错误码意味着什么）不绑定任何具体事故，散在个人脑子里，每次诊断都重新摸索。没有专门入口，这些知识永远进不了仓库——因为工程师不会为了沉淀"我知道怎么查设备日志"去写一份 postmortem。to-reference 把这个门槛降下来：**工程师随口一句话，agent 提取 + 确认单确认，30 秒产出可提交词条**。

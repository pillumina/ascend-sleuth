# 步骤 5：深度排查（Tier 2 未命中）

> **何时读**：步骤 4 全部候选未命中、进入深度排查时（必读）；命中候选后遇到判读标准缺口也可只取流程。
> **完成判据**：流程取用与 Tier 3 各留事件（含 `miss` 理由）；结论能指回证据，或明确「知识库未覆盖」。
> **本步产出**：`reference_lookup` / `procedure_follow` / `tier3` / `source_analysis` / `run_check` 事件与先验引用。

**先把步骤 2 收尾取到的背景先验摆出来**：未命中意味着库里没有同行案例，此刻手上与本次症状有关、又不依赖案例的先验就是步骤 2 查到的背景行（平台规格 / 软件栈事实 / 工具能力面）。命中且相关 → 用它框定排查方向（该看哪一层、哪个工具能给到证据、这版软件的已知行为）；本轮出现了步骤 2 时还不存在的检索键（新组件名 / 版本 / 平台词）→ 按 `4-verify.md` 的同一条规则补查一次背景（这一次诊断上限一次，同一个词不重复查），并记新的一条 trace。**这一步用来给未命中单一个不依赖案例的起点**：能读到的先验此前只有 43 条流程，现在还有 141 条背景。

### 方法缺口（流程加载）

**何时**：所有 Tier 2 候选都未命中、进入本步时——**此时这一步是必走的**（已有候选命中才不走；
跳过它等于把方法面留空）。**不在候选之前加载**——候选命中时流程用不上，
提前加载只是多花注意力预算。

**怎么做**（绑定在 `../procedure-gates.yaml` 的 `kind: procedure` 闸门，id 由 `verify_references.py` 校验）：

1. 读**仓库根先验层的** `references/_procedure-index.yaml`（**选择器**，只有几十行：总条数 + `category → 分片文件 + 条数 + 成本`；注意与 skill 的 `references/` 不是同一个目录，skill 支撑文件在 `skills/diagnose/references/`，先验层在仓库根 `references/`）：从中找**本轮 category 那一行**，按 `shard` 打开**该分片**；选择器里若另有 `_cross` 片（不限定类别），任何 category 都要一并打开。**本 category 没有对应分片** → 打开选择器列出的**全部分片**再选，并在 trace 写明"本 category 无专用分片"——空手去深度排查与"库中没有可用流程"是两件事，不能让前者冒充后者。**不要为了省事整读全部分片**：选择器分片的意义就是本轮只付自己那一片的成本。
2. 在分片里用 `title`/`summary` 选**一条**最贴合的流程（分片行是完整的选择器行，不截断）——**默认一条**。若该流程的前提与现场证据**明确矛盾**（如它要求的数据形态在你手上根本不成立），可换一条：同样受"连续失败 ≤2"约束，并在 trace 记冲突理由；
3. 按该行的 `file` 打开词条，读 **`content.flow[]` 全文**（step / action / check / when_to_use）——**摘要行不算加载**：实测只读摘要与不读等效，流程的反直觉判据会被摘要截断（例：摘要写"同步比例 > 0.2 则存在慢卡"，漏掉"慢卡 = WTR 最小的卡"）；
4. 按流程执行：用每步的 `check` 当判定标准（阈值、分流条件），**跳步要说明理由**；
5. 某步所需数据不在手上（流程要看"逐卡计算耗时"而导出里没有）→ 如实记 `gap`，**不臆断分支结论**；
6. 记 trace 两条（字段见 `python3 scripts/trace_event.py schema procedure_follow`）：
   ```bash
   python3 scripts/trace_event.py append <sid> --action reference_lookup --output '<取了哪条流程>' \
     --fields-json '{"purpose": "procedure", "ref_id": "<流程词条 id>", "outcome": "hit"}'
   python3 scripts/trace_event.py append <sid> --action procedure_follow --output '<按流程走到哪一步>' \
     --fields-json '{"ref_id": "<流程词条 id>", "steps_executed": [1, 2, 3], "branch_taken": "慢卡", "gap": null, "conflict": null}'
   ```
   选择器里没有本 category 的流程 → `outcome: miss` 并写明"流程层无此类流程"，**不静默跳过**。

> **流程是参考，不是结论**：流程给的是"这类问题怎么查"，不是"这次就是这个"。**它与现场证据冲突时以证据为准**（记 `conflict` 字段），分支结论仍需数据支撑才进结论；且流程走通并解决了问题**不免除 case 沉淀**（方法解决一次不等于这次事故不值得成为 case）。

> **流程错了也要能被发现**：跟随流程给出 fix、但工程师回报没解决时，在 `attribution` 事件里写 `component: reference:<ref-id>`——这样"被跟随后仍失败"的流程能进组件失败簇聚合（`component_tally.py`），否则流程层只有加载率、没有失败率，错流程会被稳定注入而无人察觉。

> **别把这一步与下面的 Tier 3 检索合成一次宽检索**：`rg '<症状词>' references/ postmortems/` 看着省事，但它把"按流程查"与"按关键词翻历史记录"压成一个动作——trace 里只剩一条 `tier3`，流程层看不见自己被加载过。**两件事、两条事件**：流程取用记 `reference_lookup`（purpose: `procedure`）+ `procedure_follow`，历史检索记 `tier3`。

> **为什么必须全文**：流程携带的是**反直觉判据**（例："等得最久的卡不是慢卡，等得最少的那张才是"）。摘要会把它压没，agent 于是回到直觉判断——实测 4/4 判错；给全文 2/2 判对。


**命中 case 也要允许取流程（判读面缺口）**

上面那条时点规则（"候选未命中才进本步"）是按**定位类**流程定的——重复踩过的坑已经有 case 兜住时，流程确实用不上。
但有一类流程不是"这是什么问题"，而是"**这个读数该怎么判**"（性能的 Host Bound / 逐级拆解 / 回读标准，
精度的是否算引入点 / 阈值从哪来）：**case 命中只说明"问题可能是它"，不说明"这次的数据该怎么读"**。

所以补一条例外，代价规则不变（一轮仍只一条）：

- **触发**：Tier 2 已命中候选，但往下走时发现**某个测量值决定了分支、而它的判读标准不在手上**
  （例：命中一条显存泄漏 case，而"泄漏该怎么判" 需要取判读类流程）；
- **做法**：同上取一条，**优先选 title 带"判读 / 拆解 / 分流 / 口径"的流程**，而不选定位类；
- **记账**：同样记 `reference_lookup`（purpose: `procedure`）+ `procedure_follow`，并在 `reason` 里写明
  "命中候选后因判读标准缺口取流程"——这一条同时是这条例外是否真的被用到的观测面；
- **边界**：**不能因此再取第二条**（预算不变）。这一条与定位类流程互斥：本轮已经取过定位类，就不重复取。


**若 Script 工具已接入**（见 `../script-integration.md`），按 category 用：interrupt→日志/core dump、precision→`mem-analyze`、performance→`ascend-profile-analyze`/`bench-run`。**当前骨架阶段多半还没接**——别假装能调，诚实告诉工程师。

**上游修复的落地实证（给「已修复 / 升级即可」结论前必做）**

上游检索只回答"有没有人报、有没有 PR"，**不回答"你的部署版本里有没有这个修复"**。给结论前走完这几步：

1. **不接受二手结论**：release note、issue 的 closed 状态、PR 标题都不是证据——issue 被 closed 可能是配置规避或未复现；PR 可能只合进主干而未 backport 到你的 release 分支。手上只有 release note 时，结论记为**未证**。
2. **提取修复特征行**：从修复 PR 的 diff / 正文 / 关联符号里挑出**可字符串检索**的特征（新增或删除的关键代码、新方法名、新参数、报错字面量的变化）——不是"语义相近的一段"。
3. **在你部署的那份代码里核对**：用特征行在**部署版本对应的源码**上核（按上面的 `src_fetch.py` 入口按版本取）。官方 tag 快照可按"落地版本 ≤ 部署版本"推断；**镜像内代码 / fork / 定制构建一律不能按 tag 推断**，必须读那份实际代码（镜像按其冻结 commit 取）。
   - 特征行**在** → 已含；**不在** → 未修复或 backport 不全（说清是哪一种）；**拿不到该版本源码** → 结论写"无法判定"。
4. **反证规则**：同文件、同类、同名前缀的**主题相邻命中不构成证据**——同一个文件里用别的方式算了同一个量，不等于这条修复在里面。
5. **静态存在 ≠ 运行时走到**：代码里有这段修复，不等于现场走到了它——实际生效的实现由注册点 / 工厂 / 选择器 / 配置开关决定。修复位于多个实现之一时，先确认现场配置走的是含修复的那条（查注册点、选择器、开关条件），否则只报"代码已含、运行时未证"。
6. **结论分档 + 给替代动作**：已含（特征行在且运行时路径能到）／未含（特征行缺，指出是未合入还是 backport 不全）／无法判定（拿不到源码）。**别只留一个"升级"建议**——同时给不升级时的规避方案。

trace 记一条 `run_check`：`--fields-json '{"check": "upstream_fix_landing", "verdict": "present|absent|unknown", "evidence": "<特征行 + 文件:行>"}'`——结论分档靠它可回看。

**vllm-kb（可选）：工具在就用，不在就走原路径**

步骤 5 有两个缺口可以交给 vllm-kb：**取哪份代码**与**修复进了哪个版本**。它是 DSH 插件，默认关。**开没开只看工具目录**：主组 `vllm_kb_code` / `vllm_kb_fix` / `vllm_kb_doc` 在就是开着；`vllm_kb_ocr` 有独立开关（DSH 里是另一行 `vllm-kb-ocr`），只影响截图转文字那一项——不要用探端点判断，那是可达性。**适用面**：本单框架必须是 vllm-ascend 或 vllm（含镜像与 fork）；不是这两家就不走，记 `skipped`、`reason: not-applicable`。

**怎么选、怎么调**：

- 按缺口取能力——源码定位 / 修复链 / 手册原文 / 截图转文字四种；能力名与用途登记在工具词条的 `content.capability`（枚举在 `references/_types.yaml` 的 `external_capabilities`）。
- 参数写法、失败分支，以及「哪些结果不能当结论」的判定，在 `../collect-gates.yaml` 的 `external-evidence` 闸门与对应工具词条里，本文不重复。

trace 记一条 `external_lookup`：`python3 scripts/trace_event.py append <sid> --action external_lookup --output '<用了哪条证据>' --fields-json '{"capability": "<能力名>", "outcome": "hit"}'`；`skipped` 的 `reason` 取 `probe-failed` / `not-configured` / `not-applicable` / `not-needed`。能力名取工具词条的 `content.capability`（不在词表里当场报错），不要写服务名与端点地址。

**跨机时间线：先核时钟，再排先后**

"哪个 rank 先挂""哪台先断"这类排序建立在**跨机时间戳可比**这个前提上，而它从来没人验证过。时钟漂移不会报错，它只会把"最早的那个"静默换成另一个节点——结论看起来一样硬。

1. 取各机都会记录的**同一个事件**当基准（任务启动广播 / HCCL 初始化 / 集群心跳），比对各机记下的时间差；
2. 秒级以内 → 可按时间排序；
3. 明显漂移（数十秒以上）、或同一对事件在各机的先后**相反** → 把"谁先"的结论降级为不确定，报告里写明时钟存疑，不要靠"多数节点都这样"倒推；
4. 时间戳整体差**整数小时** → 多半是单机时区配置（与漂移不同，先按配置错处理）。

trace 记一条 `run_check`：`--fields-json '{"check": "cross_host_clock", "verdict": "aligned|drifted|unknown", "evidence": "<基准事件 + 时间差>"}'`；现场根本没给多机日志时记 `unknown` 并写明缺什么——"没核"与"核过、对齐"不能同形。

**证据里有设备面线索时，先给一句采集面**：软件候选全未命中，且证据里出现掉卡、降频、重启、ECC、链路或供电这类设备面词时，收尾前给一句采集建议。

按 `../collect-gates.yaml` 给采集面：`interrupt-deep-debug-gap` 闸门的 `gap` 分支绑了 `npu-smi` 工具词条；需要设备日志或内核日志时，按同表的 `interrupt-evidence-gap` 闸门补。

记一条 `reference_lookup`：`--fields-json '{"purpose": "collect", "ref_id": "<采集面词条 id>", "outcome": "hit"}'`（给了采集指引记 `hit`，对方已有设备面数据记 `miss`），`--reason` 写「步骤 5 设备面线索」。

这里不读硬件表：设备面证据拿回来命中条目签名，才按 `2-route.md` 的改判规则转硬件域。

Tier 3 关键词检索（骨架阶段真正能用的兜底）：
```bash
rg -l '<症状关键词>' postmortems/    # top-3，读片段；含 inbox/ 未审草稿（标注未经人审）
```

trace 记一条 `tier3`：`python3 scripts/trace_event.py append <sid> --action tier3 --output '<读到什么>' --fields-json '{"keyword": "<kw>", "files_read": ["postmortems/<文件>.md"]}'`——Tier 3 挽救率（docs/guide/metrics.md）靠这条统计。

都没有 → 诚实说「知识库没覆盖，需手动排查；定位完用 `/to-postmortem` 沉淀」。人 + agent 联合分析。

### 源码分析（深度排查的子步骤）

报错签名指向框架代码/算子名/量化描述表（如 `fault kernel_name=QuantBatchMatMulV3`、`modelslim_config.py` 相关 KeyError）且 Tier 3 未覆盖时：

**堆栈路径落在客户环境（如 `/mnt/sfs/`）不代表公共仓没有这段代码**。路径只是运行位置，公共仓有没有这段代码要取回来看。

已知表里有仓就先取回源码，加 `--verify`。版本未定取默认分支，这是「不要猜版本」的一个例外：只回答默认分支有没有这段代码。未命中写「默认分支不含」，命中也不能推「部署版本已含」。要判某个部署版本，仍得先拿到版本（见上文「上游修复的落地实证」）。取不到、核对不通过或签名未命中（exit 3/4/5/6）都记退出码与原因。结论按本节第 2 条的退出码契约读。

1. **先定"哪个仓"，再向其确认版本**（源码分析依赖对应版本，不要猜）：
   - 已知表里有 → 直接用（`python3 scripts/src_fetch.py --list` 看全表：按层列出标准仓名 `org/repo`、别名与 host）。
   - 已知表里没有 → **按发现顺序找，不要直接问人要地址**（命令与退出码展开见 `../src-fetch.md`）：
     ① **候选表**：`python3 scripts/src_fetch.py --find "<报错签名>" --ref <版本>`。脚本按签名里的接口前缀与算子名给带理由的候选（默认 3 个），并**逐个试该版本**：只有一个候选能解析就自动取回（exit 0）；多个都能解析、只命中备用方案或零候选就 exit 3。
     ② **可枚举组织**：`--list-orgs` 看有哪些组织、哪个可枚举；`--list-org-repos cann` 现枚举该组织的仓与说明。GitCode 组织匿名可枚举，不需要账号。
     ③ **搜仓名**：上面两步没有目标仓时，按 host 选检索：GitHub 用 `gh search repos <关键词>`，GitCode 用 `gitcode search repos <关键词>`；都没有再用 web 搜索报错里的接口名、算子名、库名，得到 `org/repo` 形态的仓名。
     ④ **取回并验证**：`python3 scripts/src_fetch.py <org/repo> --ref <版本> --verify "<签名>"`。
   - 验证不过、或要判部署版本而版本定不下来时，才问工程师，按闸表 `source-location` 的那一句（"这个报错在你们那的 CANN 安装目录里落在哪个子目录？"，让他回候选编号）。**别猜仓**：取错仓产出的是错版本的证据，比不取更糟。CANN 各仓共用同一套 CANN 发布号，所以"tag 能解析"不构成定位证据。
   - **两条例外**：①签名只命中公共前缀（`aclnn xxx` 没有算子名）时候选是**备用方案**，脚本仍 exit 3，补上算子名/接口名再试；②已确认是哪个仓时把它写在签名后面（`--find "<签名>" cann/ops-nn`）以它为准，别让候选盖掉你的判断。
   - **断网现场**：加 `--offline`。它只复用本地已有版本、只给候选，不联网。
2. **获取源码（统一走 `scripts/src_fetch.py` 确定性入口，按版本取，不是"本地有什么用什么"）**：`python3 scripts/src_fetch.py <repo> --ref <tag> --verify "<签名>"`（私有/未知 → `--url`；`--list-versions` 看本地已有版本；换仓目录用 `--catalog`）。缓存**按版本平铺**在 `src-code/<org>/<repo>/<tag>/`（缓存根在主检出、跨 worktree 共读；各版本目录互不干扰，并发诊断各读各版本），命中即复用、该版本缺失即按已知 host 拉取。
   **验证是收尾动作**：仓名与 tag 都是弱证据（CANN 各仓共用发布号），签名出现在树里才算证据。`--verify` 未命中时写「不能证明是这个仓或版本」，不写「不是这个仓」；签名可能只在二进制里（编译产物或驱动包），这种情况要说明局限（展开见 `../src-fetch.md`）。
   **报错栈里有公共帧、又带客户侧标识时，两条分开验**：栈帧符号（报错栈里 `文件:行号` 处的函数名或字面量）命中，说明取回的这棵树里有这个帧；客户侧标识（计数名、业务字段名一类）未命中，只说明取回的树里没有它。两条结果各记一条 `source_analysis`。判「私有」要客户路径与公共仓不含该代码同时成立。
   **退出码就是契约，别只看输出里的路径**：`0` = 该版本已在本地产出**并核对通过**（带 `--verify` 时还要签名命中；stdout 末行 = 路径）；`3` = tag 解析不了（多半 tag 名不同，输出里有可用 tag 示例）**或候选定不下仓**（按上面的发现顺序继续）；`4` = 拉取失败（网络/私网）；`5` = 本地该版本目录核对不通过（确认要它才 `--force` 重拉）；`6` = 取到了树，但 `--verify` 的签名没出现在里面（不能证明是它）。**非零退出 = 不能把这棵树当证据**：不要拿本地其他版本的目录去读（那是错版本的证据），也不要拿 web 搜索结果当源码（搜上游 issue/PR 状态是步骤 5 的事，不是源码来源）。
   **镜像或 fork 现场**（仅 vllm-ascend / vllm）：官方 tag 的源码不是现场那份代码。工具目录里有 `vllm_kb_code` 就按镜像或分支查；没有就回 `src_fetch.py`，不拿别的版本顶替。判读与降级见本文「vllm-kb」一节。
   **「不落库」= 源码不随仓库提交、也不写进知识库**；分析仍要保留源码（`src-code/` 本地缓存），知识库只记 `source_ref` 代码指针。
   **诊断中发现缺仓不在诊断里直接改**：先用 `python3 scripts/evolve_intake.py record …` 记信号。已知表与签名候选表的唯一来源是 `source-catalog.d/<层>.yaml`，补仓方法见 `../src-fetch.md`「数据目录」。
3. **grep 定位**：搜报错签名/算子名/函数名（如 `grep -rn "QuantBatchMatMulV3" vllm_ascend/`）→ 读相关文件片段 → 分析根因。
4. **追问用户验证**：对照预期/复现/补环境信息，验证根因假设。
5. **follow-up**：查知识库是否已覆盖；再看上游是否已修复——**先按仓的 host 选通道**：GitHub 仓用 `gh search issues/prs`；GitCode 仓（CANN 各仓、torch-npu、MindSpeed）用 GitCode CLI 的 `gitcode search issues` / `gitcode issue view <编号> -R <owner/repo>`（未装或未登录时按 doctor 的 `gitcode` 项处理）。**CLI 不可用时可以用 web 搜索兜底，但只当线索**：把来源 URL 记进 trace（`source_analysis` 或证据的 `sources`），结论标「线索、未验证」，不得据此下「上游已修 / 未修」的结论；连搜索都查不到才记 `skipped` / `not-applicable`。拿到修复线索后按本文「上游修复的落地实证」走。
6. **多层级**：根因指向更底层开源仓（torch-npu、CANN 各层）→ 同样流程分析其源码（`source_ref` 指向该仓）。CANN 已开源（gitcode 的 cann 组织，常用层与定位判据见 `references/software-facts/cann-source-location.yaml`），所以"未开源"不再是结论；**闭源的只有商业发布形态的二进制/驱动包**——那种情况下**承认局限**，给方向 + 建议联系华为。
7. **沉淀**：根因清楚且知识库未覆盖 → `/to-postmortem` 记 `source_ref: {repo, ref, file, line}`（`repo` 写 `org/repo`，与 `src_fetch.py` 同一写法，且要能在 `source-catalog.d/` 解析到）；**顺手**沉淀跨事故稳定的结构事实 → `/to-reference`（software-fact / env-var-table / compat-matrix，判据："6 个月后/跨版本是否仍成立"）。

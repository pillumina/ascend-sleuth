# RSI Workspace V2 Review Ledger

基线：6cf2e8f74305c0c42a3afb13033f6a523f042f9e。用户确认 Astra 三文档不存在，授权主 Agent 制定设计并实施；标准已在 docs/plan/rsi-workspace-v2/ 冻结。基线 bundle 和测试日志保存在主检出 .s2-replay/evolve/workspace-v2-implementation/。

| 轮次/commit | Reviewer | Finding ID | 问题及证据 | 修复commit | 独立复测 | 状态 |
|---|---|---|---|---|---|---|
| 0 / 6cf2e8f7 | Architecture | AR01 | 自定义Arms未入inputDigest，4改8仍复用4 | 待修 | 待复核 | 未关闭 |
| 0 / 6cf2e8f7 | Architecture | AR02 | ACTIVE_NODES=2/DONE_NODES=0/RERUN_NODES=0 | 待修 | 待复核 | 未关闭 |
| 0 / 6cf2e8f7 | Architecture | AR03 | 派生4→8报告before=8/after=8 | 待修 | 待复核 | 未关闭 |
| 0 / 6cf2e8f7 | Integrity | IR01 | experiment.yaml篡改未检出 | 待修 | 待复核 | 未关闭 |
| 0 / 6cf2e8f7 | Integrity | IR02 | tokens=1消费100仍继续 | 待修 | 待复核 | 未关闭 |
| 0 / 6cf2e8f7 | Integrity | IR03 | Region/大小检查未进入Loop | 待修 | 待复核 | 未关闭 |
| 0 / 6cf2e8f7 | Integrity | IR04 | sequential被自动Primary拒绝 | 待修 | 待复核 | 未关闭 |
| 0 / 6cf2e8f7 | UX | UX01 | 修改选区/文本后采用旧预览，源码预审 | 待修 | 待浏览器复核 | 未关闭 |
| 0 / 6cf2e8f7 | UX | UX02 | 草稿变化后仍展示旧就绪包 | 待修 | 待浏览器复核 | 未关闭 |

基线测试：130 tests / OK；不构成端到端通过。正式验收尚未执行，不宣称PASS。

## 轮次 1：T01 独立复审

审核版本 9e1d1b97，Architecture Reviewer 独立临时检出。新增 AR-T01-01（清单外 Seed 被glob选用）、02（Seed缺失退回活文件）、03（遗漏CLI依赖）、04（多次读取Seed窗口），均保持未关闭，等待复核。

修复措施：恢复只读取manifest.seed.file；清单外执行文件拒绝；缺正文阻断；依赖包含scripts根入口；同次读取完成Seed摘要和物化。新增针对前述路径的回归，不改变AC标准。

## 阶段实施

| Task | 实施commit | 状态 |
|---|---|---|
| T01 | 9e1d1b97 | 已实施，独立复审发现问题，后续修复待复核 |
| T02/T03核心 | d0b380d8 | 已实施，等待集成复审 |
| T04前端 | b1d8de41 | 已实施，等待浏览器验收 |

T02/T05集成新增正常run CLI，直接使用ExperimentSession的动作，不手拼候选。完成后保留各Arm原生State、实际动作及输入消费证据，结果自动从状态生成并绑定Run；功能材料与业务评估分离。

## 轮次 2：冻结 89d7e178 的四角色独立审核

Architecture、Integrity、UX、E2E 均为实际独立 Subagent。前三轮曾遇审核额度限制；本轮重新调用独立审核者，不沿用未完成审核作为通过证据。审核者在外部临时目录复跑反例。主 Agent 依据证据修复，未调整 AC。

| Finding | 证据 | 修复 | 独立结论 |
|---|---|---|---|
| AR-T01-01–04 | 清单外 Seed、缺 Seed、遗漏入口依赖、多次读 Seed | 89d7e178 | Architecture 在 89d、60a 均关闭 |
| AR-T01-05 | 嵌套 seed/package.yaml 未入集合 | 60a7a6bc | 60a 独立关闭 |
| AR-T01-06 | 共享 seed 派生冲突，首修给 baseline 加未知参数 | 60a7a6bc、521c35d4 | 等待最新冻结复核 |
| AR-T01-07 | samples.eval 修改被静默覆盖 | 60a7a6bc | 空 eval 明确 E_ARGS，独立关闭 |
| IR-V2-01 | 零动作 done、手填 State 可作为 execution 回写 | 60a7a6bc | 零动作、Spec/Seed、动作输出篡改均独立拒绝，关闭 |
| E2E-V2-01 | run 完成后 args.json 缺失而退出 1 | 60a7a6bc | CLI/--json 正常，独立关闭 |
| E2E-V2-02 | AGENT-TASK 缺 root/base，复制后找不到包 | 60a7a6bc | 复制命令完整执行，独立关闭 |
| E2E-V2-03 | CP1252 输出中文报错 | 60a7a6bc | 准备入口 CP1252 实测关闭 |
| UX-V2-01 | 内联 Seed 在配置页误报未选 | 60a7a6bc | 待最新浏览器复核 |
| UX-V2-02 / P2 | 架构页缺当前算法停止条件、消费者引用细节 | 未修 | 非阻塞；保留后续独立任务，不据此声称全部 UX 需求完成 |

## 轮次 3：冻结 60a7a6bc 的独立复核

Architecture 用 git archive，E2E 用临时 clone，Integrity 用独立 git archive 复跑。期间开发检出 HEAD 改变造成的 needs_rebind 已明确排除，不当作产品失败，也不把漂移版本算冻结测试。

| Finding | 证据 | 修复措施 | 独立复测状态 |
|---|---|---|---|
| IR-V2-02（Architecture 同时复现） | 真动作完成后篡改 algorithm/target_component/budget，重算公开摘要仍能首次写 execution | 从同一结果构造函数生成预期完整 payload，逐项比较；不只核对分数 | 待最新冻结复核 |
| E2E-V2-04 | Windows 两 Run 两派生并发偶发 WinError5；持有 run.yaml 读句柄可复现 | 原子替换对暂时 PermissionError 有界重试，保留写入完整性 | 待最新冻结并发复核 |
| AR-ZIP-01 | 大小写别名 ZIP 入口接收后标 inconsistent | 解压前拒绝大小写别名、Windows 特殊路径；导入清单先写入暂存目录再互斥发布 | 待最新冻结复核 |

60a7a6bc 相关测试 153 项通过；独立 Reviewer 仍判 FAIL，原因已列。测试全通过没有覆盖上述新反例。新增回归覆盖完整结果元数据、文件名别名和短暂读占用。

## 实施任务与验收证据

| Task | 交付 | 当前状态 |
|---|---|---|
| T01 | 9e1d1b97、89d7e178、60a7a6bc 及后续修复 | 代码已实现，等待最终冻结审核 |
| T02 | d0b380d8、89d7e178、60a7a6bc | 正常 Run 实际动作、恢复、自动回写已执行 |
| T03 | d0b380d8、60a7a6bc、521c35d4 | scope/token/protected/sequential 已独立反例验证，派生修复待复核 |
| T04 | b1d8de41、60a7a6bc | 浏览器原文、Arms、生效值、材料及派生已操作；UX02 后续 |
| T05 | 89d7e178 | 浏览器实际 13 节点、12 完整、10 Parent，双 Diff 对应原生 State |
| T06 | 本文件、教程第 16 节、运行时审核与浏览器证据 | 最终 commit 验收待执行，尚未推送 |

开发阶段实际浏览器实验：`EX-P-R-20261206115939-f6962ce9a765`，Package `draft-mxbavjxk-3185dba2`。A 有 4 个候选、B 有 8 个候选，含初始 Seed；B/c3 的 Parent=c2，SEARCH-3=1、SEARCH-7=0，Feedback generation=3。派生 B population 8→6 的实际差异只有 arms.1.params.population。运行时证据在主检出 `.s2-replay/evolve/workspace-v2-implementation/`，不是手拼候选记录。

该实验生成于 60a7a6bc。后续提交改变检出版本后旧包应 needs_rebind；历史仍绑定原包。最终验收将重新生成包并执行，不覆盖旧记录。

## 轮次 4：冻结 9e9711a8 的独立复核

Integrity 复跑 12 类完整结果篡改、Spec/Seed/零动作及预算/范围/数据反例，24 项测试通过，IR01/02 均关闭。E2E 在独立 clone 复跑 19 项、追加 12 个并发进程及只读句柄占用，指定范围 PASS。300 ms 占用后恢复执行；持续占用约 1.078 s 后有界失败，释放后重试成功。Architecture 关闭 AR06、ZIP 别名及原子发布反例，并继续发现 AR10。

AR10：sequential 的 State 已完成，但结果基线取了最后 Arm 的继承 Seed，验证器重评原始 Seed，导致 E_EXECUTION_EVIDENCE。修复统一整个实验的对照为原始冻结 Seed，在实际 BaselineLoop 中复评；后臂的搜索初始候选仍继承前臂最佳。新增完整 sequential 执行及自动回写回归。待下一冻结提交独立复测；没有删弱验证规则。

复核证据：Architecture `C:/Temp/ar9e-21e2ea/`，Integrity `%TEMP%/rsi-integrity-final-9e9711a8.py`，E2E `%TEMP%/rsi-e2e-9e97-ffa0c76e/FINAL.json`。证据由各独立 Reviewer 产生。

## 轮次 5：冻结 29d389e8 的复核

E2E 再次用独立 clone 完成 parallel 19 项、两种 sequential 完整执行及回写、12 个并发进程和 Windows 读句柄占用，指定范围 PASS。Architecture 独立关闭 AR10：后臂继承最佳内容，整体原始 Seed 基线 0、候选 1，正常记录成功；全部既有反例串行复跑关闭。主 Agent 完整相关测试 156 项通过，日志 tests-29d389e8.log。

Architecture 新发现 AR11：导入 rename 前的 .import-* 暂存目录会被 scan_packages 列为可复现，rerun_plan 可创建绑定临时父包的 Run；发布后父引用失效。修复扫描过滤暂存 ID，并在统一加载入口检查合法 ID 及目录名=manifest.id；新增暂存/合法别名直接调用拒绝回归。本提交为修复候选，等待独立复核。

最终 UX 浏览器复核遇环境阻断：Reviewer 的 CUA browsers=[]，IAB 新建及绑定主 Chat 提供的 tab3 均报 Browser is not available；native Chrome AX 可读，但新标签输入报 GetCursorPos Access denied。主 Agent 的浏览器旅程正常，不能替代此独立复核。UX01 源码及独立 Node 回归已验证，最终浏览器关闭状态仍待复验。UX02 保持 P2 后续项。

Integrity 对 29d389e8 的追加审核因工具返回 usage limit 中断，不能记为已完成。9e9711a8 的独立 Integrity 结论保持其已验证范围；不外推为最终 commit 的通过。

原始证据：Architecture C:/Temp/ar29-final/staging-evidence.log；E2E %TEMP%/rsi-e2e-29d3-4ae41c05/FINAL.json。主 Agent 实际浏览器实验 EX-P-R-20261206121151-2accf91167e7，包 draft-mxbavjxk-48932093，输入与动作在专用运行目录内。下一提交及独立审核完成前不推送，不宣称 PASS。

## 轮次 6：冻结 51f5b56c 的复核

Architecture 在 rename 边界独立确认 AR11 关闭，正常导入并实际执行/记录也通过。新增 AR12：合法长 draft ID 追加摘要后超过读取端长度上限，包已生成却不可读。修复分开 draft ID（81 字符）与已发布 Package ID（200 字符有界，给摘要/历史迁移后缀留空间），恢复与迁移生成的 ID 超过相应边界时改用内容摘要命名。新增 81 字符最大草稿的读取、扫描、恢复重建、Run、导出导入回归；不缩减已有草稿输入范围。

51f5b56c 独立 Integrity 26 项测试通过，IR01/02、完整 sequential、实际原 Seed 基线复评、预算/范围/protected 数据再次通过。主 Agent 相关测试 157 项通过。新建独立 UX Reviewer 的隐藏 IAB 标签成功，工具权限阻断已恢复；已实际验证粘贴改文采用、内联 Seed 配置显示和越界选区，UX01 可关闭。最终包恢复/派生仍待新冻结提交实页复验；测试时因主 Agent 修改 Python 依赖产生的 needs_rebind 已明确标注，不作为额外产品问题。

AR12 独立证据：C:/Temp/ar51-75343e/alias-evidence.log。最终代码冻结后继续四角色复核；不把这些阶段结论提前记为整体 PASS。

AR12 首个修复提交 2c853273 的最大 ID 回归在 Windows 失败：.build- 目录把完整 Package ID 与 UUID 同时拼入路径，原子文件临时后缀使路径超过宿主可打开长度。该提交不能计为验收通过。后续修复将暂存目录命名缩为 .build-UUID，保持正式 ID、输入摘要和清单语义不变；最大 ID 的完整恢复/Run/导出导入测试实际通过。待新冻结提交独立复核，未通过前不推送。

## 轮次 7：冻结 056b7033 的复核

主 Agent 相关测试 158 项通过。独立 E2E 再次完成 parallel、两种 sequential、并发/读占用、最长 ID 完整 Run；Architecture 关闭 AR12、AR11，另发现 AR13：不同200字符父 ID、相同 Seed 的迁移回退 ID 相同，第二个迁移报 E_PACKAGE_EXISTS。修复将父 Package ID 与规范化 Seed 摘要一起计入回退 ID，保留冲突保护。新增两父同 Seed 的实际迁移与来源回归；测试缩小命名上限以避免依赖 Windows Temp 长路径设置，Architecture 的独立反例覆盖真实200字符边界。

独立 UX 已完成实际浏览器旅程：粘贴预览后改文直接采用、越界拒绝、材料绝对路径、恢复父包、生效4/8、仅B8→6派生，再恢复派生得到4/6；provenance.changedVariables只有arms.1.params.population。真实实验 EX-P-R-20261206122604-e51eb8f1e6a3 的13节点/12完整/10Parent及B/c3双Diff、评分、Feedback与原生State一致。UX01关闭，UX02为非阻塞P2，指定UX路径无新增阻塞。

主 Agent 从该父包通过浏览器生成独立 Run R-20261206122709-90f2554aec89，随后按正常 --run CLI 完整执行并自动回写 EX-P-R-20261206122709-90f2554aec89，phase=done。不是只创建目录或手工回写。

AR13修复候选等待独立复核。代码冻结后补最终四角色确认与交付commit验收；不提前推送。

## 收尾复核与当前 Finding 状态

以下为当前关闭状态；前文保留各冻结轮次当时的失败结论，不以历史未关闭行代表当前状态。源码冻结 e85f9087 的 Architecture、Integrity、E2E 独立复核均无未关闭阻塞；UX 对056b的真实浏览器验收通过，后续产品仅修改迁移 ID 父包绑定，前端、实验配置和执行状态机无变化。交付提交还需最后四角色确认，结果保存到主检出运行目录 final-acceptance.json。

| Finding | 修复提交 | 独立关闭证据 |
|---|---|---|
| AR01 Arms身份 | 9e1d1b97 | Architecture e85，改Arm不复用错误包 |
| AR02 完成/重跑候选缺失 | 89d7e178 | E2E e85，各Arm原生候选和Diff保留 |
| AR03 派生差异别名 | 60a7a6bc | Architecture e85，实际before/after正确 |
| IR01 初始包篡改 | 9e1d1b97、89d7e178 | Integrity e85，执行文件与依赖篡改阻断 |
| IR02 初始token预算 | d0b380d8 | Integrity e85，限1实际用100后停止且记100 |
| IR03 Scope不进入执行 | d0b380d8 | Integrity e85，越界/超长/多文件拒绝 |
| IR04 sequential默认Primary | 89d7e178 | E2E e85，两种复评完整执行 |
| UX01 旧预览/选区 | b1d8de41 | 独立UX056b，改文后直接采用当前摘要 |
| UX02 旧就绪包未失效 | b1d8de41 | Node UI state回归；最终浏览器再复核 |
| AR-T01-01–04 | 89d7e178 | Architecture e85，四项原反例关闭 |
| AR-T01-05 嵌套清单遗漏 | 60a7a6bc | Architecture e85，清单外文件拒绝 |
| AR-T01-06 共享seed派生 | 521c35d4 | Architecture e85，baseline无未知参数、共享seed更新 |
| AR-T01-07 样本变化丢失 | 60a7a6bc | Architecture e85，明确拒绝空搜索样本 |
| IR-V2-01 伪完成Run | 60a7a6bc | Integrity e85，Spec/Seed/零动作/伪输出全部拒绝 |
| IR-V2-02 元数据篡改 | 9e9711a8 | Integrity e85，首次回写前12类篡改拒绝 |
| E2E-V2-01–03 CLI/目录/编码 | 60a7a6bc | E2E e85，原命令与CP1252通过 |
| E2E-V2-04 Windows占用 | 9e9711a8 | E2E e85，短占用成功、长占用有界失败可重试 |
| AR-ZIP-01 别名/发布 | 9e9711a8 | Architecture e85，路径与原子发布反例关闭 |
| AR10 sequential基线 | 29d389e8 | Architecture/Integrity/E2E e85，原Seed基线与后臂继承一致 |
| AR11 暂存包可运行 | 51f5b56c | Architecture e85，扫描及直接调用均拒绝 |
| AR12 ID长度 | 2c853273、056b7033 | Architecture/E2E e85，最大合法输入全链通过 |
| AR13 迁移ID碰撞 | e85f9087 | Architecture e85，两父同Seed各自迁移、来源正确 |
| UX-V2-01 内联Seed误未选 | 60a7a6bc | 独立UX056b实际浏览器关闭 |
| UX-V2-02 / P2 | 未修 | 非阻塞后续：Architecture Explorer停止条件、消费者细节 |

| Task ID | 实施状态 | 验证 |
|---|---|---|
| T01 | 已实施，已知阻塞关闭 | 身份/库存/篡改/导入/并发/迁移独立反例 |
| T02 | 已实施，已知阻塞关闭 | 真实Session完整Run、动作重放、自动回写 |
| T03 | 已实施，已知阻塞关闭 | Scope/protected/token/sequential/冻结恢复派生 |
| T04 | 已实施，保留P2 | 原文/粘贴/Arms/生效配置/材料/恢复/派生实页 |
| T05 | 已实施，已知阻塞关闭 | 每Arm树、逐样本、Feedback、Parent与SeedDiff |
| T06 | 收尾复核 | 159项测试通过；交付commit复核及最终实跑后才可推送 |

## 远端基线合流

推送前发现 fork/rsi/proposal-traceability 已到5b89dddb，父提交为本次起点6cf2e8f7及main的72adf531。相对起点远端新增77个提交，主要是硬件知识与面板，Python变更为build_index.py、check_signature_entry.py。普通Git pack接收未完成时，已接收对象仍保留；从GitHub官方API补齐缺少的4个tree，逐对象hash-object验证与声明SHA相同，rev-list --objects --missing=error验证19,585个对象无缺失，才更新本地远端追踪引用。

61939011正常合并该远端提交，无冲突；main未修改，未force push。与e85f9087相比，scripts/evolve、Workspace CLI/server、web/rsi-workspace、config/rsi、sleuth.config.yaml及实际Seed文件内容无差异。另bd54bbd9只显式规范测试夹具换行，通过可移植性检查。最终验证将基于合流后的交付commit，重新生成冻结包；旧包仍保留原始绑定，不覆盖历史。

完整教程在docs/guide/rsi-workspace.md第16节。基线bundle、测试日志、独立审核脚本路径与浏览器证据均保留在主检出运行目录，客户Trace没有上传或复制入Git。


## Pre-PR 检视（2026-12-07）

本轮目标是可供用户测试的 Draft PR，结论为 **MERGE_READY: no**。此前 functional 验收不代表真实模型与真实 Baseline 的完整路径通过。本节是当前限制的说明，历史记录保留。

### 版本与范围

起始分支 `rsi/proposal-traceability`，HEAD `03079444` 与 Fork 一致，开发 worktree 无未提交改动。已无冲突合并上游 `1dc88965`，合流提交 `ce7ef68b`；上游近期变化主要是硬件域包拆分、知识迁移及诊断 skill，未更换 RSI 执行契约。主检出的其他工作、audit worktree 的原始修复和临时 JSON、真实实验材料均保留。

旧 audit worktree 基于 `0285960f`，不能整文件覆盖当前实现：

| 旧修复 | 处理 |
|---|---|
| Target Seed 文件范围 | 迁移到 TargetSpec.seed_globs，文件发现复用注册信息 |
| LOO 单审计臂 | 迁移；不再隐式加 control/primary。仅验证编译结构，不宣称 LOO 全链验收 |
| SkillOpt dev 角色映射、参数类型、Host 防护 | 当前已有对应实现，未重复覆盖 |
| compare 成本与缺失条件 | 迁移适用逻辑，seed=0 不按缺失处理；当前参数比较保留 arms 条件 |
| 旧包覆盖警告、旧 record 绑定 | 不迁移：会退化不可变包、输入摘要、Run 验证和持久化来源 |
| regression 只警告/允许 eval 的策略 | 不迁移，保持现有数据隔离限制，交维护者决定 |
| 材料准备任务按钮、最新同名事件选择 | 保留原始未提交补丁，后续独立整理；不声称全部修复已纳入 |

106 个已有验收截图与清单从最终 PR 文件差异移除，原件仍在本地。它们此前已在远端提交历史中，本次无 force push，未清除历史。新增差异未包含客户日志、真实答案、运行时 JSONL 或临时 JSON；凭据特征扫描无命中，不等同于历史内容已全面脱敏。

### 独立审核与修复

架构、代码正确性、数据契约、实际 UX 分别由独立 Subagent 检查；先读源码，未把实施报告当通过依据。

| 问题 | 级别 | 证据与影响 | 处置 |
|---|---|---|---|
| G6：实际加载的 Code Root 未独立绑定 | P1 | server 从自身检出导入；Workspace.root 可指向另一检出；package_lifecycle 主要绑定该 root；execution._initial_session 使用已加载实现。A 运行 --root B 时不能证明实际实现版本相同 | 未修；合入前必须明确双根契约或限制使用范围。不能删掉 rebind 来绕过 |
| G1：rubric 被当作缺 resolution | P1 | dataset.py 的 hasGroundTruth/required_fields 仅看 resolution。真实 rubric 样本重新检查仍阻塞 | 未修；需按既有 expected_kind 校验，不给样本编造 resolution |
| G2/G3：只读 Baseline 套用修改范围与候选长度 | P1 | package.py 构造 scope，ExperimentSpec._validate_scope/validate_candidate 对完整 Seed 要求 Region/max_text。真实材料先报缺 Region，指定后报超长 | 未修；需区分只读 Seed 与可变 Candidate，保持搜索约束 |
| G4/G5：单侧 Baseline 无法记录与展示 | P2 | experiments.py 的两侧必填；真实 baseline-only 校验报 candidate must be an object；Workspace/Observatory 主要读 RSIStore | 维护者确认 baseline-only 扩展；本轮不复制基线伪造 Candidate、不改 Store/Gate 协议 |
| 真实 Agent 交付与 functional Run 证据不一致 | P1 | package._task_markdown 的真实分支使用 arms CLI 与 record --origin execution；execution.verify_run 目前重放 functional 动作，不能宣称支持任意真实模型结果回写 | 未修；真实模型仍需原有入口及维护者确认的记录方式。禁止把 functional 当模型效果 |
| 目录导入短 ID、共享暂存目录、缺内容验证 | P2 | import_directory 原用 NAME_RE、固定 .import-ID，未在发布前验证实际文件清单 | d1fc92cc 修复；长 ID、并发、额外文件与内容篡改测试 |
| 导入复制期间清单变动 | P2 | 独立 reviewer 在 copytree 前改变 digest，旧逻辑发布 inconsistent 包 | d982c281 保存初始字节快照。独立复测确认 E_PACKAGE_TAMPERED、不发布、不残留暂存；测试 mock 递归签名已修正 |
| Seed 选择项无键盘语义 | P2 | 独立浏览器发现 div/span 不在 AX button 列表 | d1fc92cc 改原生 button；主 Agent 在新进程实际 Enter 后加载源文。独立复查源码完成，浏览器复测因会话不可用未完成 |
| 缺失条件被宣称一致、成本已记录却报缺失 | P2 | compare._comparability 与 summarize_event；未记录 arms/seed 不代表条件相同 | d1fc92cc 修复；含 seed=0 与 cost_dimensions 回归 |

没有确认的 P0。G6 由架构 reviewer 判 P1，契约 reviewer 判 P2；本节按复现可信度影响采用 P1。旧 audit 绑定弱化仅是移植风险，已排除，不作为已交付缺陷。

### 验收证据与边界

真实材料只读检查复现 G1、G2/G3、G4，生成新的 blocked 包而未执行；原冻结 Baseline、样本与答案未改。没有调用新模型实验，也没有把功能分数写入真实材料。

浏览器检查了当前源码进程的算法页、Seed 原文与键盘按钮、实验记录空态；旧标签页曾有历史功能候选缓存，但新进程对应旧验收目录没有事件文件，因此不将旧缓存当本次 Candidate 验收。真实多代 GEPA、Parent/Seed Diff 的本轮证据来自正常状态机执行测试，属于功能测试，不是业务收益证明。

尚未完成真实模型完整回写、跨机器双根重跑及全部浏览器用户旅程。继续保留 Draft，不宣称总体 PASS。后续先确认版本绑定及 baseline-only 契约，再修 G1–G3、真实交付入口和历史结果读取，最后完成真实模型端到端复验。

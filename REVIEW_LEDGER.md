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

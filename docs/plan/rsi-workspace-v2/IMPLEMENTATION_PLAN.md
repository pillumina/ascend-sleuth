# RSI Workspace V2 实施计划

状态：已批准

本计划将用户旅程映射到文件和提交阶段。验收标准见 ACCEPTANCE_PROTOCOL.md；不替代核心 RSI 架构。

## 目标与完成判据

完成全部 Task ID，独立审核关闭所有必须解决的问题，并在实际交付 commit 完成强制验收。

## 现状

基线 6cf2e8f7，已保存 Git bundle；130 项相关基线测试通过。基线预审不是正式通过证据。

## 工作项

| Task ID | 工作 | 文件 | 完成判据 | 依赖 |
|---|---|---|---|---|
| T01 | 冻结完整包条件、原子发布、文件完整性、导入安全 | workspace/package.py、package_lifecycle.py、context.py | AC02/03/07 | 文档冻结 |
| T02 | 实际 Run 执行、证据绑定、计量、原生历史保留 | workspace/execution.py、experiment_session.py、CLI | AC04/05/06 | T01 |
| T03 | Scope 与数据隔离、恢复派生冻结条件 | experiment_spec.py、workspace/seeds.py、dataset.py、package_lifecycle.py | AC01/03/06/07 | T01 |
| T04 | 原文/粘贴 Seed、有效 Arm 配置、旧包失效、派生交互、执行命令 | web/rsi-workspace/app.js、API | AC01/02/08 | T01–03 |
| T05 | Run/Arm 候选发现、Parent/Seed Diff、结果与对比 | workspace/change_sources.py、compare.py | AC05/08 | T02 |
| T06 | 独立 Review、负向回归、浏览器完整旅程、教程/证据 | tests、REVIEW_LEDGER.md、guide | AC01–09全部 | T01–05 |

每阶段独立提交；测试验证实际行为，不镜像实现。每轮冻结 commit 后交 Architecture、Integrity、UX、E2E 四位独立 Subagent 审核，主 Agent 修复，再由审核者复核。

## 顺序与理由

T01→T02/T03→T04/T05→T06。任务实现串行，独立只读审核可并行。Review Ledger 为每个 Finding 记录证据、修复 commit、复核与剩余问题。

## 明确不做

不修改 main，不自动创建 PR，不 force push。仅所有强制项通过后推送当前开发分支。

## 风险与触发条件

核心算法、环境或权限阻塞必须给失败证据与人工事项；不删需求或降低预期来获得通过。

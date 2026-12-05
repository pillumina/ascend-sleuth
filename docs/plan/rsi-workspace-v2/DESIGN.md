# RSI Workspace V2 交付设计

状态：已批准（用户授权本轮制定设计并实施）

本设计用于 RSI 工程师从工作台准备、执行和复核一次实验。范围包含已有配置、单文件或文本选区 Seed、多 Arm、材料、冻结执行包、独立 Run 和候选追踪；遵循设计原则一、二、三、六、七。实现任务与强制标准分别见 IMPLEMENTATION_PLAN.md、ACCEPTANCE_PROTOCOL.md。

## 目标与完成判据

从原文或粘贴文本选择 Seed，绑定有真实路径和用途说明的材料，设置 population=4/8，通过现有 ExperimentSession 驱动完整多代 GEPA，随后查看每 Arm 的 Parent、评分、Feedback 和 Diff。历史包恢复、派生、重跑必须消费冻结输入。所有强制项通过且独立审核无未关闭的阻塞项后才交付。

## 现状

复用 LoopSpec/Registry、ExperimentSpec/ArmSpec、Policy、ArtifactRule、SampleStore、RSIStore。Workspace 为准备与读侧适配层，Observatory 历史只读。基线 6cf2e8f7 的独立预审发现包摘要遗漏 Arms、冻结条件漂移、执行证据不足及候选发现不完整。

## 工作项与职责边界

Package 保存规范化 ExperimentSpec、完整草稿、有效参数、Policy、Seed、样本正文及依赖摘要。整个目录在临时目录完成后原子发布；manifest 最后写入，文件清单摘要覆盖执行文件。历史旧包缺证据显示不完整，不能升级为可重现。

Run 使用唯一 ID 和独立目录。执行前验证 Package、样本、代码及 Evaluator 依赖；禁止 needs_rebind 静默运行。执行入口复用 init_session/next_action/apply，不复制搜索策略。确定性功能驱动明确标记 functional，不宣称研究收益或 Gate accept。

每个动作保存实际输入、输出、usage 与现有 Loop State；完成 Arm 后保留原生状态。候选读取复用这些状态，身份包括 Run/Arm/原生ID，不修改算法候选结构。结果从完成状态生成，origin=execution 必须绑定完成 Run 和结果摘要；人工记录使用 manual。

Seed 内容只读一次后冻结。选区外上下文保存为独立文件，范围绑定进入 ExperimentSpec 和执行验证；仅允许对该文本片段产生候选并以冻结前后文重建完整目标。路径许可、大小、结构由 ArtifactRule 强制；Region 的语义描述仍需要 Agent/Reviewer 理解，不能称为语义程序证明。禁止程序写入评分器或材料。

搜索样本与独立复评用显式 Arm roles 隔离；受保护 test/regression 不允许进入搜索。重复评估可存在，但界面必须显示不是独立复评。token usage 进入预算实际消耗；已发生超支如实计量并停止下一动作。

恢复和派生以父包冻结内容为来源，当前默认值不覆盖父条件；完整条件摘要产生 changedVariables。跨机导入校验 ID/路径/大小/链接后发布，执行任务按本机路径生成，不执行旧绝对路径。CRLF-only 迁移只生成新包，不覆盖历史。

Web 只编辑草稿、生成包及准备 Run，不成为后台调度器。页面展示准确的 CLI 命令。Seed 输入变化使旧预览失效；变量变化使旧包过期；Arm 生效值来自同一编译器。派生使用可编辑字段而非要求用户猜点路径。

## 顺序与理由

先冻结文档和基线，再修包与执行可信度，随后修候选/UI，最后独立审核和真实浏览器验收。独立审核只读；产品改动由主 Agent 串行进行。

## 明确不做

不新增数据库、通用调度器、PR 创建/审批/合入、多文件 Seed 引擎。AlphaEvolve 真实程序入口仍明确阻断；不以模拟求和场景证明该能力。模型效果研究另行开展，确定性功能验收只验证工程链路。

## 风险与触发条件

未知依赖、缺历史正文、环境/权限或独立审核无法完成时不得 PASS。失败必须进入 REVIEW_LEDGER.md；不通过修改标准隐藏失败。

# 全流程演示：从一次诊断到知识演化

本文通过真实故障场景，演示工程师如何与诊断协作者配合完成一次排查、如何将经验整理为可复用知识，以及这些知识如何经由审核进入下一次诊断。全文无需动手运行命令，对照输入与示例输出阅读即可。

> 示例输出基于真实知识库构造，标注「示例输出」；实时条数以 `knowledge/_index.yaml` 头注和 `verify_references.py` 为准。阅读时可对照交互架构图 [ascend-sleuth-architecture.html](diagrams/ascend-sleuth-architecture.html)。

## 快速导览与阅读入口

ascend-sleuth 是面向昇腾 NPU 训练与推理故障的诊断知识库。它覆盖中断（hang、crash、OOM）、精度异常（loss 发散、FP8 衰减）与性能退化（吞吐下降、通信占比过高）三类问题。它针对昇腾 A2-910B、A3-910C、A5-950 三代平台差异大、根因高度重复且跨会话上下文易丢失的痛点，用结构化案例与自包含轨迹支撑持续排查。

系统由四层知识与两类运行载体组成：

| 组成 | 位置 | 职责 |
|---|---|---|
| Tier 1 路由表 | `triage-tree.yaml` | 按负载类型、问题性质与症状组将症状映射到命名空间 |
| Tier 2 结构化案例 | `knowledge/<ns>/*.yaml` | 记录完整诊断链路：症状、检查、根因与修复建议 |
| Tier 3 原始底稿 | `postmortems/` | 未结构化的排查记录，前两层未命中时关键词兜底 |
| 先验知识层 | `references/` | 独立于单次事故的错误码、事实与方法论，在出现信息缺口时读取 |
| 诊断轨迹 | `traces/<session_id>.yaml` | 逐步记录问答、证据与推理，支撑跨 agent 续接与误诊归因 |
| DSH 诊断面板 | Cordis 动态插件 | 可选可视化界面，将诊断、续接、沉淀与指标查看集成到会话页（见第 4.5 节） |

日常用到的核心词汇与技能：

- **case / reference / postmortem**：分别对应 Tier 2 结构化案例、独立先验知识词条与 Tier 3 原始底稿（草稿先入 `postmortems/inbox/` 待审）。
- **pre-triage**：沉淀时预判新草稿属于全新根因（`new_pattern`）、已有案例变体（`variant_of`）还是已被覆盖（`covered_by`）。
- **groom 与置信度**：`knowledge-groom` 负责分诊待审队列、汇总反馈并重算排序分数；索引由主干 job 在合入后自动重建。
- **核心技能**：`diagnose`（诊断）、`resume-diagnosis`（续接）、`to-postmortem`（沉淀案例）、`to-reference`（沉淀先验知识）、`issue-ingest`（批量导入上游 issue）、`knowledge-groom`（例行维护）；完整清单见 README。

**按需跳转**：上手安装与操作指南见 `docs/guide/`；案例与词条字段见 [case-schema.md](spec/case-schema.md)、`references/README.md` 与 `references/_types.yaml`；演进与指标机制见 [evolution-mechanism.md](mechanism/evolution-mechanism.md) 与 [diagnosis-observability.md](mechanism/diagnosis-observability.md)；全仓索引见 [docs 怎么读](README.md)。

克隆仓库后用 DSH 打开目录即可在对话中调用 `/diagnose` 等技能；其他 agent（Claude Code、Cursor、Codex 等）运行一次 `python3 scripts/enable_agent_skills.py` 自动建立链接（Windows 无开发者模式时自动退回 junction）：

```bash
git clone https://github.com/pillumina/ascend-sleuth.git
cd ascend-sleuth
```

---

## 1. 一次诊断（诊断循环）

工程师收到一段客户报错，缺少环境与版本信息：

```
/diagnose

客户推理时报错：
ERR00100 PTA call acl api failed, error code is 507015
AclNN_Runtime_Error(EZ9903): aclrtLaunchKernelWithHostArgs failed: 507015
Kernel task happen error, retCode=0x26, [aicore exception]
fault kernel_name=QuantBatchMatMulV3_NZ_NZ_int8_int8_fp16_high_performance_21
```

信息不全时，agent 先主动追问关键缺项，不直接瞎猜：

```
[示例输出] 信息还不够，需要补三样：
  ① 症状：什么操作触发？推理服务还是单算子？什么时候挂？
  ② 版本组合：引擎 + CANN + HDK/驱动 + 架构（A2/A3/A5）各是什么？
  ③ 日志：贴失败 rank + 报错栈尾，profiler 全量不用贴
```

工程师补齐已知信息：

```
客户 310P 推理机，vllm serve 跑 Qwen3.6-27B-W8A8（w8a8 量化），首请求即挂。
版本组合：vllm-ascend 0.22.1 / CANN 待查（客户回填中）/ HDK 待查。
日志就是上面那段报错栈。
```

agent 将报错归一为可检索签名，同时标记尚缺的 CANN 版本：

```
[示例输出] 症状理解：
  - 报错签名：507015（aicore execution 异常）+ QuantBatchMatMulV3（量化 matmul 算子）
    + retCode=0x26（aicore exception）→ interrupt 类
  - 已给信息：平台 310P、框架 vllm serve、模型 Qwen3.6-27B-W8A8、w8a8 量化
  - 还缺：CANN 版本（修复判定的关键），先按已有信息走，验证阶段再确认
```

随后依次走完路由、候选比对、先验佐证与逐条验证：

1. **Tier 1 路由**：`triage-tree.yaml` 将 `aicore exception` 映射到 `inference/vllm-ascend/interrupt`。
2. **Tier 2 候选过滤**：读取 `_index.yaml`（最多 5 条候选，按排序分降序），用 `quickly_check` 正则排除错误码与算子不匹配的条目，保留 `VLLM-ASC-10122`。
3. **先验知识佐证**：查 `references/errors/cann-runtime.yaml` 中的 `507015`，确认该错误码在 310P w8a8 下对应量化算子版本缺陷，升级 CANN 至 `9.1.0.beta2` 及以上可修复。
4. **逐条验证与追问**：检查项依赖具体 CANN 版本，agent 暂停并给出采集命令 `cat /usr/local/Ascend/ascend-toolkit/latest/version.cfg`。

客户回填版本为 `9.1.0.beta1` 后，agent 输出结论并将全过程写入 `traces/*.yaml`：

```
[示例输出] 版本 9.1.0.beta1 → 命中修复判定（< beta2）：
severity: service-affecting（推理中断，升级需重启）
fix: 升级 CANN ≥9.1.0.beta2（QuantBatchMatMulV3 修复合入 beta2），同步升级 vllm-ascend 镜像
注意：fix 只是建议，由工程师在客户环境执行；agent 不直接改生产。
```

遇到最高风险级别 `severity: data-loss-risk`（例如 FSDP2 断点续训后 checkpoint 文件大小异常、疑似权重写入不完整）时，流程强制先停训、保留现场并通知 owner 核对完整性，不会直接给出修复操作。

如果 Tier 2 与先验层均未命中，agent 不会硬套旧案例，而是进入 Tier 3 检索或征得同意后拉取对应版本源码排查：

```
/diagnose（未命中示例）
客户：8×Ascend，vllm-ascend 0.22.1rc1，开启 NPU Graph。32 并发（~39K 上下文）
时全 8 rank 报 aclnnScatterNdUpdate error 507011；加 --enforce-eager 后 3200/3200 稳定。

[示例输出]
① 路由与检索：interrupt 类，knowledge 与错误码表均未命中 507011。
② 征询源码分析：特征指向 KV cache 写入的 Graph capture 路径，经确认后由 src_fetch.py
   拉取 src-code/vllm-project/vllm-ascend/v0.22.1rc1/。
③ 读码定位：vllm_ascend/device/device_op.py:528（dsa_kv_compress_scatter）调用
   npu_scatter_nd_update_v2，长上下文触发内部 rtMemcpy，Graph capture 不支持该调用。
④ 上游核查：查 issue/PR 暂无已合入修复，输出根因、临时规避（--enforce-eager）
   与 source_ref（vllm-project/vllm-ascend@5f6faa0c: vllm_ascend/device/device_op.py:528）。
```

若根因继续下沉到 `torch-npu` 或 CANN 开源仓（GitCode 的 `cann` 组织），沿用同一流程定位；只有触及闭源二进制包时才止步并给出排查方向。整个诊断遵循「词法检索提名、agent 语义验证放行」：它是一个会追问、会读码、也会承认不知道的排查协作者。

---

## 2. 沉淀（从单次排查到知识预备）

诊断结束后，触发 `/to-postmortem` 会在本地待审目录生成两份文件：`postmortems/inbox/VLLM-ASC-10122.case.yaml`（结构化草稿，状态 `draft`，附预分诊标签 `new_pattern`）与 `postmortems/inbox/VLLM-ASC-10122.md`（指针式原始记录）。草稿不进入诊断上下文，也不直接提交主干。

独立于单次事故的事实与方法论走 `/to-reference`。与案例不同，先验词条产出即 `status: active`，以 PR review 为审核闸门，合入即生效：

```
/to-reference --ingest-cases "[VLLM-ASC-12461, VLLM-ASC-14166, VLLM-ASC-10944, VLLM-ASC-10122]"

[示例输出] 识别 4 条同 tag（moe）案例的共性，提炼方法论 ascend-moe-comm-triage
→ 写入 references/methodologies/（status: active，满足 case-derived 不少于 3 条引用门槛）
```

手工输入经验笔记（如 `/to-reference --file moe-comm-note.md`）时，技能会按来源可信度分级追问意图、适用平台、出处与反例：官方文档类只做单次复述确认，含糊的个人笔记则完整追问，用户放弃的条目直接丢弃。

批量吸收上游开源仓库的已分诊 issue 走 `/issue-ingest`，支持 GitHub（`gh`）与 GitCode（`gitcode`）两种来源并输出统一缓存格式：

```
/issue-ingest --repo vllm-project/vllm-ascend --labels triaged

[示例输出] 拉取 500+ 条元数据 → 过滤已处理与低信号条目 → 按评论数排序给出候选：
  #8938 [13评论][kv-cache-pool] P0/P1 同时拉起 ZMQ 端口抢占
  #6774 [13评论] qwen3.5 A2 双机启动失败（启动脚本路径）
  #10954 [12评论] GLM-5.2 工具调用传参错误（工具幻视）
→ 评估并生成 3 条草稿进 inbox，标记已导入
```

使用 GitCode 源时有三处适配差异：`closed_at` 缺失时回退取 `finished_at`（游标仍基于 `closed_at`）；无 `state_reason` 字段（过滤阶段按未解析处理）；`number` 为字符串需转为整型。

---

## 3. 整理分诊与 PR 门控（演化循环）

`knowledge-groom` 在例行维护中整理 `postmortems/inbox/`，由 agent 给建议、人做决定（每条约 30 秒确认）：

```
[示例输出] inbox 预分诊：
  VLLM-ASC-10122 → new_pattern（507015 新码，与现有案例无重叠）→ 建议升格 knowledge/
  VLLM-ASC-9503  → variant_of: VLLM-ASC-12461（同算子 MoeDistributeDispatchV2 + ROCE，
                   补充 0.20.2rc1+ 已修复）→ 建议并入并扩展 compat（触发 kb/high-risk 双签）
```

维护者逐条确认后，转正内容按对应模板开 PR（如 `knowledge_intake` 或 `knowledge_modification`，参考历史 PR `#45`、`#47`），经 CI 校验（结构检查、生成物覆盖检查、模板检查）与审批后合入 `main`，再由主干 job 重建索引并生效。

每次例行维护同时同步条目活动与反馈数据：运行 `python3 scripts/trace_entry_activity.py --apply`（兼容入口 `settle_trace_feedback.py --apply`）全量重算本机轨迹的覆盖式快照，再由 `scripts/score_entries.py` 结合反馈重算索引中的排序分。

---

## 4. 知识反哺诊断与反馈校准

新案例合入 Tier 2、新词条合入先验层后，下次再遇 `507015` 报错，系统在候选阶段即可直接命中 `VLLM-ASC-10122` 并给出升级建议，无需重走源码排查。

维护阶段还会自动产出两类演化信号：

- **共性提炼信号**：先按案例标题与症状里的可检索键聚合并生成 `ref_gap_index`（识别应回链已有词条或应新提炼词条的故障族），再按标签统计（同标签达 3 条及以上时建议运行 `--ingest-cases`，例如 4 条 `moe` 案例提炼出 `ascend-moe-comm-triage`）。
- **参考层统计**：统计 trace 中 `reference_lookup` 命中次数，无数据时如实显示为 0。

排序分数的校准只采信用户明确反馈，而不把「被检索命中」算作有效（命中可能并未解决实际问题）：

```
[示例输出] 诊断后回访：
  用户：解决了 → trace 记录 {action: feedback, case: VLLM-ASC-10122, outcome: resolved}
  用户：没解决 → trace 记录 {action: feedback, case: VLLM-ASC-10122, outcome: not_resolved}
  未解决时当场读 trace 归因：
    case_error（检查无误但根因判断错）→ 走 PR 修订案例
    execution_error（跳过步骤或路由错）→ 走 PR 修订 skill 流程
```

随后 `trace_entry_activity.py --apply` 对本机所有 `traces/*.yaml` 执行无游标全量重算，整体覆盖写入 `metrics/entry-activity.d/deploy-<部署>.yaml`（不改写 case YAML 原文，重复运行天然幂等）：仅 `resolved` 计入有效解决，`not_resolved` 与 `partial` 计入误诊。`score_entries.py` 在有效反馈少于 3 条时保持冷启动先验（按验证来源与调查质量二维表取值，覆盖 0.1 到 0.85，例如 `VLLM-ASC-10122` 对应 0.5）；达到 3 条后结合时间衰减平滑过渡到实测后验，写入 `knowledge/_index.yaml` 供下次排序使用。详细公式见 [diagnosis-observability.md](mechanism/diagnosis-observability.md)。

---

## 4.5 DSH 面板：诊断全流程可视化操作台

在 DSH 中挂载动态 Cordis 插件后，会话视图会增加「诊断」标签页，将上述流程转为可视化操作台：

| 面板能力 | 对应环节 | 核心说明 |
|---|---|---|
| 会话列表与搜索 | 诊断入口 | 按诊断开始时间 `created_at` 倒序排列；支持按状态、框架、命中案例与待办状态筛选 |
| 轨迹展开 | 过程可视化 | 逐条展示 `summary`（摘要）、`evidence`（原文、附件与缺口）与 `reason`（决策依据） |
| 参考层徽章 | 先验知识层 | 在 `reference_lookup` 步骤标注「参考层」徽章并汇总使用次数 |
| 续接与沉淀按钮 | 续接与沉淀 | 生成标准指令供复制到对话执行；面板只做指令生成器，所有决策仍由人确认 |
| 改状态三步流 | 诊断收尾 | 选结局、补必填项、预览确认；高危动作需勾选风险说明；动作表来自 `trace_state.py` |
| 待办筛选与批量入口 | 收尾与沉淀 | 分列「未收尾」「待沉淀」「待复核」「已交草稿」与「空记录」；支持批量生成沉淀或收尾指令 |
| 等上游与查证 | 外部验证 | 命中带 `upstream` 锚点案例时提供「查上游进展」与批量查证（`verify_upstream_outcomes.py`） |
| 沉淀状态 | 转正跟踪 | 直接写入 `submitted`、`knowledge` 或 `archived`，不反查 inbox 猜测；拒绝沉淀不落记录 |
| 证据打开与指标页 | 证据与观测 | 点击打开 `traces/evidence/<session_id>/` 附件；指标页展示 `metrics/timeline.yaml` 与实时对照 |

为了支持跨 agent 续接，轨迹文件必须自包含（不依赖平台私有 memory），同时将大体积附件存放在 `traces/evidence/<session_id>/`：

```yaml
summary: "用户报告 <什么问题>。环境 <框架/平台/配置>。关键报错 <签名>。已定位 <结果>"
sedimented: {state: submitted}   # none -> submitted -> knowledge / archived

# trace 数组
- {role: user, step: 1, content: <摘要>, evidence: {inline: <原文>, files: [<相对路径>], sources: [<URL>], missing: <缺口>}}
# agent 事件包含 output（给用户）与 reason（关键决策依据）
```

下图演示一次真实本地诊断轨迹（`traces/` 为本地运行目录，不入 git）在 DSH 对话视图与诊断面板中的 9 步完整回放（路由、候选过滤、Tier 3 兜底、源码分析与结论输出）：

<img src="demo-assets/ascend-replay-hd.gif" alt="DSH 诊断面板演示回放" width="480" />

---

## 收尾与真实对应物附录

回到架构图，整套机制的核心可以概括为五点：检索负责提名而验证决定放行；agent 给建议而人审决定转正；每次兜底后沉淀让知识持续变厚；排序只采信用户可信反馈；自包含轨迹支撑跨会话无缝续接。

| 示例内容 | 仓库对应位置 |
|---|---|
| `507015` / `QuantBatchMatMulV3` 诊断案例 | `knowledge/inference/vllm-ascend/interrupt/VLLM-ASC-10122.yaml` 与 `references/errors/cann-runtime.yaml` |
| 预分诊并入示例（9503 并入 12461） | PR `#45` |
| MoE 故障排查方法论 | `references/methodologies/ascend-moe-comm-triage.yaml` |
| 条目活动汇总与排序算分 | `scripts/trace_entry_activity.py`（兼容 `settle_trace_feedback.py`）与 `scripts/score_entries.py` |
| 上游 issue 批量导入流水线 | [issue-ingest-pipeline.md](guide/issue-ingest-pipeline.md) |
| 交互式架构图 | [ascend-sleuth-architecture.html](diagrams/ascend-sleuth-architecture.html) |
| 轨迹字段样例 | `diagnosis_state.yaml.example` |
| 面板演示动画 | `docs/demo-assets/ascend-replay-hd.gif` |

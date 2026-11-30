# VLLM-ASC-13646: xgrammar 无界 schema 下数组持续扩写——模型能力问题，非框架缺陷

> 源是结构化 GitHub issue 线程（已以 wontfix 关闭），按 to-postmortem 优化②——只写指针，不重写。
> 由 issue-ingest 批次（外部 skill 能力迁移）产出，升格为 `knowledge/inference/vllm-ascend/precision/`。

**源文档**：https://github.com/vllm-project/vllm-ascend/issues/13646
**修复 PR**：无（结论为模型能力问题，业务侧规避）
**框架**：vllm-ascend（推理侧；结论与平台无关）
**category**：precision
**investigation_quality**：high（同 prompt/tokenizer/schema/greedy 下 transformers+CPU、transformers+torch_npu、vllm-ascend TP16 三层对照）

## 现象（用户首帖）

Qwen3-235B-A22B-Instruct-2507 + `response_format: json_schema`（xgrammar 后端），schema 中 `array<string>` 没有 `maxItems` 时，回复以 `finish_reason=length` 结束、数组项持续扩写。300 token 截断点上：CPU 输出 63 个标签（63 个唯一）、torch_npu 69 个（69 个唯一）、vllm-ascend TP16 92 个（只有 17 个唯一）。

## 一句话根因

该模型在 xgrammar 约束解码下偏好继续生成而不是闭合无界数组；CPU 与 NPU 在冻结边界的 top-5 候选一致，其他模型同 schema 下能正常闭合。无界 schema 是使能条件而非充分原因，不构成昇腾或 vllm-ascend 的精度缺陷。

## fix

业务侧约束输出上界：给 array 加 `maxItems`、string 加长度上界，或在 prompt 内约束条数。升级 vllm-ascend 无效。

## 建议 quickly_check 信号

`xgrammar` / `response_format` / `maxItems` / `finish_reason=length` + 数组项重复

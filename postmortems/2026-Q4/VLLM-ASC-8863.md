# VLLM-ASC-8863: --enable-lora 触发回复截断、stop token 错成 <|endoftext|>、复读与 parser 失效

> 源是结构化 GitHub issue 线程 + 修复 PR，按 to-postmortem 优化②——只写指针，不重写。
> 由 issue-ingest 批次（外部 skill 能力迁移）产出，升格为 `knowledge/inference/vllm-ascend/precision/`。

**源文档**：https://github.com/vllm-project/vllm-ascend/issues/8863
**修复 PR**：https://github.com/vllm-project/vllm-ascend/pull/6958（merged 2026-03-10，改 `vllm_ascend/worker/model_runner_v1.py`）
**框架**：vllm-ascend（推理侧，A2 910B3）
**category**：precision
**investigation_quality**：medium（维护者定位到 LoRA 路径并给出修复 PR；stop token 选择路径未逐行复核）

## 现象（用户首帖）

Qwen3-32B + `--enable-lora`（没有挂任何 `--lora-modules`）时，流式与非流式 chat 回复都提前截断，`stop_reason` 记成 151643（`<|endoftext|>`）而不是 151645（`<|im_end|>`），并伴随单词复读与 reasoning parser 失效。去掉 `--enable-lora` 全部恢复正常。

## 一句话根因

vllm-ascend 的 LoRA 路径（`max_loras` / `num_active_lora` 附近）在启用 `--enable-lora` 后影响了采样终止与解析，stop token 被选错、parser 输入错位。维护者给出的修复方向是升级到含 PR #6958 的 v0.18.0。

## fix

升级到 v0.18.0 及以上（含 PR #6958；vllm 与 vllm-ascend 同时用 v0.18.0 tag）。临时规避：去掉 `--enable-lora`。

## 建议 quickly_check 信号

`--enable-lora` / `stop_reason: 151643` / `<|endoftext|>` / 单词复读 + reasoning parser 失效

# VLLM-ASC-13863: async scheduling + MTP 高并发下 accepted-token 计数被覆盖 → 复读/丢 token

> 源是结构化 GitHub issue 线程（open，triaged；无已合入修复），按 to-postmortem 优化②——只写指针，不重写。
> 由 issue-ingest 批次（外部 skill 能力迁移）产出，以 pending-investigation 收录进 `knowledge/inference/vllm-ascend/precision/`。

**源文档**：https://github.com/vllm-project/vllm-ascend/issues/13863
**参考 PR**：#12255（只降低发生率，未根治）
**框架**：vllm-ascend（推理侧，A3 2 卡 TP2）
**category**：precision
**investigation_quality**：medium（报告者受控压力复现 + 状态映射分析；无维护者确认、无合并修复）

## 现象（用户首帖）

Qwen3.5/Qwen3.6 系在 async scheduling、MTP、prefix caching 同时开启、高并发与 KV 压力下偶发复读、丢 token 或乱码。受控复现里应用 #12255 后仍有 2/512 前台输出不一致（KV 峰值 100%）；关闭 async scheduling 后 0/1024。

## 一句话根因

async `condense()` 在 `_prepare_inputs` 用 `prev_positions` 重映射之前改写了持久 `InputBatch` 行，新请求把上一轮的 accepted-token 计数覆盖成默认值 1；重映射读到 1，Mamba/GDN 状态拷贝偏移，于是重放或丢失固定 token。属软件状态映射缺陷。

## fix

workaround：关闭 async scheduling（实测 0/1024）。根治方案（issue 提出、未合入）：用独立的 accepted-token buffer 保存上一轮计数，async 事件完成后再按 `prev_positions` 重映射，最后写回 `InputBatch`。

## 建议 quickly_check 信号

`--async-scheduling` / `qwen3_5_mtp` / `accepted` / 高并发下复读或乱码、无报错

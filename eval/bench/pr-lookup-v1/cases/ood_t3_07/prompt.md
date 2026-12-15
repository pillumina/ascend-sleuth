# v0.32.0rc1 vs v0.34.0rc1 发布差异核验与回移可行性审计

生产环境目前大量业务锁在 `v0.32.0rc1` 与 `v0.34.0rc1`，但近期连续触发两起严重阻塞问题，需要精准定位截至 `2026-12-11T09:01:00Z` 的 `main` 分支修复 PR、确认两个 tag 是否均受影响，并评估把这两个修复回移（cherry-pick）到 `v0.32.0rc1` 分支的依赖与冲突风险：

## 问题 A：GLM-5.3-Flash + MTP 在大 `--max-num-batched-tokens` 下报 NPU GM 标量错误
- 现象：部署 **GLM-5.3-Flash** 混合注意力模型并开启 TP + MTP 复用，当 `--max-num-batched-tokens=6144` 时运行正常，但调大到 `16384` 或跑 `64K/1K` 长文压测时，`npu_kv_quant_sparse_flash_attention_vllm` 稳定触发 **NPU GM scalar fault (`errcode 264`)**，怀疑 `topk_indices_buffer` 的 TP padding 列存在未初始化脏数据。

## 问题 B：Batch-Job-Aware 调度器在空闲态永久饿死不接新请求
- 现象：启用 batch-job-aware scheduler 后，当配置的 KV reserve 预留配额覆盖了全部可用空闲 KV blocks 时，即使当前运行队列完全为空（0 running requests），调度器也拒绝准入首个批处理作业，导致整个实例永久卡死空转。

## 需回答的问题
1. 分别定位问题 A 与问题 B 的精确修复 PR（共 2 个 `repo#PR`）。
2. 核验 `v0.32.0rc1` 与 `v0.34.0rc1` 是否包含上述修复（`AFFECTED` / `PARTIAL` / `FIXED`）。
3. 基于源码 diff 评估将这两个修复回移到 `v0.32.0rc1` 的可行性与冲突点。

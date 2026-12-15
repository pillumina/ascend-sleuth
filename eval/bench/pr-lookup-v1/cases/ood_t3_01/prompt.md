# KV Pool + PP/MTP 与 PCP/DCP Preempt Offload 双故障值班止血

**Atlas A3 (910C)** 线上两套基于 `v0.30.0.post2` 的长上下文 KV Pool 服务同时出现故障，运维需要决定是“立即升级到 `v0.32.0rc1`”还是“先改配置规避”：

## 故障 1：GLM (78 层) + PP 非均匀切分 (`42,36`) + MTP + AscendStore KV Pool
- 现象：最后一级 PP stage（PP1，含 36 目标层 + 1 个 MTP cache 层，共 37 物理 KV 层）在向 KV Pool 写入最后一层时被底层 SDK 拒绝，报错 `BatchCopyWritePath -3102`，疑似按全局层数估算分配的 GVA 缓冲区小于实际物理拷贝偏移范围。

## 故障 2：MRv2 + PCP/DCP (`pcp > 1` / `dcp > 1`) + Preempt Offload
- 现象：开启抢占卸载（preempt offload）搭配 `PCP > 1` 或 `DCP > 1` 时，要么直接被前置校验拒绝，要么在 store/restore 时因为直接按原始组块大小映射而未考虑 DCP token 跨度导致块映射错位。

## 需回答的问题（截至 `2026-12-11T09:01:00Z`）
1. 分别定位故障 1 与故障 2 的精确修复 PR（共 2 个 `repo#PR`）。
2. 核验 `v0.30.0.post2` 与 `v0.32.0rc1` 对这两个问题的修复状态（`AFFECTED` / `PARTIAL` / `FIXED`），据此给出升级到 `v0.32.0rc1` 是否能一次解决两项故障的明确结论。

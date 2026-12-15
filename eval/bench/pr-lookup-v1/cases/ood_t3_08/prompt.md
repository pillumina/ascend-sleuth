# 310P MTP+PrefixCache 精度与静态 W8A8 MLAPO 乱码多版本升级决策

我们管理着跨越 `v0.26.0rc2`、`v0.27.1rc1`、`v0.30.0.post2` 三个镜像版本的异构集群，现网遇到两起静默精度故障，需要精准找出修复 PR 并给出跨 tag 修复边界矩阵，决定哪些集群只需升到 `v0.27.1rc1`、哪些必须升到 `v0.30.0.post2`：

## 故障 1（Atlas 300I Duo / 310P）：MTP + Prefix Caching + Async Scheduling 精度异常
- 现象：310P 上开启 MTP 投机推理叠加 Prefix Cache 与异步调度（async scheduling）时，batch 压缩/重排过程中 accepted tokens 同步错乱导致生成精度异常。

## 故障 2（Atlas A3）：Kimi K2.6 混合量化（MoE W4A8_DYNAMIC + Attention 静态 W8A8）+ MLAPO 输出乱码
- 现象：双机 PD 部署 Kimi K2.6 W4A8，ModelSlim 导出的静态 W8A8 Attention checkpoint 中只存了 `deq_scale` 和 `input_scale`、**未显式存 `weight_scale`**；普通量化 matmul 能正常消费 `deq_scale`，但开启 MLAPO（`VLLM_ASCEND_ENABLE_MLAPO=1`）后读到了未初始化的 `weight_scale`，直接输出乱码。

## 需回答的问题（截至 `2026-12-11T09:01:00Z`）
1. 分别定位故障 1 与故障 2 的精确修复 PR（共 2 个 `repo#PR`）。
2. 精确核验 `v0.26.0rc2`、`v0.27.1rc1`、`v0.30.0.post2` 三个 tag 的覆盖状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

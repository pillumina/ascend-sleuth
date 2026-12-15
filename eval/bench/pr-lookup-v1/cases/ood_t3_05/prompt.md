# Ascend 950 (A5) 开启 VLLM_BATCH_INVARIANT=1 仍出现批次数值漂移止血

我们在 **Ascend 950 (A5)** 上为金融合规与 RL 采样一致性场景开启了 `export VLLM_BATCH_INVARIANT=1`，分别测试了 `v0.32.0rc1` 与 `v0.34.0rc1` 两个镜像。结果在 `v0.32.0rc1` 上发现：**同一个 prompt 在 `batch_size=1` 与 `batch_size=16` 下输出的 logprobs / token 依然存在批次相关性数值漂移**，并没有真正保证 batch invariance！

## 现场配置
- **硬件与候选镜像**：Ascend 950 (A5)，`v0.32.0rc1` / `v0.34.0rc1`
- **启动脚本**：
  ```bash
  export VLLM_BATCH_INVARIANT=1
  vllm serve /models/Qwen3-32B     --tensor-parallel-size 4     --max-model-len 16384
  ```

## 需回答的问题（截至 `2026-12-11T09:01:00Z`）
1. 定位修复 A5 上 `VLLM_BATCH_INVARIANT=1` 仍发生数值漂移（RMSNorm residual 路径绕过门控直接走了不支持 batch invariance 的融合自定义算子）的精确 PR（`repo#PR`）。
2. 逐一核验 `v0.32.0rc1` 与 `v0.34.0rc1` 是否受影响（`AFFECTED` / `FIXED`），确认直接升级到 `v0.34.0rc1` 是否可彻底止血。

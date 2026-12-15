# 上线前配置主动体检（零报错日志）

我们正在 **Atlas 800I A3 (910C)** 上准备部署 **DeepSeek-V4.1 W8A8** 的 PD 分离 Decode 节点，为了降低 Decode 阶段的 MLP 通信延迟，准备在 `vllm-ascend` 中开启细粒度 Dense MLP TP（`mlp_tensor_parallel_size=2`），常规 `--tensor-parallel-size` 保持为 `1`，结合 DP + EP 部署，候选镜像为 `v0.30.0.post2` 与 `v0.34.0rc1`。目前尚未上流量，也没有任何报错日志，请做上线前排雷审计。

## 部署配置
- **硬件与镜像**：Atlas A3 (16 卡 Decode 实例)，`v0.30.0.post2` / `v0.34.0rc1`
- **启动脚本**：
  ```bash
  export VLLM_USE_V2_MODEL_RUNNER=1
  vllm serve /models/DeepSeek-V4.1-W8A8     --tensor-parallel-size 1     --data-parallel-size 16     --enable-expert-parallel     --quantization ascend     --kv-transfer-config '{"kv_connector":"MooncakeConnectorV1","kv_role":"kv_consumer"}'     --additional-config '{"finegrained_tp_config":{"mlp_tensor_parallel_size":2}}'     --max-model-len 65536
  ```

## 需回答的问题
1. 该配置在截至 `2026-12-11T09:01:00Z` 的历史提交中是否存在已知隐患（特别是涉及共享专家 W8A8 融合计算与细粒度 MLP TP 的耦合问题）？给出精确修复 PR（`repo#PR`）。
2. `v0.30.0.post2` 与 `v0.34.0rc1` 两个版本是否受影响（`AFFECTED` / `FIXED`）？
3. 在不升级镜像的前提下，如何通过启动参数规避该风险？

# Ascend 950 (A5) MXFP8 O-Proj TP + MRv2 DSACP 上线前配置体检

我们准备在 **Ascend 950 (A5)** 集群部署 **DeepSeek-V4-Flash W8A8-MXFP8** 模型的 PD 分离服务：Prefill 侧启用 **MRv2 + DSA Context Parallel (DSACP)**，Decode 侧使用普通 `TP=1` 搭配细粒度 **O-Proj TP (`oproj_tensor_parallel_size=8`)** 跑 MXFP8 量化投影。候选基线镜像为老的 `v0.29.0.rc1` 与当前稳定版 `v0.30.0.post2`，请做上线前排雷审计。

## 部署配置
- **硬件与候选镜像**：Ascend 950 (A5)，`v0.29.0.rc1` / `v0.30.0.post2`
- **Decode 侧启动脚本节选**：
  ```bash
  export VLLM_USE_V2_MODEL_RUNNER=1
  vllm serve /models/DeepSeek-V4-Flash-MXFP8     --tensor-parallel-size 1     --data-parallel-size 8     --enable-expert-parallel     --quantization ascend     --additional-config '{"oproj_tensor_parallel_size":8,"enable_dsa_cp":true}'
  ```

## 需回答的问题（截至 `2026-12-11T09:01:00Z`）
1. 该 A5 MXFP8 O-Proj TP + MRv2 DSACP 组合是否存在已知启动/推理缺陷？给出精确修复 PR（`repo#PR`）。
2. 逐一核验 `v0.29.0.rc1` 与 `v0.30.0.post2` 是否受影响（`AFFECTED` / `FIXED`）。

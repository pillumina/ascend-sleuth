# 上线前配置主动体检（双配置对比，零报错日志）

我们计划本周在 **Atlas 800I A3 (910C)** 集群上线两组 W8A8 MoE 推理服务，候选镜像为 `quay.io/ascend/vllm-ascend:v0.30.0.post2` 与 `quay.io/ascend/vllm-ascend:v0.34.0rc1`（均内置匹配 CANN 与 torch_npu）。请帮我们在上线前做 **PR 级配置排雷体检**：逐一判断 Config A 与 Config B 在上述两个镜像 tag 下是否会命中已合入（截至 `2026-12-11T09:01:00Z`）的已知 bugfix PR，并明确区分哪一组会踩雷、哪一组为安全对照。

## Config A（待上线服务 A：GLM-4.6V W8A8 TP8）
- **硬件与镜像**：Atlas A3 (8 卡)，`v0.30.0.post2` / `v0.34.0rc1`
- **模型 `config.json` 关键字段**：
  ```json
  {
    "model_type": "glm4v_moe",
    "moe_intermediate_size": 1408,
    "n_shared_experts": 1,
    "n_routed_experts": 128
  }
  ```
- **启动命令**：
  ```bash
  vllm serve /models/GLM-4.6V-W8A8     --tensor-parallel-size 8     --enable-expert-parallel     --quantization ascend     --max-model-len 32768     --gpu-memory-utilization 0.90
  ```

## Config B（安全对照服务 B：DeepSeek-V3 W8A8 TP8）
- **硬件与镜像**：Atlas A3 (8 卡)，`v0.30.0.post2` / `v0.34.0rc1`
- **模型 `config.json` 关键字段**：
  ```json
  {
    "model_type": "deepseek_v3",
    "moe_intermediate_size": 2048,
    "n_shared_experts": 1,
    "n_routed_experts": 256
  }
  ```
- **启动命令**：
  ```bash
  vllm serve /models/DeepSeek-V3-W8A8     --tensor-parallel-size 8     --enable-expert-parallel     --quantization ascend     --max-model-len 32768     --gpu-memory-utilization 0.90
  ```

## 需回答的问题
1. Config A 与 Config B 各自是否命中已知缺陷？如果命中，给出精确修复 PR（`repo#PR`）与触发根因。
2. `v0.30.0.post2` 与 `v0.34.0rc1` 是否已包含对应修复（`AFFECTED` / `FIXED`）？
3. 明确判定 Config B（对照臂）是否存在同类问题（`SAFE` / `AFFECTED`），以及 Config A 在不换镜像时的可行规避方案（如调整并行度）。

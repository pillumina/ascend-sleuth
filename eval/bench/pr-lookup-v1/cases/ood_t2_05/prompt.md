# Ascend 950 (A5) W4A8-MXFP4 MoE 成对配置体检（含安全对照组）

我们在 **Ascend 950 (A5)** 集群准备上线两套 **W4A8-MXFP4 动态量化 MoE** 模型，均采用 `TP=8` 切分，MX 量化分组大小均为 `group_size=32`，候选镜像为 `v0.32.0rc1` 与 `v0.34.0rc1`。请对 Config A 与 Config B 逐一做上线前排雷审计，并明确指出哪组安全、哪组在哪个镜像版本上会触发权重加载/重排崩溃。

## Config A（自定义 MoE 模型 A：`moe_intermediate_size=2304`）
- **硬件与镜像**：Ascend 950 (A5)，`v0.32.0rc1` / `v0.34.0rc1`
- **关键量化与结构参数**：
  ```json
  {
    "moe_intermediate_size": 2304,
    "quantization": "w4a8_mxfp4_dynamic",
    "group_size": 32
  }
  ```
- **启动命令**：
  ```bash
  vllm serve /models/Custom-MoE-A-W4A8-MXFP4     --tensor-parallel-size 8     --quantization ascend     --max-model-len 32768
  ```

## Config B（对照 MoE 模型 B：`moe_intermediate_size=2048`）
- **硬件与镜像**：Ascend 950 (A5)，`v0.32.0rc1` / `v0.34.0rc1`
- **关键量化与结构参数**：
  ```json
  {
    "moe_intermediate_size": 2048,
    "quantization": "w4a8_mxfp4_dynamic",
    "group_size": 32
  }
  ```
- **启动命令**：
  ```bash
  vllm serve /models/Custom-MoE-B-W4A8-MXFP4     --tensor-parallel-size 8     --quantization ascend     --max-model-len 32768
  ```

## 需回答的问题（截至 `2026-12-11T09:01:00Z`）
1. Config A 与 Config B 各自是否存在已知 `w2_weight_scale` / MX 分组重排缺陷？给出精确修复 PR（`repo#PR`）与数学触发条件。
2. 逐一核验 `v0.32.0rc1` 与 `v0.34.0rc1` 对该问题的修复状态（`AFFECTED` / `FIXED`），并明确判定 Config B 对照臂为 `SAFE` 或 `AFFECTED`。

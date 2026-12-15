# Hybrid / GDN 混合架构 + MRv2 + DP + MTP + 结构化输出上线前双雷体检

我们计划在 **Atlas A3 (910C)** 上线 **Hybrid/GDN 混合注意力模型**（线性注意力 GDN + 全注意力混合架构），开启 `VLLM_USE_V2_MODEL_RUNNER=1`、`DP=2 + EP`、`PIECEWISE` ACLGraph 捕获、**MTP 投机推理（`num_speculative_tokens=3`）**，并且线上 API 对外放开 **JSON Schema 结构化输出（Guided Decoding / Grammar）**。候选镜像横跨 `v0.30.0.post2`、`v0.32.0rc1`、`v0.34.0rc1` 三个版本，请做上线前 PR 级排雷审计。

## 部署配置
- **硬件与候选镜像**：Atlas A3，`v0.30.0.post2` / `v0.32.0rc1` / `v0.34.0rc1`
- **启动脚本**：
  ```bash
  export VLLM_USE_V2_MODEL_RUNNER=1
  vllm serve /models/Qwen3-Next-Hybrid-GDN     --data-parallel-size 2     --tensor-parallel-size 4     --enable-expert-parallel     --compilation-config '{"cudagraph_mode":"PIECEWISE","cudagraph_capture_sizes":[1,4,8,12]}'     --speculative-config '{"method":"mtp","num_speculative_tokens":3}'     --max-model-len 32768
  ```
- **典型线上请求特征**：包含到达上下文边界的短/长混合请求，以及带有 `response_format={"type":"json_schema",...}` 的结构化输出请求（语法约束可能在某一步裁剪掉全部 MTP draft tokens）。

## 需回答的问题（截至 `2026-12-11T09:01:00Z`）
1. 识别该配置在“PIECEWISE DP+MTP dummy padding 同步”与“结构化输出语法裁剪全部 MTP 草稿后的 GDN 状态选择”两条路径上潜伏的已知缺陷，给出精确修复 PR（共 2 个 `repo#PR`）。
2. 逐一核验 `v0.30.0.post2`、`v0.32.0rc1`、`v0.34.0rc1` 三个版本各自的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

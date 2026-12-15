# Ascend 950 (A5) 多模态 + DSpark 部署前配置体检

我们计划在 **Ascend 950DT (A5)** 上使用 `quay.io/ascend/vllm-ascend:v0.34.0rc1`（容器内 `transformers==5.19.0`）部署 **MiniMax-M3.1-Flash** 多模态模型并开启 DSpark 投机推理。上线前压测发现服务虽然能正常拉起且结果正确，但 Attention 后端疑似**静默退回到了 FIA**，且 Decode 阶段依然存在 CPU 序列长度同步开销，没有走上 A5 原生 CANN FlashAttn 路径。

## 部署配置与模型元信息
- **硬件与软件**：Ascend 950DT (A5)，`v0.34.0rc1`，`transformers==5.19.0`
- **模型 `config.json` 关键字段**：
  ```json
  {
    "model_type": "minimax_m3_vl",
    "text_config": {
      "model_type": "minimax_m3_vl_text",
      "architectures": ["MiniMaxM3ForCausalLM"]
    }
  }
  ```
- **启动脚本**：
  ```bash
  export VLLM_USE_V2_MODEL_RUNNER=1
  vllm serve /models/MiniMax-M3.1-Flash-VL     --tensor-parallel-size 8     --speculative-config '{"method":"dspark","model":"/models/MiniMax-M3.1-Flash-DSpark","num_speculative_tokens":3}'     --max-model-len 65536
  ```

## 需回答的问题
1. 截至 `2026-12-11T09:01:00Z`，是否已有对应修复 PR 解决该 A5 + `transformers 5.19` 下 MiniMax 多模态文本子配置识别缺失的问题？给出精确 `repo#PR`。
2. `v0.34.0rc1` 是否已包含该修复（`AFFECTED` / `FIXED`）？
3. 说明为何 `transformers 5.19` 会触发该行为差异，以及临时绕行时需要注意的坑（例如直接改 `config.json` 或 `--hf-overrides` 的实际生效边界）。

# 上线前长跑稀疏 KV Offload 配置体检（零报错日志）

我们计划在 **Atlas A3 (910C)** 上开启 **MRv2 + 稀疏注意力 KV Offload（Sparse KV Offload）+ MTP** 承接 7×24 小时高吞吐线上流量（单日千万级短/长随机 `request_id` 请求），候选镜像为 `v0.30.0.post2`、`v0.32.0rc1`、`v0.34.0rc1`。此前短时冒烟测试全部正常，没有报错日志，但架构评审担心长跑场景下常驻缓存（resident cache）的请求归属标识在跨请求复用时是否存在静默碰撞污染风险。

## 部署配置
- **硬件与候选镜像**：Atlas A3，`v0.30.0.post2` / `v0.32.0rc1` / `v0.34.0rc1`
- **启动脚本**：
  ```bash
  export VLLM_USE_V2_MODEL_RUNNER=1
  vllm serve /models/DeepSeek-V4.1-Flash-W8A8     --tensor-parallel-size 8     --enable-prefix-caching     --speculative-config '{"method":"mtp","num_speculative_tokens":2}'     --additional-config '{"sparse_kv_offload_config":{"enable":true}}'     --max-model-len 131072
  ```

## 需回答的问题（截至 `2026-12-11T09:01:00Z`）
1. 该 Sparse KV Offload 长跑配置是否存在已知跨请求缓存归属冲突/污染缺陷？给出精确修复 PR（`repo#PR`）与根因。
2. 逐一核验 `v0.30.0.post2`、`v0.32.0rc1`、`v0.34.0rc1` 是否已包含该修复（`AFFECTED` / `FIXED`）。

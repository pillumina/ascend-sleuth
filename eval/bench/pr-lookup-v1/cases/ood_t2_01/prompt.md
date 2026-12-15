# 上线前异构 PD 配置主动体检（零报错日志）

我们计划在 **Atlas A3 (910C)** 上线一套**异构 PD 分离**服务：Prefill 节点采用 `PP=2, TP=4`（高吞吐切分），Decode 节点采用 `PP=1, TP=8`（低延迟切分），P 与 D 两侧的 **KV-head 切分方式不一致**，通过 `MooncakeConnector` 传输 KV Cache，同时模型包含多层 KV 与单张量索引缓存（或 MTP draft cache）。目前准备在 `v0.30.0.post2`、`v0.32.0rc1`、`v0.34.0rc1` 三个镜像中择一上线，尚未跑真实流量，请做上线前 PR 级排雷体检。

## 部署配置
- **硬件与候选镜像**：Atlas A3，`v0.30.0.post2` / `v0.32.0rc1` / `v0.34.0rc1`
- **Prefill 节点启动命令**：
  ```bash
  vllm serve /models/DeepSeek-V4-Flash-W8A8     --pipeline-parallel-size 2     --tensor-parallel-size 4     --kv-transfer-config '{"kv_connector":"MooncakeConnectorV1","kv_role":"kv_producer"}'     --speculative-config '{"method":"mtp","num_speculative_tokens":1}'
  ```
- **Decode 节点启动命令**：
  ```bash
  vllm serve /models/DeepSeek-V4-Flash-W8A8     --pipeline-parallel-size 1     --tensor-parallel-size 8     --kv-transfer-config '{"kv_connector":"MooncakeConnectorV1","kv_role":"kv_consumer"}'     --speculative-config '{"method":"mtp","num_speculative_tokens":1}'
  ```

## 需回答的问题（截至 `2026-12-11T09:01:00Z`）
1. 该异构 P/D + PP 切分配置在接收端 KV reformat / group 选择路径是否存在已知缺陷？给出精确修复 PR（`repo#PR`）。
2. 逐一核验 `v0.30.0.post2`、`v0.32.0rc1`、`v0.34.0rc1` 三个镜像 tag 是否受影响（`AFFECTED` / `FIXED`）。

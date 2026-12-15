# 多机 Headless DP Worker + 动态 EPLB 上线前体检（零报错日志）

我们计划在 **Atlas A2/A3** 双机 16 卡上使用 vLLM 原生多机 DP 模式部署 MoE 大模型：主节点运行 API server + DP 0..7，从节点以 **`--headless`** 模式拉起 DP 8..15，并且为了解决长尾专家负载倾斜，开启了**动态 EPLB（`--enable-eplb`）**。候选镜像为 `v0.30.0.post2` 与 `v0.32.0rc1`，尚未上机验证，请做上线前排雷体检。

## 从节点启动脚本
- **硬件与候选镜像**：Atlas A2 / A3 双机 16 卡，`v0.30.0.post2` / `v0.32.0rc1`
- **从节点启动命令**：
  ```bash
  vllm serve /models/DeepSeek-V3-W8A8     --headless     --data-parallel-size 16     --data-parallel-size-local 8     --data-parallel-start-rank 8     --data-parallel-address <HEAD_NODE_IP>     --data-parallel-rpc-port 13345     --enable-expert-parallel     --enable-eplb     --quantization ascend
  ```

## 需回答的问题（截至 `2026-12-11T09:01:00Z`）
1. `--headless` 多机从节点搭配动态 EPLB 是否会命中已知启动崩溃（如 daemon 子进程限制）？给出精确修复 PR（`repo#PR`）。
2. 逐一核验 `v0.30.0.post2` 与 `v0.32.0rc1` 是否已包含该修复（`AFFECTED` / `FIXED`）。

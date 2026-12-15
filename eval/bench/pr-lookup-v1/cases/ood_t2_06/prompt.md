# 多 LoRA + Ascend Recompute 调度器长跑双雷体检（零报错日志）

我们计划在 **Atlas A2/A3** 集群上使用多租户 **LoRA** 推理服务，同时开启 Ascend 自定义调度器（Recompute / DyntraLB scheduler）并启用动态 LoRA 适配器挂载（`--enable-lora --max-loras 4`），集群还会周期性触发 Worker/Engine 生命周期重建与多适配器高并发轮换（存在部分 running 请求因等待流水线输出或编码器预算在当前步被跳过）。候选镜像为 `v0.30.0.post2` 与 `v0.34.0rc1`，请在上线前做全面 PR 级排雷体检。

## 部署配置
- **硬件与候选镜像**：Atlas A2 / A3，`v0.30.0.post2` / `v0.34.0rc1`
- **启动脚本**：
  ```bash
  vllm serve /models/Qwen2.5-72B-Instruct     --tensor-parallel-size 4     --enable-lora     --max-loras 4     --max-lora-rank 64     --additional-config '{"recompute_scheduler_enable":true}'     --max-model-len 32768
  ```

## 需回答的问题（截至 `2026-12-11T09:01:00Z`）
1. 排查该“多 LoRA + 自定义 Ascend 调度器 + 反复重建/高并发多适配器”场景下潜伏的**全部已知缺陷**（涵盖长跑 HBM/Host 内存泄漏与 `max_loras` 准入超限崩溃两类问题），给出精确修复 PR（共 2 个 `repo#PR`）。
2. 逐一核验 `v0.30.0.post2` 与 `v0.34.0rc1` 的修复覆盖状态（`AFFECTED` / `PARTIAL` / `FIXED`），并明确指出升到 `v0.34.0rc1` 后是否仍有未修隐患。

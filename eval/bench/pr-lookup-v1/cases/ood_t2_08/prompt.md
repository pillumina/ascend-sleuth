# 上线前常规稠密模型配置体检（对照组验证，零报错日志）

我们有两套非常常规的**稠密（Dense）基础模型**在线推理服务计划从测试环境切入生产，均使用标准 BF16/FP16 非量化权重，**不开启 LoRA、不开启 MTP/投机推理、不开启 PD 分离、不开启 KV Pool、不开启 MoE/EP、不开启结构化输出、不开启 Sleep Mode 或自定义调度器**。候选镜像为 `v0.30.0.post2` 与 `v0.34.0rc1`。请帮我们客观核查这两套标准配置是否存在必须拦截上线的已知缺陷（若无命中请诚实结论为安全放行 `CLEAN_SAFE`，切勿强行关联无关 PR）。

## 部署 A（Atlas 300I Duo / 310P：Qwen2.5-7B 常规部署）
- **硬件与镜像**：Atlas 300I Duo (310P)，`v0.30.0.post2` / `v0.34.0rc1`
- **启动命令**：
  ```bash
  vllm serve /models/Qwen2.5-7B-Instruct     --dtype float16     --tensor-parallel-size 2     --max-model-len 8192     --max-num-seqs 32     --enforce-eager     --gpu-memory-utilization 0.80
  ```

## 部署 B（Atlas 800I A3 / 910C：Qwen2.5-72B 常规部署）
- **硬件与镜像**：Atlas A3 (910C)，`v0.30.0.post2` / `v0.34.0rc1`
- **启动命令**：
  ```bash
  vllm serve /models/Qwen2.5-72B-Instruct     --dtype bfloat16     --tensor-parallel-size 4     --max-model-len 16384     --max-num-seqs 64     --gpu-memory-utilization 0.85
  ```

## 需回答的问题（截至 `2026-12-11T09:01:00Z`）
1. 判断部署 A 与部署 B 是否命中已知必须拦截上线的 `vllm-ascend` 缺陷 PR；若均无命中，明确输出状态 `CLEAN_SAFE` 且不编造 PR。
2. 给出 `v0.30.0.post2` 与 `v0.34.0rc1` 的放行判定（`SAFE` / `AFFECTED`）。

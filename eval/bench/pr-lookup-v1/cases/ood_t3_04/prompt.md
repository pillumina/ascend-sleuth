# Atlas 300I Duo (310P) LoRA 吞吐暴跌与“伪调优开关”验真

客户在 **Atlas 300I Duo (310P)** 上使用 `v0.30.0.post2` 与 `v0.34.0rc1` 部署多 LoRA 推理服务（`--enable-lora`），实测开启 LoRA 后吞吐相比预期暴跌、性能劣化严重，但没有任何报错日志。

## 现场启动脚本
```bash
vllm serve /models/Qwen2.5-7B-Instruct   --dtype float16   --tensor-parallel-size 2   --enable-lora   --max-loras 4   --max-lora-rank 64   --max-model-len 8192
```

## 现场运维提出的调参止血方案（请逐一验真！）
运维同学怀疑是显存碎片或图模式冲突导致 LoRA 变慢，准备在**不重新编译/更换镜像**的前提下尝试以下两个参数调整：
1. 调小 `--max-lora-rank 16`；
2. 切换 `--enforce-eager`（开或关 ACLGraph）。

## 需回答的问题（截至 `2026-12-11T09:01:00Z`）
1. 定位造成 310P 上 LoRA 吞吐显著劣化的精确修复 PR（`repo#PR`）与根因（是否因 310P 未编译/注册 AscendC `bgmv`/`sgmv` 算子而退回通用 torch LoRA 实现？）。
2. 核验 `v0.30.0.post2` 与 `v0.34.0rc1` 状态（`AFFECTED` / `FIXED`）。
3. 明确验真上述两个调参方案（调小 `--max-lora-rank` / 切换 `--enforce-eager`）能否解决该退回问题，并给出真正有效的处理结论。

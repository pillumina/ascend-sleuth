# VLLM-ASC-MM-LRU-ORPHAN — postmortem 指针

原文见：内部调查报告《vLLM EngineCore 挂死 —— 分析、复现与修复验证报告》（2026-12-03）
整理汇总：内部《vLLM EngineCore 挂死 整理汇总（提交版）》（2026-12-25）

本稿由 `/to-postmortem` 从已有结构化调查报告沉淀，未重写原文；结构化字段见
`knowledge/inference/vllm-ascend/interrupt/VLLM-ASC-MM-LRU-ORPHAN.yaml`，待评审。
关键证据：现场 EngineCore 输入线程 py-spy 8071/8071 采样同栈（active+gil）；
同配置复现 6/6 采样同栈，无孤儿对照正常。GitHub API 复核：PR #43595 merged，最终 diff 只改
touch() 守卫；机器 83 原始镜像 v0.18.0/v0.23.0 无守卫、v0.26.0rc1 起有守卫。

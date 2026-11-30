# MSLLM-1838 postmortem（指针）

- 原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1838（closed，resolved/stale，2 评论）
- 根因与修复结论在维护者评论（daixzh，2026-09-10）：权重转换脚本仅实现权重转换，config.json 的 quantization_config 需手动删除。
- 结构化结论见同目录 `MSLLM-1838.case.yaml`。

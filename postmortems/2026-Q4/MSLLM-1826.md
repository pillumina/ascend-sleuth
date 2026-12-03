# MSLLM-1826 postmortem（指针）

- 原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1826（closed，resolved/stale，2 评论）
- 结论在维护者评论（daixzh，2026-09-07）：convert_ckpt.py 不在 transformer>=5 中使用，requirements 特意限制便于下架；已完成下架，权重转换全部采用 convert_ckpt_v2.py。
- 结构化结论见同目录 `MSLLM-1826.case.yaml`。

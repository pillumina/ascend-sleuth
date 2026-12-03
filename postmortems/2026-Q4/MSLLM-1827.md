# MSLLM-1827 postmortem（指针）

- 原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1827（closed，resolved/stale，2 评论）
- 根因与修复结论在维护者评论（qyzqyz，2026-09-04）：「此处代码确实被错误的修改了」，给出 convert_mg2hf.py 的回退实现（优先 num_query_groups）。
- 无关联 fix PR，升格档位为 upstream-maintainer-confirmed。
- 结构化结论见同目录 `MSLLM-1827.case.yaml`。

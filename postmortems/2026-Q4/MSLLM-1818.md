# MSLLM-1818 postmortem（指针）

- 原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1818（closed，resolved/stale，2 评论）
- 修复：PR #4993（https://gitcode.com/Ascend/MindSpeed-LLM/pull/4993）已合入 master；已核对 PR 变更（2 文件，+18/-8）与 issue 所述修复位一致：npu_sparse_mla_with_indexer_loss.py（issue 原文写 npu_sparse_flash_mla_with_indexer_loss.py 的 loss_coeff 缩放）与 dsa_indexer.py（统一 loss scale）。
- 维护者 wxy1105（2026-08-31）确认关联 PR 已合入并关单。
- 结构化结论见同目录 `MSLLM-1818.case.yaml`。

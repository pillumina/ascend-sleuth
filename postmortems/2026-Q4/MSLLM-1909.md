# MSLLM-1909 postmortem（指针）

- 原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1909（closed，resolved，Milestone MindSpeed 26.3.0，2 评论）
- 结论在 issue 正文（作者 guoywang，2026-09-29）：TFT rollback 补记训练日志时各 rank 按本地 `args.iteration` 与 loss 缓存独立判定——各 rank 停点不同则 collective 路径不一致；输出 rank 已打印 loss 但未更新 `args.iteration` 时重复补记该步。
- 预期行为（已按此修复）：由实际输出训练日志的 rank 对该步是否补记作一次判定并同步给所有 rank；正常打印或补记调用完成后才标记该步；输出 rank 无 loss 缓存时全 rank 一致跳过；极端中断时允许重复打印。
- 修复 PR 已核对变更文件并合入（2026-09-30）：
  - !5120（base master，https://gitcode.com/Ascend/MindSpeed-LLM/merge_requests/5120）：`mindspeed_llm/core/high_availability/tft_optimizer_data_repair.py`、`mindspeed_llm/core/high_availability/tft_rollback.py`、`mindspeed_llm/training/training.py`
  - !5119（base 26.2.0，https://gitcode.com/Ascend/MindSpeed-LLM/merge_requests/5119），同主题
- 结构化结论见同目录 `MSLLM-1909.case.yaml`。

# MSLLM-1911 postmortem（指针）

- 原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1911（closed，resolved，Milestone MindSpeed 26.3.0，2 评论）
- 结论在 issue 正文（作者 guoywang，2026-09-30）：TFT 回滚恢复重建 DataLoader 与数据迭代器，多进程加载（num_workers=2）下约十余次运行出现一次 worker 异常退出；`--num-workers 0` 未复现，worker 首个故障原因未确认（`gc.collect()` 只是检测位置）。
- 修复方案：仅在开启高可用时给标准 map-style DataLoader 启用 `persistent_workers`，回滚时重置 `single`/`cyclic` 采样器并复用现有 worker；保留通用预热逻辑与不适合复用的回退路径。作者声明是否完全消除原始异常需 NPU/TFT 场景验证。
- 修复 PR 已核对变更文件并合入（2026-09-30）：
  - !5126（base 26.2.0，https://gitcode.com/Ascend/MindSpeed-LLM/merge_requests/5126）：`mindspeed_llm/core/high_availability/tft_rollback.py`、`mindspeed_llm/features_manager/high_availability/high_availability.py`、`mindspeed_llm/tasks/high_availability/dataloader_patch.py`
  - !5125（master，https://gitcode.com/Ascend/MindSpeed-LLM/merge_requests/5125），同主题
- 结构化结论见同目录 `MSLLM-1911.case.yaml`。

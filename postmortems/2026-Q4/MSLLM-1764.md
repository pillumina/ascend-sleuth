# MSLLM-1764 —— schedules.py torch.autocast("cuda") 硬编码导致 NPU 混合精度不生效

原帖见：<https://gitcode.com/Ascend/MindSpeed-LLM/issues/1764>

- 状态：closed（2026-08-13 维护者答复不提供解决方案后关闭，标签 bug/resolved，无修复 MR）。
- 复核：2026-11-30 取 master@3a037acaf045 的 `mindspeed_llm/core/pipeline_parallel/schedules.py`，`global_aux_loss_forward_step` 内 `torch.autocast("cuda", ...)` 仍在（171 行），issue 所述代码位与现网一致。
- 证据缺口：报告者未给实测精度对照数据，autocast 在 NPU 不生效的行为来自机理分析；草稿 verification 记 `investigation`，升格需补实测或 owner 双签。
- 草稿：`MSLLM-1764.case.yaml`（同目录）。

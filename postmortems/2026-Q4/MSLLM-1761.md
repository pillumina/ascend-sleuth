# MSLLM-1761 —— clip_grads.py device='cuda' 硬编码导致 NPU 弹性训练梯度裁剪中断

原帖见：<https://gitcode.com/Ascend/MindSpeed-LLM/issues/1761>

- 状态：closed（2026-08-13 维护者答复不提供解决方案后关闭，标签 bug/resolved，无修复 MR）。
- 复核：2026-11-30 取 master@3a037acaf045 的 `mindspeed_llm/core/optimizer/clip_grads.py`，`get_grad_norm_fp32_scale_in_running` 内 `device='cuda'` 硬编码仍在，issue 所述代码位与现网一致。
- 证据缺口：报告者未给完整复现日志，报错形态来自 issue 文字；草稿 verification 记 `investigation`，升格需补现场复现或 owner 双签。
- 草稿：`MSLLM-1761.case.yaml`（同目录）。

# MSLLM-1837 postmortem（指针）

- 原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1837（closed，resolved，3 评论）
- 结论：issue 正文即完整定位——推理 prompt 传 NPU LongTensor，`_encode_no_template` 对一维/二维 Tensor 直接调 `.numpy()`，NPU 张量报 `TypeError: can't convert npu:0 device type tensor to numpy`。验证环境 master fffc206f、Ascend 910B3、PyTorch 2.9.0 + torch_npu。
- 修复 MR !5026（https://gitcode.com/Ascend/MindSpeed-LLM/merge_requests/5026）：`mindspeed_llm/inference/text_generation/tokenization.py` 一维/二维分支改 `.cpu().tolist()`，另增 `tests/pipeline/ut/inference/test_tokenization.py` 回归（CPU/NPU × 一维/批量 × 连续/非连续）。修复前 4 failed / 4 passed，修复后 8 passed。
- 注意：该 MR 截至 2026-11-30 仍为 open 未合入；issue 被维护者按流程关闭。升格前需复核 MR 状态。
- 结构化结论见同目录 `MSLLM-1837.case.yaml`。

# MSLLM-1769 —— DeepSeek-V4-Flash LoRA 全重计算下 PP0 分片 B 矩阵梯度恒为 0

原文见：<https://gitcode.com/Ascend/MindSpeed-LLM/issues/1769>（closed，resolved）；
根因与修复见 PR !4921 描述：<https://gitcode.com/Ascend/MindSpeed-LLM/merge_requests/4921>（merged，2026-08-14）。

要点：

- 症状：PP2 TP1 EP8、recompute-granularity=full + recompute-method=uniform 下，PP0 分片 LoRA B 矩阵梯度全为 0；PP1 正常。
- 根因：embedding 冻结后输出 requires_grad=False，LoRA 输出钩子的注册条件限定 `recompute_method == 'block'`，uniform 下未注册，PP0 的 LoRA 分支不进计算图；PP1 因 pipeline 通信张量自带 requires_grad=True 不受影响。
- 修复：PR !4921 把注册条件放宽为 `recompute_granularity == 'full'`（mindspeed_llm/training/training.py），已合入 master；26.1.0 由 !4936/!4937 回补。

待核：linear_o_down_proj 层 A/B 不更新是独立缺陷，归 issue #1772 / PR !4922，未并入本条。

# MSLLM-1401 postmortem

原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1401（含维护者两轮评论）。

要点：DualPipeV 与 `--moe-expert-capacity-factor` 同开在 `fused_moe_permute.py:50` 校验阶段报 AssertionError。维护者（HANHU1CHEN）确认互斥是预期约束，不是 bug：capacity 改变 permute 输入 shape，融合 permute 算子无法保证正确性；DualPipeV 强依赖 `--moe-permute-fusion` 做 overlap，故间接冲突。修复方向是配置层换 aux_loss 负载均衡；报错信息优化与解耦降级仅被"认可/纳入考虑"，无 fix PR，勿记成既定修复。

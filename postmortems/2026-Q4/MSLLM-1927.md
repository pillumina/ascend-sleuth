# 原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1927

根因与修复的完整表述在 PR !5151 描述与 diff 里（已 merged 合入 master；diff 核对命中 issue 所述两处代码位：`apply_quantization_modules` 的 4 条件 `_recompute_aware` 注入替换强制 `mode='all'`，`QuantizeConfig.get_key_dtype` 去掉 `recipe()` 调用括号）。

- 结构化 case 草稿：`postmortems/inbox/MSLLM-1927.case.yaml`（draft；verification: upstream-fix-merged，fix_type: code-patch）。

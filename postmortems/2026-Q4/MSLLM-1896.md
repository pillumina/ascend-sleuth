# MSLLM-1896 —— IndexerLossAutoScaler.set_loss_scale_from_batch_stats 对 num_items_in_batch=0 无除零保护，报 ZeroDivisionError；MR !5088 改真值判断回退 1/gradient_accumulation_steps

原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1896（closed，resolved 标签；正文仅一行症状，1 条评论为机器人模板；结论在修复 MR !5088，报告者即修复作者）。

## 结构化结论

- 对应 case 草稿：MSLLM-1896.case.yaml（同目录，status: draft）。
- 来源形态：GitCode 上游 issue 且修复 MR 已合入 master（!5088，merge commit 40c9671920cc，2026-09-23），verification 取 upstream-fix-merged。
- 预分诊：new_pattern（对照 knowledge/_index/training__mindspeed-llm.list，候选 MSLLM-1780、MSLLM-1437、MSLLM-1525 均比对，无同根因 case；证据见 YAML 头注释）。

## fix 核对

MR !5088 变更文件 mindspeed_llm/fsdp2/models/common/indexer_loss.py（+3/-2），补丁把 `if num_items_in_batch is not None:` 改为 `if num_items_in_batch:`，与 issue 所述除零位置一致，记 code-patch。

## 证据缺口

- issue 未给 MindSpeed-LLM 分支号或 milestone（仅「012版本环境」），compat.ranges 留空待补。

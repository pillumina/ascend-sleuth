# MSLLM-1895 —— DeepSeek-V4 CSA TND + CP 空 rank 不参与 backward collective 致训练 hang；MR !5086 以 anchor 与 gather_tnd_local_num 对齐

原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1895（closed，resolved 标签；1 条评论为机器人模板，结论在修复 MR；issue 正文完整给出触发条件、现象清单与修复方案）。

## 结构化结论

- 对应 case 草稿：MSLLM-1895.case.yaml（同目录，status: draft）。
- 来源形态：GitCode 上游 issue 且修复 MR 已合入 master（!5086，merge commit 6698873754e0，2026-09-24，报告者即修复创建者），verification 取 upstream-fix-merged。
- 预分诊：new_pattern（对照 knowledge/_index/training__mindspeed-llm.list，候选 MSLLM-FA-MASK-GRADNAN、MSLLM-1437、MSLLM-1525 均比对，无同根因 case；同族问题 MSLLM-1865 另立草稿，两者根因不同——1865 是 TP>1 SP 前缀 KV 偏移与空 rank 占位缺失，本条是空 rank backward collective 不一致）。

## fix 核对

MR !5086 变更文件 mindspeed_llm/tasks/models/transformer/deepseek4/csa.py、deepseek_utils.py、mindspeed_llm/ops/npu_sparse_flash_mla_with_indexer_loss.py 与 tests 镜像；补丁含 issue 修复方案第 3、4、5 条所述 `_ZeroGradientAnchor`、`_EmptyIndexerLossCommunicationAnchor`、`gather_tnd_local_num`，记 code-patch。

## 证据缺口

- issue 环境信息只给 CANN 9.1.0，未给 MindSpeed-LLM 分支号或 milestone，compat.ranges 留空待补。

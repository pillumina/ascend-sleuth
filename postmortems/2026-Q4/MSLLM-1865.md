# MSLLM-1865 —— LoRA + TND + CP>1 报 EI0005/hang：TP>1 SP 前缀 KV 偏移误算 + 空 rank 无占位 collective 顺序不一致；MR !5059/!5061 修复

原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1865（closed，resolved 标签；正文仅标题一行症状，1 条评论为机器人模板；结论在两个修复 MR 的描述与测试记录）。

## 结构化结论

- 对应 case 草稿：MSLLM-1865.case.yaml（同目录，status: draft）。
- 来源形态：GitCode 上游 issue 且修复 MR 已合入 master（!5059、!5061，均注明 fixes #1865），verification 取 upstream-fix-merged。
- 预分诊：new_pattern（对照 knowledge/_index/training__mindspeed-llm.list，候选 MSLLM-1437、MSLLM-1707、MSLLM-1780 均比对，无同根因 case；同族问题 MSLLM-1895 另立草稿，根因不同）。

## fix 核对

- MR !5059：变更文件 csa.py、dsa_indexer.py，TP>1 SP 前缀 KV 偏移/长度改按整 CP 窗口计算。
- MR !5061：变更文件 compressor.py、csa.py、dsa_indexer.py 与 tests 镜像，补丁含空 rank 占位（`new_full`/`new_zeros`）与 4096-gather 后排序 anchor。
两个 MR 补丁与 MR 描述一致，记 code-patch。

## 证据缺口

- issue 未附 MindSpeed-LLM 版本或分支号，compat.ranges 留空待补。

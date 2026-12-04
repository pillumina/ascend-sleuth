# MSLLM-1934 —— SFT 开启 MTP 与 reset_attention_mask 报 F.pad TypeError：DecoderPackedMTFDataset MTP 分支转 list 后仍无条件 F.pad（关联 sft_trainer 展平 MTP 维度的第二处缺陷）

原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/��closed，含全部评论；结论见评论尾部）。

## 结构化结论

- 对应 case 草稿：MSLLM-1934.case.yaml（同目录，status: draft）。
- 来源形态：GitCode 上游 issue，维护者确认 resolution；无 fix PR，verification 取 upstream-maintainer-confirmed。
- 预分诊：new_pattern（对照 knowledge/_index/training__mindspeed-llm.list，全库无同根因 case；候选比对见 YAML 头注释）。

## 证据缺口

- 上游未给 fix PR 或未给 PR 号，修复代码位未随变更核实，草稿按 issue 内描述记 fix，升格前如需可补核 MR 变更文件。

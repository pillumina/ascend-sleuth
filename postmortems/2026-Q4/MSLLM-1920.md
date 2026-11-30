# MSLLM-1920 —— 26.0.0 分支 requirements 依赖自冲突：datasets 无上界拉入 pyarrow 26（强制 numpy>=2）与 numpy<2 pin 冲突，import 即失败

原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/��closed，含全部评论；结论见评论尾部）。

## 结构化结论

- 对应 case 草稿：MSLLM-1920.case.yaml（同目录，status: draft）。
- 来源形态：GitCode 上游 issue，维护者确认 resolution；无 fix PR，verification 取 upstream-maintainer-confirmed。
- 预分诊：new_pattern（对照 knowledge/_index/training__mindspeed-llm.list，全库无同根因 case；候选比对见 YAML 头注释）。

## 证据缺口

- 上游未给 fix PR 或未给 PR 号，修复代码位未随变更核实，草稿按 issue 内描述记 fix，升格前如需可补核 MR 变更文件。

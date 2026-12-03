# 原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1905

来源为结构化 issue，按 to-postmortem 规则只写指针，不重写定位过程。

- 现象、堆栈、触发条件、排查结论与修复 MR 见 issue 正文与 MR !5107（已核对变更文件：tft_replica_optimizer.py、tft_replica_optimizer_fp16.py、新增 tft_tensor_recovery.py）。
- 结构化 case 草稿：`postmortems/inbox/MSLLM-1905.case.yaml`（draft；verification: upstream-fix-merged）。

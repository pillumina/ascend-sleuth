# MSLLM-1928 postmortem（指针）

- 原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1928（closed，2 评论）
- 结论在维护者评论（Rostellaria，2026-10-20）：HCCL 建通信域需在 NPU 网络适配器上绑定监听 socket，端口 16666 已被占用，首个集合通信算子 HcclAllgather 失败；npu-smi 显示 NPU 0 HBM 占用 85964/98304 MB（约 86%）而利用率 0%，是上次训练进程（或别的任务）残留。清理干净后重跑即可。
- 日志原文要点：各 rank 在 `mindspeed_llm/training/utils.py:864` 的 `dist.all_gather_object` 处报 `ERR00100 PTA call acl api failed`，内层为 `Communication_Error_Bind_IP_Port(EI0020)`；报错 Solution 提到单机多进程场景可用 `HCCL_NPU_SOCKET_PORT_RANGE` 配置端口。
- 无 fix PR，属环境残留问题。
- 结构化结论见同目录 `MSLLM-1928.case.yaml`。

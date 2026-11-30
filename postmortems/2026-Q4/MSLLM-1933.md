# MSLLM-1933 postmortem

# 原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1933

结构化提炼见同目录 `MSLLM-1933.case.yaml`。

补充核对（2026-11-30）：
- issue 页面「Link PR」栏为空，但操作记录有 2026-10-21「Associated pull request」事件（同日 close + resolved）；按 compressor/dtype 检索定位到 PR #5176（同作者 iansheng，2026-10-20 创建、10-21 10:50 合入，issue 10:52 关闭），正文根因链与 issue 逐句对应，判定为关联修复。
- 变更文件核对（PR #5176 API files，+24/-0，2 个文件）：`tests/mindspeed_llm/tasks/models/transformer/deepseek4/compressor.py` 新增 `compressor2fp32_fp16module_init_wrapper`（Float16Module 构造后把 wkv/wgate 权重 to(torch.float32)）；`tests/mindspeed_llm/features_manager/transformer/multi_latent_attention/csa_feature.py` 在 `register_patches` 按 `args.kv_compress` 门控注册到 `megatron.core.transformer.module.Float16Module.__init__`，沿 dsa_indexer / mhc 的既有 wrapper 模式。修复实际落在测试侧补丁层（mindspeed patch 机制），不动核心模块本体。
- issue 未给 MindSpeed-LLM 自身版本/milestone（标题「018 version」指 Megatron-Core 0.18 适配分支），`compat.ranges` 留空待补。

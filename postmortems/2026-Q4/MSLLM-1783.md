# MSLLM-1783 postmortem（指针）

- 原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1783（closed，resolved，1 评论，2026-09-15 关闭）
- 结论在 issue 正文（作者 EVA1，2026-08-18）：mxfp8 量化路径迁移到消费 FSDPTurbo 包后，本地 `QuantizeConfig`（`mindspeed_llm/fsdp2/distributed/parallel_engine_config.py`）字段名与 FSDPTurbo 转换流水线期望的不一致，三个失效点：
  1. 硬崩溃：`ModelConvertersContainer.__init__` 读 `config.converters`，本地字段叫 `quant_converters`，抛 `AttributeError`；
  2. 量化静默跳过：FSDPTurbo 门控读 `config.quant_recipe`，本地字段叫 `recipe_name`，恒为 `None`；
  3. 缺字段：`quant_format`、`block_size`、`fsdp_world_size` 在本地 `QuantizeConfig` 上不存在，`get_mxfp8linear_config` 读它们失败。
- 修复 PR 已核对变更文件并合入（2026-09-15）：!4962（fix/mxfp8-quant-config-adapt → master，https://gitcode.com/Ascend/MindSpeed-LLM/merge_requests/4962），改动 `parallel_engine_config.py`（QuantizeConfig 继承 FSDPTurbo 基类）、`model_factory.py`（构造改传 FSDPTurbo 字段名）、`mindspeed_parallel_engine.py`（两处门控改读 `quant_recipe`）、`arguments.py`（新增 `quant_format`/`quant_block_size`），与 issue 所述代码位一致。
- 版本：issue 与 PR 均只写 master 分支，未给 MindSpeed-LLM 自身版本号或 milestone，`compat.ranges` 留空待补。
- 结构化结论见同目录 `MSLLM-1783.case.yaml`。

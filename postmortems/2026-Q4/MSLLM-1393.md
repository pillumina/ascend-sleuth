# MSLLM-1393 postmortem（指针）

- 原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1393（closed/resolved，2 评论）
- 现象：qwen3-32b-32k LoRA 训练开 `--use-ascend-mc2` 后 loss NaN，msprobe 溢出检测显示 `NPU.npu_all_gather_base_mm` forward 输出（shape `[4096, 75968]`，bf16）Max/Min/Mean 全 NaN，调用栈在 `mindspeed/core/tensor_parallel/mc2_feature/linear_function.py:264`。
- 根因：维护者 cjy840282（2026-06-12）回复：MC 特性尚未正式发布（见仓库 `docs/zh/pytorch/features/README.md`），该测试场景当前仓库不支持。
- 修复：无 fix PR；关闭 `--use-ascend-mc2` 后无精度问题，建议改用官方脚本 `examples/mcore/qwen3/tune_qwen3_32b_4K_lora_ptd.sh`（26.0.0 分支）。
- 升格档位为 upstream-maintainer-confirmed；结构化结论见同目录 `MSLLM-1393.case.yaml`。

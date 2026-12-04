# MSLLM-1404 postmortem

原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1404（含 msprobe dump 数据与维护者评论）。

要点：qwen3-4b 32k LoRA SFT（A3、cann_8.5.2、mindspeed-llm 26.0.0）4 卡 CP4 下 step0 即 NaN 溢出，换 ulysses/megatron CP 算法均复现、换 TP4 不复现。msprobe stack 指向 `mindspeed/core/memory/reuse_param/reuse_distrib_optimizer.py:348`（fp32_tensor_convert_to_fp16_tensor_dis）。维护者（cjy840282）定论：当前仓库不支持该测试 case，LoRA 显存占用不高，关闭 `--reuse-fp32-param` 即正常，另给官方已验证脚本 `examples/mcore/qwen3/tune_qwen3_4b_4K_lora_ptd.sh`。无 fix PR，属配置层规避。

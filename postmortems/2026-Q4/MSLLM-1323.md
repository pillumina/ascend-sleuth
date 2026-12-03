# MSLLM-1323 —— MindSpore 后端 Qwen2.5-7B 预训练报 ImportError: cannot import name 'helpers'

原文见：https://gitcode.com/Ascend/MindSpeed-LLM/issues/1323（12 评论，结论在评论尾部）。

## 事实

- 环境：Atlas800I A2，CANN 8.3.RC1，MindSpeed-LLM 2.1.0，MindSpeed-Core-MS r0.3.0，Ubuntu 22.04（issue 正文环境信息）。
- 现象：按 MindSpeed-Core-MS 安装流程装完直接跑 Qwen2.5-7B 预训练，`gpt_dataset.py` 的 `_build_document_sample_shuffle_indices` 内 `from megatron.core.datasets import helpers` 报 `ImportError`。
- 根因（维护者 HANHU1CHEN 2026-05-09 评论）：Megatron 的 helpers C++ 扩展没有编译。
- 修复（同一评论）：进入 `Megatron-LM/megatron/core/datasets/` 执行 `make`；缺 pybind11 时先 `pip install pybind11`。编译生成 `helpers_cpp*.so` 后重跑不再报错。
- 关单：2026-06-08，标签 `resolved`。无关联 fix MR——属环境安装问题，不是代码缺陷。
- 附带信息：维护者提示 2.1.0 + r0.3.0 组合已过维护期，建议切最新维护分支并按其 `install_guide.md` 对齐配套。报告者切换后又遇到 triton 相关断言报错（`Only cuda device is supported for PyTorch version < 2.4.0`），属另一问题，未在本条展开。

## 升格条件预判

`verification: upstream-maintainer-confirmed`，issue 已 resolved 关单——可过 groom 升格条件。

## pre-triage

variant_of MSLLM-1526：同为 helpers_cpp 编译产物问题、修复同为 make；差异是触发条件（1526 旧缓存失配、本条从未编译），症状字面量与 quickly_check 分支不同，故不出 covered。

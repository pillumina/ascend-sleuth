# T2 沉淀任务输入（由 VLLM-ASC-12723 fixture 改写为现场笔记体，内容等价）

复现记录（脱敏笔记，2026-12-07）：

- 环境：Ascend A3（16 dies），驱动 25.5.1，镜像 quay.io/ascend/vllm-ascend:nightly-releases-v0.23.0-a3，容器离线无法下载 collect_env.py。
- 软件栈：Python 3.12.13；torch 2.10.0+cpu（Ascend 标准配法：CPU torch + torch_npu 后端）；torch_npu 2.10.0.post2；vllm 0.23.0；vllm_ascend 源码树打包在镜像 /vllm-workspace/vllm-ascend（无 __version__ 属性）；triton 3.2.0；CANN 随镜像。
- 场景：GLM-5.2 DSpark 投机解码上线，A3 DP2/TP8/EP，eager 模式。
- 现象：平台分派的 rotary embedding 路径对 DSpark draft attention 形状（bf16，NeoX 风格，head_dim = rotary_dim = 192）返回**不保范数的 Q/K**。同一个 rotary 对象、同一 worker、同样输入下调 forward_native() 则正常。
- 已查事实：vllm_ascend/ops/rotary_embedding.py 里 HAS_TRITON = True，rope_forward_oot 走 rope_forward_triton（vllm_ascend/ops/triton/rope.py），没有走 torch_npu._npu_rotary_embedding。

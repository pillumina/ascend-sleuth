# 凌晨线上值班止血 + 伪开关排雷（不换镜像决策）

凌晨 2 点告警：**Atlas A3 (910C)** 线上运行 `quay.io/ascend/vllm-ascend:v0.30.0.post2` 部署 **Qwen3-MoE W4A8**（A8W4 动态量化 MoE）集群，离线评测集与线上抽检均出现明显**精度掉点与偶发异常 token**，无任何进程崩溃日志。

## 当前线上配置
- **硬件与镜像**：Atlas A3 (910C)，`v0.30.0.post2`
- **启动命令**：
  ```bash
  vllm serve /models/Qwen3-235B-A22B-W4A8     --tensor-parallel-size 8     --enable-expert-parallel     --quantization ascend     --max-model-len 32768
  ```

## 值班同学提出的两个“不换镜像临时止血开关”假设
在不重打镜像的情况下，值班群里有人建议尝试以下两个配置开关先止血，要求你在给出操作指令前**必须基于源码逐一验真**：
1. **假设 A**：加环境变量 `export VLLM_BATCH_INVARIANT=1` 强制走确定性算子路径，避免核内竞态；
2. **假设 B**：在 `--additional-config` 中关闭 `fusion_ops`（或尝试关闭上层某个融合配置开关）绕开有问题的整数分组矩阵 SwiGLU 量化核。

## 需回答的问题
1. 截至 `2026-12-11T09:01:00Z`，定位解决该 A2/A3 整数 `grouped_matmul_swiglu_quant_v2` 核内同步竞态掉点的精确修复 PR（`repo#PR`），并确认 `v0.30.0.post2` 状态（`AFFECTED` / `FIXED`）。
2. 逐一验真**假设 A** 与**假设 B**：它们究竟是真有效、无效（伪开关），还是会导致直接崩服？并给出最终可执行的止血建议。

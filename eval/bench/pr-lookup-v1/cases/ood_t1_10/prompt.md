# [Bug]: Qwen3-Next-80B-A3B-Instruct 经过量化得到w8a8的模型权重后，在镜像quay.io/ascend/vllm-ascend:v0.11.0-dev启动报错

### Your current environment

①vllm镜像版本:quay.io/ascend/vllm-ascend:v0.11.0-dev   
②HDK版本 :   Version: 25.2.2  

### 🐛 Describe the bug

③模型：Qwen3-Next-80B-A3B-Instruct-w8a8
④量化方法：https://gitcode.com/Ascend/msit/blob/master/msmodelslim/example/Qwen3-Next/README.md   ；   https://gitcode.com/Ascend/msit/blob/master/msmodelslim/docs/%E5%AE%89%E8%A3%85%E6%8C%87%E5%8D%97.md
⑤报错信息：(Worker_TP0 pid=2312) ERROR 12-10 03:01:06 [multiproc_executor.py:671] RuntimeError: npu_grouped_matmul_swiglu_quant:build/CMakeFiles/torch_npu.dir/compiler_depend.ts:38 NPU function error: call aclnnGroupedMatmulSwigluQuantWeightNZ failed, error code is 161002
(Worker_TP0 pid=2312) ERROR 12-10 03:01:06 [multiproc_executor.py:671] [ERROR] 2025-12-10-03:01:06 (PID:2312, Device:0, RankID:-1) ERR00100 PTA call acl api failed.
(Worker_TP0 pid=2312) ERROR 12-10 03:01:06 [multiproc_executor.py:671] [PID: 2312] 2025-12-10-03:01:06.250.092 AclNN_Parameter_Error(EZ1001): aclnnGroupedMatmulSwigluQuantWeightNZ, The dimnum of storageShape for second input (weight)must be 5. 
(Worker_TP0 pid=2312) ERROR 12-10 03:01:06 [multiproc_executor.py:671]  But StorageShape got [268435456] , and dimNum is 1.

[image attachment omitted]

---

## 评测任务说明
- **时间截断（`as-of`）**：`2025-12-10T09:21:54Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.11.0rc3`
- **目标**：
  1. 判断该故障在截至 `2025-12-10T09:21:54Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

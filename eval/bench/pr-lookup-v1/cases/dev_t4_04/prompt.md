# [Bug]: A5单机使用0.34.0rc1混部GLM5.3拉起失败:NameError: name 'PythonMod' is not defined

### Your current environment

PyTorch version: 2.10.0+cpu
Is debug build: False

OS: Ubuntu 22.04.5 LTS (aarch64)
GCC version: (Ubuntu 11.4.0-1ubuntu1~22.04.3) 11.4.0
Clang version: 15.0.7
CMake version: version 4.5.1
Libc version: glibc-2.35

Python version: 3.12.13 (main, Nov 28 2026, 09:12:16) [GCC 11.4.0] (64-bit runtime)
Python platform: Linux-6.6.0-159.4.3.154.oe2403sp4.aarch64-aarch64-with-glibc2.35

CPU:
Architecture:                         aarch64
CPU op-mode(s):                       64-bit
Byte Order:                           Little Endian
CPU(s):                               384
On-line CPU(s) list:                  0-383
Vendor ID:                            HiSilicon
BIOS Vendor ID:                       HiSilicon
BIOS Model name:                      Kunpeng 950 7592C
Model:                                0
Thread(s) per core:                   2
Core(s) per socket:                   96
Socket(s):                            2
Stepping:                             0x0
Frequency boost:                      disabled
CPU max MHz:                          2300.0000
CPU min MHz:                          1200.0000
BogoMIPS:                             200.00
Flags:                                fp asimd evtstrm aes pmull sha1 sha2 crc32 atomics fphp asimdhp cpuid asimdrdm jscvt fcma lrcpc dcpop sha3 sm3 sm4 asimddp sha512 sve asimdfhm dit uscat ilrcpc flagm ssbs sb dcpodp sve2 sveaes svepmull svebitperm svesha3 svesm4 flagm2 frint svei8mm svebf16 i8mm bf16 dgh rng ecv afp rpres wfxt rprfm hbc ls64 ls64_v
L1d cache:                            12 MiB (192 instances)
L1i cache:                            24 MiB (192 instances)
L2 cache:                             192 MiB (192 instances)
L3 cache:                             546 MiB (24 instances)
NUMA node(s):                         4
NUMA node0 CPU(s):                    0-95
NUMA node1 CPU(s):                    96-191
NUMA node2 CPU(s):                    192-287
NUMA node3 CPU(s):                    288-383
Vulnerability Gather data sampling:   Not affected
Vulnerability Itlb multihit:          Not affected
Vulnerability L1tf:                   Not affected
Vulnerability Mds:                    Not affected
Vulnerability Meltdown:               Not affected
Vulnerability Mmio stale data:        Not affected
Vulnerability Reg file data sampling: Not affected
Vulnerability Retbleed:               Not affected
Vulnerability Spec rstack overflow:   Not affected
Vulnerability Spec store bypass:      Mitigation; Speculative Store Bypass disabled via prctl
Vulnerability Spectre v1:             Mitigation; __user pointer sanitization
Vulnerability Spectre v2:             Mitigation; CSV2, but not BHB
Vulnerability Srbds:                  Not affected
Vulnerability Tsa:                    Not affected
Vulnerability Tsx async abort:        Not affected
Vulnerability Vmscape:                Not affected

Versions of relevant libraries:
[pip3] ge-py-onnx-plugin-bridge==0.0.1
[pip3] numpy==1.26.4
[pip3] pyzmq==27.3.0
[pip3] torch==2.10.0+cpu
[pip3] torch_c_dlpack_ext==0.1.5
[pip3] torch_npu==2.10.0.post7
[pip3] torchaudio==2.10.0+cpu
[pip3] torchvision==0.25.0+cpu
[pip3] transformers==5.19.0
[conda] Could not collect
vLLM Version: 0.34.0
vLLM Ascend Version: 0.34.0rc1

ENV Variables:
ASCEND_TOOLKIT_LATEST_HOME=/usr/local/Ascend/ascend-toolkit/latest
ATB_OPSRUNNER_KERNEL_CACHE_LOCAL_COUNT=1
ATB_STREAM_SYNC_EVERY_RUNNER_ENABLE=0
ATB_STREAM_SYNC_EVERY_KERNEL_ENABLE=0
ATB_CXX_ABI=1
ATB_OPSRUNNER_KERNEL_CACHE_GLOABL_COUNT=5
ATB_HOME_PATH=/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1
ASCEND_TOOLKIT_HOME=/usr/local/Ascend/cann-9.3.0.P257
ATB_COMPARE_TILING_EVERY_KERNEL=0
ASCEND_OPP_PATH=/usr/local/Ascend/cann-9.3.0.P257/opp
LD_LIBRARY_PATH=/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/lib:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/examples:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/tests/atbopstest:/usr/local/Ascend/cann-9.3.0.P257/lib64:/usr/local/Ascend/cann-9.3.0.P257/lib64/plugin/opskernel:/usr/local/Ascend/cann-9.3.0.P257/lib64/plugin/nnengine:/usr/local/Ascend/cann-9.3.0.P257/opp/built-in/op_impl/ai_core/tbe/op_tiling/lib/linux/aarch64:/usr/local/Ascend/driver/lib64:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/lib:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/examples:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/tests/atbopstest:/usr/local/Ascend/ascend-toolkit/latest/tools/aml/lib64:/usr/local/Ascend/ascend-toolkit/latest/tools/aml/lib64/plugin:/usr/local/Ascend/ascend-toolkit/latest/lib64:/usr/local/Ascend/ascend-toolkit/latest/lib64/plugin/opskernel:/usr/local/Ascend/ascend-toolkit/latest/lib64/plugin/nnengine:/usr/local/Ascend/ascend-toolkit/latest/opp/built-in/op_impl/ai_core/tbe/op_tiling:/usr/local/python3.12.13/lib::/usr/local/lib
ASCEND_AICPU_PATH=/usr/local/Ascend/cann-9.3.0.P257
ATB_STREAM_SYNC_EVERY_OPERATION_ENABLE=0
ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0.P257
ATB_MATMUL_SHUFFLE_K_ENABLE=1
ATB_WORKSPACE_MEM_ALLOC_ALG_TYPE=1
ATB_SHARE_MEMORY_NAME_SUFFIX=
ASCEND_CUSTOM_OPP_PATH=/usr/local/python3.12.13/lib/python3.12/site-packages/fla_npu/opp/vendors/fla_npu_transformer
TORCH_DEVICE_BACKEND_AUTOLOAD=1
PYTORCH_NVML_BASED_CUDA_CHECK=1
TORCHINDUCTOR_COMPILE_THREADS=1
TORCHINDUCTOR_CACHE_DIR=/tmp/torchinductor_root


NPU:
+------------------------------------------------------------------------------------------------------------------+
| npu-smi 25.6.rc2                                 Version: 25.6.rc2                                               |
+--------+------------------+---------------+----------------------------------------------------------------------+
| NPU ID | Name             | Health        | Power(W)              Temp(C)                  Hugepages-Usage(page) |
|        |                  | Bus-Id        | NPU Util(%)           Memory-Usage(MB)         HBM-Usage(MB)         |
+========+==================+===============+======================================================================+
| 0      | Ascend950DT      | OK            | 401.8                 48                       0     / 0             |
|        |                  | NA            | 0                     0     / 0                95444 / 98304         |
+===========================+===============+======================================================================+
| 1      | Ascend950DT      | OK            | 393.3                 50                       0     / 0             |
|        |                  | NA            | 0                     0     / 0                95449 / 98304         |
+===========================+===============+======================================================================+
| 2      | Ascend950DT      | OK            | 397.4                 50                       0     / 0             |
|        |                  | NA            | 0                     0     / 0                95442 / 98304         |
+===========================+===============+======================================================================+
| 3      | Ascend950DT      | OK            | 388.7                 46                       0     / 0             |
|        |                  | NA            | 0                     0     / 0                95448 / 98304         |
+===========================+===============+======================================================================+
| 4      | Ascend950DT      | OK            | 396.8                 48                       0     / 0             |
|        |                  | NA            | 0                     0     / 0                95451 / 98304         |
+===========================+===============+======================================================================+
| 5      | Ascend950DT      | OK            | 402.1                 48                       0     / 0             |
|        |                  | NA            | 0                     0     / 0                95445 / 98304         |
+===========================+===============+======================================================================+
| 6      | Ascend950DT      | OK            | 402.2                 48                       0     / 0             |
|        |                  | NA            | 0                     0     / 0                95447 / 98304         |
+===========================+===============+======================================================================+
| 7      | Ascend950DT      | OK            | 404.7                 50                       0     / 0             |
|        |                  | NA            | 0                     0     / 0                95450 / 98304         |
+===========================+===============+======================================================================+
+---------------------------+---------------+----------------------------------------------------------------------+
| NPU ID                    | Process id    | Process name       | Process memory(MB)    | Process id in container |
+===========================+===============+======================================================================+
| 0                         | 1311093       | VLLM::Worker_TP    | 90554                 | 96188                   |
+===========================+===============+======================================================================+
| 1                         | 1311881       | VLLM::Worker_TP    | 90558                 | 96429                   |
+===========================+===============+======================================================================+
| 2                         | 1312875       | VLLM::Worker_TP    | 90554                 | 96890                   |
+===========================+===============+======================================================================+
| 3                         | 1313924       | VLLM::Worker_TP    | 90558                 | 97351                   |
+===========================+===============+======================================================================+
| 4                         | 1314946       | VLLM::Worker_TP    | 90558                 | 97812                   |
+===========================+===============+======================================================================+
| 5                         | 1315653       | VLLM::Worker_TP    | 90558                 | 98273                   |
+===========================+===============+======================================================================+
| 6                         | 1316677       | VLLM::Worker_TP    | 90558                 | 98734                   |
+===========================+===============+======================================================================+
| 7                         | 1317788       | VLLM::Worker_TP    | 90558                 | 99195                   |
+===========================+===============+======================================================================+

CANN:
package_name=Ascend-cann-toolkit
version=9.3.0.P257
innerversion=V100R001C13SPC001B202
compatible_version=[V100R001C15],[V100R001C23],[V100R001C10],[V100R001C11],[V100R001C12]
arch=aarch64
os=linux
path=/usr/local/Ascend/cann-9.3.0.P257


### 🐛 Describe the bug

安装官网配置
export ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7
export HCCL_OP_EXPANSION_MODE="AIV"
export HCCL_BUFFSIZE=400
export PYTORCH_NPU_ALLOC_CONF=expandable_segments:True
export TASK_QUEUE_ENABLE=1
export VLLM_ASCEND_ENABLE_FLASHCOMM1=1
export VLLM_ASCEND_ENABLE_PREFETCH_MLP=1

export VLLM_USE_V2_MODEL_RUNNER=1

vllm serve /root/.cache/modelscope/hub/models/vllm-ascend/GLM-5.3-w4a4c8-mxfp4 \
  --host 0.0.0.0 \
  --port 8000 \
  --api-server-count 1 \
  --data-parallel-size 1 \
  --tensor-parallel-size 8 \
  --enable-expert-parallel \
  --max-model-len 135000 \
  --max-num-batched-tokens 16384 \
  --max-num-seqs 20 \
  --served-model-name glm \
  --gpu-memory-utilization 0.9 \
  --enable-prefix-caching \
  --trust-remote-code \
  --quantization ascend \
  --enable-auto-tool-choice \
  --tool-call-parser glm47 \
  --reasoning-parser glm47 \
  --kv-cache-dtype fp8 \
  --attention_config.indexer_kv_dtype fp8 \
  --additional-config '{"enable_flashcomm1": true, "enable_cpu_binding": true, "multistream_overlap_shared_expert": true}'
拉起模型报错
(Worker_TP0_EP0 pid=36215) ERROR 12-11 02:45:32 [multiproc_executor.py:1223]     return compiled_fn(runtime_args)
(Worker_TP0_EP0 pid=36215) ERROR 12-11 02:45:32 [multiproc_executor.py:1223]            ^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP0_EP0 pid=36215) ERROR 12-11 02:45:32 [multiproc_executor.py:1223]   File "/usr/local/python3.12.13/lib/python3.12/site-packages/torch/_functorch/_aot_autograd/runtime_wrappers.py", line 729, in inner_fn
(Worker_TP0_EP0 pid=36215) ERROR 12-11 02:45:32 [multiproc_executor.py:1223]     outs = compiled_fn(args)
(Worker_TP0_EP0 pid=36215) ERROR 12-11 02:45:32 [multiproc_executor.py:1223]            ^^^^^^^^^^^^^^^^^
(Worker_TP0_EP0 pid=36215) ERROR 12-11 02:45:32 [multiproc_executor.py:1223]   File "/usr/local/python3.12.13/lib/python3.12/site-packages/torch/_functorch/_aot_autograd/utils.py", line 108, in g
(Worker_TP0_EP0 pid=36215) ERROR 12-11 02:45:32 [multiproc_executor.py:1223]     return f(*args)
(Worker_TP0_EP0 pid=36215) ERROR 12-11 02:45:32 [multiproc_executor.py:1223]            ^^^^^^^^
(Worker_TP0_EP0 pid=36215) ERROR 12-11 02:45:32 [multiproc_executor.py:1223]   File "/usr/local/python3.12.13/lib/python3.12/site-packages/torch_npu/dynamo/npugraph_ex/npu_fx_compiler.py", line 551, in **call**
(Worker_TP0_EP0 pid=36215) ERROR 12-11 02:45:32 [multiproc_executor.py:1223]     gm_result = self.run_kernel(*args, **kwargs)
(Worker_TP0_EP0 pid=36215) ERROR 12-11 02:45:32 [multiproc_executor.py:1223]                 ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP0_EP0 pid=36215) ERROR 12-11 02:45:32 [multiproc_executor.py:1223]   File "<string>", line 90, in kernel
(Worker_TP0_EP0 pid=36215) ERROR 12-11 02:45:32 [multiproc_executor.py:1223] NameError: name 'PythonMod' is not defined
(Worker_TP0_EP0 pid=36215) ERROR 12-11 02:45:32 [multiproc_executor.py:1223]

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-12-11T06:54:04Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.34.0rc1`
- **目标**：
  1. 判断该故障在截至 `2026-12-11T06:54:04Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

# [Bug]: A3上使用vllm_ascend 0.20.2rc1版本部署讯飞客户自研星火模型出现rope算子报错ub overflow

### Your current environment

<details>
<summary>The output of `python collect_env.py`</summary>

root@ubuntu:/home/<USER>/packages# python collect_env.py
Collecting environment information...
PyTorch version: 2.10.0+cpu
Is debug build: False

OS: Ubuntu 22.04.5 LTS (aarch64)
GCC version: (Ubuntu 11.4.0-1ubuntu1~22.04.3) 11.4.0
Clang version: 15.0.7
CMake version: version 4.3.2
Libc version: glibc-2.35

Python version: 3.11.15 (main, May 13 2026, 07:56:17) [GCC 11.4.0] (64-bit runtime)
Python platform: Linux-5.15.0-25-generic-64k-aarch64-with-glibc2.35

CPU:
Architecture: aarch64
CPU op-mode(s): 64-bit
Byte Order: Little Endian
CPU(s): 256
On-line CPU(s) list: 0-255
Vendor ID: HiSilicon
Model name: Kunpeng-920
Model: 0
Thread(s) per core: 1
Core(s) per socket: 64
Socket(s): 4
Stepping: 0x1
BogoMIPS: 200.00
Flags: fp asimd evtstrm aes pmull sha1 sha2 crc32 atomics fphp asimdhp cpuid asimdrdm jscvt fcma dcpop asimddp asimdfhm ssbs
L1d cache: 16 MiB (256 instances)
L1i cache: 16 MiB (256 instances)
L2 cache: 128 MiB (256 instances)
L3 cache: 256 MiB (8 instances)
NUMA node(s): 4
NUMA node0 CPU(s): 0-63
NUMA node1 CPU(s): 64-127
NUMA node2 CPU(s): 128-191
NUMA node3 CPU(s): 192-255
Vulnerability Itlb multihit: Not affected
Vulnerability L1tf: Not affected
Vulnerability Mds: Not affected
Vulnerability Meltdown: Not affected
Vulnerability Spec store bypass: Mitigation; Speculative Store Bypass disabled via prctl
Vulnerability Spectre v1: Mitigation; __user pointer sanitization
Vulnerability Spectre v2: Not affected
Vulnerability Srbds: Not affected
Vulnerability Tsx async abort: Not affected

Versions of relevant libraries:
[pip3] numpy==2.3.5
[pip3] pyzmq==27.1.0
[pip3] torch==2.10.0+cpu
[pip3] torch_npu==2.10.0
[pip3] torchaudio==2.10.0+cpu
[pip3] torchvision==0.25.0+cpu
[pip3] transformers==5.5.3
[conda] Could not collect
vLLM Version: 0.20.2
vLLM Ascend Version: 0.20.2rc1

ENV Variables:
ASCEND_TOOLKIT_LATEST_HOME=/usr/local/Ascend/ascend-toolkit/latest
ATB_OPSRUNNER_KERNEL_CACHE_LOCAL_COUNT=1
ATB_STREAM_SYNC_EVERY_RUNNER_ENABLE=0
ATB_STREAM_SYNC_EVERY_KERNEL_ENABLE=0
ATB_OPSRUNNER_KERNEL_CACHE_GLOABL_COUNT=5
ATB_HOME_PATH=/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1
ASCEND_TOOLKIT_HOME=/usr/local/Ascend/cann-9.0.0
ATB_COMPARE_TILING_EVERY_KERNEL=0
ASCEND_OPP_PATH=/usr/local/Ascend/cann-9.0.0/opp
LD_LIBRARY_PATH=/usr/local/Ascend/cann-9.0.0/lib64:/usr/local/Ascend/cann-9.0.0/lib64/plugin/opskernel:/usr/local/Ascend/cann-9.0.0/lib64/plugin/nnengine:/usr/local/Ascend/cann-9.0.0/opp/built-in/op_impl/ai_core/tbe/op_tiling:/usr/local/Ascend/driver/lib64:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/lib:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/examples:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/tests/atbopstest:/usr/local/Ascend/ascend-toolkit/latest/tools/aml/lib64:/usr/local/Ascend/ascend-toolkit/latest/tools/aml/lib64/plugin:/usr/local/Ascend/ascend-toolkit/latest/lib64:/usr/local/Ascend/ascend-toolkit/latest/lib64/plugin/opskernel:/usr/local/Ascend/ascend-toolkit/latest/lib64/plugin/nnengine:/usr/local/Ascend/ascend-toolkit/latest/opp/built-in/op_impl/ai_core/tbe/op_tiling:/usr/local/python3.11.15/lib::/usr/local/lib
ASCEND_AICPU_PATH=/usr/local/Ascend/cann-9.0.0
ATB_STREAM_SYNC_EVERY_OPERATION_ENABLE=0
ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.0.0
ATB_MATMUL_SHUFFLE_K_ENABLE=1
ATB_WORKSPACE_MEM_ALLOC_ALG_TYPE=1
ATB_SHARE_MEMORY_NAME_SUFFIX=
TORCH_DEVICE_BACKEND_AUTOLOAD=1
TORCHINDUCTOR_CACHE_DIR=/tmp/torchinductor_root
PYTORCH_NVML_BASED_CUDA_CHECK=1
TORCHINDUCTOR_COMPILE_THREADS=1

CANN:
package_name=Ascend-cann-toolkit
version=9.0.0
innerversion=V100R001C10SPC001B250
compatible_version=[V100R001C21],[V100R001C22],[V100R001C23],[V100R001C25],[V100R001C10]
arch=aarch64
os=linux
path=/usr/local/Ascend/cann-9.0.0
root@ubuntu:/home/<USER>/packages#

</details>


### 🐛 Describe the bug

A3上使用vllm_ascend 0.20.2rc1版本部署讯飞客户自研星火模型出现rope算子报错ub overflow。

[image attachment omitted]

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-10-12T02:48:34Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.20.2rc1`
- **目标**：
  1. 判断该故障在截至 `2026-10-12T02:48:34Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

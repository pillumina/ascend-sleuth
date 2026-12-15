# [Bug]:[vllm-ascend v0.23.0rc1 + HDK 26.1 + DeepSeek-V4] PD分离下开启 memcache 性能劣化：128K输入序列时，lookup 与本地 prefix cache 重叠

### Your current environment

<details>
<summary>The output of `python collect_env.py`</summary>

```text
root@A3-03:/data/v23.0rc1_dsv4_pro# python collect_env.py 
Collecting environment information...
PyTorch version: 2.10.0+cpu
Is debug build: False

OS: Ubuntu 22.04.5 LTS (aarch64)
GCC version: (Ubuntu 11.4.0-1ubuntu1~22.04.3) 11.4.0
Clang version: 15.0.7
CMake version: version 4.4.0
Libc version: glibc-2.35

Python version: 3.12.13 (main, Jul  7 2026, 19:40:26) [GCC 11.4.0] (64-bit runtime)
Python platform: Linux-5.10.0-216.0.0.115.oe2203sp4.aarch64-aarch64-with-glibc2.35

CPU:
Architecture:                       aarch64
CPU op-mode(s):                     64-bit
Byte Order:                         Little Endian
CPU(s):                             640
On-line CPU(s) list:                0-639
Vendor ID:                          HiSilicon
BIOS Vendor ID:                     HiSilicon
BIOS Model name:                    Kunpeng 920 7286Z
Model:                              0
Thread(s) per core:                 2
Core(s) per socket:                 80
Socket(s):                          4
Stepping:                           0x0
Frequency boost:                    disabled
CPU max MHz:                        3100.0000
CPU min MHz:                        400.0000
BogoMIPS:                           200.00
Flags:                              fp asimd evtstrm aes pmull sha1 sha2 crc32 atomics fphp asimdhp cpuid asimdrdm jscvt fcma lrcpc dcpop sha3 sm3 sm4 asimddp sha512 sve asimdfhm dit uscat ilrcpc flagm ssbs sb dcpodp flagm2 frint svei8mm svef32mm svef64mm svebf16 i8mm bf16 dgh rng ecv
L1d cache:                          20 MiB (320 instances)
L1i cache:                          20 MiB (320 instances)
L2 cache:                           400 MiB (320 instances)
L3 cache:                           560 MiB (8 instances)
NUMA node(s):                       8
NUMA node0 CPU(s):                  0-79
NUMA node1 CPU(s):                  80-159
NUMA node2 CPU(s):                  160-239
NUMA node3 CPU(s):                  240-319
NUMA node4 CPU(s):                  320-399
NUMA node5 CPU(s):                  400-479
NUMA node6 CPU(s):                  480-559
NUMA node7 CPU(s):                  560-639
Vulnerability Gather data sampling: Not affected
Vulnerability Itlb multihit:        Not affected
Vulnerability L1tf:                 Not affected
Vulnerability Mds:                  Not affected
Vulnerability Meltdown:             Not affected
Vulnerability Mmio stale data:      Not affected
Vulnerability Retbleed:             Not affected
Vulnerability Spec rstack overflow: Not affected
Vulnerability Spec store bypass:    Mitigation; Speculative Store Bypass disabled via prctl
Vulnerability Spectre v1:           Mitigation; __user pointer sanitization
Vulnerability Spectre v2:           Not affected
Vulnerability Srbds:                Not affected
Vulnerability Tsx async abort:      Not affected

Versions of relevant libraries:
[pip3] numpy==1.26.4
[pip3] pyzmq==27.1.0
[pip3] torch==2.10.0+cpu
[pip3] torch_npu==2.10.0.post2
[pip3] torchaudio==2.10.0+cpu
[pip3] torchvision==0.25.0+cpu
[pip3] transformers==5.5.4
[conda] Could not collect
vLLM Version: 0.23.0
vLLM Ascend Version: 0.23.0rc1

ENV Variables:
ASCEND_TOOLKIT_LATEST_HOME=/usr/local/Ascend/ascend-toolkit/latest
ATB_OPSRUNNER_KERNEL_CACHE_LOCAL_COUNT=1
ATB_STREAM_SYNC_EVERY_RUNNER_ENABLE=0
ATB_STREAM_SYNC_EVERY_KERNEL_ENABLE=0
ATB_CXX_ABI=1
ATB_OPSRUNNER_KERNEL_CACHE_GLOABL_COUNT=5
ATB_HOME_PATH=/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1
ASCEND_TOOLKIT_HOME=/usr/local/Ascend/cann-9.0.1
ATB_COMPARE_TILING_EVERY_KERNEL=0
ASCEND_OPP_PATH=/usr/local/Ascend/cann-9.0.1/opp
LD_LIBRARY_PATH=/usr/local/Ascend/cann-9.0.1/lib64:/usr/local/Ascend/cann-9.0.1/lib64/plugin/opskernel:/usr/local/Ascend/cann-9.0.1/lib64/plugin/nnengine:/usr/local/Ascend/cann-9.0.1/opp/built-in/op_impl/ai_core/tbe/op_tiling:/usr/local/Ascend/driver/lib64:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/lib:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/examples:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/tests/atbopstest:/usr/local/Ascend/ascend-toolkit/latest/tools/aml/lib64:/usr/local/Ascend/ascend-toolkit/latest/tools/aml/lib64/plugin:/usr/local/Ascend/ascend-toolkit/latest/lib64:/usr/local/Ascend/ascend-toolkit/latest/lib64/plugin/opskernel:/usr/local/Ascend/ascend-toolkit/latest/lib64/plugin/nnengine:/usr/local/Ascend/ascend-toolkit/latest/opp/built-in/op_impl/ai_core/tbe/op_tiling:/usr/local/python3.12.13/lib::/usr/local/lib
ASCEND_AICPU_PATH=/usr/local/Ascend/cann-9.0.1
ATB_STREAM_SYNC_EVERY_OPERATION_ENABLE=0
ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.0.1
ATB_MATMUL_SHUFFLE_K_ENABLE=1
ATB_WORKSPACE_MEM_ALLOC_ALG_TYPE=1
ATB_SHARE_MEMORY_NAME_SUFFIX=
TORCH_DEVICE_BACKEND_AUTOLOAD=1
TORCHINDUCTOR_CACHE_DIR=/tmp/torchinductor_root
PYTORCH_NVML_BASED_CUDA_CHECK=1
TORCHINDUCTOR_COMPILE_THREADS=1


NPU:
+------------------------------------------------------------------------------------------------------------------+
| npu-smi 26.1.0.b087                         Version: 26.1.0.b087                                                 |
+---------------------------+---------------+----------------------------------------------------------------------+
| NPU   Name                | Health        | Power(W)             Temp(C)                 Hugepages-Usage(page)   |
| Chip  Phy-ID              | Bus-Id        | AICore(%)            Memory-Usage(MB)        HBM-Usage(MB)           |
+===========================+===============+======================================================================+
| 0     Ascend910           | OK            | 169.3                41                      0    / 0                |
| 0     0                   | 0000:9D:00.0  | 0                    0    / 0                3169 / 65536            |
+------------------------------------------------------------------------------------------------------------------+
| 0     Ascend910           | OK            | -                    41                      0    / 0                |
| 1     1                   | 0000:9F:00.0  | 0                    0    / 0                2888 / 65536            |
+===========================+===============+======================================================================+
| 1     Ascend910           | OK            | 184.1                42                      0    / 0                |
| 0     2                   | 0000:99:00.0  | 0                    0    / 0                3116 / 65536            |
+------------------------------------------------------------------------------------------------------------------+
| 1     Ascend910           | OK            | -                    41                      0    / 0                |
| 1     3                   | 0000:9B:00.0  | 0                    0    / 0                2874 / 65536            |
+===========================+===============+======================================================================+
| 2     Ascend910           | OK            | 171.4                45                      0    / 0                |
| 0     4                   | 0000:95:00.0  | 0                    0    / 0                3107 / 65536            |
+------------------------------------------------------------------------------------------------------------------+
| 2     Ascend910           | OK            | -                    44                      0    / 0                |
| 1     5                   | 0000:97:00.0  | 0                    0    / 0                2887 / 65536            |
+===========================+===============+======================================================================+
| 3     Ascend910           | OK            | 161.7                45                      0    / 0                |
| 0     6                   | 0000:91:00.0  | 0                    0    / 0                3117 / 65536            |
+------------------------------------------------------------------------------------------------------------------+
| 3     Ascend910           | OK            | -                    44                      0    / 0                |
| 1     7                   | 0000:93:00.0  | 0                    0    / 0                2875 / 65536            |
+===========================+===============+======================================================================+
| 4     Ascend910           | OK            | 165.8                41                      0    / 0                |
| 0     8                   | 0000:8D:00.0  | 0                    0    / 0                3122 / 65536            |
+------------------------------------------------------------------------------------------------------------------+
| 4     Ascend910           | OK            | -                    41                      0    / 0                |
| 1     9                   | 0000:8F:00.0  | 0                    0    / 0                2876 / 65536            |
+===========================+===============+======================================================================+
| 5     Ascend910           | OK            | 168.2                43                      0    / 0                |
| 0     10                  | 0000:89:00.0  | 0                    0    / 0                3116 / 65536            |
+------------------------------------------------------------------------------------------------------------------+
| 5     Ascend910           | OK            | -                    41                      0    / 0                |
| 1     11                  | 0000:8B:00.0  | 0                    0    / 0                2874 / 65536            |
+===========================+===============+======================================================================+
| 6     Ascend910           | OK            | 168.4                44                      0    / 0                |
| 0     12                  | 0000:85:00.0  | 0                    0    / 0                3107 / 65536            |
+------------------------------------------------------------------------------------------------------------------+
| 6     Ascend910           | OK            | -                    43                      0    / 0                |
| 1     13                  | 0000:87:00.0  | 0                    0    / 0                2885 / 65536            |
+===========================+===============+======================================================================+
| 7     Ascend910           | OK            | 160.5                45                      0    / 0                |
| 0     14                  | 0000:81:00.0  | 0                    0    / 0                3106 / 65536            |
+------------------------------------------------------------------------------------------------------------------+
| 7     Ascend910           | OK            | -                    44                      0    / 0                |
| 1     15                  | 0000:83:00.0  | 0                    0    / 0                2887 / 65536            |
+===========================+===============+======================================================================+
+---------------------------+---------------+----------------------------------------------------------------------+
| NPU     Chip              | Process id    | Process name       | Process memory(MB)    | Process id in container |
+===========================+===============+======================================================================+
| 0       0                 | 1542967       | python3            | 112                   | 527                     |
+===========================+===============+======================================================================+
| No running processes found in NPU 1                                                                              |
+===========================+===============+======================================================================+
| No running processes found in NPU 2                                                                              |
+===========================+===============+======================================================================+
| No running processes found in NPU 3                                                                              |
+===========================+===============+======================================================================+
| No running processes found in NPU 4                                                                              |
+===========================+===============+======================================================================+
| No running processes found in NPU 5                                                                              |
+===========================+===============+======================================================================+
| No running processes found in NPU 6                                                                              |
+===========================+===============+======================================================================+
| No running processes found in NPU 7                                                                              |
+===========================+===============+======================================================================+

CANN:
package_name=Ascend-cann-toolkit
version=9.0.1
innerversion=V100R001C10SPC002B220
compatible_version=[V100R001C21],[V100R001C22],[V100R001C23],[V100R001C25],[V100R001C10]
arch=aarch64
os=linux
path=/usr/local/Ascend/cann-9.0.1

```

</details>


### 🐛 Describe the bug

启用 `MultiConnector` 中的 `AscendStoreConnector`（`backend=memcache`）后，每请求的 memcache `lookup()` 经常查到命中，但 connector 随后 **load 了 0 个 token**。只要 memcache 命中与 vLLM 本地 prefix cache 完全重叠（`num_external_hit_tokens <= num_computed_tokens`），`pool_scheduler.py` 就算出 `need_to_allocate = 0` 并返回 `(0, False)` —— 什么都不 load。在前缀复用 workload 中，共享前缀早已驻留在本地 prefix cache，这正是常见情形，于是 memcache **零边际收益，而每请求仍要付 lookup RPC 的开销**。因此在此 workload 下，启用 memcache 相比"仅本地 prefix cache / 仅 Mooncake"基线出现吞吐回退。

[image attachment omitted]

[image attachment omitted]

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-08-03T02:47:50Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.23.0rc1`
- **目标**：
  1. 判断该故障在截至 `2026-08-03T02:47:50Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

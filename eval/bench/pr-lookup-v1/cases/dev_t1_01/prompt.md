# [Bug]:  【kv-pool】lookup 只查 dcp0 导致假命中，但是load是查询所有dcp的，导致load失败，大量500（不开启重计算）、或进入失败重计算（特性耦合问题，重计算也可能有精度问题，现网我们是修改重计算不存store防止精度问题）

### Your current environment

python test.py
[W902 19:28:36.562537012 FunctionLoader.cpp:48] Warning: LD_PRELOAD detected, FunctionLoader prefers RTLD_DEFAULT for symbol resolution. (function operator())
Collecting environment information...
PyTorch version: 2.10.0+cpu
Is debug build: False

OS: Ubuntu 22.04.5 LTS (aarch64)
GCC version: (Ubuntu 11.4.0-1ubuntu1~22.04.3) 11.4.0
Clang version: 15.0.7
CMake version: version 4.4.2
Libc version: glibc-2.35

Python version: 3.12.13 (main, Aug 3 2026, 02:40:28) [GCC 11.4.0] (64-bit runtime)
Python platform: Linux-5.10.0-182.0.0.95.r1941_123.hce2.aarch64-aarch64-with-glibc2.35

CPU:
Architecture: aarch64
CPU op-mode(s): 64-bit
Byte Order: Little Endian
CPU(s): 320
On-line CPU(s) list: 0-319
Vendor ID: HiSilicon
Model: 0
Thread(s) per core: 1
Core(s) per cluster: 80
Socket(s): -
Cluster(s): 4
Stepping: 0x0
Frequency boost: disabled
CPU max MHz: 3000.0000
CPU min MHz: 400.0000
BogoMIPS: 200.00
Flags: fp asimd evtstrm aes pmull sha1 sha2 crc32 atomics fphp asimdhp cpuid asimdrdm jscvt fcma lrcpc dcpop sha3 sm3 sm4 asimddp sha512 sve asimdfhm dit uscat ilrcpc flagm ssbs sb paca pacg dcpodp flagm2 frint svei8mm svef32mm svef64mm svebf16 i8mm bf16 dgh rng ecv
L1d cache: 20 MiB (320 instances)
L1i cache: 20 MiB (320 instances)
L2 cache: 400 MiB (320 instances)
L3 cache: 560 MiB (8 instances)
NUMA node(s): 8
NUMA node0 CPU(s): 0-39
NUMA node1 CPU(s): 40-79
NUMA node2 CPU(s): 80-119
NUMA node3 CPU(s): 120-159
NUMA node4 CPU(s): 160-199
NUMA node5 CPU(s): 200-239
NUMA node6 CPU(s): 240-279
NUMA node7 CPU(s): 280-319
Vulnerability Gather data sampling: Not affected
Vulnerability Itlb multihit: Not affected
Vulnerability L1tf: Not affected
Vulnerability Mds: Not affected
Vulnerability Meltdown: Not affected
Vulnerability Mmio stale data: Not affected
Vulnerability Reg file data sampling: Not affected
Vulnerability Retbleed: Not affected
Vulnerability Spec rstack overflow: Not affected
Vulnerability Spec store bypass: Mitigation; Speculative Store Bypass disabled via prctl
Vulnerability Spectre v1: Mitigation; __user pointer sanitization
Vulnerability Spectre v2: Not affected
Vulnerability Srbds: Not affected
Vulnerability Tsx async abort: Not affected

Versions of relevant libraries:
[pip3] numpy==1.26.4
[pip3] pyzmq==27.1.0
[pip3] torch==2.10.0+cpu
[pip3] torch_npu==2.10.0.post4
[pip3] torchaudio==2.10.0+cpu
[pip3] torchvision==0.25.0+cpu
[pip3] transformers==5.5.4
[conda] Could not collect
vLLM Version: 0.23.0
vLLM Ascend Version: 0.23.1.dev22+ghttps://github.com/vllm-project/vllm-ascend/commit/39118d6f931adde268f98bf5b574f94570fc9a28f9 (git sha: 39118d6)

ENV Variables:
ASCEND_TOOLKIT_LATEST_HOME=/usr/local/Ascend/ascend-toolkit/latest
ATB_OPSRUNNER_KERNEL_CACHE_LOCAL_COUNT=1
ATB_STREAM_SYNC_EVERY_RUNNER_ENABLE=0
ASCEND_VISIBLE_DEVICES=Ascend910-0,Ascend910-1,Ascend910-2,Ascend910-3,Ascend910-4,Ascend910-5,Ascend910-6,Ascend910-7,Ascend910-8,Ascend910-9,Ascend910-10,Ascend910-11,Ascend910-12,Ascend910-13,Ascend910-14,Ascend910-15
ATB_STREAM_SYNC_EVERY_KERNEL_ENABLE=0
ATB_CXX_ABI=1
ASCEND_RUNTIME_OPTIONS=
ATB_OPSRUNNER_KERNEL_CACHE_GLOABL_COUNT=5
ATB_HOME_PATH=/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1
ASCEND_TOOLKIT_HOME=/usr/local/Ascend/cann-9.1.0
ATB_COMPARE_TILING_EVERY_KERNEL=0
ASCEND_OPP_PATH=/usr/local/Ascend/cann-9.1.0/opp
LD_LIBRARY_PATH=/usr/local/Ascend/cann-9.1.0/lib64:/usr/local/Ascend/cann-9.1.0/lib64/plugin/opskernel:/usr/local/Ascend/cann-9.1.0/lib64/plugin/nnengine:/usr/local/Ascend/cann-9.1.0/opp/built-in/op_impl/ai_core/tbe/op_tiling:/usr/local/Ascend/driver/lib64:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/lib:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/examples:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/tests/atbopstest:/usr/local/Ascend/ascend-toolkit/latest/tools/aml/lib64:/usr/local/Ascend/ascend-toolkit/latest/tools/aml/lib64/plugin:/usr/local/Ascend/ascend-toolkit/latest/lib64:/usr/local/Ascend/ascend-toolkit/latest/lib64/plugin/opskernel:/usr/local/Ascend/ascend-toolkit/latest/lib64/plugin/nnengine:/usr/local/Ascend/ascend-toolkit/latest/opp/built-in/op_impl/ai_core/tbe/op_tiling:/usr/local/python3.12.13/lib::/usr/local/lib
ASCEND_AICPU_PATH=/usr/local/Ascend/cann-9.1.0
ATB_STREAM_SYNC_EVERY_OPERATION_ENABLE=0
ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.1.0
ATB_MATMUL_SHUFFLE_K_ENABLE=1
ATB_WORKSPACE_MEM_ALLOC_ALG_TYPE=1
ATB_SHARE_MEMORY_NAME_SUFFIX=
TORCH_DEVICE_BACKEND_AUTOLOAD=1
TORCHINDUCTOR_CACHE_DIR=/tmp/torchinductor_root
PYTORCH_NVML_BASED_CUDA_CHECK=1
TORCHINDUCTOR_COMPILE_THREADS=1

NPU:
+------------------------------------------------------------------------------------------------+
| npu-smi 25.5.1 Version: 25.5.1 |
+---------------------------+---------------+----------------------------------------------------+
| NPU Name | Health | Power(W) Temp(C) Hugepages-Usage(page)|
| Chip Phy-ID | Bus-Id | AICore(%) Memory-Usage(MB) HBM-Usage(MB) |
+===========================+===============+====================================================+
| 0 Ascend910 | OK | 201.6 37 0 / 0 |
| 0 0 | 0000:9D:00.0 | 0 0 / 0 63170/ 65536 |
+------------------------------------------------------------------------------------------------+
| 0 Ascend910 | OK | - 38 0 / 0 |
| 1 1 | 0000:9F:00.0 | 0 0 / 0 62710/ 65536 |
+===========================+===============+====================================================+
| 1 Ascend910 | OK | 190.2 36 0 / 0 |
| 0 2 | 0000:99:00.0 | 0 0 / 0 62950/ 65536 |
+------------------------------------------------------------------------------------------------+
| 1 Ascend910 | OK | - 37 0 / 0 |
| 1 3 | 0000:9B:00.0 | 0 0 / 0 62677/ 65536 |
+===========================+===============+====================================================+
| 2 Ascend910 | OK | 203.3 38 0 / 0 |
| 0 4 | 0000:95:00.0 | 0 0 / 0 62969/ 65536 |
+------------------------------------------------------------------------------------------------+
| 2 Ascend910 | OK | - 38 0 / 0 |
| 1 5 | 0000:97:00.0 | 0 0 / 0 62677/ 65536 |
+===========================+===============+====================================================+
| 3 Ascend910 | OK | 201.8 37 0 / 0 |
| 0 6 | 0000:91:00.0 | 0 0 / 0 62956/ 65536 |
+------------------------------------------------------------------------------------------------+
| 3 Ascend910 | OK | - 37 0 / 0 |
| 1 7 | 0000:93:00.0 | 0 0 / 0 62710/ 65536 |
+===========================+===============+====================================================+
| 4 Ascend910 | OK | 200.8 37 0 / 0 |
| 0 8 | 0000:8D:00.0 | 0 0 / 0 62949/ 65536 |
+------------------------------------------------------------------------------------------------+
| 4 Ascend910 | OK | - 36 0 / 0 |
| 1 9 | 0000:8F:00.0 | 0 0 / 0 62700/ 65536 |
+===========================+===============+====================================================+
| 5 Ascend910 | OK | 172.3 37 0 / 0 |
| 0 10 | 0000:89:00.0 | 0 0 / 0 62967/ 65536 |
+------------------------------------------------------------------------------------------------+
| 5 Ascend910 | OK | - 37 0 / 0 |
| 1 11 | 0000:8B:00.0 | 0 0 / 0 62697/ 65536 |
+===========================+===============+====================================================+
| 6 Ascend910 | OK | 164.7 37 0 / 0 |
| 0 12 | 0000:85:00.0 | 0 0 / 0 62957/ 65536 |
+------------------------------------------------------------------------------------------------+
| 6 Ascend910 | OK | - 37 0 / 0 |
| 1 13 | 0000:87:00.0 | 0 0 / 0 62709/ 65536 |
+===========================+===============+====================================================+
| 7 Ascend910 | OK | 160.4 36 0 / 0 |
| 0 14 | 0000:81:00.0 | 0 0 / 0 62937/ 65536 |
+------------------------------------------------------------------------------------------------+
| 7 Ascend910 | OK | - 37 0 / 0 |
| 1 15 | 0000:83:00.0 | 0 0 / 0 62711/ 65536 |
+===========================+===============+====================================================+
+---------------------------+---------------+----------------------------------------------------+
| NPU Chip | Process id | Process name | Process memory(MB) |
+===========================+===============+====================================================+
| 0 0 | 416 | VLLMEngineCor | 228 |
| 0 0 | 474 | VLLMWorker_DP | 59878 |
| 0 1 | 520 | VLLMWorker_DP | 59858 |
+===========================+===============+====================================================+
| 1 0 | 574 | VLLMWorker_DP | 59838 |
| 1 1 | 687 | VLLMWorker_DP | 59838 |
+===========================+===============+====================================================+
| 2 0 | 765 | VLLMWorker_DP | 59858 |
| 2 1 | 846 | VLLMWorker_DP | 59838 |
+===========================+===============+====================================================+
| 3 0 | 927 | VLLMWorker_DP | 59858 |
| 3 1 | 1008 | VLLMWorker_DP | 59858 |
+===========================+===============+====================================================+
| 4 0 | 1089 | VLLMWorker_DP | 59838 |
| 4 1 | 1172 | VLLMWorker_DP | 59858 |
+===========================+===============+====================================================+
| 5 0 | 1253 | VLLMWorker_DP | 59858 |
| 5 1 | 1334 | VLLMWorker_DP | 59859 |
+===========================+===============+====================================================+
| 6 0 | 1415 | VLLMWorker_DP | 59858 |
| 6 1 | 1497 | VLLMWorker_DP | 59859 |
+===========================+===============+====================================================+
| 7 0 | 1579 | VLLMWorker_DP | 59838 |
| 7 1 | 1661 | VLLMWorker_DP | 59860 |
+===========================+===============+====================================================+

CANN:
package_name=Ascend-cann-toolkit
version=9.1.0
innerversion=V100R001C11SPC001B243
compatible_version=[V100R001C15],[V100R001C21],[V100R001C23],[V100R001C10]
arch=aarch64
os=linux
path=/usr/local/Ascend/cann-9.1.0

### 🐛 Describe the bug


## 一、问题现象

glm5.2 xpod06 ivh8o 实例，业务高峰期反复出现：

- **TTFT 恶化**：正常 p50≈1700ms，恶化时单请求 TTFT 12886ms（10-12 83de42d3）、24334ms（10-13 67d5cd20）
- **LOAD-FAIL 激增**：每小时 505 次 -704，夜间负载低时回落到 12 次
- **假命中死循环**：lookup 判定 block 命中（hit 含该 block），但 load 该 block 时 -704（OBJECT_NOT_FOUND）
- **无自愈**：同 prompt 后续请求反复 -704，持续 10+ 小时，唯一缓解是主备切换或夜间负载下降

## 二、根因分析（代码 + 日志双坐实）

### 2.1 bug：lookup 只查 dcp0，load 查全 dcp（维度不对称）

**三个动作的进程归属（现网代码坐实）：**

| 动作 | 执行进程 | 查的 dcp | 代码依据 |
|------|---------|---------|---------|
| lookup | 仅 rank=0 worker（dcp0） | 只有 dcp0 | ascend_store_connector.py:122 `if rank==0: LookupKeyServer` |
| load | 16 个 worker 各自 | 各自 dcp（0~15）| pool_worker.py:871 `_load_kv_sync` 每个 worker 都跑 |
| save | 16 个 worker 各自 | 各自 dcp（0~15）| 同上 |

- `LookupKeyServer`（ascend_store_connector.py:120-122）只在 `rank==0` 的 worker 启动，它调 `pool_worker.lookup_scheduler`，用 rank=0 worker 的 `dcp_rank=0` 生成 key。
- `_expand_lookup_key_variants`（pool_worker.py:2112）只展开 head_or_tp_rank 和 pp_rank，**不展开 dcp**。所以 lookup 永远只查 `dcp0@head_or_tp_rank:0~15`。
- load 时每个 TP rank worker 用自己的 `dcp_rank`（=TP rank 号），各 load 自己 dcp 的 key。

### 2.2 触发条件：驱逐删了部分 dcp 的 key

master BatchEvict 在内存触 80% 高水位时驱逐 lease 过期的 key：
- 10-12 17:42/18:01/18:25/19:06 CST 各驱逐 ~47000 key
- 10-13 07:24 CST 驱逐 46992 key

驱逐删了某些 block 的 dcp1~15（lease 过期），但 dcp0 因 lease 新鲜未被删（lookup 续期）。

### 2.3 两个条件叠加触发死循环

1. **lookup 只查 dcp0** → block N 的 dcp0 还在 → `all()` 判据满足 → 误判 block N 全命中 → hit 含 block N
2. **load 查全 dcp** → 16 个 worker 各自取 block N → dcp0 成功，dcp1~15 已被驱逐 → 15 个 OBJECT_NOT_FOUND = -704
3. -704 → LOAD-FAIL-SYNC → SAVE-CLAMP 截断 block N 不写回 → 重算
4. 同 prompt 后续请求：lookup 仍只查 dcp0 仍 found → 仍误判命中 → 仍 -704 → 死循环

### 2.4 master 日志铁证（10-12 83de42d3，block14 hash=842fa95b）

- lookup 时刻：`BatchExistKey keys_count=95, success=95`（查 dcp0，全 found）
- load 时刻：`BatchGetReplicaList keys_count=2, success=1, failures=1`，dcp1~dcp15 各失败 1 次，**dcp0 不在失败列表**
- 全天统计：842fa95b 的 dcp1~15 每个 330 次 object_not_found，dcp0 零出现（found 不打印）
- 全天 Eviction 在 17:42~19:06 有 4 次（每次 47000 key）

### 2.5 10-13 复现（67d5cd20，更干净）

- `vllm_cached=0`（HBM 完全空）→ 排除 HBM 干扰，纯粹 lookup vs load 不对称
- block11 失败：dcp1~15 失败，dcp0 成功
- 间期 07:24 驱逐 1 次

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-10-13T03:07:09Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.26.0rc1`
- **目标**：
  1. 判断该故障在截至 `2026-10-13T03:07:09Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

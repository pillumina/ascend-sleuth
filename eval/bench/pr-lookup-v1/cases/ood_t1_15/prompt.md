# [Bug]: DeepSeekv4.1-flash+vLLM v0.30.0 1P1D A2, request return content with gibberish

### Your current environment

<details>
<summary>The output of `python collect_env.py`</summary>

PyTorch version: 2.10.0+cpu
Is debug build: False

OS: Ubuntu 22.04.5 LTS (aarch64)
GCC version: (Ubuntu 11.4.0-1ubuntu1~22.04.3) 11.4.0
Clang version: 15.0.7
CMake version: version 4.4.4
Libc version: glibc-2.35

Python version: 3.12.16 (main, Oct 28 2026, 14:28:54) [GCC 11.4.0] (64-bit runtime)
Python platform: Linux-5.10.0-136.12.0.86.r1526_92.hce2.aarch64-aarch64-with-glibc2.35

CPU:
Architecture:                       aarch64
CPU op-mode(s):                     64-bit
Byte Order:                         Little Endian
CPU(s):                             192
On-line CPU(s) list:                0-191
Vendor ID:                          HiSilicon
BIOS Vendor ID:                     HiSilicon
Model name:                         Kunpeng-920
BIOS Model name:                    HUAWEI Kunpeng 920 5250
Model:                              0
Thread(s) per core:                 1
Core(s) per socket:                 48
Socket(s):                          4
Stepping:                           0x1
BogoMIPS:                           200.00
Flags:                              fp asimd evtstrm aes pmull sha1 sha2 crc32 atomics fphp asimdhp cpuid asimdrdm jscvt fcma dcpop asimddp asimdfhm ssbs
L1d cache:                          12 MiB (192 instances)
L1i cache:                          12 MiB (192 instances)
L2 cache:                           96 MiB (192 instances)
L3 cache:                           192 MiB (8 instances)
NUMA node(s):                       8
NUMA node0 CPU(s):                  0-23
NUMA node1 CPU(s):                  24-47
NUMA node2 CPU(s):                  48-71
NUMA node3 CPU(s):                  72-95
NUMA node4 CPU(s):                  96-119
NUMA node5 CPU(s):                  120-143
NUMA node6 CPU(s):                  144-167
NUMA node7 CPU(s):                  168-191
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
[pip3] pyzmq==27.2.0
[pip3] torch==2.10.0+cpu
[pip3] torch_npu==2.10.0.post7
[pip3] torchaudio==2.10.0+cpu
[pip3] torchvision==0.25.0+cpu
[pip3] transformers==5.14.1
[conda] Could not collect
vLLM Version: 0.30.0
vLLM Ascend Version: 0.30.0

ENV Variables:
ASCEND_TOOLKIT_LATEST_HOME=/usr/local/Ascend/ascend-toolkit/latest
ATB_OPSRUNNER_KERNEL_CACHE_LOCAL_COUNT=1
ATB_STREAM_SYNC_EVERY_RUNNER_ENABLE=0
ATB_STREAM_SYNC_EVERY_KERNEL_ENABLE=0
ATB_CXX_ABI=1
ATB_OPSRUNNER_KERNEL_CACHE_GLOABL_COUNT=5
ATB_HOME_PATH=/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1
ASCEND_TOOLKIT_HOME=/usr/local/Ascend/cann-9.2.1
ATB_COMPARE_TILING_EVERY_KERNEL=0
ASCEND_OPP_PATH=/usr/local/Ascend/cann-9.2.1/opp
LD_LIBRARY_PATH=/usr/local/Ascend/cann-9.2.1/lib64:/usr/local/Ascend/cann-9.2.1/lib64/plugin/opskernel:/usr/local/Ascend/cann-9.2.1/lib64/plugin/nnengine:/usr/local/Ascend/cann-9.2.1/opp/built-in/op_impl/ai_core/tbe/op_tiling:/usr/local/Ascend/driver/lib64:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/lib:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/examples:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/tests/atbopstest:/usr/local/Ascend/ascend-toolkit/latest/tools/aml/lib64:/usr/local/Ascend/ascend-toolkit/latest/tools/aml/lib64/plugin:/usr/local/Ascend/ascend-toolkit/latest/lib64:/usr/local/Ascend/ascend-toolkit/latest/lib64/plugin/opskernel:/usr/local/Ascend/ascend-toolkit/latest/lib64/plugin/nnengine:/usr/local/Ascend/ascend-toolkit/latest/opp/built-in/op_impl/ai_core/tbe/op_tiling:/usr/local/python3.12.16/lib::/usr/local/lib
ASCEND_AICPU_PATH=/usr/local/Ascend/cann-9.2.1
ATB_STREAM_SYNC_EVERY_OPERATION_ENABLE=0
ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.1
ATB_MATMUL_SHUFFLE_K_ENABLE=1
ATB_WORKSPACE_MEM_ALLOC_ALG_TYPE=1
ATB_SHARE_MEMORY_NAME_SUFFIX=
ASCEND_CUSTOM_OPP_PATH=/usr/local/python3.12.16/lib/python3.12/site-packages/fla_npu/opp/vendors/fla_npu_transformer:/usr/local/python3.12.16/lib/python3.12/site-packages/fla_npu/opp/vendors/fla_npu_transformer/op_api/lib
TORCH_DEVICE_BACKEND_AUTOLOAD=1
VLLM_DISABLE_SHARED_EXPERTS_STREAM=1
TORCHINDUCTOR_CACHE_DIR=/tmp/torchinductor_root
VLLM_USE_BREAKABLE_CUDAGRAPH=0
PYTORCH_NVML_BASED_CUDA_CHECK=1
TORCHINDUCTOR_COMPILE_THREADS=1


NPU:
+------------------------------------------------------------------------------------------------+
| npu-smi 25.5.1                   Version: 25.5.1                                               |
+---------------------------+---------------+----------------------------------------------------+
| NPU   Name                | Health        | Power(W)    Temp(C)           Hugepages-Usage(page)|
| Chip                      | Bus-Id        | AICore(%)   Memory-Usage(MB)  HBM-Usage(MB)        |
+===========================+===============+====================================================+
| 0     910B2               | OK            | 94.4        47                0    / 0             |
| 0                         | 0000:C1:00.0  | 0           0    / 0          61675/ 65536         |
+===========================+===============+====================================================+
| 1     910B2               | OK            | 98.6        48                0    / 0             |
| 0                         | 0000:01:00.0  | 0           0    / 0          61667/ 65536         |
+===========================+===============+====================================================+
| 2     910B2               | OK            | 98.2        47                0    / 0             |
| 0                         | 0000:C2:00.0  | 0           0    / 0          61666/ 65536         |
+===========================+===============+====================================================+
| 3     910B2               | OK            | 94.5        48                0    / 0             |
| 0                         | 0000:02:00.0  | 0           0    / 0          61667/ 65536         |
+===========================+===============+====================================================+
| 4     910B2               | OK            | 95.9        49                0    / 0             |
| 0                         | 0000:81:00.0  | 0           0    / 0          61454/ 65536         |
+===========================+===============+====================================================+
| 5     910B2               | OK            | 94.8        50                0    / 0             |
| 0                         | 0000:41:00.0  | 0           0    / 0          61454/ 65536         |
+===========================+===============+====================================================+
| 6     910B2               | OK            | 93.4        47                0    / 0             |
| 0                         | 0000:82:00.0  | 0           0    / 0          61454/ 65536         |
+===========================+===============+====================================================+
| 7     910B2               | OK            | 99.3        49                0    / 0             |
| 0                         | 0000:42:00.0  | 0           0    / 0          61454/ 65536         |
+===========================+===============+====================================================+
+---------------------------+---------------+----------------------------------------------------+
| NPU     Chip              | Process id    | Process name             | Process memory(MB)      |
+===========================+===============+====================================================+
| 0       0                 | 438562        |                          | 58254                   |
+===========================+===============+====================================================+
| 1       0                 | 438955        |                          | 58254                   |
+===========================+===============+====================================================+
| 2       0                 | 439837        |                          | 58254                   |
+===========================+===============+====================================================+
| 3       0                 | 440783        |                          | 58254                   |
+===========================+===============+====================================================+
| 4       0                 | 438561        |                          | 58040                   |
+===========================+===============+====================================================+
| 5       0                 | 438956        |                          | 58040                   |
+===========================+===============+====================================================+
| 6       0                 | 439753        |                          | 58040                   |
+===========================+===============+====================================================+
| 7       0                 | 440777        |                          | 58040                   |
+===========================+===============+====================================================+

CANN:
package_name=Ascend-cann-toolkit
version=9.2.1
innerversion=V100R001C12SPC002B201
compatible_version=[V100R001C15],[V100R001C23],[V100R001C10],[V100R001C11],[V100R001C12]
arch=aarch64
os=linux
path=/usr/local/Ascend/cann-9.2.1

</details>


### 🐛 Describe the bug

```
export SERVICE_URL="http://127.0.0.1:2999"

curl -sS -w '\nHTTP %{http_code}\n' "$SERVICE_URL/v1/chat/completions" \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "dsv41",
    "messages": [{"role": "user", "content": "What is 1 + 1? Answer briefly."}],
    "chat_template_kwargs": {"reasoning_effort": 50},
    "temperature": 0,
    "max_completion_tokens": 1024
  }'
```

What I've got from my llm service is:
```
{"id": "chatcmpl-8738a20a-10d5-4bc5-ab46-6ff05bae24e7", "object": "chat.completion", "created": 1794555586, "model": "dsv41", "choices": [{"index": 0, "message": {"role": "assistant", "content": " the\":\" from   **I don't know what to do**with\n the empty set,, \\\nas a result of the fact that the number of people in the world is not enough to be a problem?.  The problem is that the number of people in the world is not enough.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.1.", "refusal": null, "annotations": null, "audio": null, "function_call": null, "reasoning": null}, "logprobs": null, "finish_reason": "length", "stop_reason": null, "token_ids": null, "routed_experts": null}], "service_tier": null, "system_fingerprint": "vllm-0.30.0-dp8-ep-2405b3bf", "usage": {"prompt_tokens": 41, "total_tokens": 1065, "completion_tokens": 1024, "prompt_tokens_details": {"cached_tokens": 0}, "completion_tokens_details": null}, "prompt_logprobs": null, "prompt_token_ids": null, "prompt_text": null, "kv_transfer_params": null, "ec_transfer_params": null, "metrics": null}
HTTP 200
```

The case is that whatever I add into my user content, my service always return me with gibberish.
I've checked my sha256sum of all my w4a8 weights download from ModelScope and but all are the same, so it should not be the problem of bad safetensor loaded.
w4a8 weights downloaded from https://www.modelscope.cn/models/Eco-Tech/DeepSeek-V4.1-Flash-1017-w4a8/files

vllm-ascend downloaded from  [v0.30.0.tar.gz](<REDACTED_INTERNAL_URL>)                                 30-Oct-2026 10:27 8.01 GB

1P1D deployed with tutorial: https://docs.vllm.ai/projects/ascend/zh-cn/main/tutorials/models/DeepSeek-V4.1-Flash.html#52-1p1d-pd

[run_dp_template.sh](https://github.com/user-attachments/files/34789422/run_dp_template.sh)

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-11-13T07:56:07Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.30.0`
- **目标**：
  1. 判断该故障在截至 `2026-11-13T07:56:07Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

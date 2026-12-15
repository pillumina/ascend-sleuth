# [Bug]: DP8 场景下量化推理存在精度问题

### Your current environment

<details>
<summary>The output of `python collect_env.py`</summary>

```text
Collecting environment information...
PyTorch version: 2.7.1+cpu
Is debug build: False

OS: Debian GNU/Linux 12 (bookworm) (x86_64)
GCC version: (Debian 12.2.0-14+deb12u1) 12.2.0
Clang version: Could not collect
CMake version: version 4.1.2
Libc version: glibc-2.36

Python version: 3.11.9 (main, Dec 26 2024, 11:08:39) [GCC 12.2.0] (64-bit runtime)
Python platform: Linux-5.10.135.bsk.6-amd64-x86_64-with-glibc2.36

CPU:
Architecture:                    x86_64
CPU op-mode(s):                  32-bit, 64-bit
Address sizes:                   46 bits physical, 57 bits virtual
Byte Order:                      Little Endian
CPU(s):                          180
On-line CPU(s) list:             0-179
Vendor ID:                       GenuineIntel
BIOS Vendor ID:                  QEMU
Model name:                      Intel(R) Xeon(R) Platinum 8457C
BIOS Model name:                 pc-i440fx-5.2  CPU @ 0.0GHz
BIOS CPU family:                 1
CPU family:                      6
Model:                           143
Thread(s) per core:              2
Core(s) per socket:              45
Socket(s):                       2
Stepping:                        8
BogoMIPS:                        5199.82
Flags:                           fpu vme de pse tsc msr pae mce cx8 apic sep mtrr pge mca cmov pat pse36 clflush mmx fxsr sse sse2 ss ht syscall nx pdpe1gb rdtscp lm constant_tsc rep_good nopl xtopology nonstop_tsc cpuid pni pclmulqdq monitor ssse3 fma cx16 pcid sse4_1 sse4_2 x2apic movbe popcnt tsc_deadline_timer aes xsave avx f16c rdrand hypervisor lahf_lm abm 3dnowprefetch cpuid_fault invpcid_single ssbd ibrs ibpb stibp ibrs_enhanced fsgsbase tsc_adjust bmi1 avx2 smep bmi2 erms invpcid avx512f avx512dq rdseed adx smap avx512ifma clflushopt clwb avx512cd sha_ni avx512bw avx512vl xsaveopt xsavec xgetbv1 xsaves avx_vnni avx512_bf16 wbnoinvd arat avx512vbmi umip pku ospke waitpkg avx512_vbmi2 gfni vaes vpclmulqdq avx512_vnni avx512_bitalg avx512_vpopcntdq rdpid cldemote movdiri movdir64b fsrm md_clear serialize tsxldtrk arch_lbr amx_bf16 avx512_fp16 amx_tile amx_int8 arch_capabilities
Hypervisor vendor:               KVM
Virtualization type:             full
L1d cache:                       4.2 MiB (90 instances)
L1i cache:                       2.8 MiB (90 instances)
L2 cache:                        180 MiB (90 instances)
L3 cache:                        195 MiB (2 instances)
NUMA node(s):                    2
NUMA node0 CPU(s):               0-89
NUMA node1 CPU(s):               90-179
Vulnerability Itlb multihit:     Not affected
Vulnerability L1tf:              Not affected
Vulnerability Mds:               Not affected
Vulnerability Meltdown:          Not affected
Vulnerability Mmio stale data:   Not affected
Vulnerability Retbleed:          Not affected
Vulnerability Spec store bypass: Mitigation; Speculative Store Bypass disabled via prctl and seccomp
Vulnerability Spectre v1:        Mitigation; usercopy/swapgs barriers and __user pointer sanitization
Vulnerability Spectre v2:        Mitigation; Enhanced IBRS, IBPB conditional, RSB filling
Vulnerability Srbds:             Not affected
Vulnerability Tsx async abort:   Mitigation; TSX disabled

Versions of relevant libraries:
[pip3] numpy==1.26.4
[pip3] pyzmq==27.1.0
[pip3] torch==2.7.1+cpu
[pip3] torch_npu==2.7.1
[pip3] torchvision==0.22.1+cpu
[pip3] transformers==4.57.1
[conda] Could not collect
vLLM Version: 0.11.0
vLLM Ascend Version: 0.11.0rc2.dev6+g51e5806d7 (git sha: 51e5806d7)

ENV Variables:
ASCEND_TOOLKIT_HOME=/usr/local/Ascend/ascend-toolkit/latest
ASCEND_OPP_PATH=/usr/local/Ascend/ascend-toolkit/latest/opp
LD_LIBRARY_PATH=/usr/local/Ascend/ascend-toolkit/latest/lib64:/usr/local/Ascend/ascend-toolkit/latest/lib64/plugin/opskernel:/usr/local/Ascend/ascend-toolkit/latest/lib64/plugin/nnengine:/usr/local/Ascend/driver/lib64:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64/driver:
ASCEND_AICPU_PATH=/usr/local/Ascend/ascend-toolkit/latest
ASCEND_HOME_PATH=/usr/local/Ascend/ascend-toolkit/latest
TORCH_DEVICE_BACKEND_AUTOLOAD=1
PYTORCH_NVML_BASED_CUDA_CHECK=1
TORCHINDUCTOR_COMPILE_THREADS=1


NPU:
+------------------------------------------------------------------------------------------------+
| npu-smi 25.0.rc1.2               Version: 25.0.rc1.2                                           |
+---------------------------+---------------+----------------------------------------------------+
| NPU   Name                | Health        | Power(W)    Temp(C)           Hugepages-Usage(page)|
| Chip                      | Bus-Id        | AICore(%)   Memory-Usage(MB)  HBM-Usage(MB)        |
+===========================+===============+====================================================+
| 0     910B2C              | OK            | 89.2        56                0    / 0             |
| 0                         | 0000:75:01.0  | 0           0    / 0          58480/ 65536         |
+===========================+===============+====================================================+
| 1     910B2C              | OK            | 96.9        55                0    / 0             |
| 0                         | 0000:6F:01.0  | 0           0    / 0          58254/ 65536         |
+===========================+===============+====================================================+
| 2     910B2C              | OK            | 90.4        54                0    / 0             |
| 0                         | 0000:71:01.0  | 0           0    / 0          58253/ 65536         |
+===========================+===============+====================================================+
| 3     910B2C              | OK            | 98.1        56                0    / 0             |
| 0                         | 0000:6B:01.0  | 0           0    / 0          58253/ 65536         |
+===========================+===============+====================================================+
| 4     910B2C              | OK            | 90.5        53                0    / 0             |
| 0                         | 0000:69:01.0  | 0           0    / 0          58252/ 65536         |
+===========================+===============+====================================================+
| 5     910B2C              | OK            | 99.3        56                0    / 0             |
| 0                         | 0000:67:01.0  | 0           0    / 0          58252/ 65536         |
+===========================+===============+====================================================+
| 6     910B2C              | OK            | 92.2        53                0    / 0             |
| 0                         | 0000:65:01.0  | 0           0    / 0          58254/ 65536         |
+===========================+===============+====================================================+
| 7     910B2C              | OK            | 97.4        55                0    / 0             |
| 0                         | 0000:73:01.0  | 0           0    / 0          58252/ 65536         |
+===========================+===============+====================================================+
| 8     910B2C              | OK            | 91.9        54                0    / 0             |
| 0                         | 0000:75:02.0  | 0           0    / 0          3197 / 65536         |
+===========================+===============+====================================================+
| 9     910B2C              | OK            | 101.6       56                0    / 0             |
| 0                         | 0000:6F:02.0  | 0           0    / 0          3197 / 65536         |
+===========================+===============+====================================================+
| 10    910B2C              | OK            | 94.2        56                0    / 0             |
| 0                         | 0000:71:02.0  | 0           0    / 0          3197 / 65536         |
+===========================+===============+====================================================+
| 11    910B2C              | OK            | 94.5        58                0    / 0             |
| 0                         | 0000:6B:02.0  | 0           0    / 0          3197 / 65536         |
+===========================+===============+====================================================+
| 12    910B2C              | OK            | 97.4        53                0    / 0             |
| 0                         | 0000:69:02.0  | 0           0    / 0          3197 / 65536         |
+===========================+===============+====================================================+
| 13    910B2C              | OK            | 94.0        55                0    / 0             |
| 0                         | 0000:67:02.0  | 0           0    / 0          3197 / 65536         |
+===========================+===============+====================================================+
| 14    910B2C              | OK            | 93.5        53                0    / 0             |
| 0                         | 0000:65:02.0  | 0           0    / 0          3198 / 65536         |
+===========================+===============+====================================================+
| 15    910B2C              | OK            | 95.0        55                0    / 0             |
| 0                         | 0000:73:02.0  | 0           0    / 0          3198 / 65536         |
+===========================+===============+====================================================+
+---------------------------+---------------+----------------------------------------------------+
| NPU     Chip              | Process id    | Process name             | Process memory(MB)      |
+===========================+===============+====================================================+
| 0       0                 | 2186338       |                          | 55135                   |
+===========================+===============+====================================================+
| 1       0                 | 2186332       |                          | 54909                   |
+===========================+===============+====================================================+
| 2       0                 | 2186337       |                          | 54909                   |
+===========================+===============+====================================================+
| 3       0                 | 2186333       |                          | 54909                   |
+===========================+===============+====================================================+
| 4       0                 | 2186335       |                          | 54909                   |
+===========================+===============+====================================================+
| 5       0                 | 2186334       |                          | 54909                   |
+===========================+===============+====================================================+
| 6       0                 | 2186336       |                          | 54909                   |
+===========================+===============+====================================================+
| 7       0                 | 2186331       |                          | 54909                   |
+===========================+===============+====================================================+
| No running processes found in NPU 8                                                            |
+===========================+===============+====================================================+
| No running processes found in NPU 9                                                            |
+===========================+===============+====================================================+
| No running processes found in NPU 10                                                           |
+===========================+===============+====================================================+
| No running processes found in NPU 11                                                           |
+===========================+===============+====================================================+
| No running processes found in NPU 12                                                           |
+===========================+===============+====================================================+
| No running processes found in NPU 13                                                           |
+===========================+===============+====================================================+
| No running processes found in NPU 14                                                           |
+===========================+===============+====================================================+
| No running processes found in NPU 15                                                           |
+===========================+===============+====================================================+

CANN:
package_name=Ascend-cann-toolkit
version=8.3.RC1
innerversion=V100R001C23SPC001B235
compatible_version=[V100R001C15],[V100R001C18],[V100R001C19],[V100R001C20],[V100R001C21],[V100R001C23]
arch=x86_64
os=linux
path=/usr/local/Ascend/ascend-toolkit/8.3.RC1/x86_64-linux
```

</details>


### 🐛 Describe the bug

模型：qwen3-30B
使用msModelslim量化模型
启动命令：
export VLLM_USE_V1=1
export ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7
export HCCL_OP_EXPANSION_MODE="AIV"
export VLLM_ASCEND_ENABLE_FLASHCOMM=1
export HCCL_BUFFSIZE=1024
export OMP_PROC_BIND=false
export OMP_NUM_THREADS=10
export PYTORCH_NPU_ALLOC_CONF=expandable_segments:True
export VLLM_VERSION=0.11.0

python -m vllm.entrypoints.openai.api_server  \
       --model /Qwen3-30B_quant \
       --served-model-name Qwen3 \
       --trust-remote-code \
       --max-num-seqs 128 \
       --max-model-len 32768 \
       --max-num-batched-tokens 16384 \
       --data-parallel-size 8 \
       --tensor-parallel-size 1 \
       --port 9082 \
       --distributed_executor_backend "mp" \
       --async-scheduling True \
       --gpu-memory-utilization 0.9 \
       --enable-prefix-caching \
       --quantization ascend \
       --enable-expert-parallel

curl命令：
curl http://localhost:9082/v1/chat/completions -H "Content-Type: application/json" -d '{
  "model": "Qwen3",
  "messages": [
    {"role": "user", "content": "Give me a short introduction to large language models."}
  ],
  "temperature": 0.6,
  "top_p": 0.95,
  "top_k": 20,
  "max_tokens": 4096
}'

返回结果：

[image attachment omitted]

dp=2时，返回正常

---

## 评测任务说明
- **时间截断（`as-of`）**：`2025-11-19T07:51:01Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.11.0rc1`
- **目标**：
  1. 判断该故障在截至 `2025-11-19T07:51:01Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

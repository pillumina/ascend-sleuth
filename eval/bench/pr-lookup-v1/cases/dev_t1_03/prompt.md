# [Bug]: W8A8-MXFP8 + MRv2 EPLB silently corrupts the model after the first rearrangement on A5

### Your current environment

<details>
<summary>The output of `python collect_env.py`</summary>

```text
PyTorch version: 2.10.0+cpu
Is debug build: False

OS: openEuler 24.03 (LTS-SP4) (aarch64)
GCC version: (GCC) 12.3.1 (openEuler 12.3.1-110.oe2403sp4)
Clang version: 17.0.6 ( 17.0.6-67.oe2403sp4)
CMake version: version 4.4.4
Libc version: glibc-2.38

Python version: 3.11.10 (main, Oct 19 2026, 04:45:24) [GCC 12.3.1 (openEuler 12.3.1-110.oe2403sp4)] (64-bit runtime)
Python platform: Linux-6.6.0-145.3.34.165.oe2403sp3.aarch64-aarch64-with-glibc2.38

CPU:
Architecture:                         aarch64
CPU op-mode(s):                       64-bit
Byte Order:                           Little Endian
CPU(s):                               384
On-line CPU(s) list:                  0-383
Vendor ID:                            HiSilicon
BIOS Vendor ID:                       HiSilicon
Model name:                           -
BIOS Model name:                      Kunpeng 950 7592C To Be Filled By O.E.M. CPU @ 2.3GHz
BIOS CPU family:                      280
Model:                                0
Thread(s) per core:                   2
Core(s) per socket:                   96
Socket(s):                            2
Stepping:                             0x0
Frequency boost:                      disabled
CPU(s) scaling MHz:                   100%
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
[pip3] mypy==1.11.1
[pip3] mypy_extensions==1.1.0
[pip3] numpy==1.26.4
[pip3] onnx==1.23.2
[pip3] pyzmq==27.2.0
[pip3] sentence-transformers==6.1.0
[pip3] skl2onnx==1.20.0
[pip3] torch==2.10.0
[pip3] torch_npu==2.10.0.post7
[pip3] torchaudio==2.10.0
[pip3] torchvision==0.25.0
[pip3] transformers==5.14.1
[pip3] zmq==0.0.0
[conda] Could not collect
vLLM Version: 0.30.0
vLLM Ascend Version: 0.30.0rc2.dev157+gd4ad49796.d20261018 (git sha: d4ad49796, date: 20261018)

ENV Variables:
ATB_OPSRUNNER_KERNEL_CACHE_TILING_SIZE=10240
ATB_OPSRUNNER_KERNEL_CACHE_LOCAL_COUNT=1
ATB_STREAM_SYNC_EVERY_RUNNER_ENABLE=0
ATB_OPSRUNNER_SETUP_CACHE_ENABLE=1
ATB_WORKSPACE_MEM_ALLOC_GLOBAL=0
ATB_DEVICE_TILING_BUFFER_BLOCK_NUM=32
ATB_STREAM_SYNC_EVERY_KERNEL_ENABLE=0
ATB_OPSRUNNER_KERNEL_CACHE_GLOABL_COUNT=5
ATB_HOME_PATH=/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1
ASCEND_TOOLKIT_HOME=/usr/local/Ascend/cann-9.2.0
ATB_COMPARE_TILING_EVERY_KERNEL=0
ASCEND_OPP_PATH=/usr/local/Ascend/cann-9.2.0/opp
LD_LIBRARY_PATH=/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/lib:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/examples:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/tests/atbopstest:/usr/local/Ascend/ascend-toolkit/latest/tools/aml/lib64:/usr/local/Ascend/ascend-toolkit/latest/tools/aml/lib64/plugin:/usr/local/Ascend/ascend-toolkit/latest/lib64:/usr/local/Ascend/ascend-toolkit/latest/lib64/plugin/opskernel:/usr/local/Ascend/ascend-toolkit/latest/lib64/plugin/nnengine:/usr/local/Ascend/ascend-toolkit/latest/opp/built-in/op_impl/ai_core/tbe/op_tiling:/usr/local/Ascend/driver/lib64/common/:/usr/local/Ascend/driver/lib64/driver/:/usr/local/lib::/usr/local/Ascend/ascend-toolkit/latest/aarch64-linux/devlib:/usr/lib64
ASCEND_AICPU_PATH=/usr/local/Ascend/cann-9.2.0
ATB_OPSRUNNER_KERNEL_CACHE_TYPE=3
ATB_RUNNER_POOL_SIZE=64
ATB_STREAM_SYNC_EVERY_OPERATION_ENABLE=0
ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.0
ATB_MATMUL_SHUFFLE_K_ENABLE=1
ATB_LAUNCH_KERNEL_WITH_TILING=1
ATB_WORKSPACE_MEM_ALLOC_ALG_TYPE=1
ATB_HOST_TILING_BUFFER_BLOCK_NUM=128
ATB_SHARE_MEMORY_NAME_SUFFIX=
ASCEND_CUSTOM_OPP_PATH=/usr/local/python3.11.10/lib/python3.11/site-packages/fla_npu/opp/vendors/fla_npu_transformer:/usr/local/python3.11.10/lib/python3.11/site-packages/fla_npu/opp/vendors/fla_npu_transformer/op_api/lib
TORCH_DEVICE_BACKEND_AUTOLOAD=1
VLLM_DISABLE_SHARED_EXPERTS_STREAM=1
TORCHINDUCTOR_CACHE_DIR=/tmp/torchinductor_root
VLLM_USE_BREAKABLE_CUDAGRAPH=0
PYTORCH_NVML_BASED_CUDA_CHECK=1
TORCHINDUCTOR_COMPILE_THREADS=1


NPU:
+------------------------------------------------------------------------------------------------------------------+
| npu-smi 26.2.0.b021                              Version: 26.2.0.b021                                            |
+--------+------------------+---------------+----------------------------------------------------------------------+
| NPU ID | Name             | Health        | Power(W)              Temp(C)                  Hugepages-Usage(page) |
|        |                  | Bus-Id        | NPU Util(%)           Memory-Usage(MB)         HBM-Usage(MB)         |
+========+==================+===============+======================================================================+
| 0      | Ascend950DT      | Warning       | 392.4                 53                       0     / 0             |
|        |                  | NA            | 0                     0     / 0                4796  / 98304         |
+===========================+===============+======================================================================+
| 1      | Ascend950DT      | OK            | 391.0                 51                       0     / 0             |
|        |                  | NA            | 0                     0     / 0                4801  / 98304         |
+===========================+===============+======================================================================+
| 2      | Ascend950DT      | OK            | 391.3                 52                       0     / 0             |
|        |                  | NA            | 0                     0     / 0                4799  / 98304         |
+===========================+===============+======================================================================+
| 3      | Ascend950DT      | OK            | 396.3                 51                       0     / 0             |
|        |                  | NA            | 0                     0     / 0                4805  / 98304         |
+===========================+===============+======================================================================+
| 4      | Ascend950DT      | Warning       | 398.3                 52                       0     / 0             |
|        |                  | NA            | 0                     0     / 0                93151 / 98304         |
+===========================+===============+======================================================================+
| 5      | Ascend950DT      | OK            | 398.4                 54                       0     / 0             |
|        |                  | NA            | 0                     0     / 0                92335 / 98304         |
+===========================+===============+======================================================================+
| 6      | Ascend950DT      | OK            | 395.1                 48                       0     / 0             |
|        |                  | NA            | 0                     0     / 0                92329 / 98304         |
+===========================+===============+======================================================================+
| 7      | Ascend950DT      | Warning       | 400.3                 53                       0     / 0             |
|        |                  | NA            | 0                     0     / 0                92343 / 98304         |
+===========================+===============+======================================================================+
+---------------------------+---------------+----------------------------------------------------------------------+
| NPU ID                    | Process id    | Process name       | Process memory(MB)    | Process id in container |
+===========================+===============+======================================================================+
| No running processes found in NPU 0                                                                              |
+===========================+===============+======================================================================+
| No running processes found in NPU 1                                                                              |
+===========================+===============+======================================================================+
| No running processes found in NPU 2                                                                              |
+===========================+===============+======================================================================+
| No running processes found in NPU 3                                                                              |
+===========================+===============+======================================================================+
| 4                         | 559045        |                    | 302                   | 153206                  |
| 4                         | 563263        |                    | 87465                 | 154005                  |
| 4                         | 551844        |                    | 302                   | 152058                  |
| 4                         | 559044        |                    | 302                   | 153205                  |
+===========================+===============+======================================================================+
| 5                         | 565744        |                    | 87467                 | 154483                  |
+===========================+===============+======================================================================+
| 6                         | 563262        |                    | 87466                 | 154004                  |
+===========================+===============+======================================================================+
| 7                         | 565749        |                    | 87468                 | 154484                  |
+===========================+===============+======================================================================+

CANN:
package_name=Ascend-cann-toolkit
version=9.2.0
innerversion=V100R001C12SPC001B237
compatible_version=[V100R001C15],[V100R001C23],[V100R001C10],[V100R001C11],[V100R001C12]
arch=aarch64
os=linux
path=/usr/local/Ascend/cann-9.2.0
```

</details>


### 🐛 Describe the bug

On `releases/v0.30.0`, MRv2 EPLB with a W8A8-MXFP8 MoE checkpoint serves correctly until the first
expert rearrangement is committed, and produces garbage afterwards. There is no error, no warning
and no failed request: the server stays healthy and keeps answering.

Build: `vllm_ascend 0.30.0rc2.dev157+gd4ad49796.d20261018` (`d4ad49796`), so #18436, #18718 and
#18788 are all in. Hardware: A5, 4 cards, Qwen3-30B-A3B W8A8-MXFP8, DP2/TP2 (EP4), MRv2, STAIR,
`num_redundant_experts 4`.

### Symptom

Same server process, greedy, one request at a time, identical prompts before and after. The only
thing in between is a load run long enough to trigger rearrangement.

Before any commit:

```
'The capital of France is'  -> 'Paris. The capital of France is Paris. ...'
'The square root of 144 is' -> '12. The square root of 144 is 12'
8/8 correct
```

After a run in which 9 `Ascend async EPLB cycle committed` lines appear:

```
'The capital of France is'                  -> 'cancer cancer cancer cancer cancer ...'
'The largest planet in our solar system is' -> '的艺术 \r\n \r\n \r\n的艺术 ...'
'The chemical symbol for gold is'           -> 'anthem nihil \r\n nihil nihil cancer ...'
0/8 correct
```

### Controls

Same box, same checkpoint, same load in all three:

| Configuration | Output afterwards |
|---|---|
| no EPLB | correct |
| EPLB, `step_interval 1000000` (no rearrangement happens) | correct |
| EPLB, `step_interval 600` (9 commits) | garbage |

So it is not the checkpoint and not the load. It appears only once expert weights are actually
migrated.

The two open expert-transfer format PRs do not appear to cover it. #18015's format-preserving
allocator (`_empty_like_preserving_npu_format` in `routed_experts.py`) is already present on
this branch. I also tried #18035 on top of this build and the result was unchanged — note its
`patch_eplb.py` hunk is written against `main`, which differs from this branch there, so treat
that as a partial rather than a clean application.

### Reproduction

```shell
export VLLM_USE_V2_MODEL_RUNNER=1
export HCCL_BUFFSIZE=1024
export PYTORCH_NPU_ALLOC_CONF=expandable_segments:True

vllm serve <mxfp8 checkpoint> --quantization ascend --served-model-name qwen \
  --max-model-len 8192 -dp 2 -tp 2 --enable-expert-parallel \
  --max-num-seqs 32 --max-num-batched-tokens 8192 --no-enable-prefix-caching \
  --enable-eplb --eplb-config.policy stair --eplb-config.num_redundant_experts 4 \
  --eplb-config.window_size 200 --eplb-config.step_interval 600
```

Send a few greedy prompts, drive load until at least one cycle commits, send the same prompts again.

### Possible starting point

In `AscendW8A8MXFP8FusedMoEMethod.process_weights_after_loading`, the EPLB list path treats weights
and scales differently:

```python
weight_nd = weight.data.transpose(1, 2).contiguous()
scale_nd = scale_nd.transpose(1, 2).contiguous()
weight_list = []
for expert in weight_nd.unbind(dim=0):
    expert = expert.clone()
    if expert.device.type == "npu":
        torch_npu.npu_format_cast_(expert, ACL_FORMAT_FRACTAL_NZ,
                                   customize_dtype=torch.float8_e4m3fn)
    weight_list.append(expert)
...
scale_list = [expert.clone() for expert in scale_nd.unbind(dim=0)]
```

The weights end up in `FRACTAL_NZ`, the scales stay ND. The non-EPLB path in the same function
instead sends both through `maybe_trans_nz_with_scale(weight, target_scale, transpose_dims=(1, 2),
customize_dtype=torch.float8_e4m3fn)`.

The static layout is evidently fine, since inference is correct until the first commit. What I
would check is whether the EPLB transfer handles a list of `FRACTAL_NZ` weights and a list of ND
scales consistently — a migration that moves one correctly and the other incorrectly would produce
exactly this: correct before the first commit, garbage after.

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-10-27T08:22:00Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.30.0rc2`, `v0.30.0`
- **目标**：
  1. 判断该故障在截至 `2026-10-27T08:22:00Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

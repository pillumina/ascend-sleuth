# [Bug]: [310P] determine_available_memory() charges other processes' memory to the current instance, yielding negative  available KV cache

### Your current environment

<details>
<summary>The output of `python collect_env.py`</summary>

```text
   Collecting environment information...
   ==============================
           System Info
   ==============================
   OS                           : Ubuntu 22.04.5 LTS (aarch64)
   GCC version                  : (Ubuntu 11.4.0-1ubuntu1~22.04.3) 11.4.0
   Clang version                : Could not collect
   CMake version                : version 4.4.2
   Libc version                  : glibc-2.35

   ==============================
          PyTorch Info
   ==============================
   PyTorch version              : 2.10.0+cpu
   Is debug build               : False
   CUDA used to build PyTorch   : None
   ROCM used to build PyTorch   : N/A
   XPU used to build PyTorch    : N/A

   ==============================
         Python Environment
   ==============================
   Python version               : 3.12.13 (main, Aug  3 2026, 05:29:14) [GCC 11.4.0] (64-bit runtime)
   Python platform              : Linux-6.8.0-40-generic-aarch64-with-glibc2.35

   ==============================
             CPU Info
   ==============================
   lscpu: failed to determine number of CPUs: /sys/devices/system/cpu/possible: No such file or directory

   ==============================
   Versions of relevant libraries
   ==============================
   [pip3] numpy==1.26.4
   [pip3] pyzmq==27.1.0
   [pip3] torch==2.10.0+cpu
   [pip3] torch_npu==2.10.0.post4
   [pip3] torchaudio==2.10.0+cpu
   [pip3] torchvision==0.25.0+cpu
   [pip3] transformers==5.5.4
   [conda] Could not collect

   ==============================
            vLLM Info
   ==============================
   ROCM Version                 : Could not collect
   vLLM Version                 : 0.23.0
   vLLM Build Flags:
     CUDA Archs: Not Set; ROCm: Disabled; XPU: Disabled
   GPU Topology:
     Could not collect
```
</details>

   ### 🐛 Describe the bug

   `NPUWorker310.determine_available_memory()` mixes two different memory-accounting scopes: an **absolute whole-device**
 value (`total_memory - free_memory - torch_memory`) and a **per-profiling delta** (`profile_result.non_torch_increase`).
 Their difference approximates *the memory held by other processes on the same device*, and this value is then deducted again
 from the KV-cache budget before being halved.

   As a result, whenever another process occupies the same NPU, the reported available KV cache memory becomes negative and
 `EngineCore` fails to start. Single-tenant runs are also affected: the driver reserve is deducted twice, so the usable
 `--max-model-len` is underestimated.

   **Environment:** Atlas 300I Pro (310P3), 2 × 21527 MB, sparse device nodes `/dev/davinci0` and `/dev/davinci2`, driver/HDK
 25.2.0, CANN 9.1.0, image `quay.io/ascend/vllm-ascend:v0.23.0-310p`, file `vllm_ascend/worker/worker_310p.py`.

   #### Steps to reproduce

   Two independent vLLM instances on the same NPU. Instance A holds most of the device; instance B starts with a
 `--gpu-memory-utilization` low enough to pass the free-memory check in `_init_device()`:

   ```bash
   # A: TP2 instance occupying both devices
   export ASCEND_RT_VISIBLE_DEVICES=0,1
   vllm serve /workspace/models/llm/qwen-14b/TP2/Qwen3-14B-w8a8sc-310-vllm-tp2 \
     --host 0.0.0.0 --port 9998 --dtype float16 --quantization ascend \
     --tensor-parallel-size 2 --served-model-name qwen14 \
     --gpu-memory-utilization 0.85 --enforce-eager \
     --load-format sharded_state --max-model-len 8192

   # B: second instance on device 0, low util so that the startup check passes
   export ASCEND_RT_VISIBLE_DEVICES=0
   vllm serve /workspace/models/llm/qwen-8b/TP1/Qwen3-8B-w8a8sc-310-vllm-tp1 \
     --host 0.0.0.0 --port 9997 --dtype float16 --quantization ascend \
     --served-model-name probe \
     --gpu-memory-utilization 0.20 \
     --load-format sharded_state --max-model-len 512
   ```

   #### Actual result

   ```
   (EngineCore pid=1329) INFO 10-25 01:49:36 [default_loader.py:397] Loading weights took 4.54 seconds
   (EngineCore pid=1329) INFO 10-25 01:49:38 [model_runner_v1.py:3794] Loading model weights took 1.4226 GB
   (EngineCore pid=1329) INFO 10-25 01:49:38 [model_runner_v1.py:3821] Model runner load_model total time: 6.71 seconds
   (EngineCore pid=1329) INFO 10-25 01:49:41 [worker_310p.py:118] Available KV cache memory: -6.32 GiB (halved for workspace)
   (EngineCore pid=1329) ERROR 10-25 01:49:41 [core.py:1195] EngineCore failed to start.
   ```

   The startup free-memory check **passes** (free ≈ 4.3 GiB ≥ `0.20 × 21.02 = 4.20 GiB`); the failure appears only later, with
 a negative value. The log above was captured with a 0.6B embedding checkpoint (1.42 GB weights); the same happens with any
 generate-mode model.

   #### Analysis

   ```python
   free_memory, total_memory = torch.npu.mem_get_info()      # whole-device view
   torch_memory = torch.npu.memory_reserved()                # this-process view
   non_torch_memory_before_empty_cache = total_memory - free_memory - torch_memory
   self.non_torch_memory = profile_result.non_torch_increase
   non_torch_memory_cleared_by_empty_cache = non_torch_memory_before_empty_cache - self.non_torch_memory
   self.available_kv_cache_memory_bytes = (
       self.requested_memory - profile_result.non_kv_cache_memory - non_torch_memory_cleared_by_empty_cache
   ) // 2
   ```

   Two problems:

   1. **Mixed subjects.** `total_memory - free_memory` is *whole-device* usage (other processes + driver + self), while
 `torch.npu.memory_reserved()` is *this process* only. The remainder is therefore ≈ *other processes' footprint + driver
 reserve*, not "non-torch memory of this process".

   2. **Mixed units.** `self.non_torch_memory` is assigned `profile_result.non_torch_increase`, which is a *delta*
 (`after_profile.non_torch_memory - before_profile.non_torch_memory`, see `vllm/utils/mem_utils.py`). Subtracting a delta from
 an absolute whole-device value yields a meaningless quantity that degenerates to ≈ the other processes' footprint. The field
 name `non_torch_memory` suggests it was meant to be an absolute value, so this looks like a porting/refactor artifact.

   That value is then subtracted again from the KV budget and halved.

   **Quantitative reconciliation** (`util = 0.20`, 21.02 GiB device):

   ```
   raw = -6.32 × 2 = -12.64 GiB = requested - non_kv_cache - cleared
   requested = 0.20 × 21.02              = 4.20 GiB
   non_kv_cache (weights + peak delta)   ≈ 1.45 GiB
   ⇒ cleared                             ≈ 15.39 GiB
   ```

   `15.39 GiB` matches the memory held by the other process on that device (cross-checked with `npu-smi info` and
 `torch.npu.mem_get_info()`), confirming that another process' memory is being charged to the current instance.

   #### Expected behavior

   `available_kv_cache_memory` should only account for this instance's own footprint, as in the upstream implementation
 (`requested_memory - profile_result.non_kv_cache_memory`, all in delta / per-process scope), and must be independent of how
 much memory other processes hold.

   #### Impact

   * Any deployment where the device already hosts another process (a second vLLM instance, an unrelated `llama-server`, ...)
 fails to start, with an error message that suggests tuning `--gpu-memory-utilization` / `--max-model-len`, which cannot help.
   * Single-tenant runs are also affected: the driver reserve (~1.85 GiB, which is neither free nor part of
 `torch.npu.memory_reserved()`) is deducted an extra time, so the reported KV budget and the usable `--max-model-len` are
 underestimated.
 ```

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-10-25T03:13:07Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.30.0`
- **目标**：
  1. 判断该故障在截至 `2026-10-25T03:13:07Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

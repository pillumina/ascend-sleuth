# [Bug]: Qwen3 MoE retains upstream FusedMoE factory when imported before the Ascend patch (v0.26.0rc1)

### Your current environment

Reproduced on Ascend A3 with the following versions, collected directly from the runtime and source checkouts:

| Component | Version / revision |
| --- | --- |
| vLLM | `0.26.0`, `568afb3a13806beb53bb2e6bd518269357b237c0` |
| vLLM-Ascend | `0.26.0rc1`, `f2f74a16c3c50a76f4349d807918e83edec1e35c` |
| Python | `3.12.13` |
| PyTorch | `2.10.0+cpu` |
| torch-npu | `2.10.0.post4` |
| CANN | `9.1.0` |
| Driver / npu-smi | `25.5.1` |
| Model | `Qwen/Qwen3-Coder-30B-A3B-Instruct`, BF16 |
| Parallelism | TP4, reproduced with EP enabled and disabled |

The vLLM-Ascend checkout and vLLM MoE implementation were unmodified. The serving reproduction used an environment with additional frontend changes and a Python `runpy` launcher with a `__main__` guard; a stock CLI launch in a pristine environment has not been verified. The independent import-order reproducer below needs no application code, model checkpoint, or private data. The table lists verified environment fields rather than a full `collect_env.py` dump.

### 🐛 Describe the bug

When `vllm.model_executor.models.qwen3_moe` is imported before `vllm_ascend.patch.platform.patch_fused_moe`, it retains the original upstream `FusedMoE` factory. The Ascend patch updates the package and layer bindings, but does not update the reference already imported into the Qwen3 module. Model construction subsequently uses the upstream MoE runner instead of the Ascend runner, and startup fails during `profile_run()` before serving any requests.

The visible exception is:

```text
AttributeError: 'UnquantizedFusedMoEMethod' object has no attribute 'is_monolithic'. Did you mean: 'apply_monolithic'?
```

The property actually exists. Calling its descriptor directly reveals the underlying exception:

```text
AttributeError: 'NoneType' object has no attribute 'is_monolithic'
```

The upstream method's `experts_cls` is `None`. The normal attribute lookup masks that inner exception through `torch.nn.Module.__getattr__`.

#### Minimal reproduction of the stale factory binding

Run this in a fresh process with the versions above. This reproduces the binding problem without constructing the model or loading weights:

```python
import vllm.model_executor.layers.fused_moe as pkg
import vllm.model_executor.layers.fused_moe.layer as layer
import vllm.model_executor.models.qwen3_moe as qwen3

original = layer.FusedMoE

import vllm_ascend.patch.platform.patch_fused_moe as patch

print("layer patched:", layer.FusedMoE is patch._ascend_FusedMoE)
print("package patched:", pkg.FusedMoE is patch._ascend_FusedMoE)
print("Qwen3 patched:", qwen3.FusedMoE is patch._ascend_FusedMoE)
print("Qwen3 still uses original:", qwen3.FusedMoE is original)
```

Observed:

```text
layer patched: True
package patched: True
Qwen3 patched: False
Qwen3 still uses original: True
```

Expected: Qwen3 model construction should use the Ascend factory once the Ascend platform patch is installed, including when the model module has already been imported.

#### Startup reproduction and diagnostics

The full serving configuration used TP4, EP, BF16, `max_model_len=65536`, `max_num_batched_tokens=2048`, `max_num_seqs=256`, `gpu_memory_utilization=0.6`, prefix caching, and `FULL_DECODE_ONLY` graphs. Disabling EP still reproduced the same failure. A reduced TP4+EP run also reproduced it with dummy weights, `max_model_len=4096`, `max_num_batched_tokens=128`, `max_num_seqs=8`, and capture sizes `[1, 2, 4, 8]`.

Relevant call chain from the failing TP4+EP startup (condensed from the worker traceback):

```text
vllm_ascend/worker/worker.py:546, determine_available_memory
    self.model_runner.profile_run()
vllm_ascend/worker/model_runner_v1.py:3590, profile_run
    self._dummy_run(mc2_tokens_capacity, with_prefill=True, is_profile=True)
vllm_ascend/worker/model_runner_v1.py:3525, _dummy_run
    outputs = self._model_forward(...)
vllm/model_executor/models/qwen3_moe.py:232, forward
    final_hidden_states = self.experts(...)
vllm/model_executor/layers/fused_moe/runner/moe_runner.py:830, _forward_impl
    shared_output, hidden_states = self._apply_quant_method(...)
vllm/model_executor/layers/fused_moe/runner/moe_runner.py:564, _apply_quant_method
    if self.routed_experts.quant_method.is_monolithic:
torch/nn/modules/module.py:1965, __getattr__
    raise AttributeError(...)
AttributeError: 'UnquantizedFusedMoEMethod' object has no attribute 'is_monolithic'
```

Instrumentation at `_apply_quant_method` confirmed that `quant_method` was the upstream `vllm.model_executor.layers.fused_moe.unquantized_fused_moe_method.UnquantizedFusedMoEMethod`, and the routed-experts object was the upstream `RoutedExperts`. The `is_monolithic` descriptor was present on the class, but evaluating it directly failed because `experts_cls` was `None`.

# After the existing FusedMoE assignments:
_qwen3_moe = sys.modules.get("vllm.model_executor.models.qwen3_moe")
if (
    _qwen3_moe is not None
    and getattr(_qwen3_moe, "FusedMoE", None) is _original_FusedMoE
):
    _qwen3_moe.FusedMoE = _ascend_FusedMoE
```

The identity check preserves any explicitly replaced factory. If the module has not yet been imported, subsequent imports pick up the patched package binding. Alternatively, installing the patch earlier or using backend registration could address this more generally for other models that cache the same factory. A regression test should cover both import orders.

Related work: [RFC #13220](https://github.com/vllm-project/vllm-ascend/issues/13220), [PR #13268](https://github.com/vllm-project/vllm-ascend/pull/13268), and [PR #13412](https://github.com/vllm-project/vllm-ascend/pull/13412) discuss MoE integration and BF16 initialization. I did not find an existing report of this particular cached Qwen3 factory reference in the issue/PR search.

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-09-05T00:47:06Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.26.0rc1`
- **目标**：
  1. 判断该故障在截至 `2026-09-05T00:47:06Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

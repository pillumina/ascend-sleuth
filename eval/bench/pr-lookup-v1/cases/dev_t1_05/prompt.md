# [Bug]: KDAStateCopyPlan._launch crashes with "launch expects 21 arguments, got 18" — triton-ascend CompiledKernel direct-launch path signature drift

### Your current environment

```text
Image: quay.nju.edu.cn/ascend/vllm-ascend:v0.32.0rc1-a5-openeuler
vllm: 0.32.0, vllm-ascend: v0.32.0rc1 (a5)
Hardware: Ascend 950DT
Model: Kimi-K3.1-Pro w4a8-mxfp, TP8 x PP3, 3 nodes
```

### 🐛 Describe the bug

The first real forward pass (profiling dummy run or first request) crashes in the KDA linear-attention state-copy kernel launch:

```text
TypeError: launch expects 21 arguments, got 18
  vllm_ascend/models/kimi_k3.py:726 forward_attn_residual
  vllm_ascend/ops/kimi_kda.py:270/695/513 forward/_forward/_run_prefill
  vllm_ascend/ops/kda_state_copy_plan.py:221 gather
  vllm_ascend/ops/kda_state_copy_plan.py:201 _launch
  triton/compiler/compiler.py:523 runner
  triton/backends/ascend/driver.py:242 __call__
```

Root cause: `KDAStateCopyPlan._launch` calls the kernel through the **direct `CompiledKernel[grid](...)` path**. In this image, the upstream triton `compiler.py:523 runner` assembles 18 launch arguments (3 grid dims + stream + function + packed_metadata + launch_metadata + enter/exit hooks + 9 kernel args), while the triton-ascend fork's `driver.py:242` launcher expects 21 — a signature drift between the two layers.

The same kernel launched through the full **JITFunction path** (which `KDAStateCopyPlan.prepare` already uses when compiling its variants at startup) works fine — that is why model startup passes and only the runtime gather/scatter path crashes.

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-11-22T16:00:12Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.30.0`
- **目标**：
  1. 判断该故障在截至 `2026-11-22T16:00:12Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

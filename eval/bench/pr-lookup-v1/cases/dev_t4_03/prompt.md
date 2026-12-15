# [Bug] DFlash2/DSpark + prefix caching corrupt output after a cache hit on Qwen3.8-27B (TP=1) on 0.30/0.31; 0.29 and MTP are fine

### Your current environment

- vLLM 0.31.0 (also reproduced on 0.30.0). vLLM 0.29.0 passes the same test.
- torch 2.13.0+cu130, flashinfer-python/cubin 0.7.0.post1 (0.6.18.post1 on 0.30.0), CUDA 13.3, driver 610.57.04
- 1× RTX PRO 5000 Blackwell 48 GB (sm_120), Ubuntu 24.04, kernel 7.0.0-34
- Target: `Qwen/Qwen3.8-27B` NVFP4 checkpoint, compressed-tensors mixed precision (NVFP4 on the MLP projections, FP8 W8A8 on attention / GDN projections / lm_head, `linear_attn.{in_proj_a,in_proj_b,norm}` and `mtp.*` unquantized via `ignore`)
- Drafter: `z-lab/Qwen3.8-27B-DFlash2` (`DFlash2DraftModel`, sliding_window 2048), `num_speculative_tokens: 7`

### 🐛 Describe the bug

Since 0.30.0, serving Qwen3.8-27B NVFP4 with the DFlash2 drafter and prefix caching enabled produces garbage after a prefix-cache hit. The first requests of a conversation are fine. From the third request on, once the prompt resumes from cached blocks, the model emits a single repeated token (`duct`, over and over) with no coherent content, and the drafter accepts nothing (`SpecDecoding metrics: Mean acceptance length: 1.00, Accepted: 0 tokens`). The same five requests against 0.29.0 come back coherent every time. I have run the comparison twice on each version.

The test is a replay of a real agent conversation: five consecutive chat-completions requests from one session (31,776 / 45,606 / 52,737 / 65,364 / 67,502 prompt tokens, 25 tool schemas, seed 17), sent in order to a fresh engine so each request hits the previous one's prefix. The conversation itself is private, but I can build a synthetic equivalent if that helps.

Serve command (production flags):

```
vllm serve /models/Qwen3.8-27B-NVFP4 --max-model-len 250000 --kv-cache-memory-bytes 17379961324 \
  --max-num-seqs 32 --gpu-memory-utilization 0.92 --kv-cache-dtype fp8 \
  --speculative-config '{"method":"dflash","model":"/models/Qwen3.8-27B-DFlash2","num_speculative_tokens":7}' \
  --enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3 \
  --override-generation-config '{"temperature":1.0,"top_p":0.95,"top_k":20,"min_p":0.0}' --scheduling-policy priority
```

env: `VLLM_USE_DEEP_GEMM=0 VLLM_ENFORCE_STRICT_TOOL_CALLING=false`. Prefix caching on (default), `mamba_cache_mode` resolves to `align`.

### What I tried, to narrow it down

All on 0.31.0, same five requests, fresh engine each time:

| Change | Result |
|---|---|
| nothing (command above) | fails at request 3 |
| PR #57128 applied (the `MambaManager.find_longest_cache_hit` / `drop_eagle_block` fix) | fails |
| `--gdn-prefill-backend triton` instead of FlashInfer | fails |
| `--linear-backend cutlass` (in-tree CUTLASS NVFP4 GEMM) | fails |
| `--linear-backend marlin` (weight-only W4A16, no activation quant) | fails |
| smaller KV pool / 180K window / util 0.94 (copied from my FP8 route) | fails |
| `"disable_eagle_block_drop": true` in the speculative config | worse: garbage from request 1, even cold |
| **no speculative config at all** | **passes 5/5** |
| **`{"method":"mtp","num_speculative_tokens":3}` (checkpoint's own MTP head)** | **passes 5/5** |
| **`{"method":"dspark","model":"RedHatAI/Qwen3.8-27B-speculator.dspark","num_speculative_tokens":7}`** | **fails at request 3** |
| **FP8 target (`Qwen/Qwen3.8-27B-FP8`, `quant_method: fp8`) with the same DFlash2 config** | **passes 5/5, twice** |

A unique `cache_salt` per request on 0.30.0 also makes requests 3–5 pass, so the failure needs an actual cache hit.

So the NVFP4 GEMM kernels are not involved (three different kernels, including weight-only, all fail), the GDN prefill kernel is not involved, and the KV pool size is not involved. What it needs is: a hidden-state drafter (DFlash2 or DSpark; MTP is fine) + a prefix-cache hit + this compressed-tensors NVFP4 target, on 0.30 or later. The FP8 checkpoint with the identical drafter config is fine. Turning off the EAGLE trailing-block drop makes it strictly worse, which reads to me like the drafter is leaving bad Mamba/GDN state in the cached tail block and the drop normally hides it inside a request but not across requests.

The compressed-tensors checkpoint is the obvious difference from the FP8 one: it has an `ignore` list covering `linear_attn` sub-modules (the bf16 `in_proj_a` / `in_proj_b` / `norm`) alongside `config_groups` that target `linear_attn.{in_proj_qkv,in_proj_z,out_proj}` at FP8. If the drafter path resolves those layers differently from the plain `fp8` loader, that would be where I'd look first, but I haven't gone further than the table above.

Related: #53912 and #55766 describe neighbouring hybrid-GDN prefix-cache corruption with speculative decoding.

### What I can provide

Per-request replay output (prompt token counts, finish reasons, draft metrics), engine logs for every ablation above, and a synthetic reproducer on request.

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-10-06T05:54:41Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.30.0`
- **目标**：
  1. 判断该故障在截至 `2026-10-06T05:54:41Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

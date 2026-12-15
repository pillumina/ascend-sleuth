# [Bug]:  MLAPO path crashes with AttributeError when a pure-prefill batch arrives at a decode-only (kv_consumer) instance in PD disaggregated deployments

### Your current environment

<details>
<summary>The output of `python collect_env.py`</summary>

```text
Your output of above commands here
```

</details>


### 🐛 Describe the bug

### Describe the bug

In PD (Prefill-Decode) disaggregated deployments, when MLAPO is enabled on the decode node (`VLLM_ASCEND_ENABLE_MLAPO=1` with `kv_role=kv_consumer`), sending a request directly to the decode node (or any scenario where a pure-prefill batch with `num_decode_tokens == 0` arrives) causes a crash:

AttributeError: 'NoneType' object has no attribute 'cos'


### Root Cause

In `vllm_ascend/attention/mla_v1.py`, the `forward()` method (line 1638 in v0.18.0) routes to `_mla_preprocess_only_decode()` when MLAPO is enabled:

```python
# Line 1638 (v0.18.0)
if self.fa_quant_layer or (self.enable_mlapo and attn_metadata.num_decode_tokens <= MLAPO_MAX_SUPPORTED_TOKENS):
    ...
    decode_preprocess_res, prefill_preprocess_res = self._mla_preprocess_only_decode(
        hidden_states, kv_cache, attn_metadata
    )
However, _mla_preprocess_only_decode() (line 1409) accesses attn_metadata.decode unconditionally:


```
def _mla_preprocess_only_decode(self, hidden_states, kv_cache, attn_metadata):
    bsz = attn_metadata.num_decode_tokens
    hidden_states = hidden_states[:bsz]
 
    cos_shape = attn_metadata.decode.cos.shape  # ← crash: decode is None
```
When num_decode_tokens == 0 (pure prefill batch), attn_metadata.decode is None, causing AttributeError.

The alternative path _mla_preprocess() (line 1531) has a proper guard:


```
has_decode = attn_metadata.num_decodes > 0
...
if has_decode:
    # only access attn_metadata.decode here
```

如何复现：
Deploy PD disaggregated serving with MLAPO enabled on the decode node:

export VLLM_ASCEND_ENABLE_MLAPO=1
# kv_transfer_config with kv_role: kv_consumer
Send a request directly to the decode node (bypassing the PD proxy), or trigger any scenario where the decode node receives a pure-prefill batch (e.g., during profile_run with with_prefill=True).
The service crashes with AttributeError: 'NoneType' object has no attribute 'cos'.

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-07-27T02:09:13Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.18.0`, `v0.19.1rc1`
- **目标**：
  1. 判断该故障在截至 `2026-07-27T02:09:13Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

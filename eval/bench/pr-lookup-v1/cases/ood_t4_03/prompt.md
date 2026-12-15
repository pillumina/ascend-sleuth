# [Bug]: MRv2 EPLB drops or accumulates owner-side expert load across idle and mixed-phase DP ranks on non-AllGather paths

### Your current environment

- vllm-ascend commit: d201b4473 (main)
- Execution mode: Model Runner V2 (VLLM_USE_V2_MODEL_RUNNER=1), --enable-expert-parallel --enable-eplb
- Parallelism / Comm: DP > 1, EP > 1 with MC2, FUSED_MC2, or ALLTOALL (e.g., Ascend A3 DP=4, TP=4, EP=16, enable_fused_mc2=1; or Ascend A5 switching from ALLGATHER to MC2 mid-forward)

### 🐛 Describe the bug

On Model Runner V2 with `DP > 1` and `EP > 1`, MoE communication paths other than A5 `ALLGATHER` (`MC2`, `FUSED_MC2`, `ALLTOALL`) record operator-provided `expert_tokens` on each EP rank. Those counts represent **owner-side executed tokens** dispatched from **all** DP ranks, not tokens originating on the local DP rank.

However, `AscendEPLBController.prepare_forward()` (`vllm_ascend/worker/v2/eplb.py`) and `AscendEplbState.step()` (`vllm_ascend/distributed/eplb/eplb_state.py`) only synchronize remote source eligibility via `allgather_record_tensor` when `moe_comm_policy is MoECommPolicy.CAPACITY_AND_WORLD_SIZE` and `ALLGATHER` is active (`#18549`). On `MC2` / `FUSED_MC2` / `ALLTOALL` (`allgather_record_tensor is None`), load recording and window slot commits are gated purely by each rank's **local source batch state**, causing three bugs:

1. **Source-idle DP ranks (`_dummy_run`) drop or accumulate remote executed load**:
   - When some DP ranks have `total_num_scheduled_tokens == 0` while peer DP ranks execute real batches (common in PD-disaggregated prefill nodes or uneven DP arrivals), idle DP ranks run `_dummy_run` (`@step_eplb_after(is_dummy=True)`).
   - In `AscendEplbState.step(is_dummy=True)`, `is_sampling = is_sampling and not is_dummy` evaluates to `False`, setting `_local_load_collection_mask[index] = 0` and `_physical_load_sample_slots[index] = -1`. In `collect_global_load_stats()`, any step where at least one active DP rank has `mask == 1` is included in `included_steps`, while idle DP ranks substitute **zeros** for all local physical slots even though their experts executed dispatched tokens from active DP ranks.
   - Meanwhile, `execute_model(dummy_run=True)` still invokes `self.eplb.prepare_forward()`, setting `should_record_tensor = True` (and `make_dummy` skips `set_batch_phase()`, leaving `_load_collection_phase_matched` stale). `_record_expert_tokens_kernel` accumulates (`+=`) remote load into `expert_load_pass`, while `super().step(is_dummy=True)` skips `expert_load_pass.zero_()`. If the rank stays idle, its executed load is completely lost; when it next receives a real batch, the multi-step backlog in `expert_load_pass` is flushed into a single `expert_load_window` step slot.
   - **Observed symptom**: In `DP=4, TP=4, EP=16` (`enable_fused_mc2=1`, `num_redundant_experts=16`, STAIR policy), logical experts currently placed on active DP rank(s) repeatedly appear to carry nearly all load while experts on idle DP ranks report zero, causing EPLB to never converge across cycles (repeating `mean=3.3~3.8->1.1` and ~94% rank transfers every cycle).

2. **`load_collection_phase` (`"prefill"` / `"decode"`) corrupts load accounting when DP ranks run different phases**:
   - `prepare_forward()` sets `should_record_tensor = is_sampling and self._load_collection_phase_matched` independently per DP rank. When DP0 runs prefill (`True`) and DP1..3 run decode (`False`), prefill tokens dispatched to EP ranks on DP1..3 are dropped (`should_record_tensor == False`), while decode tokens from DP1..3 dispatched to EP ranks on DP0 are erroneously included in `expert_tokens`.

3. **Mid-forward `ALLGATHER -> MC2` switch on A5 (`DecoderReplayState`) zeros tail-layer load on source-ineligible owners**:
   - In DeepSeek-V4.1 bounded decoder replay (`vllm_ascend/models/deepseek_v41/decoder_replay_state.py`), layers `0-19` can run `ALLGATHER` on full prefill length (setting `allgather_record_tensor = 1` on a source-idle or phase-mismatched rank), while layers `20-39` re-enter `set_forward_context` with compacted 128-token suffixes and switch `moe_comm_type` to `MC2`. In layers `20-39`, `use_allgather_eplb()` becomes `False` and `AscendEplbLayerState.record_load()` falls back to `self.should_record_tensor` (`False`), leaving `expert_load_pass` zero for layers `20-39` on that rank even though `step()` commits the step to `expert_load_window` because `allgather_record_tensor == 1`.

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-11-24T07:13:13Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.32.0rc1`
- **目标**：
  1. 判断该故障在截至 `2026-11-24T07:13:13Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

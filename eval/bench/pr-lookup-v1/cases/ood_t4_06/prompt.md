# [Bug]: CANN 9.1 MegaMoe W4A8 drops later experts within valid token capacity

### Your current environment

```text
Hardware: Ascend A3, one host, two NPU ranks used by the reproducer
CANN: 9.1.0
CANN A3 ops innerversion: V100R001C25B114
ops-transformer timestamp: 20260720_000024864
torch: 2.10.0+cpu
torch-npu: 2.10.0.post4.dev20260715
vLLM: 0.27.1
vLLM-Ascend: main @ 649582947376908c69e4759c79fadd62ce898ac5
Quantization: W4A8 / INT4 weights, INT8 dispatch
Operator: cann_ops_transformer.ops.mega_moe
Topology: EP2, four local experts per rank, topk=1
```

### Problem

CANN 9.1 `mega_moe` can incorrectly drop the output of a later local expert on the W4A8 path when an earlier expert receives enough tokens. The returned `expert_token_nums` remains correct, but the affected token outputs become zero.

This is the CANN MegaMoe path selected by current vLLM-Ascend nightly, not the legacy custom `dispatch_ffn_combine_w4_a8` operator reported in #14869.

### Reproduction

The complete standalone reproducer uses only synthetic tensors and is available here:

https://gist.github.com/QwertyJack/003fd69d5dfee2cf742c73206589eb0d

Run it with two NPUs:

```bash
wget -O probe_megamoe_w4a8_capacity.py \
  https://gist.githubusercontent.com/QwertyJack/003fd69d5dfee2cf742c73206589eb0d/raw/140d26b250f321894efaf538b85161f6362d2922/probe_megamoe_w4a8_capacity.py

ASCEND_VISIBLE_DEVICES=0,1 \
HCCL_OP_EXPANSION_MODE=AIV \
PYTHONPATH=/usr/local/Ascend/cann-9.1.0/python/site-packages \
torchrun --nnodes=1 --nproc-per-node=2 \
  --master-addr=127.0.0.1 --master-port=29696 \
  probe_megamoe_w4a8_capacity.py
```

Expected output on the affected package includes:

```json
{"bug_reproduced": true, "control_counts": [2000, 2000, 3000, 0], "control_tail": {"abs_mean": 0.65625, "zero_fraction": 0.0}, "max_recv_tokens": 7000, "rank": 0, "trigger_counts": [5000, 2000, 0, 0], "trigger_tail": {"abs_mean": 0.0, "zero_fraction": 1.0}}
```

Capacity bypass:

```bash
MAX_RECV_TOKENS=14000 \
ASCEND_VISIBLE_DEVICES=0,1 \
HCCL_OP_EXPANSION_MODE=AIV \
PYTHONPATH=/usr/local/Ascend/cann-9.1.0/python/site-packages \
torchrun --nnodes=1 --nproc-per-node=2 \
  --master-addr=127.0.0.1 --master-port=29697 \
  probe_megamoe_w4a8_capacity.py
```

With 14000, the trigger rows are nonzero and bitwise identical to the control. The script intentionally raises because the defect is no longer reproduced.

### Scope

Confirmed for CANN 9.1.0 A3 ops `V100R001C25B114` on the W4A8 MegaMoe path. This report does not claim that BF16, W8A8, other CANN builds, or other hardware are affected.

Related: #14869, which reports the analogous packed-row/token-row bug in the legacy vLLM-Ascend W4A8 fused operator.

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-08-25T08:59:05Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.26.0rc1`
- **目标**：
  1. 判断该故障在截至 `2026-08-25T08:59:05Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

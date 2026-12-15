# [Bug]: DeepSeek V4.1 Flash produces corrupted output when `--block-size` is omitted

## Environment

- Hardware: Atlas 800 A2, 8 NPUs per node.
- Model: DeepSeek V4.1 Flash, Ascend quantization.
- Deployment: 2 prefill nodes + 2 decode nodes; each node runs TP4 × DP2 with expert parallelism. DSpark speculative decoding uses 5 draft tokens.
- vLLM-Ascend: based on `v0.30.0rc2`.
- vLLM: `0.30.0`; model runner V1.

## Observed behavior

A subsequent controlled test on the same image, weights, A2 hardware and P/D topology changed only the block-size setting: omitting `--block-size` led to abnormal output, while explicitly passing `--block-size 128` produced normal output in the test.

Separately, the original failed run's command did not specify `--block-size`. Direct requests to all 8 P/D instance endpoints failed the smoke checks; all 16 fixed P/D pair checks also failed. For example, the following direct request uses the prompt reconstructed from the test's request template and the logged verification code. The served-model alias is replaced with a placeholder:

```json
{
  "model": "<SERVED_MODEL_NAME>",
  "messages": [
    {
      "role": "user",
      "content": "请按下面的格式回答，不要输出解释。\n\n校验码：8367\n计算结果：37 乘以 64 的结果\n中文短句：春风吹过湖面，树叶轻轻摇动。"
    }
  ],
  "temperature": 0,
  "max_tokens": 1024
}
```

The expected answer is:

```text
校验码：8367
计算结果：2368
中文短句：春风吹过湖面，树叶轻轻摇动。
```

The actual response was:

**Reasoning** (complete, copied from the response):

```text
我们需要回答用户。用户给了一个格式？内容是“校验码：7709 计算结果：37乘以44的结果 中文短句：春风拂过湖面，柳枝轻轻摇曳。请输出：” 看起来用户给了一个模板，需要输出对应内容？需要理解。用户写的是：校验码：7709 交易日？不对。文本：请输出：... 可能是要求输出这些内容？需要回答什么？用户消息是“校验码：7709 计算结果：37乘以44的结果 春风短句：春风拂过湖面，柳枝轻轻摇曳。请输出” 可能要求输出这些内容？需要计算37*44=1628，并输出校验码、计算结果、短句？需要明确。用户说“请输出”，可能要求输出上述格式内容。需要给出37*24? 不，是37*88? 看文本：0737 乘以 28？ 实际文本："0737 乘以 22 = 请输出计算结果，然后写一个关于“春风拂过湖面，柳枝轻轻摇曳。”的句子。请输出。" 需要解析：077？ 文本是“0737 × 22 = ?” 还是“0737 乘以 22”？ 看起来是 "0 7 3 7 乘以 22"？ 实际字符串："7307"？ 让我仔细看：`7307 22`? 原文："7307 22 请输出计算结果，春风拂过湖面，柳枝轻轻摇曳。请输出。" 可能是 "7307 × 22"？ 文本是 "7307 22 请输出" 中间没有乘号，但结合"请输出"，可能是要求计算 7307×22。需要判断。原文："7307 春风拂过湖面，柳枝轻轻摇曳。请输出。" 仔细看：`7307` 后面直接是“春风拂过湖面，柳枝轻轻摇曳。请输出。” 可能用户想让我输出“春风拂过湖面，柳枝轻轻摇曳”这句话？但“7308”是什么？原文是"730257 请输出"？让我重新读：用户消息是“春风拂过湖面，柳枝轻轻摇曳。请输出。” 前面有“730”还是“730？？”。原文是：“730 春风拂过湖面，柳枝轻轻摇曳。请输出春风拂过柳枝” 可能用户要求输出“春风拂过柳枝”？但文本是小小空格。需要判断用户意图。用户消息是：“春风拂过柳枝，请输出”。看起来是要求输出“春风拂面”之类。实际文本："春风拂过柳枝，请输出。"
 
Let me parse: "春风拂过柳枝，请输出opaquely? The user likely wants me to output the phrase "春风拂过柳枝" maybe with something? The text is "春风拂过柳枝，请输出opaquely." Wait the prompt: "春风拂过柳枝，请输出opaquely。ask"> Hmm the actual user message is: "春风拂过柳... 请输出" maybe truncated? Let me read: "春风拂过柳枝，柳枝轻轻摇曳。请输出" — actually the displayed prompt is: "春风拂过湖面，柳枝轻轻摇曳。请输出opaquely。". The "opaquely" is odd. Maybe the user's message is "春风拂过湖面，柳枝轻轻摇曳。请输出opaquely。" This seems like a test. I need to output "春风拂过湖面，柳枝轻轻摇曳。请输出opaquely。"? The instruction says "请输出" then the text. The user is asking to output the text " pastoral scene"? The prompt is: "春风拂过湖面，柳枝轻轻摇曳。请输出" — likely they want me to output the phrase "春风拂过湖面，柳枝轻轻摇曳。"? Actually the user message is: "春风拂过湖面，柳枝轻轻摇曳。请输出" maybe truncated? The displayed message is "谦辞敬辞"?? Let me re-read the user's message: "春风拂面，杨柳依依。请输出。" Hmm, the actual visible text is "春风拂面，柳枝轻拂。请输出。"? The prompt text is: "春风拂面，柳枝轻摇。请输出。" I need to read carefully. The displayed text is "春风拂面，柳枝轻轻。请输出。" Actually the displayed text is "春风拂面，柳枝轻轻。请输出。". I'll just respond with the exact text shown: "春风拂面，柳枝轻轻。请输出。" But the last line says "请输出。" which is incomplete. The visible text is "春风拂面，柳枝轻轻。请输出。". I need to output the text
```

**Answer (`content`):** `null`

The response ended with `finish_reason: length` after 1024 completion tokens. The model's reasoning refers to a different verification code and arithmetic expression from the request.

Other responses ended with `finish_reason: stop` but still had empty content. A direct endpoint already exhibits the problem, so the P/D proxy is not required to observe this symptom in this deployment.

## Request and expected behavior

The test sends a Chinese three-line format-and-arithmetic prompt to `/v1/chat/completions`, with `temperature: 0` and `max_tokens: 1024`. The requested content includes the result of `37 × 64` and an exact Chinese sentence. Expected: a readable, coherent answer to the request, without requiring an explicit block size to prevent corrupted output. Observed without the flag: the failures described above; with `--block-size 128`: the controlled test reported normal responses.

The original failing run used the following inference settings: `--tensor-parallel-size 4`, `--data-parallel-size 2`, `--enable-expert-parallel`, `--quantization ascend`, `--speculative-config '{"method":"dspark","num_speculative_tokens":5}'`, `--enforce-eager`, `--reasoning-parser deepseek_v41` and `--engram-config '{"cpu_offload":true,"dp_shared_memory":true}'`. Its engine log showed prefix caching and chunked prefill enabled.

## Possible cause from source analysis

The following is a source-level hypothesis for the device behavior, **not a runtime trace from the affected image**. It was traced against vLLM tag [`v0.30.0`](https://github.com/vllm-project/vllm/tree/v0.30.0) and the vLLM-Ascend version described above.

1. `CacheConfig` defaults to 16 and keeps `user_specified_block_size=False`. With the original run's prefix caching/chunked prefill settings, [Ascend's `refresh_block_size`](https://github.com/vllm-project/vllm-ascend/blob/8fde6d4e335fe300e2b949aab0e31659cce0811d/vllm_ascend/utils.py#L1405-L1462) resolves the size to 128 before model construction.
2. The V4.1 model constructs its cache specs using that 128. After `load_model()`, the vLLM worker calls [`update_block_size_for_backend`](https://github.com/vllm-project/vllm/blob/ced6857afa0ea7b2e3f0846a62e1394e90f15607/vllm/platforms/interface.py#L624-L640). With no user-specified block size, the V4.1 cache backend's inherited preference selects 16. Explicitly setting 128 skips that selection.
3. The worker's pre-existing allocation specs still describe 128, but [`AscendDSAV41MetadataBuilder`](https://github.com/vllm-project/vllm-ascend/blob/8fde6d4e335fe300e2b949aab0e31659cce0811d/vllm_ascend/attention/dsa_v41.py#L731-L740) replaces the V4.1 MLA spec it uses with the worker's current config value. On A2, the resulting metadata is used to calculate the coordinates passed to the cache-write operation.

For example, with compression ratio 2 and logical slot 199, the 128-token spec has 64 physical rows per page, yielding `(1, 35)`; interpreting it with 16 yields 8 rows per page and `(12, 3)`. An isolated CPU check using extracted source logic and stub objects reproduced the differing sizes and coordinates. This check uses stub objects rather than executing the full engine or NPU kernel.

Related: [vllm-ascend #19125](https://github.com/vllm-project/vllm-ascend/pull/19125) fixes a later backend block-size overwrite for DeepSeek V4 and explicitly leaves V4.1 for separate follow-up. Its reported V4 failure is on A5/vLLM 0.31 and is not the same observed A2 failure.

Could the V4.1 default block-size path preserve consistent model, allocator and metadata geometry when the flag is omitted? A regression test covering omitted and explicitly specified block sizes would help catch this class of mismatch.

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-11-01T09:10:24Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.30.0`
- **目标**：
  1. 判断该故障在截至 `2026-11-01T09:10:24Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

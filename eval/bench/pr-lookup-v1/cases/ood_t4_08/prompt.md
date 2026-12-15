# [Bug]: DeepSeek-V4-Flash-w8a8-mtp 完全相同串行请求 Prefix Cache 命中率始终为 0%

### Your current environment

### 硬件与部署信息

```text
硬件：Ascend A3，8 张 NPU
模型：DeepSeek-V4-Flash-w8a8-mtp
模型路径：/home/<USER>/models/DeepSeek-V4-Flash-w8a8-mtp

NPU 数量：8
数据并行：DP_SIZE=2
张量并行：TP_SIZE=4
专家并行：已开启

vLLM 版本：0.20.2+empty  /opt/vllm_src/vllm-0.20.2
vLLM-Ascend  0.20.2rc1
CANN 版本：9.0.0
PyTorch 版本：2.10.0
torch-npu 版本：2.10.0

Mooncake：未安装、未启用
外部 KV Connector：未启用
MTP：未启用
异步调度：未启用
```

### 相关启动配置

为了获取更多调试信息，启动前设置：

```bash
export VLLM_LOGGING_LEVEL=DEBUG
```

核心启动命令如下：

```bash
vllm serve /home/<USER>/models/DeepSeek-V4-Flash-w8a8-mtp \
  --served-model-name dsv4 \
  --host 0.0.0.0 \
  --port 8900 \
  --data-parallel-size 2 \
  --tensor-parallel-size 4 \
  --enable-expert-parallel \
  --tokenizer-mode deepseek_v4 \
  --tool-call-parser deepseek_v4 \
  --reasoning-parser deepseek_v4 \
  --enable-auto-tool-choice \
  --quantization ascend \
  --max-model-len 35536 \
  --max-num-batched-tokens 4096 \
  --max-num-seqs 16 \
  --gpu-memory-utilization 0.86 \
  --block-size 128 \
  --enable-prefix-caching \
  --no-async-scheduling \
  --compilation-config '{
    "cudagraph_mode": "FULL_DECODE_ONLY",
    "cudagraph_capture_sizes": [4, 8, 16]
  }' \
  --additional-config '{
    "ascend_compilation_config": {
      "enable_npugraph_ex": true,
      "enable_static_kernel": false
    },
    "enable_cpu_binding": true,
    "enable_flashcomm1": true,
    "enable_fused_mc2": true
  }'
```

为了排除 Chunked Prefill 对 Prefix Cache 的影响，复现问题时没有传入：

```text
--enable-chunked-prefill
```

最终复现配置为：

```text
ENABLE_PREFIX_CACHING=1
ENABLE_CHUNKED_PREFILL=0
ENABLE_MTP=0
ENABLE_ASYNC_SCHEDULING=0
DP_SIZE=2
TP_SIZE=4
```

### 🐛 Describe the bug

## 问题描述

在 `DeepSeek-V4-Flash-w8a8-mtp` 上启用本地 Prefix Cache 后，服务配置和 Metrics 都显示 Prefix Cache 已经开启，但通过普通 `/v1/chat/completions` 接口串行重复发送完全相同的请求时，Prefix Cache 始终没有产生任何命中。

观察到的现象如下：

```text
1. vllm:cache_config_info 中 enable_prefix_caching="True"。
2. 每次请求后 prefix_cache_queries_total 都正常增长。
3. prefix_cache_hits_total 始终为 0。
4. prompt_tokens_by_source_total{source="local_cache_hit"} 始终为 0。
5. 关闭 Chunked Prefill 后问题仍然存在。
6. 测试使用普通 /v1/chat/completions 接口串行执行，不是同一 batch 内无法复用的问题。
7. system prompt、user prompt、采样参数和 chat_template_kwargs 完全相同，连续执行 8 次后仍然没有命中。
8. 所有请求均正常返回 HTTP 200，服务没有崩溃。
```

当前每个请求约包含：

```text
prompt_tokens ≈ 10102
```

8 次完全相同请求的累计指标：

```text
Prefix 查询 Token 增量：80816
Prefix 命中 Token 增量：0
Prefix 命中率：0.00%
```

相同 System Prompt、不同 User Prompt 的累计指标：

```text
Prefix 查询 Token 增量：60584
Prefix 命中 Token 增量：0
Prefix 命中率：0.00%
```

不同 System Prompt 对照组的累计指标：

```text
Prefix 查询 Token 增量：40480
Prefix 命中 Token 增量：0
Prefix 命中率：0.00%
```

---

## 最小复现代码

```python
import time
from dataclasses import dataclass

import requests


API_URL = "http://127.0.0.1:8900/v1/chat/completions"
METRICS_URL = "http://127.0.0.1:8900/metrics"

MODEL = "dsv4"
ROUNDS = 8


def build_system_prompt() -> str:
    base = """
你是一名专业技术助手。

回答要求：
1. 使用中文回答。
2. 内容准确、简洁。
3. 不要输出无关内容。
4. 不要输出思考过程。
""".strip()

    rules = "\n".join(
        (
            f"补充规则 {i}：回答必须保持技术准确性，"
            "不得遗漏关键条件，不得输出与问题无关的内容。"
        )
        for i in range(1, 401)
    )

    return base + "\n\n" + rules


SYSTEM_PROMPT = build_system_prompt()
USER_PROMPT = "请解释什么是 Prefix Cache，并用一句话说明它的主要收益。"


@dataclass
class Metrics:
    queries: float
    hits: float
    local_hits: float


def metric_sum(
    text: str,
    name: str,
    required_labels: tuple[str, ...] = (),
) -> float:
    total = 0.0

    for line in text.splitlines():
        line = line.strip()

        if not line or line.startswith("#"):
            continue

        if not line.startswith(name):
            continue

        if any(label not in line for label in required_labels):
            continue

        total += float(line.rsplit(None, 1)[1])

    return total


def read_metrics() -> Metrics:
    response = requests.get(METRICS_URL, timeout=30)
    response.raise_for_status()

    text = response.text

    return Metrics(
        queries=metric_sum(
            text,
            "vllm:prefix_cache_queries_total",
            ('model_name="dsv4"',),
        ),
        hits=metric_sum(
            text,
            "vllm:prefix_cache_hits_total",
            ('model_name="dsv4"',),
        ),
        local_hits=metric_sum(
            text,
            "vllm:prompt_tokens_by_source_total",
            (
                'model_name="dsv4"',
                'source="local_cache_hit"',
            ),
        ),
    )


def main() -> None:
    payload = {
        "model": MODEL,
        "messages": [
            {
                "role": "system",
                "content": SYSTEM_PROMPT,
            },
            {
                "role": "user",
                "content": USER_PROMPT,
            },
        ],
        "max_tokens": 32,
        "temperature": 0.0,
        "top_p": 1.0,
        "stream": False,
        "chat_template_kwargs": {
            "enable_thinking": False
        },
    }

    test_before = read_metrics()

    for index in range(1, ROUNDS + 1):
        before = read_metrics()
        started = time.perf_counter()

        response = requests.post(
            API_URL,
            json=payload,
            timeout=1800,
        )
        response.raise_for_status()

        elapsed = time.perf_counter() - started
        data = response.json()

        time.sleep(0.5)
        after = read_metrics()

        usage = data.get("usage", {})

        query_delta = after.queries - before.queries
        hit_delta = after.hits - before.hits
        local_hit_delta = after.local_hits - before.local_hits

        hit_rate = 0.0
        if query_delta > 0:
            hit_rate = hit_delta / query_delta * 100

        print(f"轮次={index}")
        print(f"耗时={elapsed:.3f}s")
        print(f"Prompt Token 数={usage.get('prompt_tokens')}")
        print(f"Prefix 查询 Token 增量={query_delta}")
        print(f"Prefix 命中 Token 增量={hit_delta}")
        print(f"本地缓存命中 Token 增量={local_hit_delta}")
        print(f"Prefix 增量命中率={hit_rate:.2f}%")
        print()

        time.sleep(1)

    test_after = read_metrics()

    total_queries = test_after.queries - test_before.queries
    total_hits = test_after.hits - test_before.hits
    total_local_hits = test_after.local_hits - test_before.local_hits

    print("========== 汇总 ==========")
    print("Prefix 查询 Token 总增量：", total_queries)
    print("Prefix 命中 Token 总增量：", total_hits)
    print("本地缓存命中 Token 总增量：", total_local_hits)

    if total_queries > 0:
        print(
            "Prefix 总命中率：",
            f"{total_hits / total_queries * 100:.2f}%",
        )


if __name__ == "__main__":
    main()
```

---

## 实际行为

第一轮请求理论上应当建立本地 Prefix Cache，但第二轮以及后续所有完全相同的请求仍然没有命中任何缓存 Token。

实际汇总结果：

```text
完全相同请求预热耗时：4.414s
完全相同请求稳定平均耗时：2.323s

Prefix 查询 Token 增量：80816
Prefix 命中 Token 增量：0
Prefix 命中率：0.00%
```

相关 Metrics 始终保持为：

```text
vllm:prefix_cache_hits_total{engine="0",model_name="dsv4"} 0
vllm:prefix_cache_hits_total{engine="1",model_name="dsv4"} 0
```

```text
vllm:prompt_tokens_by_source_total{
  engine="0",
  model_name="dsv4",
  source="local_cache_hit"
} 0
```

```text
vllm:prompt_tokens_by_source_total{
  engine="1",
  model_name="dsv4",
  source="local_cache_hit"
} 0
```

同时，查询计数器持续增长：

```text
vllm:prefix_cache_queries_total{engine="0",model_name="dsv4"} ...
vllm:prefix_cache_queries_total{engine="1",model_name="dsv4"} ...
```

服务本身没有崩溃，所有请求都正常返回 HTTP 200。

---

## 预期行为

第一轮请求建立缓存后，第二轮以及后续完全相同的请求应当出现非零的本地 Prefix Cache 命中。

预期指标变化应类似：

```text
第一轮请求：
Prefix 查询 Token 增量 > 0
Prefix 命中 Token 增量 = 0

第二轮及后续完全相同请求：
Prefix 查询 Token 增量 > 0
Prefix 命中 Token 增量 > 0
本地缓存命中 Token 增量 > 0
```

对于 DeepSeek-V4 的压缩或 Hybrid KV Cache，如果实际最小可复用逻辑块大于配置的物理 `block_size=128`，命中长度可能需要按照以下粒度对齐：

```text
逻辑块大小 = block_size × compress_ratio
```

如果当前实际最小可复用前缀为 16384 Token，希望能够在文档中明确说明，并确认小于 16384 Token 的公共前缀是否预期始终为 0 命中。

---

## A/B 对比结果

### 方案 A1：开启 Prefix Cache，关闭 Chunked Prefill

```text
ENABLE_PREFIX_CACHING=1
ENABLE_CHUNKED_PREFILL=0
```

测试结果：

```text
完全相同请求稳定平均耗时：2.323s
相同 System、不同 User 平均耗时：4.118s
不同 System 对照平均耗时：2.857s

Prefix Cache 命中率：0.00%
```

虽然完全相同请求相对不同 System 对照组存在约 18.69% 的表面耗时差异，但由于所有 Prefix Cache 命中指标始终为 0，因此该耗时差异不能归因于 Prefix Cache。

### 方案 A2：关闭 Prefix Cache，开启 Chunked Prefill

```text
ENABLE_PREFIX_CACHING=0
ENABLE_CHUNKED_PREFILL=1
```

测试结果：

```text
完全相同请求预热耗时：2.626s
完全相同请求稳定平均耗时：2.533s
相同 System、不同 User 平均耗时：2.477s
不同 System 对照平均耗时：2.468s
```

在当前业务测试中，A2 三类请求耗时更加集中，但该测试不能单独用于证明 Chunked Prefill 的性能收益。

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-06-18T08:05:32Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.22.1rc1`
- **目标**：
  1. 判断该故障在截至 `2026-06-18T08:05:32Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

# [Bug][v0.23.0]: PD load-balance proxy turns backend 4xx responses into client-facing 500 and retries them uselessly

### Your current environment
vllm-ascend v0.23.0, PD disaggregated deployment using `examples/disaggregated_prefill_v1/load_balance_proxy_server_example.py`

### 🐛 Describe the bug

The PD proxy mishandles 4xx responses from the prefill/decode backends:

1. **4xx is treated as retryable**: `send_request_to_service` (~line 822) calls `response.raise_for_status()` and catches `httpx.HTTPStatusError` in the same handler as transient network errors, so a `400 Bad Request` (a permanent, client-side error) is retried `max_retries` times — guaranteed to fail every time, wasting a round-trip and spamming the log (one bad request produces 3 WARNING lines).

2. **The 400 becomes an opaque 500**: the `HTTPStatusError` propagates up through `assign_instances` (which correctly releases the prefill KV selection, but re-raises) and `handle_completions_impl`'s catch-all, and FastAPI's default handler returns a bare `500 Internal Server Error` with no body. The detailed error message the backend produced (e.g. a `VLLMValidationError` naming the offending parameter) is dropped at the first hop — `raise_for_status()` keeps only the status code.

Client consequence: a request with an invalid parameter (bad `stop_token_ids`, unknown model name, oversized prompt, ...) gets a 500 "Internal Server Error" through the proxy, which points the user's debugging at the *server* instead of their own request. Any backend 4xx is affected, not just validation errors.

For comparison, upstream vLLM's own disaggregated proxy demos handle this correctly — `vllm/examples/disaggregated/disaggregated_serving/disagg_proxy_demo.py` (and the pushconnector variant) explicitly forward `2xx` **and** `4xx` bodies to the client and only wrap `5xx` in an `HTTPException`. That distinction was lost when this example was adapted.

### Reproduce

1P1D PD deployment (any model), proxy on port 9000, backend on 7100:
```bash
# direct to prefill instance: clean 400 with full details
$ curl -s -X POST http://127.0.0.1:7100/v1/chat/completions -H 'Content-Type: application/json' \
    -d '{"model":"dsv4","messages":[{"role":"user","content":"hi"}],"stop_token_ids":[151645],"max_tokens":10}'
{"error":{"message":"token_id(s) [151645] in stop_token_ids contain out-of-vocab token ids. Vocabulary size: 129280 (parameter=stop_token_ids, value=[151645])", ...}}

# same request through the proxy: opaque 500
$ curl -s -X POST http://127.0.0.1:9000/v1/chat/completions -H 'Content-Type: application/json' -d '<same body>'
Internal Server Error
```
Proxy log shows three identical retry warnings for the same deterministic 400.

### Expected behavior

- 4xx from a backend should not be retried, and should be forwarded to the client with the original status code and error body (matching upstream `disagg_proxy_demo.py`'s `200 <= status < 300 or 400 <= status < 500` forwarding branch).
- Only 5xx / transport errors warrant retries and a wrapped error response.

Found while end-to-end testing the fix for #15200 — the engine-side 400 from that patch is invisible to clients behind this proxy.

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-08-28T13:06:24Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.23.0`
- **目标**：
  1. 判断该故障在截至 `2026-08-28T13:06:24Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

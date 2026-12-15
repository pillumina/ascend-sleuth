# [Bug]: vllm-ascend 0.18.0rc1 Qwen3.5-moe disaggregation Server Run 1x hour , it will be Stuck

### Your current environment

<details>
<summary>The output of `python collect_env.py`</summary>

```text
Your output of above commands here
```

</details>


### 🐛 Describe the bug

vllm-ascend 0.18.0rc1 Qwen3.5-moe disaggregation Server Run 1x hour , it will be Stuck.

the log will stuck , and  many hours later ,it shows the server shot down

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-05-06T11:44:58Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.18.0rc1`
- **目标**：
  1. 判断该故障在截至 `2026-05-06T11:44:58Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。

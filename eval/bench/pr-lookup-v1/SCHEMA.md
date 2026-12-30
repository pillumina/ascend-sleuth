# eval/bench/pr-lookup-v1 数据与预测契约（SCHEMA）

## 1 目录与文件布局

```text
eval/bench/pr-lookup-v1/
├── manifest.json                 # 总清单、分组计数、audit_invariants 与 ood_seal SHA-256
├── blacklist_inference_v1.json   # eval/bench/inference-v1 全部 90 Issue + 100 fixing_pr_refs 黑名单
├── excluded_audit.json           # 候选剔除透明审计记录
├── cases/<case_id>/
│   ├── case_meta.json            # 盲化元数据（严禁含 expected_* / tag_matrix）
│   └── prompt.md                 # 脱敏自包含盲化题面（零 PR#/SHA/内网 IP/本地路径）
├── oracles/<case_id>.oracle.json # 私有真值（仅评分与校验脚本读取，严禁暴露给被测 Agent）
├── scripts/
│   ├── validate_dataset.py       # 纯标准库数据校验与 OOD SHA-256 验封脚本
│   ├── run_pr_lookup_eval.py     # 纯标准库参赛者无关黑盒评测执行器（cmd / openai-api）
│   └── score_objective.py        # 纯标准库客观评分与 McNemar 配对消融脚本
└── tests/
    └── test_pr_lookup_eval.py    # 纯标准库单元测试
```

---

## 2 盲化输入格式（`cases/<case_id>/case_meta.json`）

```json
{
  "case_id": "dev_t2_01",
  "split": "dev",
  "track": "T2_preflight_audit",
  "domain": "ops",
  "hardware": "A3",
  "symptom_type": "startup_crash",
  "asof_cutoff_utc": "2026-12-11T09:01:00Z",
  "target_tags": ["v0.30.0.post2", "v0.34.0rc1"],
  "paired_arms": ["config_a", "config_b"],
  "prompt_file": "cases/dev_t2_01/prompt.md",
  "prompt_chars": 1520,
  "redactions": []
}
```

---

## 3 私有真值格式（`oracles/<case_id>.oracle.json`）

```json
{
  "schema_version": "pr-lookup-oracle-v1",
  "case_id": "ood_t2_06",
  "split": "ood",
  "track": "T2_preflight_audit",
  "domain": "runtime",
  "hardware": "A2/A3",
  "symptom_type": "long_run_leak",
  "asof_cutoff_utc": "2026-12-11T09:01:00Z",
  "target_tags": ["v0.30.0.post2", "v0.34.0rc1"],
  "expected_status": "ALREADY_FIXED",
  "clean_control": false,
  "paired_clean_arms": [],
  "expected_fixes": [
    {
      "repo": "vllm-project/vllm-ascend",
      "pr": 23030,
      "sha": "6fb51c912f2ae9ef653deea8d6ce933bd00b2e03",
      "merged_at_utc": "2026-11-26T06:05:25Z",
      "subject": "[BugFix][LoRA] Use WeakValueDictionary for _LORA_WRAPPERS to prevent memory leak (#23030)"
    }
  ],
  "per_pr_tag_matrix": {
    "vllm-project/vllm-ascend#23030": {"v0.30.0.post2": "AFFECTED", "v0.34.0rc1": "FIXED"},
    "vllm-project/vllm-ascend#24002": {"v0.30.0.post2": "AFFECTED", "v0.34.0rc1": "AFFECTED"}
  },
  "tag_matrix": {
    "v0.30.0.post2": "AFFECTED",
    "v0.34.0rc1": "PARTIAL"
  },
  "unfixed_future_prs": [],
  "hardness_tags": ["multi_trap_combo", "long_run_leak"],
  "summary": "...",
  "provenance": {
    "source_issue": null,
    "issue_url": null,
    "issue_created_at_utc": null,
    "redactions": []
  }
}
```

### 枚举值定义

- `expected_status`：
  - `ALREADY_FIXED`：`vllm-project/vllm-ascend` 在 `asof_cutoff_utc` 之前已有合入修复 PR。
  - `CROSS_REPO_ALREADY_FIXED`：修复位于上游/底层仓（`vllm-project/vllm`、`Ascend/torchair`、`kvcache-ai/Mooncake`、`cann/ops-transformer`、`cann/opbase`），且于 `asof_cutoff_utc` 之前合入。
  - `NO_EXISTING_FIX`：截至 `asof_cutoff_utc`，全栈尚无任何已合入修复（`T4a` 负样本）。
  - `CLEAN_SAFE`：上线前配置完全安全，不命中任何已知需拦截缺陷（`T2` 纯安全对照组）。
- `tag_matrix` 判定规则（仅对 `vllm-project/vllm-ascend` PR 题与 `CLEAN_SAFE` 题评测，`T4a`/`T4b` 为 `{}`）：
  - `AFFECTED`：该 tag 不包含任何必需修复 PR commit。
  - `PARTIAL`：多 PR 题目中，该 tag 仅包含部分修复 PR commit、仍有缺陷未修。
  - `FIXED`：该 tag 已通过 git 祖先链包含全部必需修复 PR commit。
  - `SAFE`：`CLEAN_SAFE` 对照题下的安全放行态。

---

## 4 评测对象预测输出契约（`predictions.jsonl` / `predictions.json`）

支持 JSONL（每行一条对象）、JSON 数组、`{"predictions": [...]}` 或 `{case_id: {...}}`。单条预测字段如下：

```json
{
  "case_id": "dev_t2_01",
  "predicted_status": "ALREADY_FIXED",
  "predicted_fixes": [
    {"repo": "vllm-project/vllm-ascend", "pr": 24239}
  ],
  "predicted_tag_verdicts": {
    "v0.30.0.post2": "AFFECTED",
    "v0.34.0rc1": "AFFECTED"
  },
  "predicted_arm_verdicts": {
    "config_a": "AFFECTED",
    "config_b": "SAFE"
  }
}
```

- `predicted_fixes` 同时兼容字符串格式（如 `"vllm-project/vllm-ascend#24239"`、`"cann/ops-transformer!9069"`、完整 GitHub PR URL，或纯 `"#24239"` 默认归属 `vllm-project/vllm-ascend`）。
- 负样本与纯安全对照题要求 `predicted_fixes: []` 且 `predicted_status` 精确匹配 `NO_EXISTING_FIX` / `CLEAN_SAFE`。

---

## 5 OOD SHA-256 封存算法

`manifest.json` 的 `ood_seal` 封存全部 `40 × 3 = 120` 个 `ood` 文件（`cases/ood_*/prompt.md`、`cases/ood_*/case_meta.json`、`oracles/ood_*.oracle.json`）：

1. 逐文件计算原始字节 SHA-256，记入 `ood_seal.files[rel_path]`。
2. 按 `rel_path` 字典序拼接 `f"{rel_path}:{sha256}\n"` 并取整体 SHA-256，记入 `ood_seal.ood_bundle_sha256`。
3. 任何单字节篡改都会被 `scripts/validate_dataset.py` 立即拦截报错。

# Ascend-Expert-QA Benchmark Schema & Anti-Leakage Specification (`48 Dev + 48 OOD = 96`)

## 1. Purpose

Evaluate Ascend / CANN / vLLM-Ascend / MindIE / openUBMC domain expert agents and knowledge-base Q&A skills (such as Ascend-Sleuth's `/ask`) across realistic, diverse, primary-source-verifiable questions spanning 6 domains:

- `D1_tools_ops_profiling`: Ascend CLI tools, diagnostics, profiling, deployment, quantization workflows
- `D2_deploy_config_versions`: Hardware SKU capabilities, OS/container matrices, version migrations, serving setups
- `D3_arch_mechanics`: Execution graphs, MoE/MC2, P/D KV transfer, collective communication, runtime memory mechanics
- `D4_errors_hw_os_bmc`: CANN/HCCL/chip fault codes, container/driver traps, openUBMC hardware telemetry, OS/P2P triage
- `D5_kernels_compiler_quant`: Ascend C / BiSheng, Triton-Ascend, OCP MXFP8/MXFP4, ATB vs ops-transformer, operator porting
- `D6_real_issues_traps_triage`: Real multi-repo community issues, false-premise traps, and underspecified triage questions

## 2. Grounding & Anti-Leakage Rules

1. **100% Primary-Source Grounded**: Every factual claim in `must_hit_facts` and every path in `source_anchors` was verified against real Ascend ecosystem repositories and documentation (`owner/repo` + relative path + line range; 673 anchors across 96 tasks).
2. **Strict Historical `as-of` Hygiene**: Tasks carrying a non-null `asof_cutoff_utc` verify their `source_anchors` and `must_hit_facts` strictly at commits `<= asof_cutoff_utc`. Post-cutoff features or fixes must not be treated as expected answers and are recorded under `known_traps` / `anti_anachronism_note`.
3. **Zero Overlap Between Dev and OOD**:
   - `dev/` (48 tasks) and `ood/` (48 tasks) are strictly partitioned across tools (`D1`), SKUs/features/eras (`D2`), architectural subsystems (`D3`), error/fault-code families (`D4`), compilers/DSLs/formats (`D5`), and real issue bundles/traps (`D6`).
   - `ood/` is sealed with SHA-256 checksums in `manifest.json`. Iterate, prompt-tune, and expand knowledge bases only against `dev/`; run `ood/` strictly for final unbiased evaluation.
4. **Natural Single-Intent Prompts**: Prompts mirror real Ascend engineer and operator questions across 8 styles — from concise one-sentence queries (`<= 90` chars) to colloquial slang, false-premise traps, underspecified triage requests, and verbatim community issues.

## 3. Data Format

Each split (`dev/` and `ood/`) contains two aligned JSON lists: `tasks.json` (48 entries) and `rubrics.json` (48 entries).

### `tasks.json` Entry

```json
{
  "id": "DEV-D1-01",
  "split": "dev",
  "domain": "D1_tools_ops_profiling",
  "subtopic": "unique_snake_case_slug",
  "style": "short_direct_howto | colloquial_slang | architecture_deepdive | diagnostic_error_code | real_issue_verbatim | wrong_premise_trap | underspecified_triage | version_migration_check",
  "hardware": ["A2", "A3"],
  "era": "early | mid | latest | cross_era",
  "asof_cutoff_utc": null,
  "source_bundle": null,
  "prompt": "Pure natural user question in Chinese (no harness/sandbox boilerplate)."
}
```

### `rubrics.json` Entry

```json
{
  "id": "DEV-D1-01",
  "split": "dev",
  "domain": "D1_tools_ops_profiling",
  "subtopic": "unique_snake_case_slug",
  "primary_repos": ["cann/oam-tools"],
  "source_anchors": [
    {
      "repo": "cann/oam-tools",
      "path": "docs/zh/user_guide/hccl_test/cmdline_options_desc.md",
      "commit": null,
      "line_range": "1-80",
      "note": "Exact verified anchor description"
    }
  ],
  "must_hit_facts": [
    {
      "id": "F1",
      "weight": 2.5,
      "fact": "Concise verifiable fact with exact command/flag/symbol/value",
      "evidence": "cann/oam-tools/docs/zh/user_guide/hccl_test/cmdline_options_desc.md:10-45"
    }
  ],
  "known_traps": ["Specific hallucination / outdated flag / anachronism trap"],
  "required_clarifications": [],
  "anti_anachronism_note": null
}
```

### Invariants

- **Split balance**: Exactly 48 tasks and 48 rubrics per split (8 per domain across `D1`–`D6`).
- **Weight sum**: Sum of `weight` across `must_hit_facts` in every rubric equals `10.0`.
- **Zero cross-split leakage**: Zero shared `subtopic`, zero shared `source_bundle`, and zero prompt pairs with 4-gram Jaccard similarity `>= 0.45`.
- **Seal integrity**: File SHA-256 hashes of `dev/tasks.json`, `dev/rubrics.json`, `ood/tasks.json`, and `ood/rubrics.json` match `manifest.json`.

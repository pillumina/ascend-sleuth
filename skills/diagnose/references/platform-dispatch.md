# Platform Dispatch（case 的 platforms 字段分发机制）

机制要点（权威承载即此处）：平台差异是 case 内的字段级差异——一个 case 可有多段按 `platforms` 键控的 `diagnosis` 分支，无 `platforms` 字段视为跨平台；诊断 phase 2.5 只注入匹配平台的背景摘要，未匹配平台不给先验。平台先验词条在 `references/platform-facts/`（经 to-reference 沉淀）；平台背景知识文档已废弃，不在此展开。

## 检测当前平台

```bash
npu-smi info | grep -i '910\|950'    # 910B / 910C / 950
```

检测结果填入 case 的 `platforms` 匹配逻辑。

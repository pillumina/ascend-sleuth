# Platform Dispatch（case 的 platforms 字段分发机制）

`platforms` 字段分发机制的完整定义——字段级差异、按 `platforms` 键控的 `diagnosis` 分支、无字段视为跨平台、平台先验承载在 `references/platform-facts/`——见 CLAUDE.md「Platform dispatch」条，此处不重复；平台背景知识文档已废弃，也不在此展开。

## 检测当前平台

```bash
npu-smi info | grep -i '910\|950'    # 910B / 910C / 950
```

检测结果填入 case 的 `platforms` 匹配逻辑。

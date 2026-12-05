# 硬件域健康检查

周批跑一次，只报不判：

```
python3 scripts/hardware_health.py
```

输出每条条目的命中、回报与过期。标志三态：

- `退化候选`：loaded ≥3 且 resolved=0；还要人看 trace 判断动作是否真的无效。
- `过期待复核`：`last_verified` 超 90 天。
- `待核实`：`verified: false`。

处置三选一：合并到同族、改动作、退休。条目草案升格见同目录 `sedimentation.md`。

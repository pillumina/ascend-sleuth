# 工作台演示输入

这两个草稿配合 `scripts/rsi_workspace_demo_data.py` 使用。脚本在运行时目录创建 4 条合成样本（`VAL-RSI-01..04`），不写仓库；草稿引用这些样本。

```bash
python3 scripts/rsi_workspace_demo_data.py
python3 scripts/rsi_workspace.py package --draft-file examples/rsi-workspace/reapo-draft.json
python3 scripts/rsi_workspace.py package --draft-file examples/rsi-workspace/alpha-draft.json
```

- `reapo-draft.json`：ReAPO 的训练/评估样本各两条，验证配置、材料与执行包；不跑完整评分。
- `alpha-draft.json`：AlphaEvolve 的求和场景，执行包内含场景配置，运行命令会写回 RSIStore。

两个草稿只引用仓库内文件与合成样本，不含客户数据。

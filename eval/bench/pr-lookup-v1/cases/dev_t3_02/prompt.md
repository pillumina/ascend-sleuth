# 发布分支分叉审计与 Cherry-Pick 回移可行性评估

我们的内部生产集群此前存在 `v0.30.0.post1`（听说该 tag 打点异常/误切分支后已撤回）与当前主推的 `v0.30.0.post2` 两条发布引用。目前生产上急需把两个近期在 `main` 上已合入的线上高频问题修复评估回移到 `v0.30.0.post2` 维护分支：

- **线上问题 1（长文本多轮压测停顿）**：6 节点 Prefill 集群长上下文压测多轮后周期性出现数秒级全局停顿，怀疑与 NPU warmup 结束后未冻结 Python GC heap 有关。
- **线上问题 2（W4A8 MoE + MTP 权重加载失败）**：部署 **Qwen3.5-397B W4A8**（MTP head 为 W8A8）模型，checkpoint 中 `shared_expert_gate` 已按块量化存储，启动加载直接报错：
  ```text
  ValueError: There is no module or parameter named 'layers.0.mlp.shared_expert_gate.weight_offset' in Qwen3_5MultiTokenPredictor
  ```

## 需回答的问题（截至 `2026-12-11T09:01:00Z`）
1. 分别找出修复上述两个问题的精确 PR（`repo#PR`）。
2. 逐一核验 `v0.30.0.post1` 与 `v0.30.0.post2` 两个 tag 是否包含这两个修复（`AFFECTED` / `PARTIAL` / `FIXED`），并核实 `v0.30.0.post1` 与 `v0.30.0.post2` 在 git 拓扑上的分支分叉情况。
3. 评估将这两个修复 cherry-pick 回移到 `v0.30.0.post2` 是否存在上下文依赖或代码冲突风险。

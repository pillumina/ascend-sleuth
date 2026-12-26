# inbox/ —— 待审知识队列（intake）

`/to-postmortem` 的新产出落这里（软件域：`<case-id>.md` + `<case-id>.case.yaml`；硬件域：`<id>-postmortem.md` + `<id>.entry.yaml` 条目草案）。
仅复盘的草稿留在本机，不进入正式季度目录。

## 语义

- `/knowledge-groom` 按需处理草稿。新增或更新案例要有本次根因证据。只有可复用的排查线索时，保留原稿和 `.groom/assessments/` 里的本地评估，不分配案例编号，不推送、不提 PR。
- 核实没有增量的草稿只在本地记录跳过原因，不提交 PR。旧版 `covered` 不再新开 PR，已经提交的 PR 仍按原记录收尾。
- 停留超过两周的待处理项在摘要中提醒。暂缺材料时记录缺口，等事实变化。
- 硬件条目草案与配套复盘单独处理。人审后跑 `python3 scripts/promote_entry_draft.py`，它校验域 schema 与样本回放后写入 `knowledge/hardware/`。
- Git 默认忽略本目录下的草稿。需要回看本机复盘时，可在共享 inbox 中用 `rg --no-ignore -g '*.md'` 指定关键词检索。引用时注明未经审核。

## 为什么是队列而不是即时审

agent 批量核对草稿和已有案例。需要补充现场事实、且答案会改变处理方式时才询问工程师。其他草稿可以继续准备，提交后由维护者审核。
设计论证见 [docs/adr/0002](../../docs/adr/0002-retrieval-no-rag-lightweight-index.md)。

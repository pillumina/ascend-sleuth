# Groom 只读检索

需要让比较者查阅知识库或回查本稿原件时，在 DSH 的测试 profile 中用 `plugin_manager` 的 `install_bundle` 安装本目录，目标填目录绝对路径。完全退出并重开 DSH Desktop。安装前确认宿主提供 `spawn`、`agentPresets` 和按会话限制工具的能力。此包不随面板批量安装。

主控通过 `groom_review` 发送单稿任务。它固定选择 `sleuth-groom`，不覆盖默认的 `subagent`。在隔离的测试目录先检查子会话实际工具列表，应当只有 `read`、`grep`、`glob`。若缺工具或出现其他工具，停止测试并检查宿主版本和插件加载状态。

按[调用约束](../../skills/knowledge-groom/references/subagent-prompts.md#调用约束)准备首条消息。路径清单和调用次数是执行约定。插件限制工具种类，不改变沙箱和审批设置。只读工具仍可读取沙箱允许的其他文件，须在宿主侧隔离其他案例、标准答案和私有材料。

卸载时在同一 profile 用 `remove_bundle` 移除 `dsh-sleuth-groom`，完全退出并重开 DSH Desktop。无工具审核仍可使用。

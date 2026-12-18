# 验收工件说明

- 截图由 Chromium 在中文界面、1440×1000 视口实拍。较早的交付件为 1200×833、JPEG 质量 36–50 的转码版本，用于控制仓库体积；C09 的 7 张截图是 1440×1000、质量 50 的 JPEG，由本机原始 JPEG 转码以控制入库与上传体积；B04 的 5 张截图同为 1440×1000、质量 50 的直接 JPEG 输出；E07 的 2 张截图也是 1440×1000、质量 50 的直接 JPEG 输出。原始 PNG、C09 原始 JPEG、Playwright trace 压缩包、E07 原始 RPC 与 dev 指令全文留在本机验收目录，没有进入分支。
- `*.json` 是脚本在对应步骤读取的页面状态，`*console.txt` 是浏览器控制台输出，`test-results/` 是客户端、宿主、Python 与 workbench 冒烟日志。
- `before/11-filter-test.jpg` 是修复前测试用途样本仍可选中的对照截图；其余无 `before/` 前缀的截图和状态是修复后的走查证据。
- `e08-before-fix-triple-click.json` 是唯一包名探针在重复提交修复前的失败输出，`e08-after-fix-triple-click.json` 是同探针修复后的输出；`e08-double-submit.json` 对照修复后的鼠标双击与同任务三连点。对应 `e08-after-fix-*.jpg` 是修复后的页面截图。
- `c09-01-default-algorithm.jpg` 至 `c09-07-config-management.jpg` 是 C09 修复后默认值、本次覆盖、覆盖后生成包、全新上下文与配置管理页的截图；`c09-acceptance.json` 与 `c09-acceptance.log` 记录 30 项检查全部通过，`before/c09-probe.json` 与 `before/c09-probe.log` 是修复前参数只有数值、没有来源提示的探针输出；`test-results/c09-client-test.txt`、`c09-host-test.txt`、`c09-smoke-test.txt` 是交付代码上的 74、33、120 项通过日志。C09 没有点击「保存全局配置」，显式配方/注册默认的链有浏览器证据，未选配方时叠加全局策略只有纯函数单测。
- `b04-01-partial-scope.jpg` 至 `b04-05-retarget-fallback.jpg` 是 B04 修复后只勾一个 diagnose 子项、直接切换优化对象、切换配方、切换算法到 ReAPO，以及 ReAPO 下切到 Tooling 时自动回退 GEPA 的截图；变更说明显示在对象/范围或算法卡片内。`b04-acceptance.json` 与 `b04-acceptance.log` 记录 30 项检查全部通过；`test-results/b04-client-test.txt`、`b04-host-test.txt`、`b04-smoke-test.txt` 是交付代码上的 76、33、120 项通过日志。B04 只实测隔离 dev 宿主，没有真实宿主、Agent 或模型运行。
- `e07-01-monitor-direct.jpg` 是全新上下文首次点「开始实验」后直接进入本次实验监控的画面，选择框自动选中 `prep-703cb7e890d3`，右下为 dev 替身收到的完整启动指令；`e07-02-second-launch.jpg` 是返回探索页用另一目标名再次启动后自动选中 `prep-f01f3fa44bca` 的画面。`e07-acceptance.json` 与 `e07-acceptance.log` 记录 10 项检查全部通过（两次启动的 prepId、run-monitor、非空指令与无错误日志）；`test-results/e07-client-test.txt`、`e07-host-test.txt`、`e07-smoke-test.txt` 是交付代码上的 78、33、120 项通过日志。只实测隔离 dev 宿主 `E_NO_SESSION` fallback；真实 DSH 会话成功路径、真实 Agent 运行、E04 的 dev 文案不一致均未因此关闭。
- 这些证据只覆盖隔离 dev 宿主里的界面与本地准备逻辑；没有真实 Agent 运行、模型调用或运行中的监控画面。截图未做脱敏裁切，样本标题来自仓库已有公开样本；工件不含凭据。

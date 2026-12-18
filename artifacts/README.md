# 验收工件说明

- 截图由 Chromium 在中文界面、1440×1000 视口实拍。交付件为 1200×833、JPEG 质量 36–50 的转码版本，用于控制仓库体积；原始 PNG、Playwright trace 压缩包和浏览器录制数据留在本机验收目录，没有进入分支。
- `*.json` 是脚本在对应步骤读取的页面状态，`*console.txt` 是浏览器控制台输出，`test-results/` 是客户端、宿主、Python 与 workbench 冒烟日志。
- `before/11-filter-test.jpg` 是修复前测试用途样本仍可选中的对照截图；其余无 `before/` 前缀的截图和状态是修复后的走查证据。
- `e08-before-fix-triple-click.json` 是唯一包名探针在重复提交修复前的失败输出，`e08-after-fix-triple-click.json` 是同探针修复后的输出；`e08-double-submit.json` 对照修复后的鼠标双击与同任务三连点。对应 `e08-after-fix-*.jpg` 是修复后的页面截图。
- 这些证据只覆盖隔离 dev 宿主里的界面与本地准备逻辑；没有真实 Agent 运行、模型调用或运行中的监控画面。截图未做脱敏裁切，样本标题来自仓库已有公开样本；工件不含凭据。

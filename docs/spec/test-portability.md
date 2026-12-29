# 测试可移植性规范

## 1 管什么

本规范约束 `tests/` 下的 Python 测试（含 `tests/groom_fixtures.py` 这类共享测试样例）与 `dsh-plugins/**/test/**/*.mjs`、`*.js` 插件测试。目标是同一份用例在 Windows、Linux、macOS 上给出同一结论，并且不依赖外网与本机运行时件。

同一用例如果只在某个平台失败，也要查明原因。新增或修改测试时，按下文逐项检查，找出代码或测试对本机环境的依赖。

为什么现在有这篇：CI 的单元测试只跑 ubuntu-latest。依赖平台默认编码、换行转换、路径分隔符或外网的用例在 Linux 上通过，合入后才在 Windows 上暴露。这类失败与业务回归在输出上不可区分，会把排查成本记到错误的对象上。

## 2 不管什么

- 业务脚本自身的跨平台实现（例如 `scripts/trace_transition.py` 的换行保留逻辑）：由脚本自己的单测覆盖。本规范只约束测试怎么写，不替代对脚本的测试。
- 插件包（`dsh-plugins/**`）的运行时实现、渲染、文案与平台适配：由各插件自己的测试、`scripts/panel_render_check.js` 与 `scripts/check_panel_tokens.py` 管。本规范只约束 `dsh-plugins/**/test/` 下的 `.mjs` / `.js` 测试怎么起 Python 子进程。
- Windows 上让 agent 发现 skill：见 [windows-setup.md](../guide/windows-setup.md)。
- 网络本身是否可达：本规范要求用例默认不等网络，不保证任何一台机器能连上 GitHub。

## 3 条目

R1–R6 与 N1–N3 是硬要求。机器检查（下称机检）覆盖的形态在 §5 表与 `scripts/check_test_portability.py` 头注里列全；每条「怎么判定」只写该条的主要判据与最常用的边界。要求句比判据宽的部分靠评审与 CI 实际运行兜底：`unit-tests-windows` 跑 Python 单测；插件 Node 测试里只有 trace-offload 的 `host-smoke`、`acceptance-experiment` 由 `plugin-smoke-windows` 在 Windows 上跑，其余插件测试靠评审兜底，已接入 CI 的只在 Linux 侧 `panel-checks` 上跑。R7 也是硬要求，但机器判不了，强度按原则十的三档标成约定（硬 / 需人工确认 / 约定）。

编号一旦发布不重用；删掉的条目留号并标注已废弃。

### R1 文本读写显式指定 UTF-8

**要求**：文本模式的 `open()`、`Path.read_text()`、`Path.write_text()`、`io.open()` 必须带 `encoding="utf-8"`。

**怎么判定**：`check_test_portability.py` 的 R1 报出。未指定时按本机 locale 解码，中文 Windows 上是 cp936，读写失败或内容乱码。检查器只判有没有显式指定（`encoding=None` 按没有指定处理）；值是不是 utf-8 靠评审与 `unit-tests-windows`。

**反例**：`path.write_text(text)`。

### R2 子进程输出显式指定 UTF-8

**要求**：`subprocess` 用 `text=True`（或 `universal_newlines=True`）时必须带 `encoding="utf-8"`。

**怎么判定**：检查器 R2 报出。子进程输出按本机 locale 解，断言里的中文与 `✓`/`✗` 会变成乱码或抛 `UnicodeDecodeError`。

**反例**：`subprocess.run([...], text=True, capture_output=True)`。

### R3 解释器路径用 sys.executable

**要求**：测试启动 Python 子进程时，命令的第一项用 `sys.executable`，不写 `"python3"`、`"python"` 或 `"py"`。

**怎么判定**：检查器 R3 报出。Windows 上 `python3` 可能不存在（安装器提供的是 `python.exe` 与 `py.exe`），用例会以「找不到命令」失败。

**反例**：`subprocess.run(["python3", "scripts/build_index.py"])`。

### R4 路径断言不写死分隔符

**要求**：断言输出路径时不用带 `/` 的字符串比较。用 `pathlib` 比较（`Path(输出).name`、`Path(输出) == 期望`），或先归一（`Path(输出).as_posix()`、`str(p).replace(os.sep, "/")`）再按 POSIX 形态比较。确属平台无关的写法按 §4 加豁免注释。

**怎么判定**：检查器 R4 报出 `endswith("/…")`、`startswith("/…")` 形态。Windows 的 `str(Path)` 用反斜杠，这类断言恒假。检查器只认单个字符串字面量；`assertEqual(str(p), "a/b")` 等其它比较形态靠评审。

**反例**：`self.assertTrue(last_line(proc).endswith("/v1.0"))`。

**正例**：`self.assertEqual(Path(last_line(proc)).name, "v1.0")`。

### R5 字节级样例显式构造

**要求**：要断言换行、BOM 等字节形态时，用 `write_bytes()` 写出确定的字节。由 `write_text()` 产出的文件，不得再用 `read_bytes()` 的结果做 `replace(b"\n", b"\r\n")` 二次转换。

**怎么判定**：检查器 R5 报出。Windows 的 `write_text` 已按 CRLF 写盘，再替换会得到 `\r\r\n`，后续 `scripts/trace_transition.py` 的写入后校验失败并回滚（`E_IO 写入后校验失败，已回滚`）。检查器只判 `read_bytes()` 的同一个表达式；先赋变量再二次转换不判，靠评审。

**反例**：`path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))`。

**正例**：先归一再转 CRLF，例如 `raw = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")`，再 `path.write_bytes(raw.replace(b"\n", b"\r\n"))`。

### R6 平台专有 API 显式跳过

**要求**：`fcntl`、`pwd`、`grp`、`termios`、`msvcrt`、`winreg` 等只在单一平台存在的模块，与 `os.fork`、`os.symlink`、`os.chmod` 等语义因平台而异的调用，必须用 `@unittest.skipUnless(...)` 跳过不支持的平台，或在用例里显式分平台。

**怎么判定**：检查器 R6 报出导入与调用。模块顶层 `import fcntl` 在 Windows 上直接 ImportError，整个测试文件红。检查器只认列出的模块与 `os.fork` / `os.symlink` / `os.chmod`；`os.geteuid()` 等其它平台专有调用靠评审。

**反例**：测试文件顶部 `import fcntl`。

**正例**：`@unittest.skipUnless(os.name == "posix", "fcntl 只在 POSIX 可用")`。

### R7 不依赖外部环境

**要求**：分两条。

- 会访问本机外网络的用例默认跳过，只在环境变量 `ASCEND_SLEUTH_NETWORK_TESTS=1` 时运行；skip 理由写清为什么默认跳过。CI 的 Linux 单测 job 设该变量，Windows 单测 job 不设。
- 用例不读主检出的运行时件（`traces/`、`metrics/skill-exec-log.yaml`、真实 DSH 会话），要测就造临时样例。用例不假设文件名大小写可区分，不使用 Windows 保留名（`CON`、`PRN`、`NUL` 等），不依赖超过 260 字符的路径。

**怎么判定**：评审，加上在无网机器（或断网）与 `git clone` 后的干净检出上各跑一遍 `python3 -m unittest discover tests`：不能挂住，且不能因为缺 `traces/`、缺 exec-log 而红。检查器不覆盖 R7。

**反例**：测试直接 `git ls-remote https://github.com/...`，内网机器上 TCP 被黑洞丢弃时挂住数十分钟；测试读取 `traces/` 下真实诊断会话。

**正例**：模块级 `NETWORK = os.environ.get("ASCEND_SLEUTH_NETWORK_TESTS") == "1"`，加 `@unittest.skipUnless(NETWORK, "需要外网：设 ASCEND_SLEUTH_NETWORK_TESTS=1 才跑")`。

### N1 插件测试起 Python 必须显式传 UTF-8 环境

**要求**：`dsh-plugins/**/test/` 下的 `.mjs` / `.js` 测试直接用 `child_process` 的 `execFile`、`execFileSync`、`spawn`、`spawnSync`（含 `promisify(execFile)` 这类改名）启动 Python 子进程时，调用选项里必须显式传 `env`，且 `env` 同时含 `PYTHONIOENCODING=utf-8` 与 `PYTHONUTF8=1`（`pythonEnv()` 的取值）。推荐直接调用所属插件的 `runPython()`，它已经解析解释器并带上 UTF-8 环境。

**怎么判定**：检查器 N1 报出调用选项里没有 `env` 属性的调用。它认首参是解释器字面量、或调用参数里出现以 `.py` 结尾的字符串字面量的调用；只看有没有 `env` 属性，不读 `env` 的值。`exec` / `execSync` 的整串 shell 命令、经变量传入的解释器或命令不判，靠评审；trace-offload 的两条套件另由 `plugin-smoke-windows` 在 Windows 上跑。经变量传入的选项对象识别不出 `env`，检查器会按缺 `env` 报，确认里面已带 env 时按 §4 加豁免说明理由。

**反例**：`execFileAsync('python3', [script], { maxBuffer: 4 * 1024 * 1024 })`。中文 Windows 上 Python 输出按 cp936 编码，Node 按 UTF-8 解码，中文变成乱码。

**正例**：`runPython([script])`，或 `execFileAsync(py.cmd, [script], { env: pythonEnv() })`。

### N2 不写死 Python 解释器名

**要求**：插件 `.mjs` / `.js` 测试不写 `python`、`python3`、`py`、`python.exe` 等解释器字面量。解释器由所属插件的 `resolvePython()` 解析（它认 `SLEUTH_TEST_PYTHON`，再依次试 `python3`、`python`、`py -3`），或直接调用 `runPython()`。Windows 的 `setup-python` 只提供 `python.exe`，`python3` 不保证存在。

**怎么判定**：检查器 N2 报出 N1 同类调用里首参是解释器字面量的写法；经变量传入的解释器不判。

**反例**：`execFileAsync('python3', [script])`。

**正例**：`runPython([script])`，或 `execFileAsync(py.cmd, [script], { env: pythonEnv() })`。

### N3 符号链接调用显式分平台或回落

**要求**：`dsh-plugins/**/test/` 下的 `.mjs` / `.js` 测试不隐式依赖创建符号链接的权限。调用 `symlink`、`symlinkSync`（含 `fs.symlinkSync` 这类成员调用）时，必须放在 `if (process.platform ...) { ... }` 的平台分支里（Windows 侧改用免管理员的目录 junction、复制夹具或跳过并给出提示），或捕获失败回落到复制，或在行内写明豁免理由。

**怎么判定**：检查器 N3 报出未被平台分支或行内豁免覆盖的 `symlink(` / `symlinkSync(` 调用。Windows 上无开发者模式或管理员权限时创建符号链接抛 `EPERM`，测试在 Linux/macOS 上通过但 Windows 上直接红。

**反例**：`symlinkSync(join(REPO, 'scripts'), join(SANDBOX, 'scripts'), 'dir')`。

**正例**：`if (process.platform === 'win32') { cpSync(src, dst, { recursive: true }) } else { symlinkSync(src, dst, 'dir') }`；或 `try { symlinkSync(src, dst, 'dir') } catch { cpSync(src, dst, { recursive: true }) }  // portability-check: allow 失败时回落到目录复制`。

## 4 有意保留的例外

- 专测平台行为的用例可以只在一个平台跑，但必须带 skip 标记与具体理由。
- 行内豁免注释 `# portability-check: allow <理由>`：该行违规确属平台无关时使用（例如 `git show` 的输出在 Windows 上也用 `/`）。理由要具体到为什么这里不会失真；空理由不算豁免。豁免只对所在行生效。
- JS 测试文件的行内豁免写 `// portability-check: allow <理由>`，同样只对所在行生效；多行调用的报点行是调用函数名那一行（例如 `execFileAsync(` 所在行），不是 options 所在的结尾行。
- 提示文案、文档、被测脚本输出里的 `python3 scripts/...`：那是给人复制的命令，不是测试启动的子进程，按原值保留。
- 测试数据字符串里的 `/tmp/...`：只要没有传给真实文件系统调用，不要求改写。

## 5 哪几条能机检

已进 CI：`scripts/check_test_portability.py`（job `test-portability`）只判 R1–R6 与 N1–N3 的下列形态。要求句比判据宽的部分靠评审、`unit-tests-windows`（Python 测试）与 `plugin-smoke-windows`（仅 trace-offload 的两条 Node 套件）。

| 规则 | 检查器覆盖的形态 | 检查器不覆盖（靠评审与 Windows 单测） |
|---|---|---|
| R1 | 文本 IO 调用没有 `encoding=`（含 `encoding=None`） | 指定的值不是 utf-8；`open()` 用位置参数传 encoding；`Path.open()` 这类非模块级调用 |
| R2 | `subprocess` 以 `text=True` / `universal_newlines=True` 调用但没有 `encoding=` | `text` 不是字面量 True 的调用 |
| R3 | 子进程命令首项、argv 列表首项、或带 `*args` 转发的调用参数是解释器字面量（普通数据列表与 `print("python3", *names)` 这类调用会误报，用豁免） | 经变量拼接、helper 间接传递的解释器名；`shell=True` 的整串命令 |
| R4 | `startswith` / `endswith` 的单个字符串字面量以 `/` 开头 | `assertEqual(str(p), "a/b")` 等其它字符串比较形态 |
| R5 | `read_bytes()` 同一表达式里直接 `replace(b"\n", b"\r\n")` | 先赋变量再二次转换 |
| R6 | 列出的平台专有模块导入与 `os.fork` / `os.symlink` / `os.chmod` 调用，未被 skip 装饰器或平台分支覆盖 | 其它平台专有调用（如 `os.geteuid()`）；`try/except ImportError` 降级与 monkeypatch 掉模块的写法；skip 条件方向写反（检查器只看装饰器名） |
| N1 | 插件测试里调用 `execFile` / `execFileSync` / `spawn` / `spawnSync` 及其 `promisify(execFile)` 改名时，首参是解释器字面量或参数含 `.py` 字符串字面量，选项对象里没有 `env` 属性 | `env` 的值是否含两个 UTF-8 变量；`exec` / `execSync` 的整串命令；经变量拼的解释器或命令；经变量传入的选项对象（会按缺 env 报，需豁免） |
| N2 | 同类调用的首参是 `python` / `python3` / `py` / `python.exe` 等解释器字面量 | 经变量传入的解释器；解构改名或从别的名字再导出的别名 |
| N3 | 标识符是 `symlink` / `symlinkSync` 且后面紧跟 `(` 的调用，未被 `if (process.platform ...) { ... }` 平台分支（含 `else` 分支）或行内豁免覆盖 | 经变量改名、解构改名或封装进 helper 后的调用；不带花括号的单句分支；平台判断不来自 `process.platform` 的写法；`try`/`catch` 回落写法（按 §4 加豁免） |

`tests/test_subprocess_encoding.py` 已在 `scripts/` 与 `tests/` 两面钉住 R2 的编码不变量；本检查器在 `tests/` 面补 R1、R3–R6（R2 与它重复覆盖）。`tests/test_check_test_portability.py` 用合成样例钉住 R1–R6 与 N1–N3 的判定和豁免。R7 不在机检范围。完整形态边界以检查器头注为准。

能写但没进：R7 的「网络用例必须带 skip」可以扫描模块里的 `urlopen`、`git clone` 调用，但用 monkeypatch 打桩网络调用的用例会被误报，未进 CI。

只能人审：R7 全部；上表「检查器不覆盖」列；每条豁免的理由是否成立；skip 理由是否写对。

CI 覆盖的平台是 Linux 与 Windows 两个。macOS 没有独立 job，R1–R7 与 N1–N3 在 macOS 上靠同一套规则与提交前实跑。

## 6 与相邻规范的关系

- 文本怎么写的词句层判定在 [writing-norms.md](writing-norms.md)；本规范管测试行为，两类判定各自独立。
- 提交前要跑的命令以 `.github/workflows/kb-checks.yml` 为准，本规范不复制命令清单。
- 设计依据：原则二（不变量写进结构）要求把「跨平台」写成机检与 CI；原则六（闸门硬度与错误代价匹配）要求强制检查只设在机械可判处；原则十（诚实退化）要求把机检覆盖不到的项标成约定并写明。

## 7 引用

规范性引用：

- `.github/workflows/kb-checks.yml`（`test-portability`、`unit-tests-windows`、`plugin-smoke-windows` 等 job）
- `scripts/check_test_portability.py`（R1–R6 与 N1–N3 的判定实现）

资料性引用：

- [design-principles.md](design-principles.md)
- [windows-setup.md](../guide/windows-setup.md)

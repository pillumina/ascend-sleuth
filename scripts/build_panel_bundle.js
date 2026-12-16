#!/usr/bin/env node
// build_panel_bundle.js —— 把面板的**动态插件源码**拼成 DSH **常驻插件包**的两个产物
//
// 为什么需要它：新版 DSH 删掉了模型侧的 `cordis_define` / `cordis_run`（源码检出 0.1.5-rc.1
// 还有、装着的 0.1.7-rc.2 只剩两个只读检查工具），面板不能再靠运行时热加载；新版支持的是
// **常驻插件包**——`package.json` 声明 `dsh.bundle.patch`，用插件管理器的 install_bundle 装进
// profile，装一次、每个会话都在、重启不丢。
//
// 面板源码是动态插件方言：文件是函数体 `return { apply(ctx) {...} }`，靠沙箱给的 `harness`
// （host 半）与 `host`（client 半）通信。**旧 DSH 仍走热加载读同一份文件**，所以这里不改面板
// 源码一个字，而是把原文嵌进常驻插件，并补一层薄适配：
//
//   host 半： harness.handle(name, fn)        → ctx.connection.rpc.handle(CHANNEL, 分发表)
//            harness.registerTool(ctx, tool)  → ctx.tools.register(tool)
//            harness.defineTool               → 能解析到就用 dsh 自带的 @deepseek-ai/dsh-tools，
//                                               解析不到就用本文件里的最小实现（包被装进
//                                               profile 时它从仓库路径出发，走不到安装处的
//                                               node_modules，静态 import 会让整个 host 半
//                                               import 失败）
//   client 半：host.call(name, args)          → ctx.get('connection').rpc.call(CHANNEL, name, args)
//
// 生成物进 git（与 knowledge/_index、triage-tree.yaml 同一约定：生成物随 PR 走），
// 一致性由 `--check` 把关——源文件改了没重跑生成器即红。
//
// 用法：
//   node scripts/build_panel_bundle.js           生成/覆盖两个产物
//   node scripts/build_panel_bundle.js --check    只校验（CI 用；不一致则退出码 1）

'use strict'

const fs = require('fs')
const path = require('path')
const crypto = require('crypto')

const repo = path.resolve(__dirname, '..')

// 包目录名 = 插件行 name；一个包带两个面板（tab id 不同，互不冲突）
const BUNDLE_DIR = 'dsh-plugins/dsh-sleuth-panels'
const BUNDLE_NAME = 'dsh-sleuth-panels'
const CHANNEL = '/ascend-sleuth-panels'

// 面板清单：id 只用于日志前缀；host/client 是动态方言的源文件（唯一真源）。
// sleuth-console 与 sleuth-settings 是 client-only：前者把两个面板的视图装进一个整页
// （main + sidebar.panellist），后者注册统一的 Ascend Sleuth 设置页；它们共用包里的 SLEUTH_VIEWS 登记表。
const PANELS = [
  {
    id: 'ascend-panel',
    host: 'dsh-plugins/ascend-panel/panel-host.js',
    client: 'dsh-plugins/ascend-panel/panel-client.js',
  },
  {
    id: 'ev-panel',
    host: 'dsh-plugins/ev-panel/panel-host.js',
    client: 'dsh-plugins/ev-panel/panel-client.js',
  },
  {
    id: 'sleuth-console',
    client: 'dsh-plugins/sleuth-console/console-client.js',
  },
  {
    id: 'sleuth-settings',
    client: 'dsh-plugins/sleuth-console/settings-client.js',
  },
]

// 面板包版本：写进 client 产物，运行时显示在诊断 tab 上。
// 面板是「装进 profile 的常驻插件 + 浏览器按 rev 缓存 bundle」两层，改完看不到新版时
// 无法区分"装的还是旧包"与"浏览器缓存了旧 bundle"——有这个串，一眼能判。
const PANEL_PKG = 'dsh-plugins/dsh-sleuth-panels/package.json'

function panelVersion() {
  return JSON.parse(fs.readFileSync(path.join(repo, PANEL_PKG), 'utf8')).version
}

function readSource(rel) {
  const text = fs.readFileSync(path.join(repo, rel), 'utf8')
  // 占位符替换必须是确定性的（`--check` 会把重新生成的结果与仓库里的产物逐字节比）
  return text.replace(/__PANEL_VERSION__/g, () => panelVersion())
}

function fingerprint(text) {
  return crypto.createHash('sha256').update(text, 'utf8').digest('hex').slice(0, 12)
}

function provenance(rel, text) {
  return '// ---- ' + rel + ' (sha256:' + fingerprint(text) + ') 原文开始 ----'
}

const PROVENANCE_END = '// ---- 原文结束 ----'

// ── host 半产物：常驻 Cordis 插件（ESM） ──────────────────────────────────────
function renderHost() {
  // 只有带 host 半的面板进宿主产物；sleuth-console 是纯客户端
  const sources = PANELS.filter(p => p.host !== undefined).map(p => ({ id: p.id, rel: p.host, text: readSource(p.host) }))

  const header = [
    '/* eslint-disable */',
    '// 生成物 —— 勿手改。由 `node scripts/build_panel_bundle.js` 从下列源文件拼出：',
    ...sources.map(s => '//   ' + s.rel + '  (sha256:' + fingerprint(s.text) + ')'),
    '// 校验：`node scripts/build_panel_bundle.js --check`（源文件改了没重跑生成器即红）。',
    '//',
    '// 面板源码是动态插件方言（文件是函数体，靠沙箱提供的 harness 通信）；这里原文嵌入常驻',
    '// 插件，并补一层适配：harness.handle → connection RPC 路由分发表、harness.registerTool →',
    '// ctx.tools.register、harness.defineTool → dsh 自带 @deepseek-ai/dsh-tools（解析不到时', 
    '// 用本文件的最小实现，见下面的 try/catch）。',
    "import { existsSync } from 'node:fs'",
    "import { dirname, resolve as resolvePath } from 'node:path'",
    "import { fileURLToPath } from 'node:url'",
    '',
  ].join('\n')

  const panels = sources.map(s => [
    '  {',
    "    id: '" + s.id + "',",
    '    build(harness) {',
    '      return (function () {',
    provenance(s.rel, s.text),
    s.text.replace(/\s*$/, ''),
    PROVENANCE_END,
    '      })()',
    '    },',
    '  },',
  ].join('\n')).join('\n')

  return header + [
    '// defineTool 从 dsh 安装处解析（`@deepseek-ai/dsh-tools`），但**不能写成静态 import**：',
    '// 包被装进 profile 时，模块解析从本文件的真实路径（仓库）出发，走不到安装处的 node_modules。',
    '// 静态 import 失败会让整个 host 半 import 不进来——插件不报错，只是工具与 RPC 全没注册，',
    '// 面板 tab 一个都不出现（实测：`failed to import: Cannot find package @deepseek-ai/dsh-tools`）。',
    '// 所以先试着拿真品，拿不到就用下面的最小实现接管。',
    'let sdkDefineTool',
    'try {',
    "  sdkDefineTool = (await import('@deepseek-ai/dsh-tools')).defineTool",
    '} catch {',
    '  sdkDefineTool = undefined',
    '}',
    '',
    "const CHANNEL = '" + CHANNEL + "'",
    '// 单次请求体上限（面板的 RPC 都是小 JSON；上限只为挡住失控请求）',
    'const MAX_BODY_BYTES = 1024 * 1024',
    '',
    '// 适配层：把动态插件方言的 harness 接到常驻插件 API 上。',
    '//',
    '// defineTool 有一处方言差异：动态沙箱的 harness.defineTool 会把 parameters 归一化',
    '//（JSON-Schema 包装 { type:"object", properties:{…}, required:[…] } → DSL { 字段: schema, required: true }），',
    '// 常驻包拿到的 dsh 自带 defineTool 只认 DSL。面板源码用的是包装写法，这里补这一步；',
    '// 缺了它参数校验会抛 unsupported JSON schema: parameters.type must be a value schema object，',
    '// 而那次抛在面板自身的 try/catch 之外，整个 host 半挂不上去（实测：RPC 全部没注册）。',
    '// 拿不到真品时反之：最小实现直接把面板的包装写法当 JSON Schema 交出（ctx.tools.register',
    '// 收的就是 JSON Schema，模型侧看到的 schema 与真品路径一致），只是少了参数预校验。',
    'function plainDefineTool(options) {',
    '  return {',
    '    name: options.name,',
    '    description: options.description,',
    '    parameters: options.parameters,',
    '    output: { schema: options.output.schema, render: options.output.render },',
    '    execute: options.execute,',
    '  }',
    '}',
    '',
    'function toParameterSpec(parameters) {',
    '  if (parameters === undefined || parameters === null) return {}',
    '  const isWrapper = parameters.type !== undefined || parameters.properties !== undefined',
    '  if (!isWrapper) return parameters',
    '  const required = Array.isArray(parameters.required) ? parameters.required : []',
    '  const properties = parameters.properties || {}',
    '  const spec = {}',
    '  for (const [key, schema] of Object.entries(properties)) {',
    '    const field = Object.assign({}, schema)',
    '    if (required.indexOf(key) >= 0) field.required = true',
    '    spec[key] = field',
    '  }',
    '  return spec',
    '}',
    '',
    'function makeHarness(ctx, handlers) {',
    '  return {',
    '    defineTool(options) {',
    '      if (sdkDefineTool === undefined) return plainDefineTool(options)',
    '      return sdkDefineTool(Object.assign({}, options, { parameters: toParameterSpec(options.parameters) }))',
    '    },',
    '    registerTool(_ctx, tool) { return ctx.tools.register(tool) },',
    '    handle(endpoint, fn) {',
    '      const key = String(endpoint)',
    '      handlers.set(key, fn)',
    '      return () => { handlers.delete(key) }',
    '    },',
    '  }',
    '}',
    '',
    '// shell 服务也有一处形状差异（2026-10 真机实测）：面板源码写的是',
    '//   shell.run(shell.resolve({ command, workdir, sandboxPolicy })) → { exitCode, stdout.text, stderr.text }',
    '// 而这个 DSH 的 shell 服务只有 `execute(spec) → ShellExecution`（句柄），完成信息在',
    '// `await execution.result()` 上（ShellRunResult：exitCode/signal/timedOut/aborted/stdout.text/stderr.text）。',
    '// 两边形状不同，而面板那段又把异常吞成"未找到可用的 Python 3 解释器"，所以在这里补桥：',
    '// 真服务已有 `run` 就原样透传（旧 DSH 行为不变），没有就映射到 execute + result()。',
    '//',
    '// 面板源码在 link 安装时指向仓库里的包，整页「Ascend Sleuth」又可以在没有会话时打开。',
    '// 这时会话列表可能是空的，或是别的工作区里的会话，只靠会话 cwd 解析不到仓库根，',
    '// 知识库页就会把「解析不到仓库目录」报成「读不到同步状态」。适配层从自身模块路径',
    '// 向上找带 `scripts/kb_sync.py` 与 `scripts/pr_status.py` 的检出根，经 ctx.get(\'sleuthRepoRoot\')',
    '// 交给面板；拷进 profile 的副本找不到仓库根时不提供，面板照旧退回会话。',
    'function pluginRepoRoot() {',
    '  try {',
    '    let dir = dirname(fileURLToPath(import.meta.url))',
    '    for (let i = 0; i < 6; i += 1) {',
    "      dir = resolvePath(dir, '..')",
    "      if (existsSync(resolvePath(dir, 'scripts', 'kb_sync.py'))",
    "        && existsSync(resolvePath(dir, 'scripts', 'pr_status.py'))) return dir",
    '    }',
    '  } catch (e) {',
    '    return undefined',
    '  }',
    '  return undefined',
    '}',
    'const SLEUTH_REPO_ROOT = pluginRepoRoot()',
    '',
    'function panelCtx(ctx) {',
    "  const shell = ctx.get('shell')",
    "  const facade = shell !== undefined && typeof shell.run !== 'function' && typeof shell.execute === 'function'",
    '    ? {',
    '      // 显式转发，别把 this 绑到 façade 上（服务的私有字段在真服务对象上）',
    '      resolve: (request) => shell.resolve(request),',
    '      execute: (spec) => shell.execute(spec),',
    '      run: async (spec) => {',
    '        const execution = await shell.execute(spec)',
    "        return typeof execution.result === 'function' ? await execution.result() : execution",
    '      },',
    '    } : null',
    '  if (facade === null && SLEUTH_REPO_ROOT === undefined) return ctx',
    '  return new Proxy(ctx, {',
    '    get(target, prop) {',
    '      if (prop === \'get\') return (name) => {',
    "        if (name === 'shell' && facade !== null) return facade",
    "        if (name === 'sleuthRepoRoot') return SLEUTH_REPO_ROOT",
    '        return target.get(name)',
    '      }',
    '      const value = Reflect.get(target, prop)',
    "      return typeof value === 'function' ? value.bind(target) : value",
    '    },',
    '  })',
    '}',
    '',
    'const PANELS = [',
    panels,
    ']',
    '',
    "export const name = '" + BUNDLE_NAME + "'",
    "export const inject = ['connection', 'tools']",
    '',
    'export function apply(ctx) {',
    '  const handlers = new Map()',
    '  const harness = makeHarness(ctx, handlers)',
    '',
    '  // 一条 HTTP 路由承载两个面板的所有 RPC（端点名不冲突：ascend-* / ev-*）。',
    '  //',
    '  // 为什么不用 ctx.connection.rpc.handle：它的实现是',
    '  //   get rpc() { const owner = this.ctx; return { handle: (…) => this.register(owner, …) } }',
    '  // owner 绑的是 connection 服务自己的 ctx，注册时读 owner.webServer → 报',
    '  // cannot get property "webServer" without inject（实测；in-app 的 dsh-ppt 也把这一步',
    '  // 包在 try/catch 里，真正干活的是它自己注册的 webServer 路由）。',
    '  // 客户端 connection.rpc.call 会 POST <channel>/<endpoint>，body 为',
    "  // { type: 'client-request', rpcId, method, payload }（method 是端点名，URL 里也带一份），",
    "  // 应答 { type: 'server-response', rpcId, result }，其中 result 就是下面的 { ok, value } |",
    '  // { ok: false, error } 信封（客户端会逐个校验这三个字段）。',
    "  ctx.inject(['webServer'], (webCtx) => {",
    '    webCtx.effect(() => webCtx.webServer.register({',
    "      kind: 'prefix',",
    '      path: CHANNEL,',
    '      handler: async (req, res) => {',
    "        if (req.method !== 'POST') {",
    "          res.setHeader('Allow', 'POST')",
    '          res.writeHead(405)',
    '          res.end()',
    '          return',
    '        }',
    "        const rejection = webCtx.get('connection')?.requestRejection?.(req)",
    '        if (rejection !== undefined) {',
    '          res.writeHead(rejection)',
    "          res.end(rejection === 401 ? 'unauthorized' : 'forbidden')",
    '          return',
    '        }',
    '        const chunks = []',
    '        let received = 0',
    '        for await (const chunk of req) {',
    '          received += chunk.length',
    '          if (received > MAX_BODY_BYTES) {',
    '            res.writeHead(413)',
    "            res.end('payload too large')",
    '            return',
    '          }',
    '          chunks.push(chunk)',
    '        }',
    '        let body',
    '        try {',
    "          body = JSON.parse(Buffer.concat(chunks).toString('utf8'))",
    '        } catch (e) {',
    '          res.writeHead(400)',
    "          res.end('body is not JSON')",
    '          return',
    '        }',
    "        const rawPath = new URL(req.url === undefined ? '/' : req.url, 'http://localhost').pathname",
    "        const pathEndpoint = rawPath.startsWith(CHANNEL + '/') ? rawPath.slice(CHANNEL.length + 1) : ''",
    '        // 端点优先取 URL；客户端也把端点写在 body.method 里，作为回退（前缀匹配方式变了也不至丢端点）',
    "        const endpoint = pathEndpoint !== '' ? pathEndpoint : (typeof body.method === 'string' ? body.method : '')",
    '        const fn = handlers.get(endpoint)',
    '        let result',
    '        if (fn === undefined) {',
    "          result = { ok: false, error: { code: 'not-found', message: '未知的 RPC 端点: ' + endpoint, details: {} } }",
    '        } else {',
    '          try {',
    '            const payload = body === undefined || body.payload === undefined ? {} : body.payload',
    '            result = { ok: true, value: await fn(payload) }',
    '          } catch (e) {',
    "            result = { ok: false, error: { code: 'internal', message: String((e && e.message) || e), details: {} } }",
    '          }',
    '        }',
    "        res.writeHead(200, { 'Content-Type': 'application/json' })",
    "        res.end(JSON.stringify({ type: 'server-response', rpcId: body === undefined ? undefined : body.rpcId, result }))",
    '      },',
    "    }), 'dsh-sleuth-panels: ' + CHANNEL + ' rpc route')",
    "    console.error('[dsh-sleuth-panels] RPC 路由已注册: ' + CHANNEL)",
    '  })',
    '',
    '  const disposers = []',
    '  const panelView = panelCtx(ctx)',
    '  for (const panel of PANELS) {',
    '    try {',
    '      const plugin = panel.build(harness)',
    '      const dispose = plugin.apply(panelView)',
    '      if (typeof dispose === \'function\') disposers.push(dispose)',
    '    } catch (e) {',
    "      console.error('[dsh-sleuth-panels] ' + panel.id + ' host 半挂载失败: ' + String((e && e.message) || e))",
    '    }',
    '  }',
    '',
    '  return () => {',
    '    for (const dispose of disposers) {',
    '      try { dispose() } catch (e) { /* 一个面板卸载失败不阻塞其余 */ }',
    '    }',
    '    handlers.clear()',
    '  }',
    '}',
    '',
  ].join('\n')
}

// ── client 半产物：页面的模块表产物（window.__ModuleLoader__.load） ────────────
function renderClient() {
  const sources = PANELS.filter(p => p.client !== undefined).map(p => ({ id: p.id, rel: p.client, text: readSource(p.client) }))

  const header = [
    '/* eslint-disable */',
    '// 生成物 —— 勿手改。由 `node scripts/build_panel_bundle.js` 从下列源文件拼出：',
    ...sources.map(s => '//   ' + s.rel + '  (sha256:' + fingerprint(s.text) + ')'),
    '// 校验：`node scripts/build_panel_bundle.js --check`。',
    '//',
    '// 面板源码是动态插件方言（靠沙箱提供的 host 通信）；这里原文嵌入页面产物，并补一层适配：',
    "// host.call(name, args) → ctx.get('connection').rpc.call(CHANNEL, name, args)。",
    '// React 由页面的模块表提供（与宿主同一份，不重复安装）。',
    '//',
    '// SLEUTH_VIEWS 是源文件之间的登记表：两个面板把视图写进去，sleuth-console 的整页',
    '// 按 id 取来渲染。动态热加载路径没有这个对象，面板因此退回 conversation.view 的 tab。',
    '',
  ].join('\n')

  const panels = sources.map(s => [
    '    {',
    "      id: '" + s.id + "',",
    '      build(host, styles) {',
    '        return (function () {',
    provenance(s.rel, s.text),
    s.text.replace(/\s*$/, ''),
    PROVENANCE_END,
    '        })()',
    '      },',
    '    },',
  ].join('\n')).join('\n')

  return header + [
    'window.__ModuleLoader__.load({',
    "  id: '" + BUNDLE_NAME + "',",
    '  factory: (require) => {',
    '    const module = { exports: {} }',
    '    const exports = module.exports',
    '    Object.defineProperty(exports, Symbol.toStringTag, { value: \'Module\' })',
    '',
    "    const React = require('react')",
    '',
    "    const CHANNEL = '" + CHANNEL + "'",
    '',
    '    // 适配层：动态插件方言的 host.call 接到 connection RPC 上',
    '    function makeHost(ctx) {',
    "      const connection = ctx.get('connection')",
    '      return {',
    '        call(endpoint, payload, signal) {',
    "          if (connection === undefined || connection.rpc === undefined) {",
    "            return Promise.reject(new Error('connection 服务不可用'))",
    '          }',
    '          return connection.rpc',
    '            .call(CHANNEL, String(endpoint), payload === undefined ? {} : payload, signal)',
    '            .then((outer) => {',
    '              if (outer === undefined || outer.ok !== true) {',
    "                const failure = outer && outer.error",
    '                throw new Error(failure && failure.message ? failure.message : \'RPC 失败\')',
    '              }',
    '              return outer.value',
    '            })',
    '        },',
    '      }',
    '    }',
    '',
    '    // 动态客户端沙箱还给每个包注入 `styles.insert(css) -> disposer`（自建 <style> 标签，',
    '    // 随包卸载一起清）。常驻包没有这层，这里照它的语义补一个，否则面板 apply 一上来',
    "    // `styles.insert(PANEL_CSS)` 就 ReferenceError（冒烟测试抓到过）。",
    '    function makeStyles() {',
    '      const tags = new Set()',
    '      return {',
    '        insert(css) {',
    "          if (typeof css !== 'string') throw new Error('styles.insert(css) needs a CSS string')",
    "          const tag = document.createElement('style')",
    "          tag.dataset.dshSleuthPanels = 'true'",
    '          tag.textContent = css',
    '          document.head.append(tag)',
    '          tags.add(tag)',
    '          return () => { tags.delete(tag); tag.remove() }',
    '        },',
    '        dispose() { for (const tag of tags) tag.remove(); tags.clear() },',
    '      }',
    '    }',
    '',
    '    // 面板视图登记表（见文件头）：面板 apply 时写入，sleuth-console 的整页读取。',
    '    const SLEUTH_VIEWS = {}',
    '',
    '    const PANELS = [',
    panels,
    '    ]',
    '',
    "    exports.name = '" + BUNDLE_NAME + "'",
    // `sessions` 必须声明：cordis 的 ctx.get(name) 只对声明过 inject 的服务建键，
    // 不声明就拿不到会话服务——面板的「打开会话」与侧栏「诊断记录」都靠它切会话。
    "    exports.inject = ['slots', 'connection', 'sessions']",
    '    exports.apply = function apply(ctx) {',
    '      const host = makeHost(ctx)',
    '      const styles = makeStyles()',
    '      const disposers = []',
    '      for (const panel of PANELS) {',
    '        try {',
    '          const plugin = panel.build(host, styles)',
    '          const dispose = plugin.apply(ctx)',
    "          if (typeof dispose === 'function') disposers.push(dispose)",
    '        } catch (e) {',
    "          console.error('[dsh-sleuth-panels] ' + panel.id + ' client 半挂载失败: ' + String((e && e.message) || e))",
    '        }',
    '      }',
    '      return () => {',
    '        for (const dispose of disposers) {',
    '          try { dispose() } catch (e) { /* 一个面板卸载失败不阻塞其余 */ }',
    '        }',
    '        styles.dispose()',
    '      }',
    '    }',
    '',
    '    return module.exports',
    '  },',
    '})',
    '',
  ].join('\n')
}

const ARTIFACTS = [
  { rel: BUNDLE_DIR + '/lib/index.js', render: renderHost },
  { rel: BUNDLE_DIR + '/lib/client.js', render: renderClient },
]

function main() {
  const check = process.argv.includes('--check')
  const stale = []

  for (const artifact of ARTIFACTS) {
    const target = path.join(repo, artifact.rel)
    const next = artifact.render()
    const current = fs.existsSync(target) ? fs.readFileSync(target, 'utf8') : null

    if (check) {
      if (current !== next) {
        stale.push(artifact.rel + (current === null ? '（缺失）' : '（与源文件不一致）'))
      }
      continue
    }

    if (current === next) {
      process.stdout.write('unchanged  ' + artifact.rel + '\n')
      continue
    }
    fs.mkdirSync(path.dirname(target), { recursive: true })
    fs.writeFileSync(target, next, 'utf8')
    process.stdout.write('wrote      ' + artifact.rel + '  (' + next.length + ' bytes)\n')
  }

  if (!check) return

  if (stale.length > 0) {
    process.stderr.write('面板包产物与源文件不一致（跑 `node scripts/build_panel_bundle.js` 重新生成）：\n')
    for (const rel of stale) process.stderr.write('  - ' + rel + '\n')
    process.exit(1)
  }
  process.stdout.write('面板包产物与源文件一致\n')
}

main()

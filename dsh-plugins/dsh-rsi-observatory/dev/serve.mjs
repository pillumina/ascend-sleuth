// 本地开发与验收用的宿主替身：不装 DSH，也能在浏览器里跑真实的实验台。
//
// 它复用 host/index.js 的 apply()：同一套 RPC 路由、同一组 Python 桥脚本、同一份 payload 校验，
// 只把 DSH 的 shell / webServer 服务换成 Node 的 child_process 与 http。页面加载的是
// lib/client.js 原文件；React 从 cdnjs 取 UMD 版本。
//
// 用法（仓库根目录）：
//   node dsh-plugins/dsh-rsi-observatory/dev/serve.mjs [--port 8765]
// 数据读写都在本检出的 .s2-replay/evolve（准备桥拒绝检出外的运行时目录）；在 worktree 里起
// 替身即可与主检出隔离。
// 「新建会话」在这里没有真实 Agent：指令显示在页面底部的开发面板里，供人工复制。

import http from 'node:http'
import { readFileSync } from 'node:fs'
import { spawn } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { apply } from '../host/index.js'

const here = path.dirname(fileURLToPath(import.meta.url))
const pluginDir = path.resolve(here, '..')
const repo = path.resolve(option('--root', path.resolve(pluginDir, '..', '..')))

function option(name, fallback) {
  const index = process.argv.indexOf(name)
  return index >= 0 && process.argv[index + 1] ? process.argv[index + 1] : fallback
}

const port = Number(option('--port', '8765'))

const shell = {
  resolve(spec) { return spec },
  run(spec) {
    return new Promise(function (resolve) {
      const child = spawn(spec.command, {
        cwd: spec.workdir, shell: true,
        env: Object.assign({}, process.env, spec.env || {}),
      })
      const out = []
      const err = []
      child.stdout.on('data', function (chunk) { out.push(chunk) })
      child.stderr.on('data', function (chunk) { err.push(chunk) })
      child.on('close', function (code) {
        resolve({
          exitCode: code,
          stdout: { text: Buffer.concat(out).toString('utf8') },
          stderr: { text: Buffer.concat(err).toString('utf8') },
        })
      })
    })
  },
}

let route = null
const ctx = {
  get(name) { return name === 'shell' ? shell : undefined },
  inject(names, fn) {
    fn({
      effect(run) { return run() },
      get() { return undefined },
      webServer: { register(spec) { route = spec; return function () {} } },
    })
  },
}
apply(ctx, { repo: repo, cacheTtlMs: 1 })

const page = `<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>实验台（本地开发）</title>
<style>
  body { margin: 0; font-family: system-ui, sans-serif; background: #f6f6f4; color: #1d1d1b; }
  #dev-agent { position: fixed; right: 12px; bottom: 12px; width: 360px; max-height: 40vh; overflow: auto;
    background: #fff; border: 1px solid #ccc; border-radius: 8px; padding: 8px; font-size: 12px; display: none; }
  #dev-agent pre { white-space: pre-wrap; }
</style>
<script src="https://cdnjs.cloudflare.com/ajax/libs/react/18.3.1/umd/react.development.js"></script>
<script src="https://cdnjs.cloudflare.com/ajax/libs/react-dom/18.3.1/umd/react-dom.development.js"></script>
</head><body><div id="root"></div>
<div id="dev-agent"><strong>开发替身：Agent 会收到的指令</strong>
<button type="button" onclick="this.parentNode.style.display='none'">关闭</button><pre></pre></div>
<script>
  window.__ModuleLoader__ = { load: function (definition) {
    const plugin = definition.factory(function (name) {
      if (name === 'react') return window.React
      throw new Error('dev host 不提供模块 ' + name)
    })
    const registered = {}
    function showAgent(text) {
      const box = document.getElementById('dev-agent')
      box.querySelector('pre').textContent = text
      box.style.display = 'block'
    }
    const services = {
      slots: {
        inject: function (name, fn) { return fn() },
        register: function (meta, Component) { registered[meta.name] = Component; return function () {} },
      },
      connection: { rpc: { call: async function (channel, endpoint, payload) {
        const response = await fetch(channel + '/' + endpoint, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ type: 'client-request', rpcId: String(Date.now()), method: endpoint, payload: payload }),
        })
        const body = await response.json()
        return body.result
      } } },
      uiWorkspace: { startSession: function (id, options) { showAgent(options.prompt) } },
      workspaces: { list: { getSnapshot: function () {
        return { items: [{ workspaceId: 'dev', path: ${JSON.stringify(repo.replace(/\\/g, '/'))} }] }
      } } },
    }
    plugin.apply({ get: function (name) { return services[name] }, effect: function (run) { return run() } })
    const Page = registered.main
    ReactDOM.createRoot(document.getElementById('root')).render(React.createElement(Page, { sessionId: '' }))
  } }
</script>
<script src="/client.js"></script>
</body></html>`

const server = http.createServer(async function (req, res) {
  const url = new URL(req.url, 'http://localhost')
  if (req.method === 'GET' && url.pathname === '/') {
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' })
    res.end(page)
    return
  }
  if (req.method === 'GET' && url.pathname === '/client.js') {
    res.writeHead(200, { 'Content-Type': 'text/javascript; charset=utf-8', 'Cache-Control': 'no-store' })
    res.end(readFileSync(path.join(pluginDir, 'lib', 'client.js')))
    return
  }
  if (req.method === 'GET' && url.pathname === '/favicon.ico') {
    res.writeHead(204)
    res.end()
    return
  }
  if (route && url.pathname.startsWith(route.path)) {
    await route.handler(req, res)
    return
  }
  res.writeHead(404)
  res.end('not found')
})

server.listen(port, '127.0.0.1', function () {
  console.error('[dev] 实验台：http://localhost:' + port + '  仓库 ' + repo)
})

// 在临时检出里准备最小运行数据，启动开发宿主，再跑 workbench-smoke.mjs。
// CI 与本地共用这一条入口，不依赖真实客户记录，也不改仓库本身。

import { spawn } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import net from 'node:net'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const pluginDir = path.resolve(here, '..')
const repo = path.resolve(pluginDir, '..', '..')
const python = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3')

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer()
    server.once('error', reject)
    server.listen(0, '127.0.0.1', () => {
      const port = server.address().port
      server.close((error) => error ? reject(error) : resolve(port))
    })
  })
}

function run(command, args, options) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, options)
    child.on('error', reject)
    child.on('exit', (code) => code === 0
      ? resolve()
      : reject(new Error(command + ' exited with ' + code)))
  })
}

async function waitForServer(baseUrl, server) {
  for (let attempt = 0; attempt < 80; attempt += 1) {
    if (server.exitCode !== null) {
      throw new Error('开发宿主提前退出，退出码 ' + server.exitCode)
    }
    try {
      const response = await fetch(baseUrl)
      if (response.ok) return
    } catch (error) {
      // 宿主启动前几次连接失败是预期情况。
    }
    await new Promise((resolve) => setTimeout(resolve, 150))
  }
  throw new Error('等待开发宿主启动超时：' + baseUrl)
}

const temp = await mkdtemp(path.join(os.tmpdir(), 'rsi-workbench-smoke-'))
let server = null
try {
  await run(python, [path.join(here, 'workbench_fixture.py'), temp],
    { cwd: repo, stdio: 'inherit' })
  const port = await freePort()
  const baseUrl = 'http://127.0.0.1:' + port
  server = spawn(process.execPath, [
    path.join(pluginDir, 'dev', 'serve.mjs'), '--port', String(port), '--root', temp,
  ], { cwd: repo, stdio: 'ignore' })
  await waitForServer(baseUrl, server)
  await run(process.execPath, [
    path.join(here, 'workbench-smoke.mjs'), '--base-url', baseUrl, '--root', temp,
  ], { cwd: repo, stdio: 'inherit' })
} finally {
  if (server) server.kill()
  await rm(temp, { recursive: true, force: true }).catch(() => {})
}

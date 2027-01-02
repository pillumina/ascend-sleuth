// 走面板真实的 HTTP 路由。测试只替换宿主服务和临时检出。
import fs from 'node:fs'
import path from 'node:path'
import { apply } from '../lib/index.js'

export function panelRpc(root, { cwd = root, sessionDir = root, ...services } = {}) {
  const session = { id: 'test', header: { cwd: sessionDir } }
  const files = {
    resolve(target, opts) {
      const base = opts?.cwd === root.replaceAll('\\', '/') ? root : cwd
      return path.resolve(base, String(target))
    },
    processPath: p => p,
    readText: file => fs.promises.readFile(file, 'utf8'),
    writeText: (file, text) => fs.promises.writeFile(file, text, 'utf8'),
    mkdir: dir => fs.promises.mkdir(dir, { recursive: true }),
    async listDir(dir) {
      return (await fs.promises.readdir(dir, { withFileTypes: true })).map(entry => ({
        name: entry.name, type: entry.isDirectory() ? 'directory' : 'file', isDirectory: entry.isDirectory(),
      }))
    },
  }
  let route
  const host = { fs: files, sessions: { list: () => [session], get: () => session }, ...services }
  apply({
    get: name => host[name],
    inject(_deps, fn) {
      fn({ effect: run => run(), get: () => undefined,
        webServer: { register(spec) { route = spec.handler; return () => {} } } })
    },
    effect() { return () => {} },
    tools: { register() {} },
  })
  return async (method, payload) => {
    const body = Buffer.from(JSON.stringify({ type: 'client-request', rpcId: 'test', method, payload }))
    let result
    await route({
      method: 'POST', url: '/ascend-sleuth-panels/' + method, headers: {},
      async *[Symbol.asyncIterator]() { yield body },
    }, { setHeader() {}, writeHead() {}, end(chunk) { result = JSON.parse(chunk).result } })
    if (!result.ok) throw new Error(result.error.message)
    return result.value
  }
}

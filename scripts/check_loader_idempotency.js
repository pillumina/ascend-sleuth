#!/usr/bin/env node
// check_loader_idempotency.js —— 校验 panel_from_file 的"重复调用=重载"匹配规则
//
// 背景：loader（dsh-plugins/loader/panel-from-file.js）是动态 Cordis 插件，代码是
// 函数体、不能 import，所以这里用**规则副本**做单元测试，并额外断言 loader 源文件里
// 仍有对应标记——两者一起保证"测试测的规则 = loader 实际用的规则"（防漂移）。
//
// 为什么规则本身要测：DSH 的 define(kind: 'existing') 只允许追加到**当前 session 拥有**
// 的插件（cordis-host-runner: found.sessionId !== request.sessionId 即抛错），所以
// 归属过滤写错会导致"想重载却抛错"或"明明有插件却新建"。
//
// 用法：node scripts/check_loader_idempotency.js   全绿退出码 0

const fs = require('fs')
const path = require('path')

const repo = path.resolve(__dirname, '..')
const LOADER = path.join(repo, 'dsh-plugins/loader/panel-from-file.js')

// —— loader 里的规则副本（与 findExisting 保持一致）——
function findExisting(rows, agentId, idPrefix) {
  if (idPrefix === undefined) return undefined
  const prefix = String(idPrefix)
  const mine = (rows || []).filter(r => r && r.agentId === agentId)
  return mine.find(r => r.pluginId === prefix)
    || mine.find(r => String(r.pluginId).replace(/-\d+$/, '') === prefix)
    || mine.find(r => String(r.pluginId).startsWith(prefix + '-'))
}

const fails = []
function expect(name, cond, extra) {
  if (cond) console.log('  ✓ ' + name)
  else { console.log('  ✗ ' + name + (extra ? ' :: ' + extra : '')); fails.push(name) }
}

const rows = [
  { pluginId: 'evbd-10', agentId: 'sess-A', currentPackageId: 'pkg-16' },
  { pluginId: 'sleu-11', agentId: 'sess-A', currentPackageId: 'pkg-15' },
  { pluginId: 'evbd-3', agentId: 'sess-OLD', currentPackageId: 'pkg-1' },   // 旧 session 遗留
  { pluginId: 'ldr-12', agentId: 'sess-OLD' },                             // 失败、无 current
]

console.log('[匹配规则]')
expect('同 session 同前缀命中', findExisting(rows, 'sess-A', 'evbd')?.pluginId === 'evbd-10')
expect('不同前缀不误命中', findExisting(rows, 'sess-A', 'sleu')?.pluginId === 'sleu-11')
expect('无关前缀返回 undefined', findExisting(rows, 'sess-A', 'zzzz') === undefined)
expect('跨 session 的插件不被认领（否则 define 会抛归属错误）',
  findExisting(rows, 'sess-NEW', 'evbd') === undefined)
expect('idPrefix 省略时不查找', findExisting(rows, 'sess-A', undefined) === undefined)
expect('精确 id 优先于前缀匹配',
  findExisting([{ pluginId: 'evbd', agentId: 'sess-A' }, { pluginId: 'evbd-10', agentId: 'sess-A' }], 'sess-A', 'evbd')?.pluginId === 'evbd')
expect('带数字后缀的旧写法也能命中', findExisting([{ pluginId: 'evbd-99', agentId: 'sess-A' }], 'sess-A', 'evbd')?.pluginId === 'evbd-99')

console.log('\n[loader 源文件仍含对应实现]')
const src = fs.readFileSync(LOADER, 'utf8')
expect('findExisting 存在', /function findExisting\(/.test(src))
expect('归属过滤按 agentId', /r\.agentId === agentId/.test(src))
expect('三段匹配（精确 / 去后缀 / 前缀）',
  /r\.pluginId === prefix/.test(src) && /replace\(\/-\\d\+\$\/, ''\) === prefix/.test(src) && /startsWith\(prefix \+ '-'\)/.test(src))
expect('同前缀重复调用走 existing 分支', /const existing = args\.pluginId === undefined \? findExisting\(/.test(src))
expect('mode 自动推导（有 currentPackageId 才 update）', /row\.currentPackageId !== undefined \? 'update' : 'run'/.test(src))
expect('返回 reused 标记', /reused: targetPluginId !== undefined/.test(src))
expect('工具重名不抛错（工具注册是进程全局的，第二份 loader 应降级）',
  /already registered/.test(src) && /本次跳过注册/.test(src))
expect('成对 RPC 守卫存在且在加载前调用', /function assertRpcPair\(/.test(src) && /assertRpcPair\(hostCode, clientCode\)/.test(src))
expect('不一致时给出可操作的错误（提示路径/工作区）', /两半不是同一版本/.test(src) && /按会话工作区解析/.test(src))


// —— 成对 RPC 一致性守卫（规则副本，与 loader 的 assertRpcPair 一致）——
function rpcNames(code, pattern) {
  const out = []
  let m
  const re = new RegExp(pattern, 'g')
  while ((m = re.exec(code)) !== null) if (out.indexOf(m[1]) < 0) out.push(m[1])
  return out
}
// 第三参 extraCallerTexts 是仓库级扫描的扩展：ev-panel host 的部分 handler 由
// 其他插件的 client 调用（ascend-* 在 dsh-sleuth-panels/lib/client.js 与
// sleuth-console/console-client.js），这些调用方不在"面板一对"里，判定 unused
// 时把它们并入调用方扫描面；missing 仍只看面板自己的 client，与 loader 运行时
// 守卫（每次只加载一对）同口径。不传时行为与 loader 的 assertRpcPair 完全一致。
function rpcMismatch(hostCode, clientCode, extraCallerTexts) {
  const called = rpcNames(clientCode, "host\\.call\\(\\s*'([^']+)'")
  const handled = rpcNames(hostCode, "harness\\.handle\\(\\s*'([^']+)'")
  const callers = [clientCode].concat(extraCallerTexts || [])
  return {
    missing: called.filter(n => hostCode.indexOf("'" + n + "'") < 0),
    unused: handled.filter(n => callers.every(t => t.indexOf("'" + n + "'") < 0)),
  }
}

console.log('\n[成对 RPC 守卫]')
{
  const hostPath = path.join(repo, 'dsh-plugins/ev-panel/panel-host.js')
  const clientPath = path.join(repo, 'dsh-plugins/ev-panel/panel-client.js')
  const host = fs.readFileSync(hostPath, 'utf8')
  const client = fs.readFileSync(clientPath, 'utf8')
  // 调用方扫描面：dsh-plugins 树下所有真在 host.call 的 JS 文本（跨插件消费方
  // 也在其中）。host 副本只有 harness.handle、不含 host.call，天然不进扫描面。
  function listCallerFiles(dir) {
    const out = []
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
      if (e.name === 'node_modules') continue
      const p = path.join(dir, e.name)
      if (e.isDirectory()) out.push(...listCallerFiles(p))
      else if (/\.(js|mjs|cjs)$/.test(e.name)) out.push(p)
    }
    return out
  }
  const callerTexts = listCallerFiles(path.join(repo, 'dsh-plugins'))
    .map(p => fs.readFileSync(p, 'utf8'))
    .filter(t => t.indexOf('host.call(') >= 0)
  const ok = rpcMismatch(host, client, callerTexts)
  expect('真实面板两半一致（不误报）', ok.missing.length === 0 && ok.unused.length === 0,
    JSON.stringify(ok))
  // 跨插件调用方的规则覆盖（合成小样本）：不传调用方时仍是"面板一对"口径
  {
    const h = "harness.handle('ascend-x', 0)\nharness.handle('ascend-y', 0)"
    const own = "host.call('ascend-x', 0)"
    const cross = "host.call('ascend-y', 0)"
    const pairOnly = rpcMismatch(h, own)
    expect('面板一对口径下，只被跨插件调用的 handler 报 unused（旧误报形态）',
      pairOnly.unused.indexOf('ascend-y') >= 0 && pairOnly.missing.length === 0,
      JSON.stringify(pairOnly))
    const withCross = rpcMismatch(h, own, [cross])
    expect('调用方扫描面扩到跨插件后不再误报',
      withCross.unused.length === 0 && withCross.missing.length === 0,
      JSON.stringify(withCross))
    expect('守卫未被放松：真无调用方的 handler 仍报 unused',
      rpcMismatch(h, own, ['与 RPC 无关的文本']).unused.indexOf('ascend-y') >= 0)
  }
  // 用"去掉 detail handler 的 host"模拟半新半旧（这正是曾导致展开报错的场景）
  const stale = host.replace(/\s*const detailDisposer = harness\.handle\('ev-idea-detail'[\s\S]*?\n    \}\)\n/, '\n')
  const bad = rpcMismatch(stale, client)
  expect('半新半旧被抓到（缺失 ev-idea-detail）', bad.missing.indexOf('ev-idea-detail') >= 0,
    JSON.stringify(bad.missing))
}

console.log('\n' + (fails.length ? '失败 ' + fails.length + ' 项: ' + fails.join(' | ') : '全部通过'))
process.exit(fails.length ? 1 : 0)

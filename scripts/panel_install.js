#!/usr/bin/env node
// panel_install.js —— 不经 GUI，按插件页走的那条 Remote 通道把面板包装进 profile
//
// 为什么需要它：桌面版的 DSH 把插件管理器的模型工具那行写成 disabled: true，模型侧就没有
// plugin_manager 可调；但侧栏「插件」页用的仍是同一个 pluginManager 服务，它经由 Connection
// 的 /api 通道暴露，信封与面板那条通道相同（`{ type: 'client-request', rpcId, method, payload }`），
// 只有 payload 固定为 `{ args }`。于是取到地址与 token 之后，模型侧也能自己装，
// 不必让人去插件页粘贴路径。
//
// 用法：
//   node scripts/panel_install.js                  # 装面板包并使能（先 inspect，已装则补使能）
//   node scripts/panel_install.js --check          # 只读：报本包的安装与使能状态（要能定到包名）
//   node scripts/panel_install.js --sync           # 拉完代码跑这一条：版本一致就按安装方式给结论
//                                                  # （link 安装只差重启，快照安装不用重装），不一致就换装，
//                                                  # 换装必须重启；配 --all 才对七个包都生效（单跑只处理面板包）。
//                                                  # link 安装下它比的是同一份磁盘版本，判不出 host 半新旧；
//                                                  # 真新旧看诊断 tab 顶部的提示；重启后核对工具与 RPC。
//   node scripts/panel_install.js --remove         # 卸载
//   node scripts/panel_install.js --spec <spec>    # 换包：绝对路径 / 包名 / git 地址 / tarball
//   node scripts/panel_install.js --all            # 一次装七个包：面板包 + 自动收尾 + vllm-kb 接入插件 + 诊断状态条 + 诊断画布 + 实验台 + Trace 外置插件
//   node scripts/panel_install.js --force          # 跳过版本相等判断，强制换装（改了源码忘了 bump 版本时用）
//   node scripts/panel_install.js --url <base> --token <token>   # 不自动找地址
//   node scripts/panel_install.js --log <harness.log 路径>
//   node scripts/panel_install.js --selftest       # 自带假服务器自测本脚本（不需要 DSH）
//
// --check 只对能定到包名的目标给判断：spec 是本地路径时从它的 package.json 读包名，
// inspect 认了这个 spec 时用 inspect 回的 name。定不到包名（包名 / git / tarball 形式的 spec，
// 而 inspect 回 refused）时它不列 profile 的全表，只说明定不到包名并退 1；目标没装也退 1。
//
// 退出码：0 = 操作完成（装好并使能、--check 有结果、--remove 成功都是 0；application 可能是
//        restart-required，表示要重启 DSH Desktop 才加载新版本）；2 = 拿不到 DSH 的地址与 token，
//        或地址取到了但连不上，或 /api 没有认领这个端点、未授权；1 = 其他失败（spec 被拒、
//        安装返回 failed、应答不合法）

'use strict'

const fs = require('fs')
const http = require('node:http')
const path = require('path')
const { resolveTarget, noTargetLines, sessionCookie, rpcCall } = require('./lib/panel_endpoint')
const {
  PANEL_PACKAGES,
  resolveDshHome,
  resolveActiveProfile,
  isValidProfileName,
  packageStatus,
} = require('./lib/panel_desktop')

const API_CHANNEL = '/api'
// 包清单只有一份（scripts/lib/panel_desktop.js 的 PANEL_PACKAGES）：`--all` 与快检、临时实例验证共用，
// 新增/删除包只改那一处，避免两处清单漂移。
const PACKAGE_SPECS = PANEL_PACKAGES.map((item) => path.resolve(__dirname, '..', item.spec))
// 无参默认目标固定是面板包，不依赖 PANEL_PACKAGES 的顺序（重排数组不会静默改默认安装目标）。
const DEFAULT_SPEC = path.resolve(
  __dirname,
  '..',
  PANEL_PACKAGES.find((item) => item.name === 'dsh-sleuth-panels').spec,
)

function parseArgs(argv) {
  const args = { spec: DEFAULT_SPEC, check: false, remove: false, url: null, token: null, log: null, quiet: false, all: false, force: false }
  for (let i = 0; i < argv.length; i += 1) {
    const flag = argv[i]
    const value = argv[i + 1]
    if (flag === '--spec') { args.spec = value; i += 1 } else if (flag === '--url') { args.url = value; i += 1 } else if (flag === '--token') { args.token = value; i += 1 } else if (flag === '--log') { args.log = value; i += 1 } else if (flag === '--check') { args.check = true } else if (flag === '--remove') { args.remove = true } else if (flag === '--sync') { args.sync = true } else if (flag === '--quiet') { args.quiet = true } else if (flag === '--all') { args.all = true } else if (flag === '--force') { args.force = true } else if (flag === '--help' || flag === '-h') { args.help = true }
  }
  return args
}

// 路径形式的 spec 能本地读包名；包名/git/tarball 形式交给 inspect 回答
function localPackageVersion(spec) {
  if (!path.isAbsolute(spec)) return null
  try {
    const manifest = JSON.parse(fs.readFileSync(path.join(spec, 'package.json'), 'utf8'))
    return typeof manifest.version === 'string' && manifest.version !== '' ? manifest.version : null
  } catch (e) {
    return null
  }
}

function localPackageName(spec) {
  if (!path.isAbsolute(spec)) return null
  try {
    const manifest = JSON.parse(fs.readFileSync(path.join(spec, 'package.json'), 'utf8'))
    return typeof manifest.name === 'string' && manifest.name !== '' ? manifest.name : null
  } catch (e) {
    return null
  }
}

// 版本一致时给"要不要重启"的结论：link 与快照的更新方式不同，判不出安装方式时给通用结论。
// 纯函数便于自测：kind 只认 'link' / '快照' / '版本'，其余（含 null）都按判不出处理。
function upToDateText(kind, name, version) {
  const head = '已是最新（' + String(name) + ' ' + String(version) + '）：'
  if (kind === 'link') return head + 'link 安装，代码随仓库更新；重启 DSH 后加载（不用重装）。要强制换装加 --force。'
  if (kind === '快照') return head + '快照安装，版本一致，不用重装。要强制换装加 --force。'
  if (kind === '版本') return head + '按版本安装，版本一致，不用重装。要强制换装加 --force。'
  return head + '不用重装。面板代码刚更新过时，要重启 DSH 才加载。要强制换装加 --force。'
}

// 判本机是哪种安装方式：只读 DSH_HOME 里的 profile 登记。判不出（没有 DSH_HOME / profile、
// 包名对不上、profile 读不到、或未登记）就返回 null。任何失败都当判不出，永不抛错。
// 安装方式按本机 profile 判；`--url` 指向另一实例时这里可能判不出，结论会退成通用文案。
function localInstallKind(name) {
  try {
    const home = resolveDshHome(null)
    if (home === null || home.home === null) return null
    const active = resolveActiveProfile(home.home, null)
    if (active === null || !isValidProfileName(active.profile)) return null
    const status = packageStatus(home.home, active.profile, name)
    if (status === null || status === undefined || status.error) return null
    if (status.kind === 'link' || status.kind === '快照' || status.kind === '版本') return status.kind
    return null
  } catch (e) {
    return null
  }
}

// 打一次 API Gateway 的一元 Remote：payload 固定 { args }
async function apiCall(endpoint, args, target, cookie) {
  const response = await rpcCall(API_CHANNEL, endpoint, { args }, target.base, cookie)
  const envelope = response.envelope
  const valid = envelope !== null && typeof envelope === 'object' && envelope.type === 'server-response' && envelope.rpcId === response.rpcId && typeof envelope.result === 'object' && envelope.result !== null
  return { status: response.status, text: response.text, envelope: valid ? envelope : null }
}

// 一次调用的三种收场：端点在不在、业务认不认、结果是什么
function classify(callResult) {
  if (callResult.status === 404 || callResult.status === 405) return { unreachable: true }
  if (callResult.status === 401 || callResult.status === 403) return { unauthorized: callResult.status }
  if (callResult.status !== 200 || callResult.envelope === null) return { malformed: true }
  if (callResult.envelope.result.ok !== true) return { failure: callResult.envelope.result.error === undefined ? {} : callResult.envelope.result.error }
  return { value: callResult.envelope.result.value }
}

async function openTarget(args, io) {
  const target = resolveTarget(args)
  if (target === null) {
    io.say('安装：拿不到 DSH 的地址与 token\n')
    for (const line of noTargetLines(process.env, args.log)) io.say('  ' + line + '\n')
    io.say('  可显式传 --url <base> --token <token>，或 --log <harness.log 路径>\n')
    return { kind: 'no-target' }
  }
  io.say('安装目标：' + target.base + '（地址取自 ' + target.source + '）\n')
  let session
  try {
    session = await sessionCookie(target.base, target.token)
  } catch (e) {
    io.warn('  地址取到了（' + target.base + '）但连不上：' + String((e && e.message) || e) + '\n')
    return { kind: 'unreachable' }
  }
  io.say('  索引页 HTTP ' + session.status + (session.cookie === null ? '（未拿到 cookie）' : '（已拿到会话 cookie）') + '\n')
  return { kind: 'ok', base: target.base, cookie: session.cookie }
}

function describeGuard(guard, io, endpoint) {
  if (guard.unreachable === true) {
    io.warn('  /api 没认领 ' + endpoint + '（HTTP 404）：这一版 DSH 的 API Gateway 没在服务这个端点\n')
    return 2
  }
  if (guard.unauthorized !== undefined) {
    io.warn('  未授权（HTTP ' + guard.unauthorized + '）：' + (guard.unauthorized === 403 ? 'host 不在信任列表里\n' : 'token 过期或 cookie 没换成\n'))
    return 2
  }
  if (guard.malformed === true) {
    io.warn('  应答不合法（要 { type: "server-response", rpcId, result }）\n')
    return 1
  }
  io.warn('  ' + endpoint + ' 返回失败：' + String(guard.failure.code) + ' ' + String(guard.failure.message) + '\n')
  return 1
}

async function ensureEnabled(name, target, io) {
  const call = await apiCall('pluginManager/setBundleEnabled', { name: name, enabled: true }, target, target.cookie === undefined ? null : target.cookie)
  const guard = classify(call)
  if (guard.value === undefined) return describeGuard(guard, io, 'pluginManager/setBundleEnabled')
  const change = guard.value
  io.say('  已装，使能结果：changed=' + change.changed + ' application=' + change.application + '\n')
  if (change.application === 'restart-required') io.say('  application=restart-required：要重启 DSH Desktop 才加载新版本\n')
  return change.application === 'failed' || change.application === 'cancelled' ? 1 : 0
}

async function runInstall(args, io) {
  if (args.all === true) {
    let code = 0
    for (const spec of PACKAGE_SPECS) {
      io.say(`\n== ${path.basename(spec)}\n`)
      const one = await runInstall(Object.assign({}, args, { spec, all: false }), io)
      if (one !== 0) code = one
    }
    return code
  }
  const say = io.quiet ? () => {} : io.say
  const warn = io.quiet ? () => {} : io.warn
  if (args.help === true) {
    say('用法见本文件头部注释。\n')
    return 0
  }

  const target = await openTarget(args, io)
  if (target.kind !== 'ok') return 2

  const call = await apiCall('pluginManager/inspect', { spec: args.spec }, target, target.cookie)
  const guard = classify(call)
  if (guard.value === undefined) return describeGuard(guard, io, 'pluginManager/inspect')
  const inspection = guard.value

  if (args.check === true) {
    const listed = classify(await apiCall('pluginManager/listBundles', {}, target, target.cookie))
    if (listed.value === undefined) return describeGuard(listed, io, 'pluginManager/listBundles')
    const name = inspection.status === 'accepted' && inspection.name !== undefined ? inspection.name : localPackageName(args.spec)
    if (name === null) {
      say('  定不到包名：' + String(args.spec) + ' 不是能读到 package.json 的本地路径，这次 inspect 也没认它\n')
      say('  要查状态就传本地路径；不看状态就直接跑不带 --check 的安装\n')
      return 1
    }
    const rows = (Array.isArray(listed.value) ? listed.value : []).filter((one) => one.name === name)
    if (rows.length === 0) {
      say('  没有装：' + name + '\n')
      return 1
    }
    for (const row of rows) {
      say('  ' + row.name + ' ' + String(row.version) + '：installed=' + row.installed + ' enabled=' + row.enabled + ' removable=' + row.removable + '\n')
    }
    return 0
  }

  // 更新判定：**默认就走这里**，不额外要用户记一条命令。
  // 判据是版本号相等，与插件管理器自己的去重口径一致（它按 name+version 判"已装"，同版本
  // 重装返回 changed=false、产物根本不换）。所以：
  //   已装且版本相同 → 只补使能，并按本机是 link 还是快照说清"要不要重启"；
  //   已装但版本不同 → 卸了换装，并明说要重启（host 半在进程启动时装载，刷新页面只换浏览器那一半）。
  // link 安装下比的是同一份磁盘版本，判不出 host 半新旧，所以结论按安装方式给，判不出时给通用结论。
  async function versionState(target, io, inspection, spec) {
    const listed = classify(await apiCall('pluginManager/listBundles', {}, target, target.cookie))
    if (listed.value === undefined) return { code: describeGuard(listed, io, 'pluginManager/listBundles') }
    const name = inspection.status === 'accepted' && inspection.name !== undefined ? inspection.name : localPackageName(spec)
    if (name === null) return { code: 1 }
    const rows = (Array.isArray(listed.value) ? listed.value : []).filter((one) => one.name === name)
    return { name: name, rows: rows, local: localPackageVersion(spec), installed: rows.length ? String(rows[0].version) : null }
  }

  if (args.sync === true || inspection.status === 'refused') {
    const st = await versionState(target, io, inspection, args.spec)
    if (st.code !== undefined) return st.code
    if (args.force !== true && st.installed !== null && st.local !== null && st.installed === st.local) {
      say('  ' + upToDateText(localInstallKind(st.name), st.name, st.local) + '\n')
      if (st.rows.length && st.rows[0].enabled !== true) return ensureEnabled(st.name, target, io)
      return 0
    }
    if (st.installed !== null) {
      say('  版本不一致：已装 ' + String(st.installed) + ' → 仓库里 ' + String(st.local) + '，换装。\n')
      const removed = classify(await apiCall('pluginManager/removeBundle', { name: st.name }, target, target.cookie))
      if (removed.value === undefined) return describeGuard(removed, io, 'pluginManager/removeBundle')
    }
    const reinstalled = classify(await apiCall('pluginManager/installBundle', { spec: args.spec, options: { enabled: true } }, target, target.cookie))
    if (reinstalled.value === undefined) return describeGuard(reinstalled, io, 'pluginManager/installBundle')
    const ch = reinstalled.value
    say('  装好了：changed=' + ch.changed + ' application=' + ch.application + '\n')
    if (ch.application === 'failed' || ch.application === 'cancelled') {
      warn('  安装没成功：' + JSON.stringify(ch.error) + '\n')
      return 1
    }
    // application 在换版本时不可靠（实测报 applied 却仍加载旧包），结论按"文件换没换"给。
    if (ch.changed) say('  **要重启 DSH Desktop 才生效**（host 半在启动时装载；刷新页面只换浏览器那一半）。\n')
    say('  重启后核对：面板顶部不再显示「面板有新版」；要查登记再跑 node scripts/panel_install.js --check。\n')
    return 0
  }

  if (args.remove === true) {
    const name = inspection.status === 'accepted' && inspection.name !== undefined ? inspection.name : localPackageName(args.spec)
    if (name === null) {
      warn('  --remove 要知道包名，而 ' + String(args.spec) + ' 不是能读到 package.json 的本地路径\n')
      return 1
    }
    const removed = classify(await apiCall('pluginManager/removeBundle', { name: name }, target, target.cookie))
    if (removed.value === undefined) return describeGuard(removed, io, 'pluginManager/removeBundle')
    say('  卸载结果：changed=' + removed.value.changed + ' application=' + removed.value.application + '\n')
    return removed.value.application === 'failed' || removed.value.application === 'cancelled' ? 1 : 0
  }

  if (inspection.status === 'refused') {
    if (inspection.problem !== 'already-installed') {
      warn('  这个 spec 被拒：' + String(inspection.problem) + ' ' + String(inspection.reason) + '\n')
      return 1
    }
    const name = localPackageName(args.spec)
    if (name === null) {
      warn('  已装，但 spec 不是本地路径，读不到包名，无法确认使能状态\n')
      return 1
    }
    return ensureEnabled(name, target, io)
  }

  if (inspection.bundle === false) {
    warn('  这个包没有 bundle 补丁（package.json 的 dsh.bundle.patch），装上不会带来面板 tab\n')
  }
  const installed = classify(await apiCall('pluginManager/installBundle', { spec: args.spec, options: { enabled: true } }, target, target.cookie))
  if (installed.value === undefined) return describeGuard(installed, io, 'pluginManager/installBundle')
  const change = installed.value
  say('  安装结果：stage=' + change.stage + ' target=' + change.target + ' changed=' + change.changed + ' application=' + change.application + '\n')
  if (change.application === 'restart-required') say('  application=restart-required：要重启 DSH Desktop 才加载新版本\n')
  for (const warning of Array.isArray(change.warnings) ? change.warnings : []) say('  警告：' + String(warning) + '\n')
  if (change.application === 'failed' || change.application === 'cancelled') {
    warn('  安装没成功：' + JSON.stringify(change.error) + '\n')
    return 1
  }
  say('  下一步：node scripts/panel_rpc_probe.js 验面板通道，再刷新页面看 tab\n')
  return 0
}

// 自测：假服务器只做这几件事，把各条判定各走一遍（不需要 DSH，所以 CI 里也能跑）
function startFakeServer(specPaths) {
  const server = http.createServer((req, res) => {
    const url = new URL(req.url === undefined ? '/' : req.url, 'http://127.0.0.1')
    if (req.method === 'GET' && url.pathname === '/') {
      res.writeHead(303, { 'set-cookie': 'dsh-install-selftest=1; Path=/' })
      res.end()
      return
    }
    if (req.method !== 'POST' || !url.pathname.startsWith('/api/')) {
      res.writeHead(404)
      res.end('not found')
      return
    }
    const endpoint = url.pathname.slice('/api/'.length)
    let raw = ''
    req.on('data', (chunk) => { raw += chunk })
    req.on('end', () => {
      const body = JSON.parse(raw)
      const args = body.payload.args === undefined ? {} : body.payload.args
      const spec = typeof args.spec === 'string' ? args.spec : ''
      const reply = (result) => {
        res.writeHead(200, { 'content-type': 'application/json' })
        res.end(JSON.stringify({ type: 'server-response', rpcId: body.rpcId, result }))
      }
      if (spec === specPaths.unclaimed) {
        res.writeHead(404)
        res.end('not found')
        return
      }
      if (endpoint === 'pluginManager/inspect') {
        if (spec === specPaths.failing) reply({ ok: true, value: { status: 'accepted', kind: 'path', name: 'selftest-bundle', bundle: true, registry: null } })
        else if (spec === specPaths.already) reply({ ok: true, value: { status: 'refused', problem: 'already-installed', reason: 'selftest 已装' } })
        else if (spec === specPaths.refused) reply({ ok: true, value: { status: 'refused', problem: 'not-a-package', reason: 'selftest 故意拒' } })
        else reply({ ok: true, value: { status: 'accepted', kind: 'path', name: 'selftest-bundle', bundle: true, registry: null } })
        return
      }
      if (endpoint === 'pluginManager/installBundle') {
        if (spec === specPaths.failing) reply({ ok: true, value: { stage: 'install', target: spec, enabled: true, changed: true, application: 'failed', error: { code: 'invalid-spec', diagnostic: 'selftest 故意失败' }, warnings: [] } })
        else reply({ ok: true, value: { stage: 'install', target: spec, enabled: true, changed: true, application: 'applied', warnings: [] } })
        return
      }
      if (endpoint === 'pluginManager/setBundleEnabled') {
        reply({ ok: true, value: { stage: 'enable', target: args.name, enabled: true, changed: false, application: 'applied', warnings: [] } })
        return
      }
      if (endpoint === 'pluginManager/listBundles') {
        reply({ ok: true, value: [{ name: 'selftest-bundle', version: '1.0.0', enabled: true, installed: true, removable: true }] })
        return
      }
      if (endpoint === 'pluginManager/removeBundle') {
        reply({ ok: true, value: { stage: 'remove', target: args.name, changed: true, application: 'applied', warnings: [] } })
        return
      }
      res.writeHead(404)
      res.end('not found')
    })
  })
  return new Promise((resolve) => {
    server.listen(0, '127.0.0.1', () => resolve({ server, port: server.address().port }))
  })
}

async function selftest() {
  const quiet = { quiet: true, say: () => {}, warn: () => {} }
  const dir = fs.mkdtempSync(path.join(require('os').tmpdir(), 'panel-install-selftest-'))
  fs.writeFileSync(path.join(dir, 'package.json'), JSON.stringify({ name: 'selftest-bundle', version: '1.0.0' }))
  const specPaths = {
    accepted: dir,
    already: dir,
    refused: path.join(dir, 'refused'),
    failing: path.join(dir, 'failing'),
    unclaimed: path.join(dir, 'unclaimed'),
  }
  const { server, port } = await startFakeServer(specPaths)
  const base = 'http://127.0.0.1:' + port
  // 安装方式判定的夹具：现有用例里"版本一致"那条会读它，自测不碰真实 DSH 环境。
  const home = path.join(dir, 'home')
  fs.mkdirSync(path.join(home, 'profiles', 'selftest'), { recursive: true })
  fs.writeFileSync(path.join(home, 'profiles', 'selftest', 'package.json'), JSON.stringify({
    name: 'dsh-profile-selftest',
    dependencies: { 'selftest-bundle': 'link:' + dir },
    dsh: { profile: { bundles: ['selftest-bundle'] } },
  }), 'utf8')
  const savedHome = process.env.DSH_HOME
  const savedProfile = process.env.DSH_PROFILE
  process.env.DSH_HOME = home
  process.env.DSH_PROFILE = 'selftest'
  const cases = [
    { name: '正常安装', spec: specPaths.accepted, want: 0 },
    { name: '已装则补使能', spec: specPaths.already, want: 0 },
    { name: 'spec 被拒', spec: specPaths.refused, want: 1 },
    { name: '安装返回 failed', spec: specPaths.failing, want: 1 },
    { name: '--check 读到状态', spec: specPaths.accepted, check: true, want: 0 },
    { name: '--check 定不到包名', spec: specPaths.refused, check: true, want: 1 },
    { name: '--remove 卸载', spec: specPaths.accepted, remove: true, want: 0 },
    { name: 'api 没认领端点', spec: specPaths.unclaimed, want: 2 },
    { name: '拿不到地址', spec: specPaths.accepted, noTarget: true, want: 2 },
    { name: '地址连不上', spec: specPaths.accepted, url: 'http://127.0.0.1:1', want: 2 },
  ]
  let bad = 0
  try {
    for (const item of cases) {
      const args = Object.assign(parseArgs([]), {
        spec: item.spec,
        check: item.check === true,
        remove: item.remove === true,
        url: item.url !== undefined ? item.url : (item.noTarget === true ? null : base),
        token: item.noTarget === true ? null : 'selftest-token',
        log: item.noTarget === true ? path.join(dir, 'no-such-harness.log') : null,
      })
      const got = await runInstall(args, quiet)
      const ok = got === item.want
      if (!ok) bad += 1
      process.stdout.write('  ' + (ok ? 'ok  ' : 'FAIL') + ' ' + item.name + '：exit=' + got + '（期望 ' + item.want + '）\n')
    }
  } finally {
    if (savedHome === undefined) delete process.env.DSH_HOME
    else process.env.DSH_HOME = savedHome
    if (savedProfile === undefined) delete process.env.DSH_PROFILE
    else process.env.DSH_PROFILE = savedProfile
    await new Promise((resolve) => server.close(resolve))
  }
  // 版本一致时的文案只测纯函数：三种安装方式各一条，不读真实 DSH 环境。
  const textCases = [
    { name: 'link 安装的文案', kind: 'link', want: ['link 安装', '重启'] },
    { name: '快照安装的文案', kind: '快照', want: ['快照安装', '不用重装'] },
    { name: '按版本安装的文案', kind: '版本', want: ['按版本安装', '不用重装'] },
    { name: '判不出安装方式的文案', kind: null, want: ['重启 DSH'] },
  ]
  for (const item of textCases) {
    const text = upToDateText(item.kind, 'selftest-bundle', '1.0.0')
    const ok = item.want.every((word) => text.includes(word))
    if (!ok) bad += 1
    process.stdout.write('  ' + (ok ? 'ok  ' : 'FAIL') + ' ' + item.name + '：' + text + '\n')
  }
  if (bad > 0) {
    process.stderr.write('panel-install 自测未通过：' + bad + ' 例\n')
    return 1
  }
  process.stdout.write('panel-install selftest ok（10 例：安装 / 已装使能 / spec 被拒 / 安装失败 / 查状态 / 查状态定不到包名 / 卸载 / 端点没认领 / 拿不到地址 / 地址连不上；文案 4 例：link / 快照 / 版本 / 判不出）\n')
  return 0
}

async function main() {
  const argv = process.argv.slice(2)
  if (argv.includes('--selftest')) return selftest()
  return runInstall(parseArgs(argv), { say: (text) => process.stdout.write(text), warn: (text) => process.stderr.write(text) })
}

// 不用 process.exit：fetch 的连接句柄还在收尾时硬退，Windows 上会撞 libuv 断言
main().then((code) => { process.exitCode = code }).catch((error) => {
  process.stderr.write('安装脚本异常：' + String((error && error.stack) || error) + '\n')
  process.exitCode = 1
})

// 用 Chrome DevTools Protocol 驱动真实页面，产出操作截图。
// 用法：node scripts/rsi_workspace_shots.mjs [--base http://127.0.0.1:8765] [--out docs/screenshots/rsi-workspace]
import { spawn } from 'node:child_process'
import { mkdtemp, mkdir, writeFile, readFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

const args = process.argv.slice(2)
const opt = (name, fallback) => {
  const index = args.indexOf(name)
  return index >= 0 ? args[index + 1] : fallback
}
const BASE = opt('--base', 'http://127.0.0.1:8765')
const OUT = resolve(opt('--out', 'docs/screenshots/rsi-workspace'))
const ALG = opt('--algorithm', 'gepa')
const TARGET = opt('--target', 'skill')
const COMPONENT = opt('--component', 'skills/diagnose/SKILL.md')
const SEED = opt('--seed', COMPONENT)
const SAMPLES = opt('--samples', '')
const CHROME = process.env.CHROME_PATH
  || 'C:/Program Files/Google/Chrome/Application/chrome.exe'

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

async function waitFor(fn, timeout = 20000, interval = 200) {
  const started = Date.now()
  let last
  while (Date.now() - started < timeout) {
    try { const value = await fn(); if (value) return value } catch (error) { last = error }
    await sleep(interval)
  }
  throw last || new Error('timeout')
}

const port = 9300 + Math.floor(Math.random() * 400)
const profile = await mkdtemp(join(tmpdir(), 'rsi-ws-shots-'))
const chrome = spawn(CHROME, [
  '--headless=new', '--disable-gpu', '--hide-scrollbars', '--no-first-run',
  '--no-default-browser-check', '--disable-extensions',
  `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
  '--window-size=1500,1300', 'about:blank',
], { stdio: 'ignore' })

const cleanup = async () => {
  try { chrome.kill() } catch (_) {}
}
process.on('exit', cleanup)

await waitFor(async () => {
  const res = await fetch(`http://127.0.0.1:${port}/json/version`)
  return res.ok
})
await sleep(400)
const page = (await fetch(`http://127.0.0.1:${port}/json/list`).then((r) => r.json()))
  .find((item) => item.type === 'page')
if (!page) throw new Error('no page target')

const ws = new WebSocket(page.webSocketDebuggerUrl)
await new Promise((resolve, reject) => {
  ws.addEventListener('open', resolve, { once: true })
  ws.addEventListener('error', reject, { once: true })
})
let seq = 0
const pending = new Map()
ws.addEventListener('message', (event) => {
  const msg = JSON.parse(event.data)
  if (!msg.id || !pending.has(msg.id)) return
  const { resolve, reject } = pending.get(msg.id)
  pending.delete(msg.id)
  if (msg.error) reject(new Error(msg.error.message))
  else resolve(msg.result)
})
function cmd(method, params = {}) {
  const id = ++seq
  ws.send(JSON.stringify({ id, method, params }))
  return new Promise((resolve, reject) => pending.set(id, { resolve, reject }))
}

async function evaluate(expression) {
  const result = await cmd('Runtime.evaluate', {
    expression, awaitPromise: true, returnByValue: true,
  })
  if (result.exceptionDetails) {
    throw new Error(result.exceptionDetails.exception?.description
      || result.exceptionDetails.text || 'page exception')
  }
  return result.result?.value
}

async function shot(name) {
  await evaluate("document.querySelectorAll('.toast').forEach((el) => el.remove())")
  await cmd('Emulation.setDeviceMetricsOverride', {
    width: 1500, height: 1300, deviceScaleFactor: 1, mobile: false,
  })
  await sleep(200)
  const metrics = await cmd('Page.getLayoutMetrics')
  const height = Math.min(2600, Math.ceil((metrics.cssContentSize || metrics.contentSize || {}).height || 1300) + 20)
  await cmd('Emulation.setDeviceMetricsOverride', {
    width: 1500, height, deviceScaleFactor: 1, mobile: false,
  })
  await sleep(260)
  const { data } = await cmd('Page.captureScreenshot', { format: 'png' })
  await mkdir(OUT, { recursive: true })
  const path = join(OUT, name + '.png')
  await writeFile(path, Buffer.from(data, 'base64'))
  console.log('shot', path)
  return path
}

async function goto(url) {
  await cmd('Page.navigate', { url })
  await waitFor(async () => evaluate("document.readyState === 'complete'"))
  await waitFor(async () => {
    const text = await evaluate("(document.querySelector('#view')?.innerText || '')")
    return text.length > 30 && !text.includes('读取中')
  }, 30000)
  await sleep(400)
}

await cmd('Page.enable')
await cmd('Runtime.enable')
await cmd('Emulation.setDeviceMetricsOverride', {
  width: 1500, height: 1300, deviceScaleFactor: 1, mobile: false,
})
await goto(BASE + '/')
await waitFor(async () => (await evaluate('typeof S === "object" && !!S.boot')), 20000)

let samples = {}
if (SAMPLES) samples = JSON.parse(SAMPLES)
else if (ALG === 'reapo') samples = {
  train: ['VAL-RSI-01', 'VAL-RSI-02'], eval: ['VAL-RSI-03', 'VAL-RSI-04'],
}
else if (ALG !== 'alphaevolve') samples = {
  eval: ['REG-COMMON-CPU-CACHE-MISS', 'REG-COMMON-CPU-THREAD-SWITCH',
         'REG-COMMON-DISPATCH-BATCH-SMALL'],
}
await evaluate(`(() => {
  const a = S.boot.algorithms.find((item) => item.id === ${JSON.stringify(ALG)});
  S.draft.algorithm = ${JSON.stringify(ALG)};
  S.draft.recipe = a ? (a.recipe || '') : '';
  S.draft.target = ${JSON.stringify(TARGET)};
  S.draft.component = ${JSON.stringify(COMPONENT)};
  S.draft.seed = {kind: 'file', path: ${JSON.stringify(SEED)}};
  S.draft.samples = ${JSON.stringify(samples)};
  saveDraft(); render();
})()`)
await sleep(900)

const manifest = []
const record = async (name, title) => {
  manifest.push({ name, title, path: await shot(name) })
}

await record('01-algorithm', '算法与目标：算法卡片、目标、参数')

await evaluate("S.view='config';S.configTab='global';render()")
await sleep(900)
await record('02-config-global', '配置：全局 sleuth.config.yaml 原文与校验')

await evaluate("S.configTab='algorithm';render()")
await sleep(1100)
await record('03-config-recipe', '配置：算法 recipe 原文与参数含义')

const overrideParams = ALG === 'reapo' ? {rounds: 2, feedback_mode: 'full'}
  : ALG === 'alphaevolve' ? {dimensions: {size: [17]}, max_evaluations: 3}
    : {population: 2}
const overrideBudget = ALG === 'reapo' ? {target_runs: 8, worker_calls: 4}
  : ALG === 'alphaevolve' ? {target_runs: 3} : {target_runs: 4}

await evaluate(`S.draft.override = ${JSON.stringify({
  params: overrideParams, budget: overrideBudget, seed: 0,
  userRules: ['不要修改测试样本'],
})}; S.configTab='override';render()`)
await sleep(500)
await record('04-config-override', '配置：本次实验参数与预算覆盖')

await evaluate("S.configTab='effective';render()")
await sleep(1300)
await record('05-config-effective', '配置：生效值、来源与覆盖链')

await evaluate(`S.draft.seed={kind:'file',path:${JSON.stringify(SEED)}};
  S.draft.samples=${JSON.stringify(samples)};
  saveDraft(); S.view='seed'; render()`)
await sleep(500)
await evaluate(`previewSeed({kind:'file',path:${JSON.stringify(SEED)}})`)
await sleep(900)
await record('06-seed', '种子候选：来源、版本、摘要与预览')

await evaluate("S.view='materials';render()")
await sleep(1300)
await record('07-materials', '实验材料：按算法动态状态与样本选择')

await evaluate("S.materialTab='explorer'; renderMaterials(S.token)")
await sleep(1000)
await record('07b-dataset-explorer', '数据来源：路径、数量、兼容性与消费者')
await evaluate("document.querySelector('[data-act=\"dataset-preview\"]')?.click()")
await sleep(1200)
await record('07c-dataset-preview', '数据来源：真实样本原始视图与暴露边界')
await evaluate("S.materialTab='roles'; renderMaterials(S.token)")
await sleep(800)
await record('07d-data-roles', '数据角色：物理位置、治理用途与消费角色的区别')
await evaluate("S.materialTab='flow'; renderMaterials(S.token)")
await sleep(800)
await record('07e-data-flow', '数据流：运行前、运行中、运行后')

await evaluate("S.view='dataset';render()")
await sleep(1300)
await record('08-dataset', '数据检查：错误、警告与需人工确认')

await evaluate("S.view='protocol';render()")
await sleep(1200)
await record('09-protocol', '实验约束：强制、指令与人工审核')

await evaluate("S.view='pipeline';render()")
await sleep(1000)
await record('09b-pipeline', 'Pipeline：六个 Stage、实现、输入输出与算法关系')

await evaluate("S.view='package';render()")
await sleep(400)
await evaluate('buildPackage()')
await waitFor(async () => (await evaluate('!!S.pkg')), 20000)
await sleep(700)
await record('10-package', '执行包：阻塞项、文件、Agent 指令')

await evaluate("S.view='experiments';render()")
await sleep(1200)
await evaluate(`openExperiment('EX-P-OFFLINE-6c92102f9f50')`)
await sleep(1200)
await record('11-experiments', '实验记录：真实 RSIStore 事件与逐样本分数')

await evaluate(`S.experiments = S.experiments || null; S.view='compare'; render()`)
await sleep(1200)
await evaluate(`S.compare.ids=['EX-OFFLINE-GEPA-SUM','EX-OFFLINE-CONTROL-SUM','EX-P-OFFLINE-d6dd07f40502'];
  S.compare.goal='algorithm'; render()`)
await sleep(500)
await evaluate('runCompare()')
await waitFor(async () => (await evaluate('!!S.compare.result')), 20000)
await sleep(900)
await record('12-compare-algorithm', '实验对比：GEPA 与 AlphaEvolve 同场景')

await evaluate(`S.compare.ids=['EX-P-OFFLINE-8ed910db73ea','EX-P-OFFLINE-e78df85bc7cd'];
  S.compare.goal='algorithm'; render()`)
await sleep(400)
await evaluate('runCompare()')
await waitFor(async () => (await evaluate("!!S.compare.result && S.compare.result.experiments.length===2")), 20000)
await sleep(800)
await record('13-compare-incompatible', '实验对比：条件不一致时的可比性检查')

await evaluate(`(async () => { await api('drafts', {action:'save', draft:S.draft}); S.view='drafts'; render(); })()`)
await sleep(1000)
await record('14-drafts', '草稿：保存的下一轮起点')

await writeFile(join(OUT, 'manifest.json'), JSON.stringify({
  generatedAt: new Date().toISOString(), base: BASE, shots: manifest,
}, null, 2))
console.log('done', manifest.length, 'shots')
ws.close()
await cleanup()
process.exit(0)

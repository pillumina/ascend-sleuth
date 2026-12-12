'use strict';
// Frontend state unit checks. These do not replace browser acceptance.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const elements = new Map();
const handlers = {};
function element(value = '') { return {value, textContent:'', innerHTML:'', disabled:false}; }
for (const id of ['seedStart','seedEnd','seedRegion','seedInline','seedMeta','seedPreview','configBody']) elements.set('#'+id, element());
elements.set('[data-act="use-seed"]', element());
const context = vm.createContext({console, setTimeout, clearTimeout, window:{},
  localStorage:{getItem:()=>null,setItem:()=>{}},
  document:{querySelector:(key)=>elements.get(key)||null, querySelectorAll:()=>[],
    addEventListener:(type, fn)=>{(handlers[type] ||= []).push(fn);}},
});
const source = fs.readFileSync(path.join(__dirname, '../../web/rsi-workspace/app.js'),'utf8').replace(/boot\(\);\s*$/, '');
vm.runInContext(source, context);
const run = (code) => vm.runInContext(code, context);
(async () => {
  run("toast = () => {}; render = () => {}; renderSeedPreview = () => {}; saveDraft();");
  for (const mutation of ["S.draft.goal='changed'", "S.draft.primaryArm='other'", "S.draft.composition='sequential'", "S.draft.override.seed=42", "S.draft.arms=[{name:'a',params:{population:8}}]", "S.draft.materials={feedback:{path:'/actual'}}", "S.draft.samples={eval:['sample-1']}"]) {
    run("S.pkg={id:'old'};" + mutation + ';saveDraft();');
    assert.equal(run('S.pkg'), null, mutation);
    assert.equal(run('S.stalePackage'), 'old');
  }
  elements.get('#seedInline').value = 'old\ntext\n';
  elements.get('#seedStart').value = '1'; elements.get('#seedEnd').value = '1';
  run("S.seedKind='inline'; S.draft.target='skill'; S.seedPreview={spec:{kind:'inline',text:'stale'}}; var requests=[]; api=async (endpoint,payload)=>{requests.push({endpoint,payload});return {digest:'new-hash',rev:'HEAD',path:'',selection:payload.seed.selection,preview:payload.seed.text};};");
  elements.get('#seedInline').value = 'new\ntext\n';
  elements.get('#seedStart').value = '2'; elements.get('#seedEnd').value = '2';
  await run('useSeed()');
  assert.equal(run('S.draft.seed.text'), 'new\ntext\n');
  assert.equal(run('S.draft.seed.selection.startLine'), 2);
  assert.equal(run('requests.length'), 1);
  elements.get('#seedStart').value = '3'; elements.get('#seedEnd').value = '2';
  await run('useSeed()');
  assert.equal(run('requests.length'), 1, 'invalid range must not silently inspect full text');
  assert.equal(run('S.seedPreview'), null);
  elements.get('#seedStart').value = '1'; elements.get('#seedEnd').value = '1';
  run('var finish; api=()=>new Promise((resolve)=>{finish=resolve;});');
  const pending = run('previewSeed()');
  run('invalidateSeedPreview(); finish({digest:"outdated"});');
  await pending;
  assert.equal(run('S.seedPreview'), null, 'a stale response must not restore preview');
  run("api=async()=>({effective:{arms:[{name:'actual',loop:'gepa',params:{population:8},budget:{target_runs:40}}],randomSeed:99},spec:{primary_arm:'actual'}});");
  await run('renderEffective(S.token)');
  assert.match(elements.get('#configBody').innerHTML, /actual/);
  assert.match(elements.get('#configBody').innerHTML, /population/);
  assert.match(elements.get('#configBody').innerHTML, /99/);
  run("api=async()=>({effective:{arms:[],randomSeed:1},blocking:['material absent']});");
  await run('renderEffective(S.token)');
  assert.match(elements.get('#configBody').innerHTML, /material absent/);
  assert.doesNotMatch(elements.get('#configBody').innerHTML, /编译后的实际执行条件/);
  console.log('workspace UI state checks passed');
})().catch((err)=>{console.error(err);process.exitCode=1;});

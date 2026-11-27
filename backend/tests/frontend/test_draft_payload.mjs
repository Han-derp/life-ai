// Run: node tests/frontend/test_draft_payload.mjs [path-to-action-center.js]
import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
const file = process.argv[2] || new URL('../../frontend/js/action-center.js', import.meta.url);
const source = fs.readFileSync(file, 'utf8').replaceAll('\r\n', '\n');
const start = source.indexOf('async function saveDraft(');
const end = source.indexOf('\n}\n', start);
assert.ok(start >= 0 && end > start);
let sent;
const context = vm.createContext({
  post: async (url, payload) => { sent = {url, payload}; },
  showToast: () => {}, el: () => ({replaceChildren() {}}), loadPlans: async () => {},
});
vm.runInContext(source.slice(start, end + 2), context);
for (const metadata of [{assumptions:['only 30 minutes'],needs_confirmation:['due tomorrow?']}, {}]) {
  const plan = {title:'test',steps:[{title:'one',minutes:10}], ...metadata};
  const button = {};
  await context.saveDraft(plan, button);
  assert.equal(sent.url, '/action-plans');
  assert.equal(JSON.stringify(sent.payload.assumptions), JSON.stringify(metadata.assumptions || []));
  assert.equal(JSON.stringify(sent.payload.needs_confirmation), JSON.stringify(metadata.needs_confirmation || []));
  assert.equal(button.disabled, false);
}
console.log('PASS: draft metadata survives save; old drafts use empty lists');

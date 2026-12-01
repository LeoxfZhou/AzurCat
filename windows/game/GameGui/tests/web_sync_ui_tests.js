const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../web/sync.js'), 'utf8');
const panel = source.slice(source.lastIndexOf('(() => {', source.indexOf("const base = '/api/web-sync'")));
const settings = {
  server_url: 'https://saved.invalid',
  auto_sync_after_scan: false,
  auto_sync_after_train: false
};
const guard = {id: 'guard1', previousCount: 10, incomingCount: 1, droppedCount: 9};

function fixture() {
  const elements = new Map();
  const requests = [];
  let poll;
  function element(id) {
    if (!elements.has(id)) {
      elements.set(id, {
        value: '', checked: false, open: false, dataset: {}, handlers: {},
        classList: {contains: () => true, toggle() {}},
        addEventListener(name, handler) { this.handlers[name] = handler; },
        showModal() { this.open = true; },
        close() { this.open = false; }
      });
    }
    return elements.get(id);
  }
  vm.runInNewContext(panel, {
    $: element, document: {querySelector: element}, appState: {},
    automationRequest: (url, payload) =>
      new Promise((resolve, reject) => requests.push({url, payload, resolve, reject})),
    setInterval: callback => { poll = callback; },
    AbortSignal
  });
  return {element, requests, poll};
}

async function main() {
  const {element, requests, poll} = fixture();
  const initial = poll();
  requests.shift().resolve(settings);
  await initial;
  const form = element('#web-sync-form');
  const draft = element('#web-sync-url');
  const feedback = element('#web-sync-feedback');
  const test = element('#web-sync-test');
  const push = element('#web-sync-push');
  const status = element('#web-sync-status');

  draft.value = 'https://draft.invalid';
  form.handlers.input();
  assert.equal(test.disabled, true);
  test.onclick();
  assert.equal(requests.length, 0);
  form.handlers.submit({preventDefault() {}});
  requests.shift().reject(new Error('save failed'));
  await new Promise(resolve => setImmediate(resolve));
  requests.shift().resolve(settings);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(draft.value, 'https://draft.invalid');
  assert.match(feedback.textContent, /save failed/);

  draft.value = settings.server_url;
  form.handlers.input();
  const stalePoll = poll();
  const oldRequest = requests.shift();
  push.onclick();
  push.onclick();
  assert.equal(requests.length, 1);
  requests.shift().resolve({...settings, status: {state: 'success', message: 'new result'}});
  await new Promise(resolve => setImmediate(resolve));
  oldRequest.resolve({...settings, status: {state: 'success', message: 'old poll'}});
  await stalePoll;
  assert.match(status.textContent, /new result/);

  const guarded = poll();
  requests.shift().resolve({...settings, guard});
  await guarded;
  const dialog = element('#web-sync-dialog');
  element('#web-sync-review').onclick();
  assert.equal(dialog.open, true);
  const expired = poll();
  requests.shift().resolve({...settings, guard: {...guard, id: 'guard2'}});
  await expired;
  assert.equal(dialog.open, false);
  assert.match(feedback.textContent, /失效/);

  push.onclick();
  requests.shift().reject(new DOMException('timeout', 'TimeoutError'));
  await new Promise(resolve => setImmediate(resolve));
  assert.match(feedback.textContent, /超时/);
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, '/api/web-sync');
  requests.shift().resolve(settings);
  console.log('Web sync UI: dirty settings, stale responses, guard expiry and timeout passed');
}

main().catch(error => { console.error(error); process.exitCode = 1; });

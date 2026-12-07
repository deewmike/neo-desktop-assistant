const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const panelScript = path.join(__dirname, '../productivity/web/timers.js');

async function checkPanel(file) {
  let draws = 0;
  let requests = 0;
  const intervals = [];
  const listeners = new Map();
  const pending = [];
  const panel = {hidden: true};
  const indicator = {};
  const elements = {
    timersPanel: panel, timerIndicator: indicator, timerForm: {}, timerTab: {},
    timersList: {replaceChildren() { draws++; }, append() {}},
  };
  const listen = (event, handler) => listeners.set(event, handler);
  const document = {
    hidden: false, getElementById: name => elements[name],
    createElement: () => ({append() {}}), addEventListener: listen,
  };
  vm.runInNewContext(fs.readFileSync(file, 'utf8'), {
    document, window: {addEventListener: listen}, location: {}, performance: {now: () => 10},
    api: async () => {
      requests++;
      return [{id: 'test', status: 'running', remaining: 1, duration: 1}];
    },
    safe: run => pending.push(Promise.resolve(run())),
    setInterval(run, interval) { intervals.push({run, interval}); },
  });
  const flush = async () => { await Promise.all(pending.splice(0)); };
  const advance = async seconds => {
    for (let second = 1; second <= seconds; second++) {
      for (const {run, interval} of intervals) {
        if ((second * 1000) % interval === 0) run();
      }
      await flush();
    }
  };

  await flush();
  assert.equal(indicator.hidden, false);
  await advance(10);
  const awayDraws = draws;
  document.hidden = true;
  const beforeHidden = requests;
  await advance(10);
  const hiddenRequests = requests - beforeHidden;

  panel.hidden = false;
  document.hidden = false;
  listeners.get('visibilitychange')?.();
  await flush();
  await advance(1);
  assert.ok(draws > awayDraws, 'The countdown renders again when the panel is visible');
  return {awayDraws, hiddenRequests};
}

test('Timers keep the indicator active and suspend unnecessary rendering and network requests', async () => {
  const actual = await checkPanel(panelScript);
  assert.deepEqual(actual, {awayDraws: 0, hiddenRequests: 0});
});

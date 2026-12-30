'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');
const { promisify } = require('node:util');
const run = promisify(require('node:child_process').execFile);
const path = require('node:path');

async function demo(t, cancel = false) {
  const events = [];
  const server = http.createServer(async (req, res) => {
    let raw = '';
    for await (const chunk of req) raw += chunk;
    const data = JSON.parse(raw);
    res.setHeader('Content-Type', 'application/json');
    assert.equal(req.method, 'POST');
    if (req.url === '/api/execution/runner/claim') {
      assert.deepEqual(data, { code: 'SIM-PAIR-SECRET', mode: 'simulation' });
      return res.end(JSON.stringify({ token: 'TOKEN-SECRET', url: 'http://replaced.invalid', script: 'throw 0' }));
    }
    assert.equal(req.url, '/api/execution/runner/event');
    assert.equal(req.headers.authorization, 'Bearer TOKEN-SECRET');
    assert.doesNotMatch(raw, /SECRET|SIM-ACCOUNT|SIM-CARD|SIM-RECEIVER/);
    events.push(data);
    if (cancel) res.statusCode = 409;
    res.end(JSON.stringify({ ok: !cancel }));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => server.close());
  const url = 'http://127.0.0.1:' + server.address().port;
  const output = await run(process.execPath, [path.join(__dirname, 'transfer.cjs'), '--demo', '--center', url], {
    env: { ...process.env, KONE_PAIR_CODE: 'SIM-PAIR-SECRET' },
  }).catch(err => err);
  assert.doesNotMatch(output.stdout + output.stderr, /SECRET|SIM-ACCOUNT|SIM-CARD|SIM-RECEIVER/);
  return { events, output };
}

test('CLI reports simulation, gated handoffs, screenshots and API checks', async t => {
  const { output, events } = await demo(t);
  assert.match(output.stdout, /模拟/);
  assert.deepEqual(events.map(x => x.event).filter(x => x !== 'heartbeat'),
    ['pause', 'resume', 'pause', 'resume', 'finish']);
  const finish = events.at(-1);
  assert.equal(finish.outcome, 'passed');
  assert.equal(finish.evidence.filter(x => x.kind === 'page' && x.png && x.ok).length, 5);
  assert.ok(finish.evidence.some(x => x.kind === 'api' && x.ok && x.detail.includes('200')));
});

test('cancellation stops CLI without another event or retry', async t => {
  const { output, events } = await demo(t, true);
  assert.equal(output.code, 1);
  assert.equal(events.length, 1);
});

test('live config must bind exact case, target environment and version', () => {
  const { matchesClaim } = require('./cli.cjs');
  const c = require('./transfer.example.json');
  const claim = { case_id: c.caseId, version: c.version, environment: c.environment };
  assert.ok(matchesClaim(c, claim));
  for (const other of [{ case_id: 999 }, { version: 'x' }, { environment: 'other' }])
    assert.equal(matchesClaim(c, { ...claim, ...other }), false);
});

test('offline service command prints a single finish JSON for success or business error', async () => {
  for (const fail of [false, true]) {
    const args = [path.join(__dirname, 'demo.cjs')];
    if (fail) args.push('--fail');
    const { stdout } = await run(process.execPath, args, { env: { ...process.env, KONE_PAIR_CODE: 'SIM-SECRET' } });
    const result = JSON.parse(stdout);
    assert.deepEqual(Object.keys(result).sort(), ['actual', 'evidence', 'outcome']);
    assert.equal(result.outcome, fail ? 'failed' : 'passed');
    assert.match(result.actual, /模拟/);
    assert.equal(result.evidence.find(x => x.kind === 'api').ok, !fail);
    assert.doesNotMatch(stdout, /SECRET|SIM-ACCOUNT|SIM-CARD|SIM-RECEIVER/);
  }
});

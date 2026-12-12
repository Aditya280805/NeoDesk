const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const ts = require('typescript')

const m = { exports: {} }
vm.runInNewContext(ts.transpileModule(fs.readFileSync('src/lib/strategyWatch.ts', 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText, { module: m, exports: m.exports })
const lib = m.exports
const form = { underlying_id: ' reliance ', call_otm_percent: '2', min_days_to_expiry: '7', min_premium_yield_percent: '1.5' }

test('watch form is normalised and validated', () => {
  assert.deepEqual(JSON.parse(JSON.stringify(lib.toWatchBody(form))), { kind: 'covered_call', underlying_id: 'RELIANCE', call_otm_percent: '2', min_days_to_expiry: 7, min_premium_yield_percent: '1.5' })
  assert.throws(() => lib.toWatchBody({ ...form, underlying_id: 'REL; x' }), /NSE symbol/)
  assert.throws(() => lib.toWatchBody({ ...form, min_days_to_expiry: '0' }), /whole number/)
  assert.throws(() => lib.toWatchBody({ ...form, min_premium_yield_percent: '0' }), /threshold/)
})

test('unread count and backtest question', () => {
  const list = { watches: [], alerts: [{ read: false }, { read: true }, { read: false }], archive: {} }
  assert.equal(lib.isWatchList(list), true)
  assert.equal(lib.unreadCount(list), 2)
  assert.equal(lib.unreadCount(null), 0)
  assert.equal(lib.backtestQuestion({ underlying_id: 'INFY', call_otm_percent: '2', min_days_to_expiry: 7 }), 'Backtest 2% OTM covered calls on INFY, entering at least 7 days before expiry.')
})

const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const ts = require('typescript')
const m = { exports: {} }
vm.runInNewContext(ts.transpileModule(fs.readFileSync('src/lib/holdingFit.ts', 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText, { module: m, exports: m.exports })
const lib = m.exports

test('fit responses are recognised only when read-only and complete', () => {
  assert.equal(lib.isFitResult({ read_only: true, holdings: [], unavailable: [], excluded: [] }), true)
  assert.equal(lib.isFitResult({ read_only: true, holdings: [] }), false)
  assert.equal(lib.isFitResult({ read_only: false, holdings: [], unavailable: [], excluded: [] }), false)
})

test('chat prompts carry the holding and the computed numbers as given', () => {
  assert.equal(lib.backtestQuestion('INFY', '2', 7), 'Backtest 2% OTM covered calls on INFY, entering at least 7 days before each expiry.')
  const q = lib.explainQuestion({ symbol: 'INFY', quantity: '400', cycles: 29, first_expiry: '2024-07-25', last_expiry: '2026-11-26', called_away: 12, result_per_share: '268.40' }, '2')
  assert.match(q, /29 monthly cycles/); assert.match(q, /called away 12 times/); assert.match(q, /₹268\.40 per share/); assert.match(q, /low confidence/)
})

test('reason codes read as plain words', () => {
  assert.equal(lib.reasonLabel('not_in_archive'), 'not in the NSE archive')
  assert.equal(lib.reasonLabel('something_new'), 'something new')
})

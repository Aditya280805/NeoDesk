const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const ts = require('typescript')
const m = { exports: {} }
vm.runInNewContext(ts.transpileModule(fs.readFileSync('src/lib/whatIfRisk.ts', 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText, { module: m, exports: m.exports })
const lib = m.exports
const plain = v => JSON.parse(JSON.stringify(v))

test('legs are normalised and only carry the fields their kind needs', () => {
  const legs = lib.toLegs([
    { kind: 'stock', side: 'BUY', symbol: ' reliance ', quantity: '500', price: '1300', expiry: '2026-12-29', strike: '1400' },
    { kind: 'call', side: 'SELL', symbol: 'RELIANCE', quantity: '500', price: '', expiry: '2026-12-29', strike: '1400' },
  ])
  assert.deepEqual(plain(legs), [
    { kind: 'stock', side: 'BUY', symbol: 'RELIANCE', quantity: 500, price: '1300' },
    { kind: 'call', side: 'SELL', symbol: 'RELIANCE', quantity: 500, expiry: '2026-12-29', strike: '1400' },
  ])
})

test('bad legs are refused with the leg number', () => {
  assert.throws(() => lib.toLegs([{ ...lib.emptyLeg('call', 'TCS'), quantity: '1', expiry: '2026-12-29' }]), /Leg 1: enter a strike/)
  assert.throws(() => lib.toLegs([{ ...lib.emptyLeg(), symbol: 'TCS', quantity: '1.5' }]), /whole number/)
  assert.throws(() => lib.toLegs([{ ...lib.emptyLeg(), symbol: 'TCS; x', quantity: '1' }]), /NSE symbol/)
})

test('a holding seeds a covered call: one short call on that symbol', () => {
  assert.deepEqual(plain(lib.coveredCallSeed('INFY')), [{ kind: 'call', side: 'SELL', symbol: 'INFY', quantity: '', price: '', expiry: '', strike: '' }])
  assert.equal(lib.isWhatIfResult({ read_only: true, answer: '', changes: [], exposure: {} }), true)
  assert.equal(lib.isWhatIfResult({ read_only: false, answer: '', changes: [], exposure: {} }), false)
})

test('an unset limit reads as "no limit set", not as a failure', () => {
  const m = lib
  assert.equal(m.outcomeLabel({ outcome: 'cannot_assess', measured: null, reason_codes: ['limit_not_configured'] }), 'no limit set')
  assert.equal(m.outcomeLabel({ outcome: 'cannot_assess', measured: null, reason_codes: ['unverified_identity'] }), 'cannot assess')
  assert.equal(m.outcomeLabel({ outcome: 'breach', measured: '75', reason_codes: [] }), 'breach · 75.00')
  assert.equal(m.anyLimitMissing([{ before: { outcome: 'cannot_assess', measured: null, reason_codes: ['limit_not_configured'] } }]), true)
})

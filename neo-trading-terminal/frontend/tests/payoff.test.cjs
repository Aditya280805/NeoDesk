const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const ts = require('typescript')

const m = { exports: {} }
vm.runInNewContext(ts.transpileModule(fs.readFileSync('src/lib/payoff.ts', 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText, { module: m, exports: m.exports, Number, Math })
const lib = m.exports

test('chain rows keep only traded call and put prices', () => {
  const rows = lib.chainRows([{ strike: 100, side: 'CALL', ltp: 4 }, { strike: 100, side: 'PUT', ltp: 0 }, { strike: 'x', side: 'CALL', ltp: 1 }, { strike: 105, side: 'PUT', ltp: null }])
  assert.equal(rows.length, 1)
  assert.equal(rows[0].strike, 100)
  assert.equal(lib.chainRows(null).length, 0)
})

test('chart geometry maps the curve into the box with zero inside', () => {
  const g = lib.chartGeometry([{ price: 90, profit: -30 }, { price: 103, profit: 0 }, { price: 120, profit: 70 }], 200, 100, 0)
  assert.equal(g.x(90), 0)
  assert.equal(g.x(120), 200)
  assert.equal(g.y(70), 0)
  assert.equal(g.y(-30), 100)
  assert.equal(g.zeroY, 70)
  assert.ok(g.path.startsWith('M0.0,100.0'))
  assert.equal(lib.chartGeometry([{ price: 1, profit: 1 }], 10, 10), null)
})

test('legs and analysis are labelled and recognised', () => {
  assert.equal(lib.legLabel({ kind: 'call', side: 'sell', strike: '110', premium: '2', quantity: 50 }), 'Sell 50 × 110 call at ₹2')
  assert.equal(lib.isAnalysis({ net_premium_inr: '1', breakevens: [], curve: [], assumptions: [], max_profit_unlimited: false, max_loss_unlimited: true }), true)
  assert.equal(lib.isAnalysis({ net_premium_inr: 1 }), false)
})

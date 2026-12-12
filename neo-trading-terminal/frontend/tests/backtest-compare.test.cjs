const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const ts = require('typescript')

const m = { exports: {} }
vm.runInNewContext(ts.transpileModule(fs.readFileSync('src/lib/backtestCompare.ts', 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText, { module: m, exports: m.exports, require })
const lib = m.exports
const draft = { version: 'strategy-draft.1', kind: 'covered_call', underlying_id: 'RELIANCE', source: 'nse_archive', dataset_id: null, call_otm_percent: '2', put_otm_percent: null, min_days_to_expiry: 7, start_date: null, end_date: null, lots: 1, initial_capital_inr: null, opening_fee_inr: '0', expiry_fee_inr: '0', slippage_per_unit: '0', cost_source: 'x', quote_max_age_seconds: null, fill_policy: 'assume_unlimited_depth' }

test('each tweak changes exactly one setting', () => {
  const variants = lib.tweakVariants(draft)
  assert.deepEqual([...variants.map(v => v.label)], ['Call 3% OTM', 'Call 1% OTM', 'Enter ≥ 14 days before expiry'])
  for (const v of variants) {
    const changed = Object.keys(draft).filter(k => draft[k] !== v.draft[k])
    assert.equal(changed.length, 1, v.label)
  }
  assert.equal(lib.tweakVariants({ ...draft, call_otm_percent: '0.5' }).some(v => v.label.startsWith('Call -')), false)
})

test('run labels and comparison checks', () => {
  assert.equal(lib.runLabel({ id: '1', status: 'completed', draft }), 'Covered call · RELIANCE · 2% OTM · ≥7d')
  assert.equal(lib.runLabel({ id: '1', status: 'completed', request: { kind: 'collar', start: '2024-01-01T00:00:00Z', end: '2024-06-01T00:00:00Z' } }), 'Collar · 2024-01-01 → 2024-06-01')
  const metrics = { cycles: 3, called_away: 1, positive_cycles: 1, win_rate_percent: '33.33' }
  const r = { read_only: true, a: { metrics }, b: { metrics }, drivers: ['B collected ₹10 more option premium than A.'], input_differences: [{ field: 'call_otm_percent', label: 'Call OTM %', a: '2', b: '3' }] }
  assert.equal(lib.isCompareResult(r), true)
  assert.equal(lib.isCompareResult({ ...r, read_only: false }), false)
  const q = lib.explainQuestion(r)
  assert.match(q, /Call OTM %: A 2, B 3/)
  assert.match(q, /Do not tell me which one to use/)
})

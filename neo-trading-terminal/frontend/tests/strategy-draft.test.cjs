const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const ts = require('typescript')

function load(file) {
  const module = { exports: {} }
  const output = ts.transpileModule(fs.readFileSync(file, 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText
  vm.runInNewContext(output, { module, exports: module.exports, require })
  return module.exports
}

const lib = load('src/lib/strategyDraft.ts')
const ask = (() => { const m = { exports: {} }; vm.runInNewContext(ts.transpileModule(fs.readFileSync('src/lib/askAi.ts', 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText, { module: m, exports: m.exports, URLSearchParams }); return m.exports })()

const draft = {
  version: 'strategy-draft.1', kind: 'covered_call', underlying_id: 'STK', source: 'import', dataset_id: 'd1', call_otm_percent: '2', put_otm_percent: null,
  min_days_to_expiry: 7, start_date: null, end_date: null, lots: 1, initial_capital_inr: null, opening_fee_inr: '0', expiry_fee_inr: '0',
  slippage_per_unit: '0', cost_source: 'not provided; zero fees and slippage assumed', quote_max_age_seconds: null, fill_policy: 'depth_required',
}
const resolution = { request: { dataset_id: 'd1' }, entries: [], skipped: [], issues: [], assumptions: [] }

test('draft replies must be read-only and carry a full resolution', () => {
  assert.equal(lib.isDraftReply({ scope: 'strategy_draft', read_only: true, answer: 'x', agent_id: 'a', draft, resolution }), true)
  assert.equal(lib.isDraftReply({ scope: 'strategy_draft', read_only: true, answer: 'Which underlying?', agent_id: 'a', draft: null, resolution: null }), true)
  assert.equal(lib.isDraftReply({ scope: 'strategy_draft', read_only: false, answer: 'x', draft, resolution }), false)
  assert.equal(lib.isDraftReply({ scope: 'strategy_draft', read_only: true, answer: 'x', draft, resolution: { entries: [] } }), false)
})

test('edited fields: blanks become null, put stays null on covered calls, costs relabel their source', () => {
  const fields = { ...lib.draftFields(draft), call_otm_percent: ' 3 ', put_otm_percent: '5', start_date: '', lots: '2' }
  const same = lib.applyFields(draft, fields)
  assert.equal(same.call_otm_percent, '3'); assert.equal(same.put_otm_percent, null); assert.equal(same.start_date, null); assert.equal(same.lots, 2)
  assert.equal(same.cost_source, draft.cost_source)
  const costed = lib.applyFields(draft, { ...fields, opening_fee_inr: '20' })
  assert.equal(costed.cost_source, 'entered by the user on the draft card'); assert.equal(costed.opening_fee_inr, '20')
  assert.equal(lib.applyFields({ ...draft, kind: 'collar', put_otm_percent: '5' }, fields).put_otm_percent, '5')
})

test('report summary never invents a profit the engine did not claim', () => {
  const rows = Object.fromEntries(lib.summarizeReport({ net_profit: null, max_drawdown: '12', total_fees: '0', realised_cash_change: '-40',
    performance_status: 'unavailable_segments', trades: [{ status: 'filled' }, { status: 'no_fill' }] }).map(r => [r.label, r.value]))
  assert.equal(rows['Cash change'], '-₹40'); assert.equal(rows['Net profit'], 'Not claimed'); assert.equal(rows['Entries filled'], '1 of 2'); assert.match(rows.Performance, /Partial/)
  assert.deepEqual(JSON.parse(JSON.stringify(lib.summarizeReport(null))), [])
})

test('strategy drafting can be pinned from an Ask AI link', () => {
  const href = ask.askAiHref({ scope: 'strategy_draft', question: 'Backtest 2% OTM covered calls on STK' })
  assert.equal(ask.parseAskParams(href.split('?')[1]).scope, 'strategy_draft')
  assert.equal(ask.scopeLabel.strategy_draft, 'Strategy drafting')
})

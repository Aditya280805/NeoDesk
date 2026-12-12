const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const ts = require('typescript')
const vm = require('node:vm')
const source = file => fs.readFileSync('src/' + file, 'utf8')
const lib = {}
vm.runInNewContext(ts.transpileModule(source('lib/opportunities.ts'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 }
}).outputText, { exports: lib, URLSearchParams })

test('queries preserve units, zero thresholds and pinned pagination', () => {
  const params = new URLSearchParams(lib.rankingQuery({ ...lib.defaults, stock: ' ABC ', expiry: '2027-01-01',
    days: '30', cushion: '0', probability: '25', liquid: true, blocked: true }, true, 25, 'run'))
  assert.deepEqual(Object.fromEntries(params), {
    underlying: 'ABC', expiry: '2027-01-01', max_days: '30', min_days: '7', min_cushion_pct: '0',
    max_prob_called: '0.25', min_liquidity: '50', holdings_only: 'true', include_flagged: 'true',
    sort_by: 'annualized_yield_pct', limit: '25', offset: '25', run_id: 'run'
  })
  const market = new URLSearchParams(lib.rankingQuery(lib.defaults, false, 0, ''))
  assert.equal(market.get('holdings_only'), 'false')
  for (const name of ['max_days','max_prob_called','min_liquidity','run_id']) assert.ok(!market.has(name))
})
test('holdings simulation only adds the call and draft uses the selected rules', () => {
  const row = { underlying: 'ABC', expiry: '2027-01-01', metrics: {
    lot_size: 100, call_bid: '20', stock_price: '1000', strike: '1050', upside_to_strike_pct: '5', days_remaining: 20 } }
  assert.equal(lib.seedLegs(row, false).length, 2)
  const [leg] = lib.seedLegs(row, true)
  assert.equal(leg.side, 'SELL')
  assert.equal(lib.seedLegs(row, true).length, 1)
  assert.equal(lib.draftRules(row).call_otm_percent, '5.000')
  assert.equal(lib.draftRules(row).min_days_to_expiry, 20)
})
test('finder actions and lab tabs remain reachable', () => {
  const page = source('pages/opportunities.tsx')
  for (const item of ['MarketModeBanner','Whole market','My holdings','Collars','My short calls','HoldingFitPanel','PositionView']) assert.ok(page.includes(item), item)
  assert.match(source('components/CoveredCalls.tsx'), /AskAiLink/)
  assert.match(source('pages/strategies.tsx'), /<Workspace\s*\/>/)
  assert.doesNotMatch(source('pages/strategies.tsx'), /CoveredCalls|HoldingFitPanel/)
})

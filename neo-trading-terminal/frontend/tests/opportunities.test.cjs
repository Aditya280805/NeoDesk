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
    sort_by: 'gross_premium_yield_pct', limit: '25', offset: '25', run_id: 'run'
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

test('mode metrics distinguish zero from missing data and disclose volatility fallback', () => {
  assert.equal(lib.modeMetric(0), '0.00')
  assert.equal(lib.modeMetric(null), '—')
  assert.equal(lib.modeSource('nifty_realised_vol'), 'NIFTY realised volatility')
  assert.equal(lib.modeSource('india_vix'), 'India VIX')
  assert.equal(lib.modeSource(null), 'Source unavailable')
})

test('banner shows evidence and withholds strategy suggestions for unvalidated modes', () => {
  const { renderToStaticMarkup } = require('react-dom/server')
  const component = {}
  let observation
  const imports = {
    react: { useState: () => [observation], useEffect: () => {} },
    '@/lib/opportunities': lib, '@/lib/api': {}, 'lucide-react': { Activity: 'i', ArrowUpRight: 'i' },
    'next/link': { default: 'a' }
  }
  vm.runInNewContext(ts.transpileModule(source('components/opportunities/MarketModeBanner.tsx'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2020 }
  }).outputText, { exports: component, require: name => imports[name] || require(name) })
  const render = (compact = false) => renderToStaticMarkup(component.default({ compact }))
  for (const label of ['Sideways, calm', 'Choppy, volatile', 'Trending, calm', 'Breakout, volatile', 'Unclear']) {
    observation = { label, validated: false, fit: 'collar', as_of: '2026-12-11',
      vol_source: 'india_vix', metrics: { adx14: 14.5, vix_or_rv_z: 0, bb_pct: 35 } }
    const html = render()
    assert.ok(html.includes(label))
    assert.match(html, /India VIX.*2026-12-11.*14.50.*0.00.*35.00.*not yet validated/)
    assert.doesNotMatch(html, /collar/i)
    assert.ok(render(true).includes('href="/opportunities/"'))
  }
  observation = { regime: 'LOW_VOL_TREND', label: 'Trending, calm', metrics: { adx14: 37.22 } }
  assert.match(render(), /strength in either direction/)
  observation = null
  assert.match(render(), /Not available/)
})

test('collars rank by net yield and preserve a zero maximum loss filter', () => {
  const params = new URLSearchParams(lib.rankingQuery(lib.defaults, false, 0, '', '0'))
  assert.equal(params.get('sort_by'), 'net_credit_pct')
  assert.equal(params.get('max_loss_pct'), '0')
  assert.equal(new URLSearchParams(lib.rankingQuery(lib.defaults, false, 0, '')).get('max_loss_pct'), null)
})
test('drawer key figures are formatted and raw values are rounded', () => {
  const row = { metrics: { gross_premium_yield_pct: '28.571428571', downside_cushion_pct: '1.3307', prob_called: '0.349', iv: '0.2543',
    breakeven: '1282.7', liquidity_score: '76.88', if_called_return_pct: '3.64', gross_premium_per_lot: '1989.5', spread_ratio: '0.0346820809' } }
  const figures = Object.fromEntries(lib.keyFigures(row).map(f => [f.key, f.value]))
  assert.equal(figures.gross_premium_yield_pct, '28.57%')
  assert.equal(figures.prob_called, '34.90%')
  assert.equal(figures.iv, '25.43%')
  assert.equal(figures.breakeven, '₹1282.70')
  assert.equal(figures.liquidity_score, '76.9 / 100')
  assert.equal(lib.rawValue('spread_ratio', '0.0346820809'), '0.0347')
  assert.equal(lib.rawValue('call_contract_id', 'ce-X'), 'ce-X')
  assert.equal(lib.rawValue('lot_size', 115), '115')
  assert.equal(lib.rawValue('iv', null), '—')
})
test('drawer only lists saved fields on the Details tab, folded under key figures', () => {
  const drawer = source('components/opportunities/OpportunityDrawer.tsx')
  assert.match(drawer, /keyFigures\(row\)/)
  assert.match(drawer, /<details/)
  assert.match(drawer, /action === 'details' &&/)
})

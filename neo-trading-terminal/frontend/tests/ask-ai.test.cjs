const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const ts = require('typescript')

function load(file, requireMap = {}) {
  const module = { exports: {} }
  const output = ts.transpileModule(fs.readFileSync(file, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText
  vm.runInNewContext(output, { module, exports: module.exports, URLSearchParams, require: name => requireMap[name] ?? require(name) })
  return module.exports
}

const ask = load('src/lib/askAi.ts')
const plain = value => JSON.parse(JSON.stringify(value))

test('pinned chain link round-trips scope, context and question', () => {
  const href = ask.askAiHref({ scope: 'chain', question: 'Explain the 24000 call', context: { underlying: 'NIFTY', exchange: 'nse_fo', expiry: '2026-12-31' } })
  assert.ok(href.startsWith('/options-chat/?'))
  assert.deepEqual(plain(ask.parseAskParams(href.split('?')[1])), {
    scope: 'chain', question: 'Explain the 24000 call',
    context: { underlying: 'NIFTY', exchange: 'nse_fo', expiry: '2026-12-31' }, report: null,
  })
})

test('report links attach the report and never also pin a scope', () => {
  const href = ask.askAiHref({ report: { kind: 'backtest', id: 'abc' }, question: 'Summarize' })
  const parsed = plain(ask.parseAskParams(href.split('?')[1] + '&ask_scope=risk'))
  assert.deepEqual(parsed.report, { kind: 'backtest', id: 'abc' })
  assert.equal(parsed.scope, null)
  assert.equal(parsed.question, 'Summarize')
})

test('unknown scopes, report kinds and malformed market context are ignored', () => {
  const parsed = plain(ask.parseAskParams('ask_scope=orders&report_kind=trade&report_id=1&underlying=<x>&exchange=nse_fo'))
  assert.equal(parsed.scope, null)
  assert.equal(parsed.report, null)
  assert.equal(parsed.context, null)
  assert.equal(plain(ask.parseAskParams('ask_scope=chain&underlying=NIFTY&exchange=mcx')).context, null)
  assert.equal(plain(ask.parseAskParams('ask_scope=risk&underlying=NIFTY&exchange=nse_fo')).context, null, 'context only applies to chain')
})

test('drafted questions are capped at the chat limit', () => {
  const long = 'x'.repeat(2500)
  assert.equal(ask.parseAskParams(ask.askAiHref({ scope: 'portfolio', question: long }).split('?')[1]).question.length, 2000)
})

test('hasAskParams only reacts to ask links', () => {
  assert.equal(ask.hasAskParams('ask_scope=risk'), true)
  assert.equal(ask.hasAskParams('report_id=1'), true)
  assert.equal(ask.hasAskParams('foo=1'), false)
})

test('risk findings draft a question that matches their outcome', () => {
  const panel = load('src/components/PortfolioRiskPanel.tsx', { '@/lib/portfolioRisk': { olderPolicy: () => false, reportLabel: () => '' } })
  const base = { code: 'concentration', enabled: true, outcome: 'breach', measured: '62', limit: '50', unit: '%', numerator: null, denominator: null, affected_row_ids: [], reason_codes: [] }
  assert.match(panel.findingQuestion(base), /concentration check \(breach\): observed 62 % against a limit of 50 %/)
  assert.match(panel.findingQuestion({ ...base, outcome: 'cannot_assess' }), /can't the concentration check be assessed/)
  assert.match(panel.findingQuestion({ ...base, enabled: false }), /check is disabled/)
  assert.doesNotMatch(panel.findingQuestion({ ...base, unit: null, limit: null }), /null/)
})

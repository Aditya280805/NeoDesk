const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const ts = require('typescript')
const React = require('react')
const { renderToStaticMarkup } = require('react-dom/server')

function load(file, requires = {}) {
  const m = { exports: {} }
  const out = ts.transpileModule(fs.readFileSync(file, 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true } }).outputText
  vm.runInNewContext(out, { module: m, exports: m.exports, require: name => requires[name] ?? require(name), Date, Math, Number })
  return m.exports
}

const sessions = load('src/lib/chatSessions.ts')
const AnswerBody = load('src/components/chat/AnswerBody.tsx').default

test('history groups chats by recency and filters by title', () => {
  const now = new Date(2026, 11, 13, 15, 0).getTime()
  const at = (d, h) => new Date(2026, 11, d, h).toISOString()
  const list = [
    { id: 'a', title: 'NIFTY put/call ratio', updated_at: at(13, 10), created_at: '', turns: 1, scopes: ['chain'] },
    { id: 'b', title: 'Portfolio summary', updated_at: at(12, 9), created_at: '', turns: 2, scopes: ['portfolio'] },
    { id: 'c', title: 'Risk limits', updated_at: at(9, 9), created_at: '', turns: 1, scopes: ['risk'] },
    { id: 'd', title: 'Old backtest', updated_at: at(1, 9), created_at: '', turns: 1, scopes: ['strategy_draft'] },
  ]
  const groups = sessions.groupSessions(list, now)
  assert.equal(JSON.stringify(groups.map(g => [g.label, g.sessions.map(s => s.id)])), JSON.stringify([
    ['Today', ['a']], ['Yesterday', ['b']], ['Previous 7 days', ['c']], ['Earlier', ['d']]]))
  assert.equal(sessions.groupSessions(list, now, 'risk').map(g => g.sessions[0].id).join(), 'c')
  assert.equal(sessions.topicLabel('strategy_draft'), 'Backtest draft')
  assert.equal(sessions.topicLabel('chain'), 'Options')
})

test('reopened chats continue in the last specialist thread', () => {
  const turns = [
    { question: 'q1', scope: 'portfolio', created_at: '', reply: { scope: 'portfolio', conversation_id: 'p1' } },
    { question: 'q2', scope: 'chain', created_at: '', reply: { scope: 'chain', conversation_id: 'c1' } },
    { question: 'q3', scope: 'ranking', created_at: '', reply: { scope: 'ranking' } },
  ]
  assert.equal(JSON.stringify(sessions.lastSpecialist(turns)), JSON.stringify({ scope: 'chain', conversationId: 'c1' }))
  assert.equal(sessions.lastSpecialist([]), null)
  assert.equal(sessions.isSavedSession({ id: 'x', turns: [], state: {} }), true)
  assert.equal(sessions.isSavedSession({ id: 'x' }), false)
})

test('answers render lists, tables and emphasis as readable HTML, never raw markup', () => {
  const html = renderToStaticMarkup(React.createElement(AnswerBody, { text: [
    'Your portfolio is up **₹302** overall.',
    '',
    '### 1) Biggest holdings',
    '- RELIANCE: ₹20,555',
    '- HDFCBANK: ₹10,412',
    '',
    '| Symbol | P&L |',
    '|---|---|',
    '| INFY | +₹79 |',
    '',
    '1. First step',
    '2. Second step',
  ].join('\n') }))
  assert.match(html, /<p>Your portfolio is up <strong>₹302<\/strong> overall.<\/p>/)
  assert.match(html, /<h4 class="answer-heading">Biggest holdings<\/h4>/)
  assert.match(html, /<ul><li>RELIANCE: ₹20,555<\/li><li>HDFCBANK: ₹10,412<\/li><\/ul>/)
  assert.match(html, /<th>Symbol<\/th><th>P&amp;L<\/th>/)
  assert.match(html, /<td>INFY<\/td><td>\+₹79<\/td>/)
  assert.match(html, /<ol><li>First step<\/li><li>Second step<\/li><\/ol>/)
  assert.doesNotMatch(html, /\*\*|\|---/)
  const unsafe = renderToStaticMarkup(React.createElement(AnswerBody, { text: '<img src=x onerror=alert(1)>' }))
  assert.match(unsafe, /&lt;img/)
})

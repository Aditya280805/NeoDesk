const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const path = require('node:path')
const ts = require('typescript')

function harness(api) {
  let cursor = 0
  const state = []
  const listeners = new Map()
  let effectStarted = false
  const hooks = {
    useEffect(effect) { if (!effectStarted) { effectStarted = true; effect() } },
    useState(initial) {
      const id = cursor++
      if (!(id in state)) state[id] = initial
      return [state[id], value => { state[id] = value }]
    },
    useRef(initial) {
      const id = cursor++
      if (!(id in state)) state[id] = { current: initial }
      return state[id]
    },
  }
  const source = fs.readFileSync(path.join(__dirname, '../src/components/AnalyticsChat.tsx'), 'utf8')
  const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2020 } }).outputText
  const mod = { exports: {} }
  vm.runInNewContext(`(function(require,module,exports){${compiled}\n})`, { crypto: { randomUUID: () => 'action-fixed' }, window: {
    addEventListener: (name, fn) => listeners.set(name, fn), removeEventListener: name => listeners.delete(name),
  } })(
    name => name === 'react' ? hooks : name === '@/lib/api' ? { api, failure: error => error.message } : require(name), mod, mod.exports)
  let historicalInput = '', error = ''
  const render = () => {
    cursor = 0
    return mod.exports.HistoricalInputs({ context: { underlying: 'NIFTY', exchange: 'nse_fo', expiry: null },
      busy: false, historicalInput, setHistoricalInput: value => { historicalInput = value }, setError: value => { error = value } })
  }
  render.error = () => error
  return render
}

function nodes(tree, type) {
  const result = []
  function visit(value) {
    if (Array.isArray(value)) return value.forEach(visit)
    if (!value || typeof value !== 'object') return
    if (value.type === type) result.push(value)
    visit(value.props?.children)
  }
  visit(tree)
  return result
}
const settle = () => new Promise(resolve => setImmediate(resolve))

test('historical inputs attach evidence without adding another question or submit button', () => {
  const render = harness(async () => {})
  let tree = render()
  assert.equal(nodes(tree, 'form').length, 0)
  nodes(tree, 'textarea')[0].props.onChange({ target: { value: '{"provenance":"original"}' } })
  assert.equal(nodes(render(), 'textarea')[0].props.value, '{"provenance":"original"}')
})

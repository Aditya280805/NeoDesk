const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')
const React = require('react')
const { renderToStaticMarkup } = require('react-dom/server')

const FIXTURES_DIR = path.resolve(__dirname, '../../backend/evals/fixtures/specialist_api')
function readFixture(name) {
  return JSON.parse(fs.readFileSync(path.join(FIXTURES_DIR, name), 'utf8'))
}

const chainFixture = readFixture('chain.json')
const portfolioFixture = readFixture('portfolio.json')
const riskFixture = readFixture('risk.json')
const clarifyFixture = readFixture('clarify.json')
const scopeChangeFixture = readFixture('scope_change.json')

const deferred = () => {
  let resolve, reject
  const promise = new Promise((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

const settle = () => new Promise(resolve => setImmediate(resolve))

function createVmContext(globals = {}) {
  return vm.createContext({
    console,
    process,
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    AbortController,
    AbortSignal,
    DOMException,
    TextDecoder,
    URLSearchParams,
    crypto: require("node:crypto").webcrypto,
    Event,
    ...globals,
  })
}

function loadTs(relPath, overrides = {}, globals = {}, state = {}) {
  const srcRoot = path.join(__dirname, '../src')
  const filename = path.join(srcRoot, relPath)
  const normalized = path.relative(srcRoot, filename)
  const cache = state.cache || (state.cache = new Map())
  if (cache.has(normalized)) return cache.get(normalized).exports

  const context = state.context || (state.context = createVmContext(globals))
  const mod = { exports: {} }
  cache.set(normalized, mod)

  const source = fs.readFileSync(filename, 'utf8')
  const compiled = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2020,
      jsx: ts.JsxEmit.ReactJSX,
      esModuleInterop: true,
    },
  }).outputText
  const localRequire = name => {
    if (name in overrides) return overrides[name]
    if (name.startsWith('@/')) {
      const sub = name.slice(2)
      for (const ext of ['.ts', '.tsx']) {
        if (fs.existsSync(path.join(srcRoot, sub + ext))) {
          return loadTs(sub + ext, overrides, globals, { context, cache })
        }
      }
    }
    if (name.startsWith('./') || name.startsWith('../')) {
      const base = path.resolve(path.dirname(filename), name)
      for (const ext of ['.ts', '.tsx']) {
        if (fs.existsSync(base + ext)) {
          return loadTs(path.relative(srcRoot, base + ext), overrides, globals, { context, cache })
        }
      }
    }
    return require(name)
  }
  const fn = vm.runInContext(
    `(function(exports, require, module, __filename, __dirname) {\n${compiled}\n})`,
    context,
    { filename }
  )
  fn(mod.exports, localRequire, mod, filename, path.dirname(filename))
  return mod.exports
}

function depsChanged(prev, next) {
  if (!prev || !next) return true
  if (prev.length !== next.length) return true
  return next.some((v, i) => !Object.is(v, prev[i]))
}

function createHarness(options = {}) {
  const slots = []
  const effectRecords = []
  const events = new Map()
  const intervals = new Set()
  const requests = []
  const responseQueue = []
  let monitorWatcherCalls = []
  let cursor = 0
  let pendingEffects = []

  const hooks = {
    ...React,
    useState(initial) {
      const i = cursor++
      if (!(i in slots)) slots[i] = typeof initial === 'function' ? initial() : initial
      return [
        slots[i],
        next => {
          slots[i] = typeof next === 'function' ? next(slots[i]) : next
        },
      ]
    },
    useRef(initial) {
      const i = cursor++
      if (!(i in slots)) slots[i] = { current: initial }
      return slots[i]
    },
    useCallback(fn, deps) {
      const i = cursor++
      const rec = slots[i]
      if (!rec || depsChanged(rec.deps, deps)) {
        slots[i] = { fn, deps }
      }
      return slots[i].fn
    },
    useEffect(fn, deps) {
      const i = cursor++
      const rec = effectRecords[i]
      if (!rec || deps === undefined || depsChanged(rec.deps, deps)) {
        pendingEffects.push({ i, fn, deps, prevCleanup: rec?.cleanup })
      }
    },
  }

  const fakeWindow = {
    location: { port: '8000', protocol: 'http:', hostname: '127.0.0.1' },
    addEventListener(name, fn) {
      events.set(name, fn)
    },
    removeEventListener(name) {
      events.delete(name)
    },
    dispatchEvent(event) {
      events.get(event.type)?.(event)
    },
  }

  const fakeDoc = {
    visibilityState: 'visible',
    addEventListener() {},
    removeEventListener() {},
  }

  let contextError

  const fakeFetch = async (url, init = {}) => {
    const parsedBody = init.body ? JSON.parse(init.body) : undefined
    requests.push({ url, method: init.method || 'GET', body: parsedBody, signal: init.signal })
    const entry = responseQueue.shift()
    if (!entry) throw new contextError(`Unexpected fetch: ${init.method || 'GET'} ${url}`)
    const result = typeof entry === 'function' ? await entry({ url, method: init.method || 'GET', body: parsedBody, signal: init.signal }) : entry
    if (result instanceof Error) throw new contextError(result.message)
    if (result instanceof contextError) throw result
    const status = result.status ?? 200
    return {
      ok: status >= 200 && status < 300,
      status,
      headers: new Headers(),
      body: url.endsWith('/stream') ? new ReadableStream({ start(controller) {
        controller.enqueue(new TextEncoder().encode(`event: stage\ndata: {"stage":"model"}\n\nevent: completed\ndata: ${JSON.stringify(result.data)}\n\n`))
        controller.close()
      } }) : undefined,
      json: async () => result.data,
    }
  }

  const sharedGlobals = {
    process: { env: {} },
    window: fakeWindow,
    document: fakeDoc,
    fetch: fakeFetch,
    setInterval: (fn, ms) => {
      const id = setInterval(fn, ms)
      intervals.add(id)
      return id
    },
    clearInterval: id => {
      intervals.delete(id)
      clearInterval(id)
    },
  }

  const vmState = { context: createVmContext(sharedGlobals), cache: new Map() }
  contextError = vm.runInContext('Error', vmState.context)

  const apiMod = loadTs('lib/api.ts', {}, sharedGlobals, vmState)
  const portfolioEvidenceMod = loadTs('lib/portfolioEvidence.ts', {}, sharedGlobals, vmState)
  const portfolioRiskMod = loadTs('lib/portfolioRisk.ts', { './portfolioEvidence': portfolioEvidenceMod }, sharedGlobals, vmState)
  const PortfolioEvidence = loadTs('components/PortfolioEvidence.tsx', {
    react: React,
    '@/lib/portfolioEvidence': portfolioEvidenceMod,
  }, sharedGlobals, vmState).default
  const PortfolioRiskPanel = loadTs('components/PortfolioRiskPanel.tsx', {
    react: React,
    '@/lib/portfolioRisk': portfolioRiskMod,
  }, sharedGlobals, vmState).default

  const monitoringMod = {
    watchVisibleSnapshots(refresh, onVisibility) {
      monitorWatcherCalls.push({ active: true })
      const idx = monitorWatcherCalls.length - 1
      onVisibility?.(true)
      return () => {
        monitorWatcherCalls[idx].active = false
      }
    },
  }

  const PortfolioRiskSettings = ({ onRevision }) => {
    hooks.useEffect(() => {
      onRevision?.(0)
    }, [onRevision])
    return React.createElement('section', { 'data-testid': 'risk-settings', className: 'portfolio-risk-settings' }, 'Portfolio risk policy')
  }

  const Icon = () => null
  const Link = ({ href, children, ...props }) => React.createElement('a', { href, ...props }, children)
  const OptionsChat = loadTs('pages/options-chat.tsx', {
    react: hooks,
    'next/link': { __esModule: true, default: Link },
    'lucide-react': { __esModule: true, MessageCircle: Icon, RefreshCw: Icon, Send: Icon, ShieldCheck: Icon },
    '@/lib/api': apiMod,
    '@/lib/optionsMonitoring': options.realMonitoring
      ? loadTs('lib/optionsMonitoring.ts', {}, sharedGlobals, vmState)
      : monitoringMod,
    '@/lib/portfolioEvidence': portfolioEvidenceMod,
    '@/lib/portfolioRisk': portfolioRiskMod,
    '@/components/PortfolioEvidence': { __esModule: true, default: PortfolioEvidence },
    '@/components/PortfolioRiskPanel': { __esModule: true, default: PortfolioRiskPanel },
    '@/components/PortfolioRiskSettings': { __esModule: true, default: PortfolioRiskSettings },
  }, sharedGlobals, vmState).default

  function render() {
    cursor = 0
    pendingEffects = []
    const tree = OptionsChat()
    for (const eff of pendingEffects) {
      eff.prevCleanup?.()
      const cleanup = eff.fn()
      effectRecords[eff.i] = { deps: eff.deps, cleanup }
    }
    return tree
  }

  function unmount() {
    for (const rec of effectRecords) {
      rec?.cleanup?.()
    }
    for (const id of intervals) clearInterval(id)
    intervals.clear()
  }

  return {
    render,
    unmount,
    requests,
    monitorWatcherCalls,
    queue: (...items) => responseQueue.push(...items),
    expire: () => fakeWindow.dispatchEvent(new Event('neodesk:session-expired')),
    html: tree => renderToStaticMarkup(tree),
  }
}

function treeNodes(node) {
  if (Array.isArray(node)) return node.flatMap(treeNodes)
  if (!node || typeof node !== 'object') return []
  return [node, ...treeNodes(node.props?.children)]
}

function textOf(node) {
  if (Array.isArray(node)) return node.map(textOf).join('')
  if (node == null || typeof node === 'boolean') return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  return textOf(node.props?.children)
}

function findScopeSelect(tree) {
  return treeNodes(tree).find(n => n.type === 'select' && n.props['aria-label'] === 'Chat scope')
}

function findInputByLabel(tree, labelPrefix) {
  const label = treeNodes(tree).find(n => n.type === 'label' && textOf(n).startsWith(labelPrefix))
  if (!label) return undefined
  return treeNodes(label).find(n => n.type === 'input' || n.type === 'select')
}

function findTextarea(tree) {
  return treeNodes(tree).find(n => n.type === 'textarea')
}

function findForm(tree) {
  return treeNodes(tree).find(n => n.type === 'form' && treeNodes(n).some(c => c.type === 'textarea'))
}

function findButton(tree, label) {
  return treeNodes(tree).find(n => n.type === 'button' && (textOf(n) === label || n.props['aria-label'] === label))
}

function findMonitoringCheckbox(tree) {
  return treeNodes(tree).find(n => n.type === 'input' && n.props.type === 'checkbox')
}

const readyStatus = () => ({
  status: 200,
  data: {
    configured: true,
    model_configured: true,
    mcp_ready: true,
    enabled: true,
    provider: 'openai',
    api_key_env: 'OPENAI_API_KEY',
    setup_error: null,
    model: 'gpt-4.1-mini',
    read_only: true,
  },
})

test('Auto-select routes chain, portfolio, and risk in one request each and activates concrete refresh only after routing', async () => {
  for (const [scopeName, fixture, expectedPattern, forbiddenPattern] of [
    ['chain', chainFixture, /Kotak snapshot · NIFTY · 26Nov2026/, /portfolio-evidence|portfolio-risk/],
    ['portfolio', portfolioFixture, /portfolio-evidence/, /portfolio-risk|Risk assessment/],
    ['risk', riskFixture, /portfolio-risk/, /portfolio-evidence|Portfolio summaries/],
  ]) {
    const h = createHarness()
    try {
      h.queue(readyStatus())
      h.render()
      await settle()

      let tree = h.render()
      assert.equal(findScopeSelect(tree), undefined)
      tree = h.render()

      // Before concrete scope exists, snapshot refresh and periodic monitoring are disabled.
      assert.equal(findButton(tree, 'Refresh snapshot').props.disabled, true)
      assert.equal(findMonitoringCheckbox(tree).props.disabled, true)

      findTextarea(tree).props.onChange({ target: { value: fixture.request.message } })
      tree = h.render()

      h.queue({
        status: 200,
        data: { scope: scopeName, ...fixture.response },
      })
      await findForm(tree).props.onSubmit({ preventDefault() {} })
      await settle()

      const unifiedCalls = h.requests.filter(r => r.url === '/api/options-agent/unified-chat/stream')
      assert.equal(unifiedCalls.length, 1)
      assert.equal(unifiedCalls[0].body.message, fixture.request.message)

      tree = h.render()
      const html = h.html(tree)
      assert.match(html, new RegExp(fixture.response.agent_id))
      assert.match(html, new RegExp(`data-scope="${scopeName}"`, 'i'))
      assert.match(html, expectedPattern)
      assert.doesNotMatch(html, forbiddenPattern)

      // Once routed to a concrete scope, snapshot refresh & monitoring are enabled.
      assert.equal(findButton(tree, 'Refresh snapshot').props.disabled, false)
      assert.equal(findMonitoringCheckbox(tree).props.disabled, false)
    } finally {
      h.unmount()
    }
  }
})

test('Auto-select clarify renders text only, creates no specialist conversation, and keeps refresh disabled', async () => {
  const h = createHarness()
  try {
    h.queue(readyStatus())
    h.render()
    await settle()

    let tree = h.render()
    assert.equal(findScopeSelect(tree), undefined)
    tree = h.render()
    findTextarea(tree).props.onChange({ target: { value: clarifyFixture.request.message } })
    tree = h.render()

    h.queue({ status: clarifyFixture.status_code, data: clarifyFixture.response })
    await findForm(tree).props.onSubmit({ preventDefault() {} })
    await settle()

    tree = h.render()
    const html = h.html(tree)
    assert.match(html, new RegExp(clarifyFixture.response.answer.slice(0, 35)))
    assert.match(html, /master_router/)
    assert.match(html, /data-scope="clarify"/i)
    assert.doesNotMatch(html, /options-evidence/)
    assert.doesNotMatch(html, /portfolio-evidence/)
    assert.doesNotMatch(html, /portfolio-risk/)
    assert.doesNotMatch(html, /Kotak snapshot/)
    assert.doesNotMatch(html, /Cited evidence/)
    assert.equal(findButton(tree, 'Refresh snapshot').props.disabled, true)
    assert.equal(findMonitoringCheckbox(tree).props.disabled, true)

    // Follow-up after clarify must not send any conversation_id.
    findTextarea(tree).props.onChange({ target: { value: portfolioFixture.request.message } })
    tree = h.render()
    h.queue({ status: 200, data: { scope: 'portfolio', ...portfolioFixture.response } })
    await findForm(tree).props.onSubmit({ preventDefault() {} })
    await settle()

    const unifiedCalls = h.requests.filter(r => r.url === '/api/options-agent/unified-chat/stream')
    assert.equal(unifiedCalls.length, 2)
    assert.equal(unifiedCalls[1].body.conversation_id ?? null, null)
  } finally {
    h.unmount()
  }
})

test('HTTP 409 conversation_scope_changed preserves draft, retains conversation until New chat confirmation, and never auto-resubmits', async () => {
  const h = createHarness()
  try {
    h.queue(readyStatus())
    h.render()
    await settle()

    let tree = h.render()
    assert.equal(findScopeSelect(tree), undefined)
    tree = h.render()
    findTextarea(tree).props.onChange({ target: { value: chainFixture.request.message } })
    tree = h.render()

    const initialCid = scopeChangeFixture.request.conversation_id
    h.queue({
      status: 200,
      data: { scope: 'chain', ...chainFixture.response, conversation_id: initialCid },
    })
    await findForm(tree).props.onSubmit({ preventDefault() {} })
    await settle()

    // Now send scope-changing follow-up.
    tree = h.render()
    findTextarea(tree).props.onChange({ target: { value: scopeChangeFixture.request.message } })
    tree = h.render()

    h.queue({
      status: scopeChangeFixture.status_code,
      data: scopeChangeFixture.response,
    })
    await findForm(tree).props.onSubmit({ preventDefault() {} })
    await settle()

    tree = h.render()
    const requestsBeforeConfirm = h.requests.length
    assert.equal(requestsBeforeConfirm, 3) // status + turn 1 + 409 turn 2 (NO automatic retry)

    // Draft preserved in textarea, prior turn retained until user confirms New chat.
    assert.equal(findTextarea(tree).props.value, scopeChangeFixture.request.message)
    const alert = treeNodes(tree).find(n => n.props?.role === 'alert')
    assert.ok(alert, 'Expected scope-change alert')
    assert.match(textOf(alert), new RegExp(scopeChangeFixture.response.detail.message))
    assert.match(h.html(tree), new RegExp(chainFixture.response.answer.slice(0, 30)))

    const newChatInAlert = findButton(alert, 'New chat')
    assert.ok(newChatInAlert, 'Expected New chat action button inside scope-change alert')
    newChatInAlert.props.onClick()
    await settle()

    // Still no auto-resubmission!
    assert.equal(h.requests.length, requestsBeforeConfirm)

    tree = h.render()
    // Incompatible conversation state cleared, draft preserved.
    assert.equal(findTextarea(tree).props.value, scopeChangeFixture.request.message)
    assert.doesNotMatch(h.html(tree), new RegExp(chainFixture.response.answer.slice(0, 30)))
    assert.equal(findMonitoringCheckbox(tree).props.disabled, true)

    // Manual resubmission now creates a fresh conversation without old conversation_id.
    h.queue({ status: 200, data: { scope: 'risk', ...riskFixture.response } })
    await findForm(tree).props.onSubmit({ preventDefault() {} })
    await settle()

    const lastCall = h.requests.at(-1)
    assert.equal(lastCall.url, '/api/options-agent/unified-chat/stream')
    assert.equal(lastCall.body.conversation_id ?? null, null)
    assert.equal(lastCall.body.message, scopeChangeFixture.request.message)
  } finally {
    h.unmount()
  }
})

test('Auto-select rejects invalid or incomplete specialist payloads safely without partial evidence', async () => {
  const h = createHarness()
  try {
    h.queue(readyStatus())
    h.render()
    await settle()

    let tree = h.render()
    assert.equal(findScopeSelect(tree), undefined)
    tree = h.render()
    findTextarea(tree).props.onChange({ target: { value: 'Check risk' } })
    tree = h.render()

    h.queue({
      status: 200,
      data: { scope: 'risk', agent_id: 'portfolio_risk', answer: 'Missing risk report', conversation_id: 'cid-bad' },
    })
    await findForm(tree).props.onSubmit({ preventDefault() {} })
    await settle()

    tree = h.render()
    const html = h.html(tree)
    const alert = treeNodes(tree).find(n => n.props?.role === 'alert')
    assert.ok(alert)
    assert.equal(textOf(alert), 'Portfolio risk response is missing required risk report evidence.')
    assert.doesNotMatch(html, /Missing risk report/)
    assert.doesNotMatch(html, /portfolio-risk/)
    assert.equal(findMonitoringCheckbox(tree).props.disabled, true)
  } finally {
    h.unmount()
  }
})

test('follow-up sends conversation_id and monitoring watcher stops on mode switch or New chat', async () => {
  const h = createHarness()
  try {
    h.queue(readyStatus())
    h.render()
    await settle()

    let tree = h.render()
    assert.equal(findScopeSelect(tree), undefined)
    tree = h.render()
    findTextarea(tree).props.onChange({ target: { value: portfolioFixture.request.message } })
    tree = h.render()

    h.queue({ status: 200, data: { scope: 'portfolio', ...portfolioFixture.response } })
    await findForm(tree).props.onSubmit({ preventDefault() {} })
    await settle()

    tree = h.render()
    h.queue({ status: 200, data: portfolioFixture.response.portfolio_snapshot })
    findMonitoringCheckbox(tree).props.onChange({ target: { checked: true } })
    await settle()
    h.render()
    assert.equal(h.monitorWatcherCalls.length, 1)
    assert.equal(h.monitorWatcherCalls[0].active, true)

    findTextarea(h.render()).props.onChange({ target: { value: 'Follow-up on positions' } })
    tree = h.render()
    h.queue({ status: 200, data: { scope: 'portfolio', ...portfolioFixture.response } })
    await findForm(tree).props.onSubmit({ preventDefault() {} })
    await settle()

    const chatCalls = h.requests.filter(r => r.url === '/api/options-agent/unified-chat/stream')
    assert.equal(chatCalls.length, 2)
    assert.equal(chatCalls[0].body.conversation_id, undefined)
    assert.equal(chatCalls[1].body.conversation_id, portfolioFixture.response.conversation_id)

    findButton(h.render(), 'New chat').props.onClick()
    await settle()
    h.render()
    assert.equal(h.monitorWatcherCalls[0].active, false)
    assert.equal(findMonitoringCheckbox(h.render()).props.disabled, true)
  } finally {
    h.unmount()
  }
})

test('Auto follow-up clarify retains active conversation_id and rejects spurious conversation_id on initial clarify', async () => {
  const h = createHarness()
  try {
    h.queue(readyStatus())
    h.render()
    await settle()

    // Part A: establish an Auto portfolio conversation, then receive a follow-up clarify.
    let tree = h.render()
    assert.equal(findScopeSelect(tree), undefined)
    tree = h.render()
    findTextarea(tree).props.onChange({ target: { value: portfolioFixture.request.message } })
    tree = h.render()

    h.queue({ status: 200, data: { scope: 'portfolio', ...portfolioFixture.response } })
    await findForm(tree).props.onSubmit({ preventDefault() {} })
    await settle()

    // Follow-up triggers clarify; backend echoes the existing conversation_id.
    tree = h.render()
    findTextarea(tree).props.onChange({ target: { value: 'And what about both?' } })
    tree = h.render()
    const followUpClarify = {
      ...clarifyFixture.response,
      conversation_id: portfolioFixture.response.conversation_id,
    }
    h.queue({ status: 200, data: followUpClarify })
    await findForm(tree).props.onSubmit({ preventDefault() {} })
    await settle()

    // Prior portfolio evidence remains, and the clarify turn did not add new evidence.
    tree = h.render()
    assert.match(h.html(tree), /portfolio-evidence/)

    // Turn 3 must STILL send the original conversation_id (not null/undefined).
    findTextarea(tree).props.onChange({ target: { value: 'Specifically my holdings please' } })
    tree = h.render()
    h.queue({ status: 200, data: { scope: 'portfolio', ...portfolioFixture.response } })
    await findForm(tree).props.onSubmit({ preventDefault() {} })
    await settle()

    const unifiedCalls = h.requests.filter(r => r.url === '/api/options-agent/unified-chat/stream')
    assert.equal(unifiedCalls.length, 3)
    assert.equal(unifiedCalls[1].body.conversation_id, portfolioFixture.response.conversation_id)
    assert.equal(unifiedCalls[2].body.conversation_id, portfolioFixture.response.conversation_id)

    // Part B: fresh clarify after New chat must reject a non-null conversation_id from a misbehaving server.
    findButton(h.render(), 'New chat').props.onClick()
    await settle()
    tree = h.render()
    findTextarea(tree).props.onChange({ target: { value: 'Help?' } })
    tree = h.render()
    h.queue({
      status: 200,
      data: { ...clarifyFixture.response, conversation_id: 'cid-should-not-exist-on-fresh-clarify' },
    })
    await findForm(tree).props.onSubmit({ preventDefault() {} })
    await settle()

    const treeAfterBadClarify = h.render()
    const html = h.html(treeAfterBadClarify)
    const alert = treeNodes(treeAfterBadClarify).find(n => n.props?.role === 'alert')
    assert.ok(alert)
    assert.equal(textOf(alert), 'Initial clarification response must not create a specialist conversation.')
    assert.doesNotMatch(html, /Please ask separately/)
  } finally {
    h.unmount()
  }
})

test('validateReply rejects mismatched agent_id, non-read-only replies, blank answers, mid-conversation scope flips, and partial/leaky evidence', async () => {
  const cases = [
    {
      name: 'clarify response leaking specialist evidence references',
      mode: 'auto',
      payload: {
        ...clarifyFixture.response,
        evidence_ids: [portfolioFixture.response.portfolio_snapshot.evidence_id],
        risk_report: riskFixture.response.risk_snapshot.risk_report,
      },
      expectedMessage: 'Clarification response must not include specialist evidence.',
    },
    {
      name: 'wrong agent_id in explicit chain mode',
      mode: 'chain',
      payload: { ...chainFixture.response, agent_id: 'portfolio_analysis' },
      expectedMessage: 'Unexpected specialist agent returned by server.',
    },
    {
      name: 'read_only false in explicit chain mode',
      mode: 'chain',
      payload: { ...chainFixture.response, read_only: false },
      expectedMessage: 'Unexpected response format from options agent.',
    },
    {
      name: 'whitespace-only answer in explicit chain mode',
      mode: 'chain',
      payload: { ...chainFixture.response, answer: '   \n\t  ' },
      expectedMessage: 'Unexpected response format from options agent.',
    },
    {
      name: 'portfolio_snapshot missing summary and limitations',
      mode: 'portfolio',
      payload: {
        ...portfolioFixture.response,
        portfolio_snapshot: {
          ...portfolioFixture.response.portfolio_snapshot,
          summary: undefined,
          limitations: undefined,
        },
      },
      expectedMessage: 'Portfolio analysis response is missing or mixed with invalid evidence.',
    },
    {
      name: 'portfolio response leaking risk_report',
      mode: 'portfolio',
      payload: {
        ...portfolioFixture.response,
        risk_report: riskFixture.response.risk_snapshot.risk_report,
      },
      expectedMessage: 'Portfolio analysis response is missing or mixed with invalid evidence.',
    },
    {
      name: 'portfolio response leaking risk_snapshot',
      mode: 'portfolio',
      payload: {
        ...portfolioFixture.response,
        risk_snapshot: riskFixture.response.risk_snapshot,
      },
      expectedMessage: 'Portfolio analysis response is missing or mixed with invalid evidence.',
    },
    {
      name: 'portfolio_snapshot leaking risk_inputs',
      mode: 'portfolio',
      payload: {
        ...portfolioFixture.response,
        portfolio_snapshot: {
          ...portfolioFixture.response.portfolio_snapshot,
          risk_inputs: { margin_used: '100' },
        },
      },
      expectedMessage: 'Portfolio analysis response is missing or mixed with invalid evidence.',
    },
    {
      name: 'risk_snapshot missing coverage/findings/observation_times (render crash guard)',
      mode: 'risk',
      payload: {
        ...riskFixture.response,
        risk_snapshot: {
          evidence_id: riskFixture.response.risk_snapshot.evidence_id,
          risk_report: { report_id: 'r-partial', evaluated_at: '2026-11-11T10:34:12Z', summary: 'pass' },
        },
      },
      expectedMessage: 'Portfolio risk response is missing required risk report evidence.',
    },
    {
      name: 'risk_snapshot finding has invalid code and outcome types',
      mode: 'risk',
      payload: {
        ...riskFixture.response,
        risk_snapshot: {
          ...riskFixture.response.risk_snapshot,
          risk_report: {
            ...riskFixture.response.risk_snapshot.risk_report,
            findings: riskFixture.response.risk_snapshot.risk_report.findings.map((finding, index) =>
              index === 0 ? { ...finding, code: 123, outcome: null } : finding
            ),
          },
        },
      },
      expectedMessage: 'Portfolio risk response is missing required risk report evidence.',
    },
    {
      name: 'risk response leaking top-level portfolio_snapshot',
      mode: 'risk',
      payload: {
        ...riskFixture.response,
        portfolio_snapshot: portfolioFixture.response.portfolio_snapshot,
      },
      expectedMessage: 'Portfolio risk response is missing required risk report evidence.',
    },
    ...['holdings', 'positions', 'funds', 'orders', 'sections'].map(field => ({
      name: `risk_snapshot leaking ${field}`,
      mode: 'risk',
      payload: {
        ...riskFixture.response,
        risk_snapshot: {
          ...riskFixture.response.risk_snapshot,
          [field]: field === 'sections' ? portfolioFixture.response.portfolio_snapshot.sections : [],
        },
      },
      expectedMessage: 'Portfolio risk response is missing required risk report evidence.',
    })),
  ]

  for (const tc of cases) {
    const h = createHarness()
    try {
      h.queue(readyStatus())
      h.render()
      await settle()

      let tree = h.render()
      assert.equal(findScopeSelect(tree), undefined)
      tree = h.render()
      findTextarea(tree).props.onChange({ target: { value: 'Run check' } })
      tree = h.render()

      h.queue({ status: 200, data: {scope: tc.mode, ...tc.payload} })
      await findForm(tree).props.onSubmit({ preventDefault() {} })
      await settle()

      // Must render cleanly with exact validateReply error message (not generic fallback) and omit broken evidence.
      const treeAfterError = h.render()
      const html = h.html(treeAfterError)
      const alert = treeNodes(treeAfterError).find(n => n.props?.role === 'alert')
      assert.ok(alert, `${tc.name}: expected validation error alert`)
      assert.equal(textOf(alert), tc.expectedMessage, `${tc.name}: expected exact validateReply error message`)
      assert.notEqual(textOf(alert), 'Request failed. Please try again.')
      assert.doesNotMatch(html, /class="portfolio-risk"|Portfolio risk assessment/, `${tc.name}: risk panel must not render`)
      assert.doesNotMatch(html, /portfolio-evidence/, `${tc.name}: portfolio panel must not render`)
    } finally {
      h.unmount()
    }
  }

  // Reusing another specialist's conversation ID in Auto mode without HTTP 409 must be rejected cleanly.
  const h = createHarness()
  try {
    h.queue(readyStatus())
    h.render()
    await settle()

    let tree = h.render()
    assert.equal(findScopeSelect(tree), undefined)
    tree = h.render()
    findTextarea(tree).props.onChange({ target: { value: portfolioFixture.request.message } })
    tree = h.render()
    h.queue({ status: 200, data: { scope: 'portfolio', ...portfolioFixture.response } })
    await findForm(tree).props.onSubmit({ preventDefault() {} })
    await settle()

    tree = h.render()
    findTextarea(tree).props.onChange({ target: { value: 'Switch silently' } })
    tree = h.render()
    h.queue({
      status: 200,
      data: {
        scope: 'risk',
        ...riskFixture.response,
        conversation_id: portfolioFixture.response.conversation_id,
      },
    })
    await findForm(tree).props.onSubmit({ preventDefault() {} })
    await settle()

    const treeAfterFlip = h.render()
    const html = h.html(treeAfterFlip)
    const alert = treeNodes(treeAfterFlip).find(n => n.props?.role === 'alert')
    assert.ok(alert)
    assert.equal(textOf(alert), 'Conversation scope changed unexpectedly. Start a new chat.')
    assert.doesNotMatch(html, /portfolio-risk/)
  } finally {
    h.unmount()
  }
})

test('error alert does not wrap message in <p> so .error contrast is preserved', async () => {
  const h = createHarness()
  try {
    h.queue(readyStatus())
    h.render()
    await settle()

    let tree = h.render()
    assert.equal(findScopeSelect(tree), undefined)
    tree = h.render()
    findTextarea(tree).props.onChange({ target: { value: chainFixture.request.message } })
    tree = h.render()
    h.queue({
      status: 200,
      data: { scope: 'chain', ...chainFixture.response, conversation_id: scopeChangeFixture.request.conversation_id },
    })
    await findForm(tree).props.onSubmit({ preventDefault() {} })
    await settle()

    tree = h.render()
    findTextarea(tree).props.onChange({ target: { value: scopeChangeFixture.request.message } })
    tree = h.render()
    h.queue({ status: scopeChangeFixture.status_code, data: scopeChangeFixture.response })
    await findForm(tree).props.onSubmit({ preventDefault() {} })
    await settle()

    tree = h.render()
    const alert = treeNodes(tree).find(n => n.props?.role === 'alert')
    assert.ok(alert)
    assert.equal(treeNodes(alert).some(n => n.type === 'p'), false)
    assert.match(textOf(alert), new RegExp(scopeChangeFixture.response.detail.message))
    assert.ok(findButton(alert, 'New chat'))

    // Non-409 ApiError (e.g. HTTP 503 string detail) must also render exact message in non-<p> container.
    findButton(alert, 'New chat').props.onClick()
    await settle()
    tree = h.render()
    findTextarea(tree).props.onChange({ target: { value: 'Trigger 503 error' } })
    tree = h.render()
    h.queue({ status: 503, data: { detail: 'Broker gateway unavailable right now.' } })
    await findForm(tree).props.onSubmit({ preventDefault() {} })
    await settle()

    tree = h.render()
    const apiErrAlert = treeNodes(tree).find(n => n.props?.role === 'alert')
    assert.ok(apiErrAlert)
    assert.equal(treeNodes(apiErrAlert).some(n => n.type === 'p'), false)
    assert.equal(textOf(apiErrAlert), 'Broker gateway unavailable right now.')
  } finally {
    h.unmount()
  }
})

test('snapshotError renders exact ApiError and refresh validation messages in a non-<p> alert container while retaining prior snapshot', async () => {
  const h = createHarness()
  try {
    h.queue(readyStatus())
    h.render()
    await settle()

    // Initial portfolio refresh fails with HTTP 503 ApiError.
    let tree = h.render()
    await sendTurn(h, 'portfolio', portfolioFixture.response)
    tree = h.render()
    h.queue({ status: 503, data: { detail: 'Portfolio refresh timed out at broker.' } })
    await findButton(tree, 'Refresh snapshot').props.onClick()
    await settle()

    tree = h.render()
    let snapAlert = treeNodes(tree).find(n => n.props?.role === 'alert')
    assert.ok(snapAlert, 'Expected snapshotError alert')
    assert.notEqual(snapAlert.type, 'p')
    assert.equal(treeNodes(snapAlert).some(n => n.type === 'p'), false)
    assert.match(snapAlert.props.className || '', /\berror\b/)
    assert.match(snapAlert.props.className || '', /\boptions-chat-error\b/)
    assert.equal(textOf(snapAlert), 'Portfolio refresh timed out at broker. The previous snapshot is retained below.')

    // Succeed once, enable monitoring, then fail next refresh -> retains previous snapshot & appends notice.
    h.queue({ status: 200, data: portfolioFixture.response.portfolio_snapshot })
    await findButton(tree, 'Refresh snapshot').props.onClick()
    await settle()
    tree = h.render()
    assert.match(h.html(tree), /portfolio-evidence/)

    h.queue({ status: 503, data: { detail: 'Temporary upstream outage.' } })
    findMonitoringCheckbox(tree).props.onChange({ target: { checked: true } })
    await settle()

    tree = h.render()
    snapAlert = treeNodes(tree).find(n => n.props?.role === 'alert')
    assert.ok(snapAlert)
    assert.notEqual(snapAlert.type, 'p')
    assert.equal(treeNodes(snapAlert).some(n => n.type === 'p'), false)
    assert.equal(textOf(snapAlert), 'Temporary upstream outage. The previous snapshot is retained below.')
    assert.match(h.html(tree), /portfolio-evidence/)
    assert.equal(findMonitoringCheckbox(tree).props.checked, false)

    // Incomplete refresh payload in risk mode must surface exact Error message (not generic fallback).
    await sendTurn(h, 'risk', riskFixture.response)
    tree = h.render()
    h.queue({ status: 200, data: { evidence_id: riskFixture.response.risk_snapshot.evidence_id } })
    await findButton(tree, 'Refresh snapshot').props.onClick()
    await settle()

    tree = h.render()
    snapAlert = treeNodes(tree).find(n => n.props?.role === 'alert')
    assert.ok(snapAlert)
    assert.notEqual(snapAlert.type, 'p')
    assert.equal(treeNodes(snapAlert).some(n => n.type === 'p'), false)
    assert.equal(textOf(snapAlert), 'Portfolio risk snapshot is missing risk report evidence. The previous snapshot is retained below.')

    // Incomplete chain refresh payload must be rejected before it reaches the renderer.
    await sendTurn(h, 'chain', chainFixture.response)
    tree = h.render()
    h.queue({ status: 200, data: { rows: [], underlying: 'NIFTY' } })
    await findButton(tree, 'Refresh snapshot').props.onClick()
    await settle()

    tree = h.render()
    snapAlert = treeNodes(tree).find(n => n.props?.role === 'alert')
    assert.ok(snapAlert)
    assert.equal(textOf(snapAlert), 'Options chain snapshot evidence is incomplete. The previous snapshot is retained below.')
  } finally {
    h.unmount()
  }
})


test('agent stream handles split Unicode and rejects EOF without completion', async () => {
  async function run(frames) {
    const bytes = new TextEncoder().encode(frames)
    const { agentStream } = loadTs('lib/agentStream.ts', {}, {
      TextDecoder,
    URLSearchParams,
    crypto: require("node:crypto").webcrypto, window: { location: { port: '8000' } },
      fetch: async () => new Response(new ReadableStream({ start(controller) {
        for (const byte of bytes) controller.enqueue(new Uint8Array([byte]))
        controller.close()
      } }), { status: 200 }),
    })
    return agentStream('/options-agent/chat', {}, new AbortController().signal, () => {})
  }
  const result = await run('event: completed\ndata: {"answer":"₹ validated"}\n\n')
  assert.equal(result.answer, '₹ validated')
  await assert.rejects(run('event: delta\ndata: {"content":"partial"}\n\n'), /before the answer was validated/)
})

async function sendTurn(h, scope, response, message = 'Analyze this') {
  findTextarea(h.render()).props.onChange({ target: { value: message } })
  h.queue({ status: 200, data: { scope, ...response } })
  await findForm(h.render()).props.onSubmit({ preventDefault() {} })
  await settle()
}

test('one composer retains options, portfolio, risk and rankings in the transcript', async () => {
  const h = createHarness()
  try {
    h.queue(readyStatus())
    h.render()
    await settle()
    assert.equal(treeNodes(h.render()).filter(n => n.type === 'form').length, 1)
    for (const [scope, fixture] of [['chain', chainFixture], ['portfolio', portfolioFixture], ['risk', riskFixture]]) {
      await sendTurn(h, scope, fixture.response, fixture.request.message)
    }
    await sendTurn(h, 'ranking', { agent_id: 'options_trading_analysis', answer: 'Saved yield ranking', read_only: true })
    const html = h.html(h.render())
    assert.match(html, /Saved yield ranking/)
    assert.match(html, /Portfolio Evidence/)
    assert.match(html, /Deterministic Risk Audit/)
    assert.match(html, /Kotak snapshot/)
    const last = h.requests.at(-1)
    assert.equal(last.body.workspace_chat, true)
    assert.equal(last.body.specialist_threads.portfolio, portfolioFixture.response.conversation_id)
    assert.equal(last.body.specialist_threads.risk, riskFixture.response.conversation_id)
  } finally { h.unmount() }
})


test('NSE archive evidence labels the observation date and uses closing prices', async () => {
  const h = createHarness()
  try {
    h.queue(readyStatus())
    h.render()
    await settle()
    const saved = chainFixture.response.snapshot
    await sendTurn(h, 'chain', { ...chainFixture.response, snapshot: {
      ...saved, source: 'nse_eod', session_date: '2026-11-10',
      rows: saved.rows.map(row => ({ ...row, ltp: null, close_price: 187.31 })),
    } })
    const html = h.html(h.render())
    assert.match(html, /NSE closing snapshot/)
    assert.match(html, /Historical close.*2026-11-10/)
    assert.match(html, /Call close/)
    assert.match(html, /187[.]31/)
    assert.doesNotMatch(html, /exchange freshness unverified|KOTAK REST|Call LTP/i)
  } finally {
    h.unmount()
  }
})

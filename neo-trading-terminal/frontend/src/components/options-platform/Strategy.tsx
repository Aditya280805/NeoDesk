import { SetStateAction, useCallback, useEffect, useState } from 'react'
import { integer, moneyText, object, rows, text } from '@/lib/optionsPlatform'
import { ActionForm, choices, Evidence, Fields, InputFields } from './Forms'
import { useWorkspace } from './Workspace'

const marketStates: Record<string, string> = {
  live: 'Live', partial: 'Partial coverage', stale: 'Stale',
  market_closed: 'Market closed', sample: 'Sample data', unavailable: 'Unavailable',
}
const quoteSources: Record<string, string> = { stream: 'Kotak stream', rest: 'Kotak REST', sample: 'Sample' }

function marketTime(value: unknown) {
  const time = Date.parse(String(value))
  return Number.isFinite(time) ? new Intl.DateTimeFormat('en-IN', {
    dateStyle: 'medium', timeStyle: 'medium', timeZone: 'Asia/Kolkata',
  }).format(time) + ' IST' : 'Unavailable'
}

export const costKeys = ['opening_fees_inr', 'expiry_fees_inr', 'stock_slippage_per_unit', 'call_slippage_per_unit', 'put_slippage_per_unit']
export const costs = (v: Fields) => Object.fromEntries(costKeys.map(k => [k, moneyText(v[k] ?? '', true)]))
export default function Strategy({ visible, drilldown, storedEnabled = true }: {
  visible: boolean; drilldown?: { run: string; opportunity: string }; storedEnabled?: boolean
}) {
  const { request, cancel, busy, selectReport } = useWorkspace()
  const [ignoreDrilldown, setIgnoreDrilldown] = useState(false)
  const [market, setMarket] = useState<{ key: string; value: unknown }>()
  const [report, setReport] = useState<unknown>(), [saved, setSaved] = useState<unknown>()
  const [browse, setBrowse] = useState<{ key: string; value: unknown }>()
  const [portfolio, setPortfolio] = useState<unknown>(), [localError, setLocalError] = useState('')
  const [context, setContextValues] = useState<Fields>({ underlying: 'NIFTY', expiry: '', exchange: 'nse_fo' })
  const [v, setValues] = useState<Fields>({ mode: 'hypothetical', kind: 'covered_call', quantity: '', quote_max_age_seconds: '120', name: '' })
  const underlying = context.underlying.trim().toUpperCase()
  const expiry = context.expiry
  const contextKey = JSON.stringify([underlying, expiry])
  const evidence = object(market?.key === contextKey ? market.value : undefined)
  const contracts = rows(evidence.contracts)
  const selectedExpiry = String(contracts.find(contract => contract.kind === 'call' || contract.kind === 'put')?.expiry ?? '')
  const browseKey = JSON.stringify([underlying, selectedExpiry])
  const latest = object(browse?.key === browseKey ? browse.value : undefined)
  const setContext = (next: Fields) => {
    if (next.underlying.trim().toUpperCase() === underlying && next.expiry === expiry && next.exchange === context.exchange) {
      setContextValues(next)
      return
    }
    setIgnoreDrilldown(true)
    cancel('ranking-evidence'); cancel('stored-evidence'); cancel('browsing-chain'); cancel('/analyses'); cancel('/baselines')
    setContextValues(next.underlying.trim().toUpperCase() !== underlying ? { ...next, expiry: '' } : next)
    setMarket(undefined); setBrowse(undefined); setReport(undefined); setSaved(undefined)
    setValues(previous => ({ ...previous, stock_contract_id: '', call_contract_id: '', put_contract_id: '', holding_row_id: '' }))
  }
  const setV = (next: SetStateAction<Fields>) => { cancel('/analyses'); cancel('/baselines'); setValues(previous => { const result = typeof next === 'function' ? next(previous) : next; return result.mode !== previous.mode ? { ...result, stock_contract_id: '', call_contract_id: '', put_contract_id: '', holding_row_id: '' } : result }) }
  const loadEvidence = useCallback(async (symbol: string, selected: string, key: string) => {
    const data = await request('/market/evidence', 'POST', { underlying: symbol, expiry: selected || null }, 'stored-evidence')
    if (data !== undefined) {
      setMarket({ key, value: data })
      setReport(undefined); setSaved(undefined)
    }
  }, [request])

  const pinned = Boolean(evidence.evidence_id)
  const useDrilldown = Boolean(drilldown && !ignoreDrilldown)
  useEffect(() => {
    if (!storedEnabled || useDrilldown || !visible || !underlying || pinned || (expiry && !/^\d{4}-\d{2}-\d{2}$/.test(expiry))) return
    const timer = setTimeout(() => void loadEvidence(underlying, expiry, contextKey), 350)
    return () => { clearTimeout(timer); cancel('stored-evidence') }
  }, [cancel, contextKey, expiry, loadEvidence, pinned, storedEnabled, underlying, useDrilldown, visible])

  useEffect(() => {
    if (!storedEnabled || !visible) return
    const query = new URLSearchParams({ underlying, expiry: selectedExpiry })
    const path = selectedExpiry ? `/market/chain?${query}` : '/market/status'
    let running = false
    let stopped = false
    let lastRead = 0
    let pending: ReturnType<typeof setTimeout> | undefined
    async function refresh() {
      if (running) return
      running = true
      lastRead = Date.now()
      try {
        const data = await request(path, 'GET', undefined, 'browsing-chain')
        if (!stopped) setBrowse(previous => {
          if (data !== undefined) return { key: browseKey, value: data }
          const last = object(previous?.key === browseKey ? previous.value : undefined)
          return { key: browseKey, value: { ...last, state: 'unavailable',
            coverage: { ...object(last.coverage), fresh: 0 } } }
        })
      } finally { running = false }
    }
    const initial = setTimeout(() => void refresh(), 0)
    // Coalesce quote bursts, while a quiet or missed event still yields a REST refresh.
    const onRefresh = () => {
      if (pending !== undefined) return
      pending = setTimeout(() => {
        pending = undefined
        if (running) onRefresh()
        else void refresh()
      }, 1_000)
    }
    window.addEventListener('neodesk:fno-refresh', onRefresh)
    const interval = setInterval(() => {
      if (Date.now() - lastRead >= 15_000) void refresh()
    }, 15_000)
    return () => {
      stopped = true
      clearTimeout(initial); clearTimeout(pending); clearInterval(interval)
      window.removeEventListener('neodesk:fno-refresh', onRefresh)
      cancel('browsing-chain')
    }
  }, [browseKey, cancel, request, selectedExpiry, storedEnabled, underlying, visible])

  useEffect(() => {
    if (!storedEnabled || !visible || !useDrilldown || pinned || !drilldown) return
    const { run, opportunity } = drilldown
    const timer = setTimeout(async () => {
      const data = object(await request(`/strategies/covered_call/runs/${run}/opportunities/${opportunity}/evidence`,
        'POST', undefined, 'ranking-evidence'))
      const snapshot = object(data.evidence)
      if (!snapshot.evidence_id) return
      const next = { underlying: String(data.underlying), expiry: String(data.expiry) }
      const legs = rows(snapshot.contracts)
      setContextValues(next)
      setMarket({ key: JSON.stringify([next.underlying, next.expiry]), value: snapshot })
      setValues(previous => ({ ...previous, quantity: String(data.quantity),
        stock_contract_id: String(legs.find(leg => leg.kind === 'equity')?.instrument_id ?? ''),
        call_contract_id: String(legs.find(leg => leg.kind === 'call')?.instrument_id ?? '') }))
    }, 0)
    return () => { clearTimeout(timer); cancel('ranking-evidence') }
  }, [cancel, drilldown, pinned, request, storedEnabled, useDrilldown, visible])

  const newer = Date.parse(String(latest.latest_quote_at)) > Date.parse(String(evidence.observed_at))
  const contractChoices = (kind: string) => contracts.filter(c => c.kind === kind).map(c => ({ value: String(c.instrument_id), label: `${c.instrument_id} · ${text(c.symbol)} · ${text(c.strike)} · ${text(c.expiry)} · identity ${text(c.identity_verified)}` }))
  const holdings = Object.values(object(object(object(portfolio).snapshot).sections)).flatMap(s => rows(object(s).rows))
  async function analyze() {
    try {
      setLocalError('')
      const data = await request('/analyses', 'POST', { kind: v.kind, mode: v.mode, evidence_id: evidence.evidence_id, stock_contract_id: v.stock_contract_id, call_contract_id: v.call_contract_id, put_contract_id: v.kind === 'collar' ? v.put_contract_id : null, holding_row_id: v.mode === 'owned' ? v.holding_row_id : null, quantity: integer(v.quantity), acquisition_cost_per_share: moneyText(v.acquisition_cost_per_share ?? '', true), costs: costs(v), criteria: { capital_limit_inr: moneyText(v.capital_limit_inr ?? '', true), maximum_loss_inr: moneyText(v.maximum_loss_inr ?? '', true), require_broker_margin: v.require_broker_margin === 'yes' }, quote_max_age_seconds: integer(v.quote_max_age_seconds, 1, 86400) })
      if (data !== undefined) { setReport(data); setSaved(undefined) }
    } catch (e) { setLocalError((e as Error).message) }
  }
  async function loadLegacyEvidence() {
    const data = await request('/market-snapshot', 'POST',
      { underlying, exchange: context.exchange || 'nse_fo', expiry: expiry || null }, 'stored-evidence')
    if (data !== undefined) {
      setMarket({ key: contextKey, value: data })
      setReport(undefined); setSaved(undefined)
    }
  }
  return <>{!storedEnabled ? <ActionForm title="Broker market evidence" action="Fetch market evidence"
    onSubmit={() => void loadLegacyEvidence()} disabled={busy}>
    <InputFields values={context} onChange={setContext} specs={[
      { key: 'underlying', label: 'Underlying' },
      { key: 'exchange', label: 'Exchange', options: choices('nse_fo', 'bse_fo') },
      { key: 'expiry', label: 'Expiry', optional: true },
    ]} />
    <Evidence value={pinned ? evidence : 'No server evidence selected'} />
  </ActionForm> : <section className="op-panel"><h2>NSE market evidence</h2>
    <InputFields values={context} onChange={setContext} specs={[{ key: 'underlying', label: 'Underlying' }, { key: 'expiry', label: 'Expiry', optional: true, hint: 'YYYY-MM-DD. Leave blank for the nearest expiry.' }]} />
    {!pinned && <p>No server evidence selected.</p>}
    <p aria-live="polite">
      {marketStates[String(latest.state)] ?? (browse ? 'Unavailable' : 'Checking market data…')}
      {latest.source === 'kotak' ? ' · Kotak Neo' : latest.source === 'sample' ? ' · Sample feed' : ''}
      {object(latest.coverage).eligible != null && ` · ${text(object(latest.coverage).fresh)}/${text(object(latest.coverage).eligible)} fresh`}
      {(latest.latest_quote_at || latest.last_quote_received_at) ? ` · Last received ${marketTime(latest.latest_quote_at ?? latest.last_quote_received_at)}` : ''}
    </p>
    {pinned && <p>Analysis evidence as of <time dateTime={String(evidence.observed_at)}>{marketTime(evidence.observed_at)}</time>.</p>}
    {newer && <button type="button" disabled={busy} onClick={() => { cancel('/analyses'); cancel('/baselines'); void loadEvidence(underlying, selectedExpiry, contextKey) }}>Use latest prices</button>}
    {pinned && <details><summary>Selected evidence</summary><Evidence value={evidence} /></details>}
  </section>}
  {storedEnabled && Array.isArray(latest.contracts) && <section className="op-panel"><h2>Latest option chain</h2>
    {object(latest.equity_quote).price != null && <p>Underlying last price ₹{text(object(latest.equity_quote).price)}</p>}
    <table><thead><tr><th>Contract</th><th>Strike</th><th>Bid</th><th>Ask</th><th>Source</th><th>Quote time</th><th>Freshness</th></tr></thead>
      <tbody>{rows(latest.contracts).map(row => {
        const quote = object(row.quote)
        return <tr key={String(row.id)}><th scope="row">{text(row.symbol)}</th><td>{text(row.strike)}</td><td>{text(quote.bid)}</td><td>{text(quote.ask)}</td><td>{quoteSources[String(row.quote_source)] ?? '—'}</td>
        <td>{row.observed_at ? marketTime(row.observed_at) : row.received_at ? `Received ${marketTime(row.received_at)}` : '—'}</td>
        <td>{row.quote ? latest.state === 'market_closed' ? 'Last saved' : (latest.state === 'live' || latest.state === 'partial') && row.fresh ? 'Fresh' : 'Stale' : 'Unavailable'}</td></tr>
      })}</tbody>
    </table>
  </section>}
    {localError && <p role="alert">{localError}</p>}
    <ActionForm title="Covered call or collar" action="Analyze selected contracts" disabled={busy || !evidence.evidence_id} onSubmit={() => void analyze()}><InputFields values={v} onChange={next => { if (next.mode !== v.mode) next = { ...next, holding_row_id: '' }; if (next.kind !== v.kind) next = { ...next, put_contract_id: '' }; setV(next) }} specs={[
      { key: 'mode', label: 'Position basis', options: choices('owned', 'hypothetical') }, { key: 'kind', label: 'Strategy', options: choices('covered_call', 'collar') },
      { key: 'stock_contract_id', label: 'Equity contract', options: contractChoices('equity') }, { key: 'call_contract_id', label: 'Short call contract', options: contractChoices('call') },
      ...(v.kind === 'collar' ? [{ key: 'put_contract_id', label: 'Protective put contract', options: contractChoices('put') }] : []),
      ...(v.mode === 'owned' ? [{ key: 'holding_row_id', label: 'Server holding row', options: holdings.map(r => ({ value: String(r.row_id), label: `${r.row_id} · ${r.exchange}|${r.token} · quantity ${text(r.available_quantity)}` })) }] : []),
      { key: 'quantity', label: 'Quantity (units)' }, { key: 'acquisition_cost_per_share', label: 'Acquisition cost per share INR', optional: true },
      ...costKeys.map(key => ({ key, label: key.replaceAll('_', ' '), optional: true })), { key: 'capital_limit_inr', label: 'Capital limit INR', optional: true }, { key: 'maximum_loss_inr', label: 'Maximum downside INR', optional: true }, { key: 'require_broker_margin', label: 'Require broker margin', options: choices('yes', 'no'), optional: true }, { key: 'quote_max_age_seconds', label: 'Maximum quote age seconds' }
    ]} />{v.mode === 'owned' && <button type="button" disabled={busy} onClick={async () => { const data = await request('/association-evidence', 'POST'); if (data !== undefined) setPortfolio(data) }}>Fetch owner holding rows</button>}<p>Blank assumptions stay unset. Enter explicit zero for no cost. Monetary amounts are sent as decimal strings.</p></ActionForm>
    <section className="op-panel"><h2>Analysis, basis and scenarios</h2><Evidence value={report ?? 'No analysis yet'} />{Boolean(object(report).report_id) && <><button onClick={() => selectReport('strategy', String(object(report).report_id))}>Explain this saved analysis</button><ActionForm title="Save immutable baseline" action="Save baseline" disabled={busy} onSubmit={async () => { const data = await request('/baselines', 'POST', { analysis_id: object(report).report_id, name: v.name }); if (data !== undefined) setSaved(data) }}><InputFields values={v} onChange={setV} specs={[{ key: 'name', label: 'Baseline name' }]} /></ActionForm></>}<Evidence value={saved ?? 'No baseline saved'} /></section>
  </>
}

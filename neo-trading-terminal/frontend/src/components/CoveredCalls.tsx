import { useEffect, useState } from 'react'
import { useTerminal } from '@/components/Layout'
import { failure } from '@/lib/api'
import { PlatformRequests } from '@/lib/optionsPlatform'
import AskAiLink from '@/components/AskAiLink'

const path = '/strategies'
const pageSize = 25
const returns = [
  ['gross_premium_yield_pct', 'Gross premium yield'],
  ['annualized_yield_pct', 'Annualized yield'],
  ['if_called_return_pct', 'If-called return'],
  ['downside_cushion_pct', 'Downside cushion'],
  ['prob_called', 'ITM probability (risk-neutral)'],
  ['risk_adjusted_yield', 'Risk-adjusted yield'],
] as const
type Sort = typeof returns[number][0]
type Candidate = {
  id: string; underlying: string; expiry: string; flags: string[]
  metrics: Record<string, string | number | null>
}
type Ranking = {
  id: string; input_cutoff: string; total: number
  coverage: Record<string, number | object | null>
  exclusion_counts: Record<string, number>
  opportunities: Candidate[]
}
type Filters = { underlying: string; expiry: string; sort: Sort; flagged: boolean }
type Definition = { strategy_key: string; display_name: string }
type Position = {
  reference: string; underlying: string; contract: string; expiry: string
  lot_size: number | null; short_lots: string | null; short_units: string
  covered_units: string | null; uncovered_units: string | null
  entry_premium_per_unit: string | null; estimated_buyback: string | null; quote_at: string | null
}
type Holding = {
  underlying: string; held_shares: string | null; deliverable_shares: string | null
  committed_shares: string | null; free_shares: string | null
  uncovered_shares: string | null; additional_lots: number | null; next_expiry_lot_size: number | null
}
type Positions = {
  portfolio_observed_at: string | null; portfolio_state: string
  market: { state: string; last_quote_received_at: string | null }
  holdings: Holding[]; positions: Position[]; issues: string[]; coverage_known: boolean
}

function time(value: string | number | null | undefined) {
  const stamp = typeof value === 'string' ? Date.parse(value) : NaN
  return Number.isFinite(stamp) ? new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'medium',
  }).format(stamp) + ' IST' : '—'
}
function percent(value: string | number | null | undefined) {
  return value == null ? '—' : `${Number(value).toFixed(2)}%`
}
function ageAtRun(value: string | number | null | undefined, cutoff: string) {
  const seconds = typeof value === 'string' ? (Date.parse(cutoff) - Date.parse(value)) / 1000 : NaN
  return Number.isFinite(seconds) && seconds >= 0 ? `${Math.floor(seconds)}s` : '—'
}
const text = (value: string | number | null | undefined) => value ?? '—'
const label = (value: string) => value.replaceAll('_', ' ')

export default function CoveredCalls() {
  const { user } = useTerminal()
  return user ? <StrategyBrowser key={user.id} /> : <p>Sign in to view covered calls.</p>
}

function StrategyBrowser() {
  const [definitions, setDefinitions] = useState<Definition[]>([])
  const [key, setKey] = useState('covered_call')
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    const requests = new PlatformRequests()
    requests.request(path).then(data => { if (active) setDefinitions(data as Definition[]) },
      cause => { if (active) setError(failure(cause)) })
    return () => { active = false; requests.invalidate() }
  }, [])
  if (error) return <p role="alert">{error}</p>
  if (!definitions.length) return <p role="status">Waiting for available strategies.</p>
  const selected = definitions.find(definition => definition.strategy_key === key) ?? definitions[0]
  return <section className="panel padded">
    {definitions.length > 1 && <label>Strategy <select value={selected.strategy_key} onChange={e => setKey(e.target.value)}>
      {definitions.map(item => <option key={item.strategy_key} value={item.strategy_key}>{item.display_name}</option>)}
    </select></label>}
    <StrategyView key={selected.strategy_key} definition={selected} />
  </section>
}

function StrategyView({ definition }: { definition: Definition }) {
  const [tab, setTab] = useState<'yields' | 'positions'>('yields')
  return <>
    <h2>{definition.display_name}</h2>
    <nav aria-label="Strategy views" className="toolbar">
      <button type="button" aria-pressed={tab === 'yields'} onClick={() => setTab('yields')}>Yields</button>
      {definition.strategy_key === 'covered_call' && <button type="button" aria-pressed={tab === 'positions'} onClick={() => setTab('positions')}>Positions</button>}
    </nav>
    <div hidden={tab !== 'yields'}><Yields strategy={definition.strategy_key} visible={tab === 'yields'} /></div>
    {tab === 'positions' && <PositionView strategy={definition.strategy_key} />}
  </>
}

function Yields({ strategy, visible }: { strategy: string; visible: boolean }) {
  const [filters, setFilters] = useState<Filters>({ underlying: '', expiry: '', sort: 'annualized_yield_pct', flagged: false })
  const [page, setPage] = useState({ offset: 0, run: '', refresh: 0 })
  const [data, setData] = useState<{ query: string; run: Ranking | null; state: string }>()
  const [error, setError] = useState<{ query: string; message: string }>()
  const query = new URLSearchParams({ limit: String(pageSize), offset: String(page.offset), sort_by: filters.sort,
    include_flagged: String(filters.flagged) })
  if (page.run) query.set('run_id', page.run)
  if (filters.underlying.trim()) query.set('underlying', filters.underlying.trim())
  if (filters.expiry) query.set('expiry', filters.expiry)
  const queryString = query.toString()
  const requestKey = `${queryString}:${page.refresh}`
  const run = data?.query === requestKey ? data.run : undefined
  useEffect(() => {
    if (!visible) return
    let current = true
    const requests = new PlatformRequests()
    let pending = false
    const load = () => {
      if (pending) return
      pending = true
      requests.request(`${path}/${strategy}/yields?${queryString}`).then(result => {
        if (current) {
          const saved = result as { run: Ranking | null; ranking_state: string }
          setData({ query: requestKey, run: saved.run, state: saved.ranking_state })
          setError(undefined)
        }
      }, cause => { if (current) setError({ query: requestKey, message: failure(cause) }) })
        .finally(() => { pending = false })
    }
    load()
    const poll = page.run ? undefined : setInterval(() => {
      if (document.visibilityState === 'visible') load()
    }, 15_000)
    return () => { current = false; clearInterval(poll); requests.invalidate() }
  }, [page.run, queryString, requestKey, strategy, visible])

  function filter(values: Partial<Filters>) {
    setFilters(previous => ({ ...previous, ...values }))
    setPage(previous => ({ ...previous, offset: 0, run: run?.id ?? previous.run }))
  }

  const failureMessage = error?.query === requestKey ? error.message : null
  return <>
    <div className="toolbar">
      <label>Stock <input value={filters.underlying} onChange={e => filter({ underlying: e.target.value })} /></label>
      <label>Expiry <input type="date" value={filters.expiry} onChange={e => filter({ expiry: e.target.value })} /></label>
      <label>Rank by <select value={filters.sort} onChange={e => filter({ sort: e.target.value as Sort })}>
        {returns.map(([key, name]) => <option key={key} value={key}>{name}</option>)}
      </select></label>
      <label><input type="checkbox" checked={filters.flagged} onChange={e => filter({ flagged: e.target.checked })} /> Show blocked</label>
      {page.run && <button type="button" onClick={() => setPage(previous => ({ offset: 0, run: '', refresh: previous.refresh + 1 }))}>Show latest ranking</button>}
    </div>
    {failureMessage && <p role="alert">{failureMessage}</p>}
    {!failureMessage && run === undefined && <p role="status">Loading rankings…</p>}
    {run === null && <p>No completed ranking is available yet.</p>}
    {run && <>
      <p>{label(data?.state ?? 'unavailable')} · Run as of {time(run.input_cutoff)} · {String(run.coverage.ranked ?? 0)} ranked · {String(run.coverage.flagged ?? 0)} flagged
        {' · '}{run.coverage.mwpl_evidence ? 'NSE ban report verified for this run' : 'NSE ban status unavailable'}</p>
      <p className="fine-print">Minimum 7 days to expiry. Banned or unknown MWPL status blocks a call. Wide spreads and unverified bid size are warnings.</p>
      {Object.keys(run.exclusion_counts).length > 0 && <details><summary>Exclusion reasons</summary><ul>
        {Object.entries(run.exclusion_counts).map(([reason, count]) => <li key={reason}>{label(reason)} · {count}</li>)}
      </ul></details>}
      {run.opportunities.length === 0 ? <p>No calls match these filters.</p> : <div className="table-scroll"><table>
        <thead><tr><th>Stock</th><th>Expiry</th><th>Days</th><th>Strike</th><th>Lot</th><th>Spot</th><th>Bid</th><th>Ask</th>
          {returns.map(([key, name]) => <th key={key}>{name}</th>)}<th>Call quote time</th><th>Age at run</th><th>F&amp;O ban</th><th>Flags</th><th>Analysis</th></tr></thead>
        <tbody>{run.opportunities.map(row => <tr key={row.id}>
          <th scope="row">{row.underlying}</th><td>{row.expiry}</td><td>{text(row.metrics.days_remaining)}</td>
          <td>{text(row.metrics.strike)}</td><td>{text(row.metrics.lot_size)}</td><td>{text(row.metrics.stock_price)}</td>
          <td>{text(row.metrics.call_bid)}</td><td>{text(row.metrics.call_ask)}</td>
          {returns.map(([key]) => <td key={key}>{percent(key === 'prob_called' && row.metrics[key] != null ? Number(row.metrics[key]) * 100 : row.metrics[key])}</td>)}
          <td>{time(row.metrics.call_quote_at)}</td><td>{ageAtRun(row.metrics.call_quote_at, run.input_cutoff)}</td>
          <td>{text(row.metrics.ban_status)}</td><td>{row.flags.length ? row.flags.map(flag => <span key={flag} className="badge">{label(flag)}</span>) : '—'}</td>
          <td><div className="table-actions">
            {strategy === 'covered_call' && <a target="_blank" rel="noopener" href={`/options-platform/?run=${run.id}&opportunity=${row.id}`}>Analyze <span className="sr-only">(new tab)</span></a>}
            {strategy === 'covered_call' && <AskAiLink description={`Ask AI about the ${row.underlying} ${text(row.metrics.strike)} covered call`} ask={{ scope: 'ranking',
              question: `In the saved covered-call ranking, explain the ${row.underlying} ${text(row.metrics.strike)} call expiring ${row.expiry}: why does it rank where it does, and what do its flags and quote age mean?` }} />}
          </div></td>
        </tr>)}</tbody>
      </table></div>}
      {run.total > pageSize && <nav className="toolbar" aria-label="Rankings pages">
        <button type="button" disabled={page.offset === 0} onClick={() => setPage({ ...page, run: run.id, offset: page.offset - pageSize })}>Previous</button>
        <span>{page.offset + 1}–{Math.min(run.total, page.offset + pageSize)} of {run.total}</span>
        <button type="button" disabled={page.offset + pageSize >= run.total} onClick={() => setPage({ ...page, run: run.id, offset: page.offset + pageSize })}>Next</button>
      </nav>}
    </>}
  </>
}

function PositionView({ strategy }: { strategy: string }) {
  const [account, setAccount] = useState<'paper' | 'broker'>('paper')
  const [revision, setRevision] = useState(0)
  const requestKey = `${account}:${revision}`
  const [result, setResult] = useState<{ key: string; data?: Positions; error?: string }>()
  const view = result?.key === requestKey ? result : undefined
  const data = view?.data
  useEffect(() => {
    let current = true
    const requests = new PlatformRequests()
    requests.request(`${path}/${strategy}/positions?account=${account}`).then(value => {
      if (current) setResult({ key: requestKey, data: value as Positions })
    }, cause => { if (current) setResult({ key: requestKey, error: failure(cause) }) })
    return () => { current = false; requests.invalidate() }
  }, [account, requestKey, strategy])
  return <>
    <div className="toolbar">
      <label>Account <select value={account} onChange={e => { setAccount(e.target.value as 'paper' | 'broker'); setRevision(n => n + 1) }}>
        <option value="paper">Paper</option><option value="broker">Broker</option>
      </select></label>
      <button type="button" disabled={!view} onClick={() => setRevision(n => n + 1)}>Refresh positions</button>
    </div>
    {!view && <p role="status">Loading {account} positions…</p>}
    {view?.error && <p role="alert">{view.error}</p>}
    {data && <>
      <p>Portfolio {label(data.portfolio_state)} · {time(data.portfolio_observed_at)}</p>
      <p>Market {label(data.market.state)} · {time(data.market.last_quote_received_at)}</p>
      {!data.coverage_known && <p>Share coverage is unavailable for this portfolio snapshot.</p>}
      {data.issues.length > 0 && <p>{data.issues.map(label).join(', ')}</p>}
      <h3>Share coverage</h3>
      {data.holdings.length === 0 ? <p>No matching F&O stock holdings.</p> : <div className="table-scroll"><table>
        <thead><tr><th>Stock</th><th>Held</th><th>Deliverable</th><th>Committed</th><th>Free</th><th>Uncovered</th><th>Next expiry lot size</th><th>Additional lots</th></tr></thead>
        <tbody>{data.holdings.map(row => <tr key={row.underlying}><th scope="row">{row.underlying}</th>
          <td>{text(row.held_shares)}</td><td>{text(row.deliverable_shares)}</td><td>{text(row.committed_shares)}</td><td>{text(row.free_shares)}</td>
          <td>{text(row.uncovered_shares)}</td><td>{text(row.next_expiry_lot_size)}</td><td>{text(row.additional_lots)}</td>
        </tr>)}</tbody>
      </table></div>}
      <h3>Short calls</h3>
      {data.positions.length === 0 ? <p>No verified short calls were found.</p> : <div className="table-scroll"><table>
        <thead><tr><th>Contract</th><th>Expiry</th><th>Lot size</th><th>Short lots</th><th>Short units</th><th>Covered</th><th>Uncovered</th><th>Entry premium / unit</th><th>Estimated buyback</th><th>Quote time</th></tr></thead>
        <tbody>{data.positions.map(row => <tr key={row.reference}><th scope="row">{row.contract}</th>
          <td>{row.expiry}</td><td>{text(row.lot_size)}</td><td>{text(row.short_lots)}</td><td>{row.short_units}</td><td>{text(row.covered_units)}</td>
          <td>{text(row.uncovered_units)}</td><td>{text(row.entry_premium_per_unit)}</td><td>{text(row.estimated_buyback)}</td><td>{time(row.quote_at)}</td>
        </tr>)}</tbody>
      </table></div>}
    </>}
  </>
}

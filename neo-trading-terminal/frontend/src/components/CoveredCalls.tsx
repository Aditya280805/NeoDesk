import { useEffect, useState } from 'react'
import { failure } from '@/lib/api'
import { PlatformRequests } from '@/lib/optionsPlatform'
import AskAiLink from '@/components/AskAiLink'

import OpportunityDrawer, { type Selection } from './opportunities/OpportunityDrawer'
import { defaults, rankingQuery, sorts, pageSize, percent, type Result, type Filters, type Sort } from '@/lib/opportunities'

const path = '/strategies'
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
const text = (value: string | number | null | undefined) => value ?? '—'
const label = (value: string) => value.replaceAll('_', ' ')

export default function CoveredCalls({ owned, collar = false }: { owned: boolean; collar?: boolean }) {
  const [maxLoss, setMaxLoss] = useState('')
  const title = collar ? 'Collars' : 'Covered calls'
  const [filters, setFilters] = useState(defaults)
  const [selected, setSelected] = useState<Selection>()
  const [page, setPage] = useState({ offset: 0, run: '', refresh: 0 })
  const [data, setData] = useState<Result & { query: string }>()
  const [error, setError] = useState<{ query: string; message: string }>()
  const queryString = rankingQuery(filters, owned, page.offset, page.run, collar ? maxLoss : undefined)
  const requestKey = `${queryString}:${page.refresh}`
  const run = data?.query === requestKey ? data.run : undefined
  useEffect(() => {
    let current = true
    const requests = new PlatformRequests()
    let pending = false
    const load = () => {
      if (pending) return
      pending = true
      requests.request(`${path}/${collar ? 'collar' : 'covered_call'}/yields?${queryString}`).then(result => {
        if (current) {
          setData({ ...result as Result, query: requestKey })
          setError(undefined)
        }
      }, cause => { if (current) setError({ query: requestKey, message: failure(cause) }) })
        .finally(() => { pending = false })
    }
    const timer = setTimeout(load, 250)
    const poll = page.run || owned ? undefined : setInterval(() => {
      if (document.visibilityState === 'visible') load()
    }, 15_000)
    return () => { current = false; clearTimeout(timer); clearInterval(poll); requests.invalidate() }
  }, [page.run, queryString, requestKey, owned, collar])

  function filter(values: Partial<Filters>) {
    setFilters(previous => ({ ...previous, ...values }))
    setPage(previous => ({ ...previous, offset: 0, run: run?.id ?? previous.run }))
  }
  const state = data?.query === requestKey ? data.ranking_state : ''
  const closing = state === 'historical_close'
  const closeControls = data?.ranking_state === 'historical_close'
  const failed = error?.query === requestKey
  const universe = run?.coverage.universe
  const extra = !['gross_premium_yield_pct', 'prob_called'].includes(filters.sort)
  return <section className="panel finder-panel">
    <div className="finder-controls">
      <h2>{title}</h2>
      {!collar && <label>Rank by <select value={filters.sort} onChange={e => filter({ sort: e.target.value as Sort })}>
        {Object.entries(sorts).map(([key, name]) => <option key={key} value={key}
          disabled={closeControls && ['prob_called', 'risk_adjusted_yield'].includes(key)}>{name}</option>)}
      </select></label>}
      <button onClick={() => setPage({ offset: 0, run: '', refresh: page.refresh + 1 })}>
        {page.run ? 'Show latest ranking' : 'Refresh'}</button>
    </div>
    <div className="finder-filters">
      <label>Stock<input placeholder="All stocks" value={filters.stock} onChange={e => filter({ stock: e.target.value })} /></label>
      <label>Expiry window<select value={filters.days} onChange={e => filter({ days: e.target.value })}>
        <option value="">7+ days</option>
        {[7, 14, 30, 45, 60].map(n => <option key={n} value={n}>{n === 7 ? '7 days' : '7–' + n + ' days'}</option>)}
      </select></label>
      <label>Exact expiry<input type="date" value={filters.expiry} onChange={e => filter({ expiry: e.target.value })} /></label>
      {collar ? <label>Max loss at expiry %<input type="number" min="0" step="any" placeholder="Any"
        value={maxLoss} onChange={e => { setMaxLoss(e.target.value); filter({}) }} /></label> : <>
      <label>Min cushion %<input type="number" min="0" max="100" step="any" placeholder="Any"
        value={filters.cushion} onChange={e => filter({ cushion: e.target.value })} /></label>
      {!closeControls && <><label>Max called %<input type="number" min="0" max="100" step="any" placeholder="Any"
        value={filters.probability} onChange={e => filter({ probability: e.target.value })} /></label>
      <label><input type="checkbox" checked={filters.liquid} onChange={e => filter({ liquid: e.target.checked })} /> Liquid only (≥50)</label></>}</>}
      <label><input type="checkbox" checked={filters.blocked} onChange={e => filter({ blocked: e.target.checked })} /> Show blocked</label>
      <button className="text-link" onClick={() => { filter(defaults); setMaxLoss('') }}>Reset</button>
    </div>
    {failed && <p role="alert">{error.message}{run && ' · Showing the last successful response.'}</p>}
    {!failed && run === undefined && <p role="status">Loading {title.toLowerCase()}…</p>}
    {run === null && <p>No ranking yet. The collector runs during market hours.</p>}
    {run && data && <>
      <div className="finder-status" role="status">
        <strong>{failed ? 'Refresh failed' : closing ? 'NSE closing prices' : state === 'market_closed' ? 'Market closed · last saved prices' : state === 'stale' ? 'Stale quotes' : label(state)}</strong>
        <span>{closing ? run.session_date + ' · Historical comparison' : 'As of ' + time(run.input_cutoff)}</span>
        <span>{run.total} {run.total === 1 ? 'match' : 'matches'}</span>
      </div>
      {closing && <div className="finder-close-note">
        <p>Live quotes are unavailable. {collar
          ? 'Each call is paired with the closest traded put at or below the stock close. Compare the downside floor with the upside cap.'
          : 'Premium % is the call close as a share of the stock close, earned once by expiry. It is also the downside cushion. Compare it with the upside you give up above the strike.'}</p>
        <p>Figures use closing prices before costs. Check current bids, asks, lot sizes and restrictions before acting.</p>
      </div>}
      {closing && (filters.liquid || filters.probability || ['prob_called', 'risk_adjusted_yield'].includes(filters.sort))
        ? <p>Liquidity and probability require live quotes. Reset filters to see closing prices.</p>
        : !run.opportunities.length ? <p>{run.filter_exclusions?.coverage_unknown
        ? 'Share coverage is unavailable. Check your broker connection and refresh.'
        : run.exclusion_counts.mwpl_unknown ? 'The exchange ban list could not be verified. Use Show blocked to inspect excluded rows.'
        : collar && run.exclusion_counts.no_observed_same_expiry_put ? 'No matching put quotes were captured. Refresh after put prices are available.'
        : state === 'stale' ? 'The saved quotes are out of date. Check the F&O collector and refresh after the next capture.'
        : run.filter_exclusions?.insufficient_shares && owned ? 'No matching holding has enough free shares for one additional lot.'
        : 'No ' + (collar ? 'collars' : 'calls') + ' match these filters.'}</p> : <div className="table-scroll">
        <table><thead><tr><th>Stock</th>{closing && <><th>Stock close ₹</th><th>Call close ₹</th>{collar && <th>Put close ₹</th>}</>}<th>{collar ? 'Call strike ₹' : 'Strike ₹'}</th>{collar && <th>Put strike ₹</th>}<th>Expiry</th><th>Days</th>
          {owned && <><th>Held</th><th>Free</th><th>Lots coverable</th></>}
          {collar ? <><th>Net premium % ↓</th><th>Net credit ₹/share</th><th>Expiry floor</th><th>Expiry cap</th><th>Max loss</th></> : <>
          <th title="Premium ÷ stock price, earned once by expiry. Also the downside cushion.">Premium % {filters.sort === 'gross_premium_yield_pct' && '↓'}</th>
          {!closing && <><th title="Risk-neutral probability of finishing in the money">Called chance</th><th>IV</th><th>Liquidity</th></>}
          {extra && <th>{sorts[filters.sort]}</th>}</>}{!closing && <th>Mode</th>}<th>Flags</th><th>Actions</th>
        </tr></thead>
        <tbody>{run.opportunities.map(row => {
          const m = row.metrics
          const open = (action: Selection['action']) => setSelected({ row, run, definitions: data.metric_definitions, action })
          return <tr key={row.id} onClick={collar ? undefined : () => open('details')}>
            <th scope="row">{collar ? row.underlying : <button className="text-link" aria-haspopup="dialog">{row.underlying}</button>}</th>
            {closing && <><td>{m.stock_price}</td><td>{m.call_close}</td>{collar && <td>{m.put_close}</td>}</>}
            <td>{m.strike}</td>{collar && <td>{m.put_strike}</td>}<td>{row.expiry}</td><td>{m.days_remaining}</td>
            {owned && <><td>{row.held_shares}</td><td>{row.free_shares}</td><td>{row.lots_coverable}</td></>}
            {collar ? <><td><b>{percent(m.net_credit_pct)}</b></td><td>{m.net_credit ?? '—'}</td>
              <td>{percent(m.floor_pct)}</td><td>{percent(m.cap_pct)}</td><td>{percent(m.max_loss_pct)}</td></> : <>
            <td><b>{percent(m.gross_premium_yield_pct)}</b></td>
            {!closing && <><td>{percent(m.prob_called, true)}</td><td>{percent(m.iv, true)}</td>
            <td>{m.liquidity_score == null ? '—' : Number(m.liquidity_score).toFixed(1)}</td></>}
            {extra && <td>{percent(m[filters.sort])}</td>}</>}
            {!closing && <td><span className="badge stock-mode" title={row.stock_regime_as_of ? 'As of ' + row.stock_regime_as_of + ' IST' : undefined}>
              {row.stock_regime_label || 'Not available'}
            </span></td>}
            <td>{row.blocked && <strong>Blocked </strong>}{row.flags.length ? row.flags.map(flag => <span key={flag} className="badge">{label(flag)}</span>) : '—'}</td>
            <td onClick={e => e.stopPropagation()}><div className="table-actions">
              <AskAiLink ask={{ scope: 'ranking', question: collar ? `Rank collars on ${row.underlying} with expiry ${row.expiry}${maxLoss ? ' and max loss ' + maxLoss + '%' : ''}.` : `Compare covered calls on ${row.underlying}${owned ? ' in my holdings' : ''}. Explain the ₹${m.strike} call expiring ${row.expiry} from the ranking dated ${run.session_date ?? time(run.input_cutoff)}.` }} />
              {!collar && <>{!closing && <button onClick={() => open('risk')}>What-if</button>}
              <button onClick={() => open('draft')}>Backtest</button></>}
            </div></td>
          </tr>
        })}</tbody></table></div>}
      <footer>
        <div className="finder-controls">
          <span>Ranked {run.coverage.ranked} · Warnings {run.coverage.soft_flagged ?? '—'} · Blocked {run.coverage.blocked ?? '—'} · Filtered {Object.values(run.filter_exclusions ?? {}).reduce((a,b) => a+b, 0)}</span>
      {run.total > pageSize && <nav className="toolbar" aria-label="Rankings pages">
        <button type="button" disabled={page.offset === 0} onClick={() => setPage({ ...page, run: run.id, offset: page.offset - pageSize })}>Previous</button>
        <span>{page.offset + 1}–{Math.min(run.total, page.offset + pageSize)} of {run.total}</span>
        <button type="button" disabled={page.offset + pageSize >= run.total} onClick={() => setPage({ ...page, run: run.id, offset: page.offset + pageSize })}>Next</button>
      </nav>}
        </div>
        {universe && <p>{universe.contracts_covered != null
          ? `${universe.contracts_covered} observed calls in the priority allocation across ${universe.symbols_covered} stocks · nearest two expiries, strikes up to 15% above spot`
          : 'Stream coverage unavailable'} · {universe.observed_calls} calls observed across all feeds. {universe.puts_covered != null && `${universe.puts_covered} observed puts in the priority allocation. `}Calls and puts share the subscription budget, which reduces priority call coverage.</p>}
        <details><summary>Eligibility and exclusions</summary>
          {closing ? <p>Only traded contracts with a valid close and lot size are compared. Unknown or banned MWPL status blocks a row.</p> : collar ? <>
            <p>Net premium is the call price minus the put price, as a share of the stock price, earned once by expiry. Floor and cap show returns at expiry before costs. Stale quotes and unknown or banned MWPL status block a collar.</p>
            <p>{run.coverage.call_candidates ?? '—'} covered-call candidates checked for an observed put with the same expiry and lot size.</p>
          </> : <p>Unknown or banned MWPL status blocks a call. Wide spreads and unverified bid sizes are warnings. Called chance is a risk-neutral model estimate without dividends.</p>}
          {Object.entries(run.exclusion_counts).map(([reason,n]) => <p key={reason}>{label(reason)} · {n}</p>)}
          {Object.entries(run.filter_exclusions ?? {}).map(([reason,n]) => <p key={reason}>Filtered by {label(reason)} · {n}</p>)}
        </details>
      </footer>
    </>}
    {selected && <OpportunityDrawer selection={selected} owned={owned} close={() => setSelected(undefined)} />}
  </section>
}

export function PositionView({ strategy }: { strategy: string }) {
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

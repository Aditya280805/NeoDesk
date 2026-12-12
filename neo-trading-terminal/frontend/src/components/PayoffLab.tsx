import { useEffect, useState } from 'react'
import { api, failure } from '@/lib/api'
import AskAiLink from '@/components/AskAiLink'
import {
  chainRows, chartGeometry, inr, isAnalysis, isBuilt, legLabel,
  type BuiltTemplate, type ChainRow, type PayoffAnalysis, type PayoffLeg, type TemplateInfo,
} from '@/lib/payoff'

const W = 640, H = 240

type Chain = { underlying: string; exchange: string; expiry: string; lot_size: number; rows: ChainRow[]; retrieved_at: string; source: string }

/** Pick a template, price it from a chain snapshot, edit legs and see the expiry payoff. Calculation only; nothing is ordered. */
export default function PayoffLab() {
  const [templates, setTemplates] = useState<TemplateInfo[]>([])
  const [underlying, setUnderlying] = useState('NIFTY'), [exchange, setExchange] = useState('nse_fo')
  const [chain, setChain] = useState<Chain | null>(null)
  const [template, setTemplate] = useState('bull_call_spread'), [lots, setLots] = useState('1'), [width, setWidth] = useState('1')
  const [spot, setSpot] = useState(''), [iv, setIv] = useState(''), [days, setDays] = useState(''), [fees, setFees] = useState('')
  const [built, setBuilt] = useState<BuiltTemplate | null>(null)
  const [legs, setLegs] = useState<PayoffLeg[]>([])
  const [analysis, setAnalysis] = useState<PayoffAnalysis | null>(null)
  const [error, setError] = useState(''), [busy, setBusy] = useState(false)

  useEffect(() => {
    let live = true
    api<{ templates: TemplateInfo[] }>('/options-platform/payoff/templates').then(r => { if (live) setTemplates(r.templates) }).catch(e => { if (live) setError(failure(e)) })
    return () => { live = false }
  }, [])

  async function act(fn: () => Promise<void>) {
    setBusy(true); setError('')
    try { await fn() } catch (e) { setError(failure(e)) } finally { setBusy(false) }
  }
  const optional = (v: string) => v.trim() === '' ? null : v.trim()
  const extras = () => ({ spot: optional(spot), iv_percent: optional(iv), days_to_expiry: optional(days) === null ? null : Number(days), fees_inr: optional(fees) ?? '0' })

  const loadChain = () => act(async () => {
    const snap = await api<Record<string, unknown>>('/options-agent/snapshot', 'POST', { underlying, exchange })
    const rows = chainRows(snap.rows)
    if (!rows.length) throw new Error('The chain came back with no traded prices.')
    setChain({ underlying: String(snap.underlying ?? underlying), exchange, expiry: String(snap.expiry ?? ''), lot_size: Number(snap.lot_size) || 1,
               rows, retrieved_at: String(snap.retrieved_at ?? ''), source: String(snap.source ?? '') })
    setBuilt(null); setAnalysis(null); setLegs([])
  })

  const build = () => act(async () => {
    if (!chain) return
    const raw = await api<unknown>('/options-platform/payoff/template', 'POST',
      { template, rows: chain.rows, lot_size: chain.lot_size, lots: Number(lots), width: Number(width), ...extras() })
    if (!isBuilt(raw)) throw new Error('Unexpected payoff response.')
    setBuilt(raw); setLegs(raw.legs); setAnalysis(raw.analysis)
  })

  const recalc = () => act(async () => {
    const raw = await api<unknown>('/options-platform/payoff', 'POST', { legs, ...extras() })
    if (!isAnalysis(raw)) throw new Error('Unexpected payoff response.')
    setAnalysis(raw)
  })

  const setLeg = (i: number, key: keyof PayoffLeg, value: string) =>
    setLegs(legs.map((l, j) => j !== i ? l : { ...l, [key]: key === 'quantity' ? Number(value) : value }))

  const geo = analysis ? chartGeometry(analysis.curve, W, H) : null
  const question = built && analysis
    ? `Explain this ${built.name} on ${chain?.underlying} expiring ${chain?.expiry}: ${legs.map(legLabel).join('; ')}. `
      + `Max profit ${analysis.max_profit_unlimited ? 'unlimited' : inr(analysis.max_profit_inr)}, max loss ${analysis.max_loss_unlimited ? 'unlimited' : inr(analysis.max_loss_inr)}, `
      + `breakevens ${analysis.breakevens.join(', ') || 'none'}. What market move does it need, and what are the risks?`
    : ''

  return (
    <section className="panel padded payoff-lab" aria-label="Payoff lab">
      <header className="backtest-compare-head"><h2>Payoff lab</h2></header>
      <p className="fine-print">Pick a structure, price it from the current option chain, then adjust any leg. The chart is the profit or loss at expiry. Calculation only: nothing is ordered.</p>
      {error && <p className="error" role="alert">{error}</p>}
      <form className="strategy-watch-form" onSubmit={e => { e.preventDefault(); void loadChain() }}>
        <label>Underlying<input value={underlying} onChange={e => setUnderlying(e.target.value.toUpperCase())} maxLength={40} /></label>
        <label>Exchange<select value={exchange} onChange={e => setExchange(e.target.value)}><option value="nse_fo">NSE F&amp;O</option><option value="bse_fo">BSE F&amp;O</option></select></label>
        <button type="submit" disabled={busy || !underlying.trim()}>Load chain</button>
      </form>
      {chain && <p className="fine-print">{chain.underlying} · expiry {chain.expiry || 'nearest'} · lot {chain.lot_size} · {chain.rows.length} traded prices · {chain.source} {chain.retrieved_at.slice(0, 16).replace('T', ' ')}</p>}
      {chain && <form className="strategy-watch-form" onSubmit={e => { e.preventDefault(); void build() }}>
        <label>Strategy<select value={template} onChange={e => setTemplate(e.target.value)}>
          {templates.map(t => <option key={t.id} value={t.id}>{t.name} · {t.view}</option>)}</select></label>
        <label>Lots<input type="number" min="1" value={lots} onChange={e => setLots(e.target.value)} /></label>
        <label>Width (strike steps)<input type="number" min="1" max="10" value={width} onChange={e => setWidth(e.target.value)} /></label>
        <label>Spot (optional)<input type="number" step="any" value={spot} onChange={e => setSpot(e.target.value)} /></label>
        <label>IV % (optional)<input type="number" step="any" value={iv} onChange={e => setIv(e.target.value)} /></label>
        <label>Days to expiry (optional)<input type="number" min="1" value={days} onChange={e => setDays(e.target.value)} /></label>
        <label>Costs ₹ (optional)<input type="number" step="any" min="0" value={fees} onChange={e => setFees(e.target.value)} /></label>
        <button type="submit" className="primary" disabled={busy}>Build payoff</button>
      </form>}
      {built && <>
        <h3>{built.name} <span className="fine-print">· {built.view}</span></h3>
        <ul className="fine-print">{built.notes.map(n => <li key={n}>{n}</li>)}</ul>
        <div className="table-scroll"><table className="data-table">
          <thead><tr><th>Leg</th><th>Side</th><th>Strike</th><th>Premium / price</th><th>Units</th></tr></thead>
          <tbody>{legs.map((l, i) => <tr key={i}>
            <td>{l.kind}</td>
            <td><select value={l.side} onChange={e => setLeg(i, 'side', e.target.value)}><option value="buy">buy</option><option value="sell">sell</option></select></td>
            <td>{l.kind === 'stock' ? '—' : <input type="number" step="any" value={l.strike ?? ''} onChange={e => setLeg(i, 'strike', e.target.value)} />}</td>
            <td><input type="number" step="any" min="0" value={l.premium} onChange={e => setLeg(i, 'premium', e.target.value)} /></td>
            <td><input type="number" min="1" value={l.quantity} onChange={e => setLeg(i, 'quantity', e.target.value)} /></td>
          </tr>)}</tbody></table></div>
        <button type="button" disabled={busy} onClick={() => void recalc()}>Recalculate</button>
      </>}
      {analysis && <>
        <dl className="payoff-metrics">
          <div><dt>Net premium</dt><dd>{inr(analysis.net_premium_inr)} {analysis.net_premium_type}</dd></div>
          <div><dt>Max profit</dt><dd>{analysis.max_profit_unlimited ? 'Unlimited' : inr(analysis.max_profit_inr)}</dd></div>
          <div><dt>Max loss</dt><dd>{analysis.max_loss_unlimited ? 'Unlimited' : inr(analysis.max_loss_inr)}</dd></div>
          <div><dt>Breakevens</dt><dd>{analysis.breakevens.length ? analysis.breakevens.join(' · ') : 'None'}</dd></div>
          <div><dt>Reward : risk</dt><dd>{analysis.reward_to_risk ?? '—'}</dd></div>
          <div><dt>Chance of profit</dt><dd>{analysis.probability_of_profit_percent === null ? 'Add IV and days to expiry' : `${analysis.probability_of_profit_percent}% (model)`}</dd></div>
          {analysis.expected_move && <div><dt>Expected move (±1σ)</dt><dd>±{inr(analysis.expected_move.one_sigma_inr)} → {analysis.expected_move.low}–{analysis.expected_move.high}</dd></div>}
        </dl>
        {geo && <svg className="payoff-chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Expiry payoff from ${geo.minP} to ${geo.maxP}`}>
          {geo.zeroY !== null && <line x1="0" x2={W} y1={geo.zeroY} y2={geo.zeroY} className="payoff-zero" />}
          {analysis.breakevens.map(b => Number(b)).filter(b => b >= geo.minP && b <= geo.maxP).map(b =>
            <g key={b}><line x1={geo.x(b)} x2={geo.x(b)} y1="0" y2={H} className="payoff-breakeven" /><text x={geo.x(b) + 3} y="12" className="payoff-label">{b}</text></g>)}
          <path d={geo.path} className="payoff-line" fill="none" />
          <text x="4" y={H - 4} className="payoff-label">{geo.minP.toLocaleString('en-IN')}</text>
          <text x={W - 4} y={H - 4} textAnchor="end" className="payoff-label">{geo.maxP.toLocaleString('en-IN')}</text>
        </svg>}
        <ul className="fine-print">{analysis.assumptions.map(a => <li key={a}>{a}</li>)}</ul>
        {question && <AskAiLink ask={{ scope: 'chain', question, context: { underlying: chain?.underlying ?? underlying, exchange, expiry: null } }} label="Explain this payoff" />}
      </>}
    </section>
  )
}

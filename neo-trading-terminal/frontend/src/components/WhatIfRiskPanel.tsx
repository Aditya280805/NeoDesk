import { useEffect, useRef, useState } from 'react'
import { Plus, ShieldQuestion, Trash2 } from 'lucide-react'
import { api, failure } from '@/lib/api'
import AskAiLink from '@/components/AskAiLink'
import {
  CHANGE_LABEL, CHECK_LABEL, anyLimitMissing, emptyLeg, isWhatIfResult, outcomeLabel, toLegs,
  type LegForm, type LegKind, type WhatIfResult,
} from '@/lib/whatIfRisk'

const KINDS: LegKind[] = ['stock', 'call', 'put', 'future']
const inr = (v: string) => Number.isFinite(Number(v)) ? new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 2 }).format(Number(v)) : v

/** Hypothetical pre-trade check: proposed legs on a copy of the live portfolio. Places no orders. */
export default function WhatIfRiskPanel({ seed }: { seed?: { legs: LegForm[]; key: number } }) {
  const [legs, setLegs] = useState<LegForm[]>(() => seed?.legs ?? [emptyLeg()])
  const [result, setResult] = useState<WhatIfResult | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const panel = useRef<HTMLElement>(null)

  useEffect(() => {
    if (!seed) return
    const timer = setTimeout(() => {
      setLegs(seed.legs); setResult(null); setError('')
      panel.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    }, 0)
    return () => clearTimeout(timer)
  }, [seed])

  const update = (i: number, patch: Partial<LegForm>) => setLegs(legs.map((l, j) => j === i ? { ...l, ...patch } : l))

  async function check() {
    setBusy(true); setError(''); setResult(null)
    try {
      const raw = await api<unknown>('/options-agent/portfolio/what-if-risk', 'POST', { legs: toLegs(legs) })
      if (!isWhatIfResult(raw)) throw new Error('Unexpected what-if response.')
      setResult(raw)
    } catch (e) { setError(failure(e)) } finally { setBusy(false) }
  }

  const describe = legs.map(l => `${l.side} ${l.quantity || '?'} ${l.symbol.toUpperCase() || '?'} ${l.kind}${l.strike ? ' ' + l.strike : ''}${l.expiry ? ' ' + l.expiry : ''}`).join(', ')
  return (
    <section className="panel padded whatif-panel" ref={panel} aria-label="What-if risk check">
      <header className="whatif-header">
        <ShieldQuestion size={16} />
        <b>What-if risk check</b>
        <small>Hypothetical · checked on a copy of your portfolio · no order is placed</small>
      </header>
      <div className="whatif-legs">
        {legs.map((leg, i) => (
          <div className="whatif-leg" key={i}>
            <select aria-label={`Leg ${i + 1} type`} value={leg.kind} disabled={busy}
              onChange={e => update(i, { kind: e.target.value as LegKind, ...(e.target.value === 'stock' ? { expiry: '', strike: '' } : {}) })}>
              {KINDS.map(k => <option key={k} value={k}>{k}</option>)}
            </select>
            <select aria-label={`Leg ${i + 1} side`} value={leg.side} disabled={busy} onChange={e => update(i, { side: e.target.value as 'BUY' | 'SELL' })}>
              <option value="BUY">BUY</option><option value="SELL">SELL</option>
            </select>
            <input aria-label={`Leg ${i + 1} symbol`} placeholder="Symbol" value={leg.symbol} disabled={busy} onChange={e => update(i, { symbol: e.target.value })} />
            <input aria-label={`Leg ${i + 1} quantity`} placeholder="Qty (units)" inputMode="numeric" value={leg.quantity} disabled={busy} onChange={e => update(i, { quantity: e.target.value })} />
            <input aria-label={`Leg ${i + 1} price`} placeholder={leg.kind === 'stock' ? 'Price ₹' : 'Premium ₹'} inputMode="decimal" value={leg.price} disabled={busy} onChange={e => update(i, { price: e.target.value })} />
            {leg.kind !== 'stock' && <input aria-label={`Leg ${i + 1} expiry`} placeholder="Expiry YYYY-MM-DD" value={leg.expiry} disabled={busy} onChange={e => update(i, { expiry: e.target.value })} />}
            {(leg.kind === 'call' || leg.kind === 'put') && <input aria-label={`Leg ${i + 1} strike`} placeholder="Strike" inputMode="decimal" value={leg.strike} disabled={busy} onChange={e => update(i, { strike: e.target.value })} />}
            {legs.length > 1 && <button type="button" aria-label={`Remove leg ${i + 1}`} disabled={busy} onClick={() => setLegs(legs.filter((_, j) => j !== i))}><Trash2 size={13} /></button>}
          </div>
        ))}
      </div>
      <div className="whatif-actions">
        {legs.length < 8 && <button type="button" disabled={busy} onClick={() => setLegs([...legs, emptyLeg('call')])}><Plus size={13} /> Add leg</button>}
        <button type="button" className="primary" disabled={busy} onClick={() => void check()}>{busy ? 'Checking…' : 'Check against my portfolio'}</button>
      </div>
      {error && <p role="alert" className="whatif-error">{error}</p>}
      {result && (
        <div className="whatif-result" aria-live="polite">
          <table>
            <thead><tr><th>Check</th><th>Now</th><th>After</th><th>Change</th></tr></thead>
            <tbody>{result.changes.map(c => (
              <tr key={c.code} className={`whatif-${c.change}`}>
                <td>{CHECK_LABEL[c.code]}{c.limit ? <small> limit {c.limit} {c.unit}</small> : null}</td>
                <td>{outcomeLabel(c.before)}</td>
                <td>{c.change === 'not_modelled' ? 'not modelled' : outcomeLabel(c.after)}</td>
                <td><span className="tag">{CHANGE_LABEL[c.change]}</span></td>
              </tr>
            ))}</tbody>
          </table>
          {anyLimitMissing(result.changes) && (
            <p className="whatif-notes">Some checks have no limit set, so they cannot pass or fail. Set your limits in risk settings to turn them on.</p>
          )}
          <dl className="whatif-exposure">
            <div><dt>Cash for stock</dt><dd>{inr(result.exposure.stock_cash)}</dd></div>
            <div><dt>Premium received</dt><dd>{inr(result.exposure.option_premium)}</dd></div>
            {result.exposure.symbol_shares.map(s => (
              <div key={s.symbol}><dt>{s.symbol} share of holdings</dt><dd>{s.before_percent ?? '—'}% → {s.after_percent ?? '—'}%</dd></div>
            ))}
          </dl>
          {result.notes.length > 0 && <ul className="whatif-notes">{result.notes.map(n => <li key={n}>{n}</li>)}</ul>}
          <div className="whatif-actions">
            <AskAiLink label="Explain my risk checks" ask={{ scope: 'risk', question: `I am considering: ${describe}. Explain my current risk checks and what limits apply.` }} />
          </div>
          <small className="fine-print">Margin for the proposed legs is not modelled. Share-of-holdings figures are informational, not policy checks.</small>
        </div>
      )}
    </section>
  )
}

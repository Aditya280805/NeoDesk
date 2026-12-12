import { useState } from 'react'
import { History } from 'lucide-react'
import { api, failure } from '@/lib/api'
import AskAiLink from '@/components/AskAiLink'
import { backtestQuestion, explainQuestion, isFitResult, reasonLabel, type FitResult } from '@/lib/holdingFit'

const inr = (v: string | null) => v == null ? '—' : new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 }).format(Number(v))
const signed = (v: string) => (Number(v) > 0 ? '+' : '') + Number(v).toLocaleString('en-IN', { maximumFractionDigits: 2 })

/** How covered calls on the user's own holdings would have done, from the NSE daily archive. Places no orders. */
export default function HoldingFitPanel() {
  const [otm, setOtm] = useState('2')
  const [minDays, setMinDays] = useState('7')
  const [result, setResult] = useState<FitResult | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function run() {
    setBusy(true); setError('')
    try {
      const otmValue = Number(otm), days = Number(minDays)
      if (!(otmValue >= 0 && otmValue <= 50)) throw new Error('OTM % must be between 0 and 50.')
      if (!Number.isInteger(days) || days < 1 || days > 60) throw new Error('Days before expiry must be a whole number from 1 to 60.')
      const raw = await api<unknown>('/options-agent/portfolio/strategy-fit', 'POST', { call_otm_percent: otm, min_days_to_expiry: days })
      if (!isFitResult(raw)) throw new Error('Unexpected strategy-fit response.')
      setResult(raw)
    } catch (e) { setError(failure(e)) } finally { setBusy(false) }
  }

  const skipped = result ? [...result.unavailable, ...result.excluded] : []
  return (
    <section className="panel padded fit-panel" aria-label="Covered-call history on my holdings">
      <header className="whatif-header">
        <History size={16} />
        <b>Covered calls on my holdings</b>
        <small>History from NSE daily closes · low confidence · not a recommendation</small>
      </header>
      <div className="whatif-actions">
        <label>Call OTM % <input aria-label="Call OTM percent" inputMode="decimal" value={otm} disabled={busy} onChange={e => setOtm(e.target.value)} /></label>
        <label>Enter ≥ days before expiry <input aria-label="Minimum days to expiry" inputMode="numeric" value={minDays} disabled={busy} onChange={e => setMinDays(e.target.value)} /></label>
        <button type="button" className="primary" disabled={busy} onClick={() => void run()}>{busy ? 'Checking history…' : 'Check my holdings'}</button>
      </div>
      {error && <p role="alert" className="whatif-error">{error}</p>}
      {result && (
        <div className="whatif-result" aria-live="polite">
          {result.holdings.length ? (
            <div className="table-scroll">
              <table>
                <thead><tr><th>Holding</th><th>Cycles</th><th>Called away</th><th>Avg premium</th><th>vs just holding, per share</th><th>For your lots</th><th /></tr></thead>
                <tbody>{result.holdings.map(h => (
                  <tr key={h.symbol}>
                    <td>{h.symbol}<small> {h.quantity} sh · lot {h.current_lot_size}</small></td>
                    <td>{h.cycles}<small> {h.first_expiry.slice(0, 7)} → {h.last_expiry.slice(0, 7)}</small></td>
                    <td>{h.called_away} of {h.cycles}</td>
                    <td>{h.avg_premium_yield_percent}%</td>
                    <td className={Number(h.result_per_share) >= 0 ? 'positive' : 'negative'}>
                      ₹{signed(h.result_per_share)}{h.result_percent_of_avg_price ? <small> {signed(h.result_percent_of_avg_price)}%</small> : null}
                    </td>
                    <td>{h.lots_coverable ? `${inr(h.result_for_coverable_lots_inr)} · ${h.lots_coverable} lot${h.lots_coverable > 1 ? 's' : ''}` : <small>below one lot</small>}</td>
                    <td><div className="table-actions">
                      <AskAiLink label="Backtest" description={`Draft a full backtest for ${h.symbol}`} ask={{ scope: 'strategy_draft', question: backtestQuestion(h.symbol, result.call_otm_percent, result.min_days_to_expiry) }} />
                      <AskAiLink description={`Ask AI about ${h.symbol} covered calls`} ask={{ scope: 'portfolio', question: explainQuestion(h, result.call_otm_percent) }} />
                    </div></td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          ) : <div className="empty-state">None of your holdings have option history in the archive.</div>}
          {skipped.length > 0 && <p className="fine-print">Not included: {skipped.map(s => `${s.symbol ?? 'holdings'} (${reasonLabel(s.reason)})`).join(', ')}.</p>}
          {result.holdings.some(h => h.notes.length) && <ul className="whatif-notes">{result.holdings.flatMap(h => h.notes.map(n => <li key={h.symbol + n}>{h.symbol}: {n}</li>))}</ul>}
          <ul className="whatif-notes">{result.limitations.map(l => <li key={l}>{l}</li>)}</ul>
        </div>
      )}
    </section>
  )
}

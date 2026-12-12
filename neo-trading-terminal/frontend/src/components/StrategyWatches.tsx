import { useEffect, useState } from 'react'
import { Bell, RefreshCw, Trash2 } from 'lucide-react'
import { api, failure } from '@/lib/api'
import AskAiLink from '@/components/AskAiLink'
import { backtestQuestion, isWatchList, STATUS_LABEL, toWatchBody, type WatchForm, type WatchList } from '@/lib/strategyWatch'

const BASE = '/options-platform/strategy-watches'
const EMPTY: WatchForm = { underlying_id: '', call_otm_percent: '2', min_days_to_expiry: '7', min_premium_yield_percent: '1.5' }

/** End-of-day watches on covered-call setups. Alerts are information only; nothing is ever ordered. */
export default function StrategyWatches({ onSeen }: { onSeen?: () => void }) {
  const [list, setList] = useState<WatchList | null>(null)
  const [form, setForm] = useState<WatchForm>(EMPTY)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let live = true
    api<unknown>(BASE).then(raw => {
      if (!live) return
      if (!isWatchList(raw)) throw new Error('Unexpected watch response.')
      setList(raw)
      if (raw.alerts.some(a => !a.read)) api(`${BASE}/alerts/read`, 'POST').then(() => onSeen?.()).catch(() => {})
    }).catch(e => { if (live) setError(failure(e)) })
    return () => { live = false }
  }, [onSeen])

  async function act(fn: () => Promise<unknown>) {
    setBusy(true); setError('')
    try {
      await fn()
      const raw = await api<unknown>(BASE)
      if (isWatchList(raw)) setList(raw)
    } catch (e) { setError(failure(e)) } finally { setBusy(false) }
  }

  const add = () => act(async () => { await api(BASE, 'POST', toWatchBody(form)); setForm(EMPTY) })
  const remove = (id: string) => act(() => api(`${BASE}/${encodeURIComponent(id)}`, 'DELETE'))
  const checkNow = () => act(() => api(`${BASE}/check`, 'POST'))
  const set = (k: keyof WatchForm) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value })

  return (
    <section className="panel padded strategy-watches" aria-label="Strategy watches">
      <header className="backtest-compare-head">
        <h2><Bell size={16} /> Watches</h2>
        <button type="button" className="ask-ai-link" disabled={busy} onClick={() => void checkNow()}><RefreshCw size={12} /> Check now</button>
      </header>
      <p className="fine-print">
        Checked once a day against the NSE daily archive{list?.archive.last_day ? ` (latest close: ${list.archive.last_day})` : ''}.
        You get an alert when a covered-call setup&apos;s premium reaches your threshold. No order is ever placed.
      </p>
      {error && <p className="error" role="alert">{error}</p>}

      <form className="strategy-watch-form" onSubmit={e => { e.preventDefault(); void add() }}>
        <label><span>Symbol</span><input value={form.underlying_id} onChange={set('underlying_id')} placeholder="RELIANCE" /></label>
        <label><span>Call OTM %</span><input value={form.call_otm_percent} onChange={set('call_otm_percent')} /></label>
        <label><span>≥ days to expiry</span><input value={form.min_days_to_expiry} onChange={set('min_days_to_expiry')} /></label>
        <label><span>Alert at premium ≥ % of spot</span><input value={form.min_premium_yield_percent} onChange={set('min_premium_yield_percent')} /></label>
        <button type="submit" className="primary" disabled={busy}>Add watch</button>
      </form>

      {list && list.alerts.length > 0 && (
        <div className="strategy-watch-alerts">
          <h3>Alerts</h3>
          <ul>{list.alerts.map(a => (
            <li key={a.id} className={a.read ? '' : 'unread'}>
              <span>{a.message}</span>
              <span className="strategy-watch-links">
                <AskAiLink ask={{ scope: 'strategy_draft', question: backtestQuestion(a.watch) }} label="Backtest this setup" />
              </span>
            </li>
          ))}</ul>
        </div>
      )}

      {list && (list.watches.length === 0 ? (
        <p className="fine-print">No watches yet. Add one above, for example RELIANCE · 2% OTM · alert at 1.5%.</p>
      ) : (
        <table className="backtest-compare-list">
          <thead><tr><th>Watch</th><th>Latest close</th><th>Today&apos;s setup</th><th /></tr></thead>
          <tbody>{list.watches.map(w => {
            const r = w.last_result
            return (
              <tr key={w.id}>
                <td>{w.underlying_id} · {w.call_otm_percent}% OTM · ≥{w.min_days_to_expiry}d · alert at {w.min_premium_yield_percent}%</td>
                <td>{r?.day ?? '—'}</td>
                <td>{!r ? 'Not checked yet' : r.status !== 'ok' ? (STATUS_LABEL[r.status] ?? r.status)
                  : <>{r.expiry} {r.strike} call ₹{r.premium} = <b>{r.premium_yield_percent}%</b> {r.triggered ? '· alert' : '· below threshold'}</>}</td>
                <td><button type="button" className="ask-ai-link" aria-label={`Remove ${w.underlying_id} watch`} disabled={busy} onClick={() => void remove(w.id)}><Trash2 size={12} /> Remove</button></td>
              </tr>
            )
          })}</tbody>
        </table>
      ))}
      <small className="fine-print">Premiums are daily closing prices, not prices you could trade at now. History and alerts are not recommendations.</small>
    </section>
  )
}

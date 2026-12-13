import { useEffect, useRef, useState } from 'react'
import { FlaskConical, Play, RefreshCw, Square } from 'lucide-react'
import { api, failure } from '@/lib/api'
import AskAiLink from '@/components/AskAiLink'
import {
  applyFields, draftFields, isResolution, summarizeReport, SKIP_REASONS, STRATEGY_NAME, TERMINAL_JOB,
  type DraftFields, type DraftResolution, type StrategyDraft,
} from '@/lib/strategyDraft'

type Job = { id: string; status: string; error?: string | null; report?: unknown }

const FIELD_LABELS: [keyof DraftFields, string, StrategyDraft['kind'][]?][] = [
  ['long_call_otm_percent', 'Bought call OTM %', ['bull_call_spread']], ['call_otm_percent', 'Call OTM % (sold)', ['covered_call', 'collar', 'bull_call_spread']], ['put_otm_percent', 'Put OTM %', ['collar', 'short_put']], ['min_days_to_expiry', 'Min days to expiry'],
  ['lots', 'Lots per cycle'], ['start_date', 'From (YYYY-MM-DD)'], ['end_date', 'To (YYYY-MM-DD)'],
  ['initial_capital_inr', 'Capital ₹ (blank = auto)'], ['opening_fee_inr', 'Fee per leg at entry ₹'], ['expiry_fee_inr', 'Fee per option leg at expiry ₹'],
  ['slippage_per_unit', 'Slippage ₹/unit'],
]

export default function StrategyDraftCard({ draft: initialDraft, resolution: initialResolution }: { draft: StrategyDraft; resolution: DraftResolution }) {
  const [draft, setDraft] = useState(initialDraft)
  const [resolution, setResolution] = useState(initialResolution)
  const [fields, setFields] = useState(() => draftFields(initialDraft))
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [job, setJob] = useState<Job | null>(null)
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])

  const running = job !== null && !TERMINAL_JOB.includes(job.status)
  useEffect(() => {
    if (!job || !running) return
    const id = job.id
    const timer = setInterval(() => {
      if (document.visibilityState !== 'visible') return
      api<Job>(`/options-platform/backtests/${encodeURIComponent(id)}`)
        .then(next => { if (mounted.current) setJob(next) })
        .catch(e => { if (mounted.current) setError(failure(e)) })
    }, 3000)
    return () => clearInterval(timer)
  }, [job, running])

  async function preview() {
    setBusy(true); setError('')
    try {
      const next = applyFields(draft, fields)
      const raw = await api<{ draft: StrategyDraft; resolution: unknown }>('/options-platform/strategy-drafts/resolve', 'POST', next)
      if (!isResolution(raw.resolution)) throw new Error('Unexpected draft response.')
      if (!mounted.current) return
      setDraft(raw.draft); setResolution(raw.resolution); setFields(draftFields(raw.draft)); setEditing(false); setJob(null)
    } catch (e) { if (mounted.current) setError(failure(e)) } finally { if (mounted.current) setBusy(false) }
  }

  async function run() {
    if (!resolution.request || !resolution.schedule_hash) return
    setBusy(true); setError('')
    try {
      // The server re-resolves the draft and refuses (409) if it no longer matches what was reviewed.
      const started = await api<Job>('/options-platform/strategy-drafts/run', 'POST', { draft, schedule_hash: resolution.schedule_hash })
      if (mounted.current) setJob(started)
    } catch (e) { if (mounted.current) setError(failure(e)) } finally { if (mounted.current) setBusy(false) }
  }

  async function cancel() {
    if (!job) return
    try { const next = await api<Job>(`/options-platform/backtests/${encodeURIComponent(job.id)}/cancel`, 'POST'); if (mounted.current) setJob(next) }
    catch (e) { if (mounted.current) setError(failure(e)) }
  }

  const collar = draft.kind === 'collar'
  const spread = draft.kind === 'bull_call_spread'
  const shortPut = draft.kind === 'short_put'
  const summary = job?.status === 'completed' ? summarizeReport(job.report) : []
  return (
    <section className="strategy-draft-card" aria-label="Strategy draft">
      <header>
        <FlaskConical size={15} />
        <b>{STRATEGY_NAME[draft.kind] ?? draft.kind} · {draft.underlying_id}</b>
        <small>{draft.source === 'nse_archive' ? 'NSE daily archive · low confidence · ' : ''}Draft · nothing has run</small>
      </header>

      {editing ? (
        <div className="strategy-draft-fields">
          {FIELD_LABELS.filter(([, , only]) => !only || only.includes(draft.kind)).map(([key, label]) => (
            <label key={key}><span>{label}</span>
              <input value={fields[key]} disabled={busy} onChange={e => setFields({ ...fields, [key]: e.target.value })} />
            </label>
          ))}
        </div>
      ) : (
        <dl className="strategy-draft-rules">
          {spread && <div><dt>Buy call</dt><dd>{draft.long_call_otm_percent}% OTM</dd></div>}
          {!shortPut && <div><dt>{spread ? 'Sell call' : 'Call'}</dt><dd>{draft.call_otm_percent}% OTM</dd></div>}
          {(collar || shortPut) && <div><dt>{shortPut ? 'Sell put' : 'Put'}</dt><dd>{draft.put_otm_percent}% OTM</dd></div>}
          <div><dt>Entry</dt><dd>≥ {draft.min_days_to_expiry} days before expiry</dd></div>
          <div><dt>Size</dt><dd>{draft.lots} lot(s)</dd></div>
          <div><dt>Dates</dt><dd>{draft.start_date ?? 'dataset start'} → {draft.end_date ?? 'dataset end'}</dd></div>
          <div><dt>Costs</dt><dd>₹{draft.opening_fee_inr}/leg entry · ₹{draft.expiry_fee_inr}/leg expiry · ₹{draft.slippage_per_unit}/unit slip</dd></div>
        </dl>
      )}

      {resolution.entries.length > 0 && (
        <details className="strategy-draft-schedule">
          <summary>Schedule: {resolution.entries.length} cycle(s){resolution.skipped.length ? `, ${resolution.skipped.length} skipped` : ''}</summary>
          <table>
            <thead><tr><th>Enter</th><th>Expiry</th><th>Spot</th>{spread && <th>Buy call</th>}{!shortPut && <th>{spread ? 'Sell call' : 'Call'}</th>}{(collar || shortPut) && <th>Put</th>}<th>Qty</th><th>{shortPut ? 'Put bid' : 'Call bid'}</th><th>{spread ? 'Net debit' : 'Yield'}</th></tr></thead>
            <tbody>{resolution.entries.map(e => (
              <tr key={e.decision_at}>
                <td>{e.decision_at.slice(0, 16).replace('T', ' ')}</td><td>{e.expiry}</td><td>{e.spot_mid}</td>{spread && <td>{e.long_call_strike}</td>}{!shortPut && <td>{e.call_strike}</td>}
                {(collar || shortPut) && <td>{e.put_strike}</td>}<td>{e.quantity}</td><td>{shortPut ? e.put_bid : e.call_bid}</td><td>{spread ? `₹${e.net_debit ?? '—'}` : `${e.premium_yield_percent ?? '—'}%`}</td>
              </tr>
            ))}</tbody>
          </table>
          {resolution.skipped.length > 0 && (
            <ul className="strategy-draft-skipped">{resolution.skipped.map(s => <li key={s.expiry}>{s.expiry}: {SKIP_REASONS[s.reason] ?? s.reason}</li>)}</ul>
          )}
        </details>
      )}

      {resolution.issues.length > 0 && <ul className="strategy-draft-issues">{resolution.issues.map(i => <li key={i.code}>{i.detail}</li>)}</ul>}
      {resolution.assumptions.length > 0 && <ul className="strategy-draft-assumptions">{resolution.assumptions.map(a => <li key={a}>{a}</li>)}</ul>}
      {error && <p role="alert" className="strategy-draft-error">{error}</p>}

      {job && (
        <div className="strategy-draft-job" aria-live="polite">
          <span>Backtest {job.status}{job.status === 'failed' && job.error ? `: ${job.error}` : ''}</span>
          {running && <button type="button" className="ask-ai-link" onClick={() => void cancel()}><Square size={12} /> Cancel</button>}
        </div>
      )}
      {summary.length > 0 && (
        <dl className="strategy-draft-result">{summary.map(s => <div key={s.label}><dt>{s.label}</dt><dd>{s.value}</dd></div>)}</dl>
      )}

      <div className="strategy-draft-actions">
        {editing
          ? <button type="button" disabled={busy} onClick={() => void preview()}><RefreshCw size={13} /> Update preview</button>
          : <button type="button" disabled={busy || running} onClick={() => setEditing(true)}>Adjust rules</button>}
        {!editing && !job && (
          <button type="button" className="primary" disabled={busy || !resolution.request} onClick={() => void run()}><Play size={13} /> Run backtest</button>
        )}
        {job?.status === 'completed' && (
          <AskAiLink ask={{ report: { kind: 'backtest', id: job.id }, question: 'Explain this backtest: what drove the result, and what the limitations are.' }}
            label="Explain this result" />
        )}
      </div>
      <small className="strategy-draft-footnote">Historical and theoretical. Uses your imported data only; no broker orders are placed.</small>
    </section>
  )
}

import { useEffect, useState } from 'react'
import { GitCompare, RefreshCw, SlidersHorizontal } from 'lucide-react'
import { api, failure } from '@/lib/api'
import AskAiLink from '@/components/AskAiLink'
import StrategyDraftCard from '@/components/StrategyDraftCard'
import { isResolution, type DraftResolution, type StrategyDraft } from '@/lib/strategyDraft'
import {
  explainQuestion, isCompareResult, METRIC_ROWS, runLabel, tweakVariants,
  type BacktestJob, type CompareResult,
} from '@/lib/backtestCompare'

const show = (v: unknown) => v == null || v === '' ? '—' : String(v)

/** The user's saved backtests: compare two side by side, or re-run one with a single setting changed. */
export default function BacktestCompare() {
  const [jobs, setJobs] = useState<BacktestJob[]>([])
  const [picked, setPicked] = useState<string[]>([])
  const [result, setResult] = useState<CompareResult | null>(null)
  const [tweaking, setTweaking] = useState<string | null>(null)
  const [card, setCard] = useState<{ key: string; draft: StrategyDraft; resolution: DraftResolution } | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const [cardCount, setCardCount] = useState(0)
  const fetchJobs = () => api<BacktestJob[]>('/options-platform/backtests?limit=30')
  useEffect(() => {
    let live = true
    fetchJobs().then(list => { if (live) setJobs(list) }).catch(e => { if (live) setError(failure(e)) })
    return () => { live = false }
  }, [])
  function load() {
    setError('')
    fetchJobs().then(setJobs).catch(e => setError(failure(e)))
  }

  function toggle(id: string) {
    setResult(null)
    setPicked(p => p.includes(id) ? p.filter(x => x !== id) : [...p, id].slice(-2))
  }

  async function compare() {
    if (picked.length !== 2) return
    setBusy(true); setError('')
    try {
      const raw = await api<unknown>(`/options-platform/backtests/compare?a=${encodeURIComponent(picked[0])}&b=${encodeURIComponent(picked[1])}`)
      if (!isCompareResult(raw)) throw new Error('Unexpected comparison response.')
      setResult(raw)
    } catch (e) { setError(failure(e)) } finally { setBusy(false) }
  }

  async function tweak(label: string, draft: StrategyDraft) {
    setBusy(true); setError(''); setCard(null)
    try {
      const raw = await api<{ draft: StrategyDraft; resolution: unknown }>('/options-platform/strategy-drafts/resolve', 'POST', draft)
      if (!isResolution(raw.resolution)) throw new Error('Unexpected draft response.')
      setCardCount(n => n + 1)
      setCard({ key: label, draft: raw.draft, resolution: raw.resolution })
    } catch (e) { setError(failure(e)) } finally { setBusy(false) }
  }

  const done = jobs.filter(j => j.status === 'completed')
  return (
    <section className="panel padded backtest-compare" aria-label="My backtests">
      <header className="backtest-compare-head">
        <h2><GitCompare size={16} /> My backtests</h2>
        <button type="button" className="ask-ai-link" onClick={load}><RefreshCw size={12} /> Refresh</button>
      </header>
      <p className="fine-print">Tick two finished runs to compare them, or re-run one with a single setting changed. Nothing runs until you press Run.</p>
      {error && <p className="error" role="alert">{error}</p>}
      {jobs.length === 0 ? (
        <p className="fine-print">No backtests yet. Ask the AI chat to “backtest 2% OTM covered calls on RELIANCE”, then press Run on the draft card.</p>
      ) : (
        <table className="backtest-compare-list">
          <thead><tr><th /><th>Run</th><th>Status</th><th /></tr></thead>
          <tbody>{jobs.map(j => (
            <tr key={j.id}>
              <td><input type="checkbox" aria-label={`Select ${runLabel(j)}`} disabled={j.status !== 'completed'} checked={picked.includes(j.id)} onChange={() => toggle(j.id)} /></td>
              <td>{runLabel(j)}</td>
              <td>{j.status}</td>
              <td>
                {j.status === 'completed' && j.draft && (
                  <button type="button" className="ask-ai-link" onClick={() => { setTweaking(tweaking === j.id ? null : j.id); setCard(null) }}>
                    <SlidersHorizontal size={12} /> Tweak &amp; rerun
                  </button>
                )}
                {j.status === 'completed' && <AskAiLink ask={{ report: { kind: 'backtest', id: j.id }, question: 'Explain this backtest: what drove the result, and what the limitations are.' }} label="Explain" />}
              </td>
            </tr>
          ))}</tbody>
        </table>
      )}

      {tweaking && (() => {
        const job = jobs.find(j => j.id === tweaking)
        if (!job?.draft) return null
        return (
          <div className="backtest-tweaks" aria-label="Change one setting">
            <span>Change one setting:</span>
            {tweakVariants(job.draft).map(v => (
              <button key={v.label} type="button" disabled={busy} onClick={() => void tweak(v.label, v.draft)}>{v.label}</button>
            ))}
          </div>
        )
      })()}
      {card && <StrategyDraftCard key={`${card.key}-${cardCount}`} draft={card.draft} resolution={card.resolution} />}

      {done.length >= 2 && (
        <button type="button" className="primary" disabled={busy || picked.length !== 2} onClick={() => void compare()}>
          <GitCompare size={13} /> Compare {picked.length}/2 selected
        </button>
      )}

      {result && (
        <div className="backtest-compare-result" aria-live="polite">
          <table>
            <thead><tr><th /><th>A · {result.a.draft ? runLabel({ id: result.a.id, status: 'completed', draft: result.a.draft }) : 'Run A'}</th>
              <th>B · {result.b.draft ? runLabel({ id: result.b.id, status: 'completed', draft: result.b.draft }) : 'Run B'}</th></tr></thead>
            <tbody>
              {result.input_differences.map(d => (
                <tr key={d.field} className="backtest-compare-diff"><td>{d.label}</td><td>{show(d.a)}</td><td>{show(d.b)}</td></tr>
              ))}
              {METRIC_ROWS.map(([label, read]) => (
                <tr key={label}><td>{label}</td><td>{read(result.a.metrics)}</td><td>{read(result.b.metrics)}</td></tr>
              ))}
            </tbody>
          </table>
          <ul className="backtest-compare-drivers">{result.drivers.map(d => <li key={d}>{d}</li>)}</ul>
          {result.warnings.length > 0 && <ul className="whatif-notes">{result.warnings.map(w => <li key={w}>{w}</li>)}</ul>}
          <AskAiLink ask={{ report: { kind: 'backtest', id: result.b.id }, question: explainQuestion(result) }} label="Explain the difference" />
          <ul className="fine-print">{result.limitations.map(l => <li key={l}>{l}</li>)}</ul>
        </div>
      )}
    </section>
  )
}

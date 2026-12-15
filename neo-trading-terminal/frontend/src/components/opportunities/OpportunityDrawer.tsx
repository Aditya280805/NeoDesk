import { useEffect, useRef, useState } from 'react'
import { X } from 'lucide-react'
import { api, failure } from '@/lib/api'
import { draftRules, keyFigures, rawValue, seedLegs, type Candidate, type Result, type Ranking } from '@/lib/opportunities'
import { isResolution, type DraftResolution, type StrategyDraft } from '@/lib/strategyDraft'
import StrategyDraftCard from '@/components/StrategyDraftCard'
import WhatIfRiskPanel from '@/components/WhatIfRiskPanel'

export type Selection = { row: Candidate; run: Ranking; action: 'details' | 'risk' | 'draft'
  definitions: Result['metric_definitions'] }

const explanations: Record<string, string> = {
  mwpl_banned: 'The stock is on the exchange ban list.',
  mwpl_unknown: 'The ban list could not be verified.',
  bid_size_shortfall: 'Bid quantity is below one lot.',
  bid_size_unverified: 'Available bid quantity could not be verified.',
  wide_spread: 'The spread exceeds 15% of the bid.',
  crossed_quote: 'The ask is lower than the bid.',
  call_stale: 'The call quote is outside the freshness window.',
  spot_stale: 'The stock quote is outside the freshness window.',
  no_usable_ask: 'The ask is missing or invalid.',
  no_usable_bid: 'The bid is missing or invalid.',
  spot_unavailable: 'Stock price unavailable.',
  call_unavailable: 'Option quote unavailable.',
}

function Draft({ row }: { row: Candidate }) {
  const [result, setResult] = useState<{ draft: StrategyDraft; resolution: DraftResolution }>()
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    async function preview() {
      try {
        const reply = await api<{ draft: StrategyDraft; resolution: DraftResolution }>(
          '/options-platform/strategy-drafts/resolve', 'POST', draftRules(row))
        if (!reply.draft || !isResolution(reply.resolution)) throw new Error('Invalid draft response.')
        if (active) setResult(reply)
      } catch (cause) { if (active) setError(failure(cause)) }
    }
    const timer = setTimeout(preview, 0)
    return () => { active = false; clearTimeout(timer) }
  }, [row])
  if (error) return <p role="alert">{error}</p>
  return result ? <StrategyDraftCard {...result} /> : <p role="status">Preparing historical schedule…</p>
}

export default function OpportunityDrawer({ selection, owned, close }: {
  selection: Selection; owned: boolean; close: () => void
}) {
  const { row, definitions, run } = selection
  const closing = run.source === 'nse_eod'
  const [action, setAction] = useState(selection.action)
  const dialog = useRef<HTMLDialogElement>(null)
  const [seed] = useState(() => ({ key: 1, legs: seedLegs(row, owned) }))
  useEffect(() => {
    const element = dialog.current!
    element.showModal()
    return () => element.close()
  }, [])
  return <dialog className="finder-drawer" ref={dialog} aria-labelledby="contract-title"
    onCancel={close} onClick={event => { if (event.target === dialog.current) close() }}>
    <article>
      <header>
        <h2 id="contract-title">{row.underlying} · ₹{row.metrics.strike} call · {row.expiry}</h2>
        <button aria-label="Close details" onClick={close}><X size={17} /></button>
      </header>
      <nav className="finder-tabs" aria-label="Contract tools">
        <button aria-pressed={action === 'details'} onClick={() => setAction('details')}>Details</button>
        {!closing && <button aria-pressed={action === 'risk'} onClick={() => setAction('risk')}>What-if</button>}
        <button aria-pressed={action === 'draft'} onClick={() => setAction('draft')}>Backtest</button>
      </nav>
      {row.blocked && <strong>Blocked</strong>}
      {row.flags.map(flag => <p key={flag}>{explanations[flag] ?? flag.replaceAll('_', ' ')}</p>)}
      {action === 'risk' && <WhatIfRiskPanel seed={seed} />}
      {action === 'draft' && <Draft row={row} />}
      {action === 'details' && <>
        <dl className="finder-metrics finder-key-figures">{keyFigures(row).map(figure =>
          <div key={figure.key}><dt>{figure.label}</dt><dd>{figure.value}</dd>
            {definitions[figure.key] && <dd className="fine-print">{definitions[figure.key].formula}</dd>}</div>)}</dl>
        <h3>Covered call</h3>
        {row.legs.map(leg => <p key={leg.instrument_id}>{leg.side === 'long' ? 'Long stock' : 'Short call'} · {leg.quantity} units · {leg.instrument_id}</p>)}
        {closing ? <p>Historical NSE closes on {run.session_date}. Execution prices and liquidity are unavailable.</p>
          : <a className="text-link" href={`/options-platform/?run=${run.id}&opportunity=${row.id}`}>Analyze saved quotes ↗</a>}
        <details className="finder-raw">
          <summary>All saved fields</summary>
          <dl className="finder-metrics">{Object.entries(row.metrics).map(([key, value]) =>
            <div key={key}><dt>{definitions[key]?.label ?? key.replaceAll('_', ' ')}</dt>
              <dd>{rawValue(key, value)}</dd></div>)}</dl>
        </details>
      </>}
      <p className="fine-print">{run.source} · {run.calculator_version} · {run.input_cutoff}</p>
    </article>
  </dialog>
}

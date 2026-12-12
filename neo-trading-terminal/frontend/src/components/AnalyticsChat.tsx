import { useEffect, useRef, useState } from 'react'
import { api, failure } from '@/lib/api'

type Context = { underlying: string; exchange: string; expiry: string | null }
type Stage = {
  role: string; interpretation: string; status: string
  evidence: Record<string, unknown>
  claims: { evidence_id: string; path: (string | number)[]; value: unknown }[]
}
export type AnalyticsResult = {
  read_only: true
  scope: 'analytics'; status: string; answer: string; stages: Stage[]
  continuation_id: string | null; continuations_exhausted?: boolean
  selected_proposal?: { proposal_id: string; template: string; legs: { side: string; contract_id: string; quantity: number }[] } | null
  pending?: { role: string; tools: string[] }[]
}

function evidenceSummary(value: unknown) {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return null
  const record = value as Record<string, unknown>
  const reasons = record.unavailable_reasons
  return { status: typeof record.status === 'string' ? record.status : 'Coverage unknown',
    missing: typeof reasons === 'object' && reasons !== null && !Array.isArray(reasons)
      ? Object.entries(reasons).filter((entry): entry is [string, string] => typeof entry[1] === 'string') : [] }
}

export function HistoricalInputs({ context, busy, historicalInput, setHistoricalInput, setError }: {
  context: Context; busy: boolean; historicalInput: string; setHistoricalInput: (value: string) => void; setError: (value: string) => void
}) {
  const [savedImports, setSavedImports] = useState<{ dataset_id: string }[]>([])
  const [ledgerMapping, setLedgerMapping] = useState({ date_column: 'date', type_column: 'type', amount_column: 'amount_paise', unit: 'PAISE', date_format: '%Y-%m-%d' })
  const [ledgerTypeValues, setLedgerTypeValues] = useState('{}')
  const [ledgerDebitColumn, setLedgerDebitColumn] = useState('')
  const [ledgerCreditColumn, setLedgerCreditColumn] = useState('')
  const revision = useRef(0)
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    const generation = ++revision.current
    return () => { mounted.current = false; revision.current = generation + 1 }
  }, [])
  return <details><summary>Optional historical inputs</summary>
        <button type="button" disabled={busy} onClick={async () => {
          const expectedRevision = revision.current
          try {
            const response = await api<{ items: { dataset_id: string }[] }>('/options-agent/imports')
            if (mounted.current && expectedRevision === revision.current) setSavedImports(response.items)
          } catch (error) { if (expectedRevision === revision.current) setError(failure(error)) }
        }}>Show saved imports</button>
        <p>Delete removes the original saved import. Previously generated reports may retain derived summaries.</p>
        {savedImports.map(item => <div key={item.dataset_id}>
          <span>Import {item.dataset_id.slice(0, 8)}</span>
          <button type="button" disabled={busy} onClick={async () => {
            if (!window.confirm('Permanently delete this saved import? Derived reports are retained.')) return
            const expectedRevision = revision.current
            try {
              await api(`/options-agent/imports/${item.dataset_id}`, 'DELETE')
              if (mounted.current && expectedRevision === revision.current) setSavedImports(items => items.filter(row => row.dataset_id !== item.dataset_id))
            } catch (error) { if (expectedRevision === revision.current) setError(failure(error)) }
          }}>Delete import</button>
        </div>)}
        <label>Optional ledger CSV (up to 1 MiB)
          <input type="file" accept=".csv,text/csv" disabled={busy} onChange={async event => {
            const file = event.target.files?.[0]
            const selectedRevision = revision.current
            event.target.value = ''
            if (!file) return
            if (file.size > 1048576) { setError('Ledger must be at most 1 MiB.'); return }
            try {
              const text = await file.text()
              if (!mounted.current || selectedRevision !== revision.current) return
              const existing = historicalInput.trim() ? JSON.parse(historicalInput) : {
                context, observed_at: new Date().toISOString(), provenance: 'user ledger upload', licence: 'uploaded by account owner',
              }
              setHistoricalInput(JSON.stringify({ ...existing, ledger_csv: text, ledger_mapping: { ...ledgerMapping,
                ...(ledgerDebitColumn || ledgerCreditColumn ? { debit_column: ledgerDebitColumn, credit_column: ledgerCreditColumn } : {}),
                type_values: JSON.parse(ledgerTypeValues) } }, null, 2))
              setError('')
            } catch (error) { setError(failure(error)) }
          }} />
        </label>
        <fieldset disabled={busy}><legend>CSV column mapping (set before selecting the file)</legend>
          {(['date_column', 'type_column', 'amount_column'] as const).map(key => <label key={key}>{key.replaceAll('_', ' ')}
            <input value={ledgerMapping[key]} onChange={event => setLedgerMapping(value => ({ ...value, [key]: event.target.value }))} />
          </label>)}
          <label>Amount unit<select value={ledgerMapping.unit} onChange={event => setLedgerMapping(value => ({ ...value, unit: event.target.value }))}><option value="PAISE">Paise</option><option value="INR">Rupees</option></select></label>
          <label>Date format<select value={ledgerMapping.date_format} onChange={event => setLedgerMapping(value => ({ ...value, date_format: event.target.value }))}><option value="%Y-%m-%d">YYYY-MM-DD</option><option value="%d/%m/%Y">DD/MM/YYYY</option><option value="%d-%m-%Y">DD-MM-YYYY</option></select></label>
          <label>Transaction labels (JSON, for example {`{"Money In":"DEPOSIT"}`})<input value={ledgerTypeValues} onChange={event => setLedgerTypeValues(event.target.value)} /></label>
          <label>Debit column (optional; supply both columns)<input value={ledgerDebitColumn} onChange={event => setLedgerDebitColumn(event.target.value)} /></label>
          <label>Credit column<input value={ledgerCreditColumn} onChange={event => setLedgerCreditColumn(event.target.value)} /></label>
          <p>When debit and credit columns are supplied, the amount column is ignored. Transaction labels must agree with the direction; they are never guessed.</p>
        </fieldset>
        <p>Standard CSV format: date,type,amount_paise. Dates use YYYY-MM-DD; amounts are nonnegative integer paise. Types: DEPOSIT, WITHDRAWAL, CHARGE, SETTLEMENT_CREDIT, SETTLEMENT_DEBIT. Remove personal identifiers. The upload is submitted with your next question and stored privately with your account. Clear the text below to remove it before submission.</p>
        <label>Declared historical input JSON
          <textarea value={historicalInput} maxLength={2000000} disabled={busy} onChange={event => setHistoricalInput(event.target.value)} />
        </label>
        <p>Include provenance, licence, matching market context and dated OHLCV or cash-flow-adjusted returns. Imported observations are labelled unverified and retain their original dates.</p>
      </details>
}

export function AnalyticsEvidence({ result, busy, onContinue }: { result: AnalyticsResult; busy: boolean; onContinue: () => void }) {
  return <div aria-live="polite">
      <p>Status: {result.status}</p>
      {result.selected_proposal && <article aria-label="Selected hypothetical proposal">
        <h3>Selected hypothetical proposal</h3>
        <p>{result.selected_proposal.template.replaceAll('_', ' ')} · {result.selected_proposal.proposal_id}</p>
        <ul>{result.selected_proposal.legs.map(leg => <li key={leg.contract_id}>{leg.side} {leg.quantity} · {leg.contract_id}</li>)}</ul>
        <p>Post-proposal costs and combined-account risk require captured supporting inputs. Read the downstream coverage before assessing this proposal.</p>
      </article>}
      {result.stages.map((stage, index) => <article key={`${stage.role}-${index}`}>
        <h3>{stage.role.replaceAll('_', ' ')}</h3>
        <p>{stage.interpretation}</p>
        <dl>{stage.claims.map((claim, index) => <div key={index}>
          <dt>{claim.path.join(' → ')}</dt><dd>{String(claim.value ?? 'Unavailable')} · evidence {claim.evidence_id}</dd>
        </div>)}</dl>
        {Object.entries(stage.evidence).map(([name, value]) => {
          const info = evidenceSummary(value)
          return info && <div className="analytics-evidence-summary" key={name}>
            <strong>{name.replaceAll('_', ' ')} · {info.status}</strong>
            {info.missing.length > 0 && <ul>{info.missing.slice(0, 8).map(([field, reason]) => <li key={field}>{field}: {reason}</li>)}</ul>}
            {info.missing.length > 8 && <small>{info.missing.length - 8} more coverage notes in the evidence details.</small>}
          </div>
        })}
        <details><summary>Evidence, coverage and proposal candidates</summary><pre tabIndex={0} aria-label="Captured analytics evidence JSON">{JSON.stringify(stage.evidence, null, 2)}</pre></details>
      </article>)}
      {!result.stages.length && <p>{result.answer}</p>}
      {result.pending?.map(task => <p key={task.role}>Pending: {task.role.replaceAll('_', ' ')} — {task.tools.join(', ')}</p>)}
      {result.continuation_id && <button disabled={busy} onClick={onContinue}>Continue pending sections</button>}
      {result.continuations_exhausted && <p>The continuation limit was reached. Start a new analysis for remaining sections.</p>}
    </div>
}

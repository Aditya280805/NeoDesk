import { useState } from 'react'

export type MarketContext = { underlying: string; exchange: string; expiry: string | null }

// The market that options questions refer to, folded into one chip in the composer.
export default function MarketChip({ context, disabled, onChange }: {
  context: MarketContext
  disabled: boolean
  onChange: (next: MarketContext) => void
}) {
  const [open, setOpen] = useState(false)
  const label = `${context.underlying || 'No market'} · ${context.exchange.startsWith('bse') ? 'BSE F&O' : 'NSE F&O'} · ${context.expiry || 'nearest expiry'}`
  return (
    <div className="market-chip">
      <button type="button" className="market-chip-button" aria-expanded={open} disabled={disabled} onClick={() => setOpen(v => !v)}
        title="Market used for options questions">
        {label} <span aria-hidden="true">▾</span>
      </button>
      {open && (
        <div className="market-chip-popover" role="dialog" aria-label="Market for options questions">
          <label>
            Underlying
            <input value={context.underlying} maxLength={40} placeholder="NIFTY or RELIANCE"
              onChange={e => onChange({ ...context, underlying: e.target.value.toUpperCase() })} />
          </label>
          <label>
            Exchange
            <select value={context.exchange} onChange={e => onChange({ ...context, exchange: e.target.value, expiry: null })}>
              <option value="nse_fo">NSE F&amp;O</option>
              <option value="bse_fo">BSE F&amp;O</option>
            </select>
          </label>
          <label>
            Expiry
            <input value={context.expiry || ''} maxLength={40} placeholder="Nearest available"
              onChange={e => onChange({ ...context, expiry: e.target.value || null })} />
          </label>
          <p>Used for questions about option prices, open interest and the put/call ratio.</p>
          <button type="button" onClick={() => setOpen(false)}>Done</button>
        </div>
      )}
    </div>
  )
}

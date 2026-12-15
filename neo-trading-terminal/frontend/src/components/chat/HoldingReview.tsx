import { formatDecimal, type PortfolioSnapshot } from '@/lib/portfolioEvidence'

function signedPercent(value: string) {
  const formatted = formatDecimal(value, 2)
  return (formatted.startsWith('-') || formatted === '0.00' ? '' : '+') + formatted + '%'
}

export default function HoldingReview({ question, snapshot }: { question: string; snapshot: PortfolioSnapshot }) {
  const section = snapshot.sections.holdings
  if (!section || !['available', 'partial'].includes(section.state)) return null
  const words = new Set(question.toUpperCase().match(/[A-Z0-9_&-]+(?:\.[A-Z0-9_&-]+)*/g))
  const matches = section.rows.filter(row => {
    const symbol = row.symbol?.toUpperCase().replace(/-EQ$/, '')
    return symbol && (words.has(symbol) || words.has(symbol + '-EQ'))
  })
  if (matches.length !== 1 || !/\b(holding|shares?|review|profit|loss|cost|p&l)\b/i.test(question)) return null
  const row = matches[0]
  const valid = row.currency === 'INR' && !['invalid', 'ambiguous'].includes(row.identity_status ?? '')
  const loss = row.calculated_pnl?.startsWith('-')
  const move = row.move_to_cost_pct
  const change = row.five_percent_change
  const observed = Date.parse(snapshot.source_observed_at)
  return <section className="holding-review" aria-label="Holding review">
    {valid && (row.pnl_percent || move || change) && <dl>
      {row.pnl_percent && <div><dt>Return on cost</dt><dd>{signedPercent(row.pnl_percent)}</dd></div>}
      {move && <div><dt>{loss ? 'Gain needed to break even' : 'Move back to cost'}</dt><dd>{signedPercent(move)}</dd></div>}
      {change && <div><dt>If the share price moves 5%</dt><dd>±₹{formatDecimal(change, 2)}</dd></div>}
    </dl>}
    <strong>What to check next</strong>
    {!valid || !row.calculated_pnl || row.issues?.length
      ? <p>Check the symbol, quantity, purchase cost and latest price against your broker statement before relying on the return.</p>
      : loss
        ? <p>Compare the latest earnings and cash flow with the reason you bought {row.symbol}. If that reason no longer holds, reassess the position now. The purchase price alone tells you little about the prospects for recovery.</p>
        : <p>Compare the value of {row.symbol} with your planned allocation. If it has grown beyond that limit, review how much of your portfolio depends on this stock.</p>}
    {valid && change && <p>Would a ₹{formatDecimal(change, 2)} drop fit your loss budget? If it would exceed it, review the position size before adding exposure.</p>}
    <small>{Number.isFinite(observed) && <>Recorded {new Intl.DateTimeFormat('en-IN', {
      timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short',
    }).format(observed)} IST. </>}
      {snapshot.exchange_freshness !== 'verified' && 'Confirm the latest quote with your broker. '}
      {row.identity_verified !== true && 'Stock identity is unverified. '}
      {valid && change && 'The scenario assumes unchanged quantity and excludes costs and taxes.'}</small>
  </section>
}

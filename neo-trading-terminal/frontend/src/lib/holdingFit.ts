// Covered-call history on the user's own holdings (NSE daily archive, low confidence). Read-only.

export type FitHolding = {
  symbol: string; quantity: string; status: 'ok'; cycles: number; first_expiry: string; last_expiry: string
  called_away: number; positive_cycles: number; premium_per_share: string; upside_given_up_per_share: string
  result_per_share: string; avg_premium_yield_percent: string; result_percent_of_avg_price: string | null
  current_lot_size: number; lots_coverable: number; result_for_coverable_lots_inr: string | null; notes: string[]; skipped: number
}
export type FitResult = {
  read_only: true; confidence: 'low'; call_otm_percent: string; min_days_to_expiry: number
  archive: { first_day: string | null; last_day: string | null }
  holdings: FitHolding[]; unavailable: { symbol: string; reason: string }[]; excluded: { symbol: string | null; reason: string }[]
  limitations: string[]
}

export const REASON_LABEL: Record<string, string> = {
  not_in_archive: 'not in the NSE archive', unverified_identity: 'identity not verified', no_quantity: 'no quantity',
  holding_limit_reached: 'over the 25-holding limit', holdings_unavailable: 'holdings unavailable',
  no_entries_resolved: 'no option history', underlying_not_in_dataset: 'no prices in the archive', no_expiries_in_range: 'no expiries in range',
}
export const reasonLabel = (code: string) => REASON_LABEL[code] ?? code.replace(/_/g, ' ')

export function isFitResult(raw: unknown): raw is FitResult {
  const r = raw as Record<string, unknown> | null
  return !!r && r.read_only === true && Array.isArray(r.holdings) && Array.isArray(r.unavailable) && Array.isArray(r.excluded)
}

/** Chat prompt that drafts the full backtest for one holding (strategy-draft specialist). */
export const backtestQuestion = (symbol: string, otm: string, minDays: number) =>
  `Backtest ${otm}% OTM covered calls on ${symbol}, entering at least ${minDays} days before each expiry.`

/** Chat prompt that asks the portfolio specialist about the holding, quoting the computed history as given. */
export const explainQuestion = (h: FitHolding, otm: string) =>
  `My ${h.symbol} holding (${h.quantity} shares): over ${h.cycles} monthly cycles from ${h.first_expiry} to ${h.last_expiry}, ` +
  `${otm}% OTM covered calls would have been called away ${h.called_away} times and changed the result by ₹${h.result_per_share} per share ` +
  `versus just holding (NSE daily closes, low confidence). Explain what this means for my holding and its limits.`

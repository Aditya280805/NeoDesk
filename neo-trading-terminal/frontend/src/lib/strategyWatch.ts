export type WatchResult = {
  status: string; day: string | null; spot?: string; expiry?: string; days_to_expiry?: number; strike?: string
  strike_otm_percent?: string; premium?: string; lot_size?: number | null; premium_yield_percent?: string
  threshold_percent?: string; triggered?: boolean
}
export type Watch = {
  id: string; kind: 'covered_call'; underlying_id: string; call_otm_percent: string; min_days_to_expiry: number
  min_premium_yield_percent: string; last_day: string | null; last_result: WatchResult | null
}
export type WatchAlert = { id: string; watch_id: string; day: string; message: string; read: boolean; result: WatchResult; watch: Omit<Watch, 'id' | 'last_day' | 'last_result'>; limitations: string[] }
export type WatchList = { watches: Watch[]; alerts: WatchAlert[]; archive: { first_day: string | null; last_day: string | null } }

export function isWatchList(raw: unknown): raw is WatchList {
  const r = raw as WatchList
  return !!r && Array.isArray(r.watches) && Array.isArray(r.alerts)
}

export const STATUS_LABEL: Record<string, string> = {
  not_in_archive: 'Not in the NSE archive',
  no_stock_price: 'No stock close on the latest day',
  no_eligible_calls: 'No call far enough from expiry on the latest day',
}

export type WatchForm = { underlying_id: string; call_otm_percent: string; min_days_to_expiry: string; min_premium_yield_percent: string }

/** Validate the form and build the request body. Throws with a plain message. */
export function toWatchBody(f: WatchForm) {
  const symbol = f.underlying_id.trim().toUpperCase()
  if (!/^[A-Z0-9&_-]{1,40}$/.test(symbol)) throw new Error('Enter an NSE symbol, for example RELIANCE.')
  const otm = Number(f.call_otm_percent), days = Number(f.min_days_to_expiry), threshold = Number(f.min_premium_yield_percent)
  if (!(otm >= 0 && otm <= 50)) throw new Error('Call OTM % must be between 0 and 50.')
  if (!Number.isInteger(days) || days < 1 || days > 90) throw new Error('Days before expiry must be a whole number from 1 to 90.')
  if (!(threshold > 0 && threshold <= 50)) throw new Error('Alert threshold must be above 0 and at most 50%.')
  return { kind: 'covered_call', underlying_id: symbol, call_otm_percent: f.call_otm_percent.trim(), min_days_to_expiry: days, min_premium_yield_percent: f.min_premium_yield_percent.trim() }
}

export function backtestQuestion(w: { underlying_id: string; call_otm_percent: string; min_days_to_expiry: number }) {
  return `Backtest ${w.call_otm_percent}% OTM covered calls on ${w.underlying_id}, entering at least ${w.min_days_to_expiry} days before expiry.`
}

export const unreadCount = (list: WatchList | null) => list ? list.alerts.filter(a => !a.read).length : 0

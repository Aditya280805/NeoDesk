import type { LegForm } from './whatIfRisk'

export const sorts = {
  annualized_yield_pct: 'Annualized yield', risk_adjusted_yield: 'Risk-adjusted yield',
  downside_cushion_pct: 'Cushion', prob_called: 'Lowest called chance',
  gross_premium_yield_pct: 'Gross premium yield', if_called_return_pct: 'If-called return',
}
export type Sort = keyof typeof sorts
export const defaults = {
  stock: '', expiry: '', days: '', cushion: '', probability: '', liquid: false, blocked: false,
  sort: 'annualized_yield_pct' as Sort,
}
export type Filters = typeof defaults
export const pageSize = 25
export function modeMetric(value?: number | null) {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(2) : '—'
}

export function modeSource(source?: string | null) {
  if (source === 'india_vix') return 'India VIX'
  if (source === 'nifty_realised_vol') return 'NIFTY realised volatility'
  return 'Source unavailable'
}

export type Candidate = {
  stock_regime?: string
  stock_regime_label?: string
  stock_regime_as_of?: string | null
  stock_regime_source?: string | null
  id: string; underlying: string; expiry: string; flags: string[]; blocked: boolean
  held_shares?: string; free_shares?: string; lots_coverable?: number
  metrics: Record<string, string | number | null>
  legs: { instrument_id: string; side: string; quantity: string }[]
}
export type Ranking = {
  id: string; input_cutoff: string; total: number; source: string; calculator_version: string
  coverage: { call_candidates?: number; call_exclusion_counts?: Record<string, number>; candidates?: number; ranked: number; blocked?: number; flagged: number; soft_flagged?: number
    universe?: { symbols_covered: number | null; contracts_covered: number | null; observed_calls: number; puts_covered?: number } }
  exclusion_counts: Record<string, number>; filter_exclusions: Record<string, number>
  opportunities: Candidate[]
}
export type Result = { run: Ranking | null; ranking_state: string
  metric_definitions: Record<string, { label: string; formula: string }> }

export function rankingQuery(f: Filters, owned: boolean, offset: number, run: string, maxLoss?: string) {
  const q = new URLSearchParams({ limit: String(pageSize), offset: String(offset), sort_by: maxLoss === undefined ? f.sort : 'annualized_net_yield',
    min_days: '7', holdings_only: String(owned), include_flagged: String(f.blocked) })
  if (run) q.set('run_id', run)
  if (f.stock.trim()) q.set('underlying', f.stock.trim())
  if (f.expiry) q.set('expiry', f.expiry)
  if (f.days) q.set('max_days', f.days)
  if (f.cushion) q.set('min_cushion_pct', f.cushion)
  if (f.probability) q.set('max_prob_called', String(Number(f.probability) / 100))
  if (f.liquid) q.set('min_liquidity', '50')
  if (maxLoss) q.set('max_loss_pct', maxLoss)
  return q.toString()
}

export function seedLegs(row: Candidate, owned: boolean): LegForm[] {
  const m = row.metrics
  const common = { symbol: row.underlying, quantity: String(m.lot_size) }
  const call: LegForm = { ...common, kind: 'call', side: 'SELL', price: String(m.call_bid ?? ''),
    expiry: row.expiry, strike: String(m.strike) }
  return owned ? [call] : [{ ...common, kind: 'stock', side: 'BUY', price: String(m.stock_price ?? ''),
    expiry: '', strike: '' }, call]
}

export function draftRules(row: Candidate) {
  const m = row.metrics
  const otm = Number(m.upside_to_strike_pct)
  const days = Number(m.days_remaining)
  if (m.upside_to_strike_pct == null || !(otm >= 0 && otm <= 50 && days >= 1 && days <= 90))
    throw new Error('Historical drafts require a strike 0–50% above spot and 1–90 days to expiry.')
  return { kind: 'covered_call', source: 'nse_archive', underlying_id: row.underlying,
    call_otm_percent: otm.toFixed(3), min_days_to_expiry: days }
}

export function percent(value: string | number | null | undefined, fraction = false) {
  return value == null ? '—' : (Number(value) * (fraction ? 100 : 1)).toFixed(2) + '%'
}

const money = (value: string | number | null | undefined) =>
  value == null || !Number.isFinite(Number(value)) ? '—' : '₹' + Number(value).toFixed(2)

/** The figures a trader reads first, already formatted. Values come only from the saved row. */
export function keyFigures(row: Pick<Candidate, 'metrics'>) {
  const m = row.metrics
  const score = m.liquidity_score == null ? '—' : Number(m.liquidity_score).toFixed(1) + ' / 100'
  return [
    { key: 'annualized_yield_pct', label: 'Annualized yield', value: percent(m.annualized_yield_pct) },
    { key: 'downside_cushion_pct', label: 'Downside cushion', value: percent(m.downside_cushion_pct) },
    { key: 'prob_called', label: 'Chance of being called', value: percent(m.prob_called, true) },
    { key: 'iv', label: 'Implied volatility', value: percent(m.iv, true) },
    { key: 'breakeven', label: 'Breakeven', value: money(m.breakeven) },
    { key: 'if_called_return_pct', label: 'Return if called', value: percent(m.if_called_return_pct) },
    { key: 'gross_premium_per_lot', label: 'Premium per lot', value: money(m.gross_premium_per_lot) },
    { key: 'liquidity_score', label: 'Liquidity', value: score },
  ]
}

/** Raw saved fields: long decimals rounded to 4 places, text left as is. */
export function rawValue(key: string, value: string | number | null | undefined) {
  if (value == null || value === '') return '—'
  if (typeof value === 'number') return Number.isInteger(value) ? String(value) : value.toFixed(4)
  if (!/^-?\d+(\.\d+)?$/.test(value) || key.endsWith('_id')) return value
  const [, decimals = ''] = value.split('.')
  return decimals.length > 4 ? Number(value).toFixed(4) : value
}

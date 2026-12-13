// Strategy drafts from chat: the server resolves rules into an explicit schedule and dry-runs it.
// Nothing starts until the user presses Run backtest, which posts the reviewed request unchanged.

export type DraftKind = 'covered_call' | 'collar' | 'bull_call_spread' | 'short_put'
export const STRATEGY_NAME: Record<DraftKind, string> = { covered_call: 'Covered call', collar: 'Collar', bull_call_spread: 'Bull call spread', short_put: 'Short put' }
export type StrategyDraft = {
  version: 'strategy-draft.1'; kind: DraftKind; underlying_id: string; source: 'import' | 'nse_archive'; dataset_id: string | null
  call_otm_percent: string; put_otm_percent: string | null; long_call_otm_percent?: string | null; min_days_to_expiry: number
  start_date: string | null; end_date: string | null; lots: number; initial_capital_inr: string | null
  opening_fee_inr: string; expiry_fee_inr: string; slippage_per_unit: string; cost_source: string
  quote_max_age_seconds: number | null; fill_policy: 'depth_required' | 'assume_unlimited_depth'
}
export type DraftEntry = {
  decision_at: string; expiry: string; days_to_expiry: number; spot_mid: string; call_contract_id?: string; call_strike?: string
  call_bid?: string; put_bid?: string; quantity: number; put_contract_id?: string; put_strike?: string; premium_yield_percent: string | null
  long_call_contract_id?: string; long_call_strike?: string; long_call_ask?: string; net_debit?: string
}
export type DraftIssue = { code: string; detail: string }
export type DraftResolution = {
  request: Record<string, unknown> | null; entries: DraftEntry[]; skipped: { expiry: string; reason: string }[]
  issues: DraftIssue[]; assumptions: string[]; schedule_hash?: string | null
}
export type DraftReply = { scope: 'strategy_draft'; agent_id: string; answer: string; draft: StrategyDraft | null; resolution: DraftResolution | null }

const isObject = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)
const isArray = (v: unknown): v is unknown[] => Array.isArray(v)

export function isDraftReply(raw: unknown): raw is DraftReply {
  if (!isObject(raw) || raw.scope !== 'strategy_draft' || raw.read_only !== true || typeof raw.answer !== 'string') return false
  if (raw.draft === null) return raw.resolution === null || raw.resolution === undefined
  return isObject(raw.draft) && isResolution(raw.resolution)
}

export function isResolution(raw: unknown): raw is DraftResolution {
  return isObject(raw) && (raw.request === null || isObject(raw.request)) && isArray(raw.entries) && isArray(raw.skipped)
    && isArray(raw.issues) && isArray(raw.assumptions)
}

export const SKIP_REASONS: Record<string, string> = {
  too_close_to_expiry: 'no quotes early enough before expiry',
  no_decision_time_with_quotes: 'no usable quotes in this cycle',
  no_quoted_strike_for_every_leg: 'no quoted strike for every leg',
  verified_settlement_missing: 'no verified expiry settlement',
  no_simultaneous_fill_quote_after_decision: 'no later quote to fill at',
  entry_limit_reached: 'more than 100 cycles',
  expiry_after_data_end: 'expires after the last day of data',
}

export type DraftFields = Record<'call_otm_percent' | 'put_otm_percent' | 'long_call_otm_percent' | 'min_days_to_expiry' | 'lots' | 'start_date' | 'end_date'
  | 'initial_capital_inr' | 'opening_fee_inr' | 'expiry_fee_inr' | 'slippage_per_unit', string>

export function draftFields(d: StrategyDraft): DraftFields {
  return {
    call_otm_percent: d.call_otm_percent, put_otm_percent: d.put_otm_percent ?? '', long_call_otm_percent: d.long_call_otm_percent ?? '', min_days_to_expiry: String(d.min_days_to_expiry),
    lots: String(d.lots), start_date: d.start_date ?? '', end_date: d.end_date ?? '', initial_capital_inr: d.initial_capital_inr ?? '',
    opening_fee_inr: d.opening_fee_inr, expiry_fee_inr: d.expiry_fee_inr, slippage_per_unit: d.slippage_per_unit,
  }
}

/** Apply edited fields. Blank optional fields become null; the server validates ranges. */
export function applyFields(d: StrategyDraft, f: DraftFields): StrategyDraft {
  const optional = (v: string) => v.trim() === '' ? null : v.trim()
  const costs = (['opening_fee_inr', 'expiry_fee_inr', 'slippage_per_unit'] as const)
  const costsChanged = costs.some(k => f[k].trim() !== d[k])
  return {
    ...d,
    call_otm_percent: f.call_otm_percent.trim(), put_otm_percent: d.kind === 'collar' || d.kind === 'short_put' ? optional(f.put_otm_percent) : null,
    long_call_otm_percent: d.kind === 'bull_call_spread' ? optional(f.long_call_otm_percent) : null,
    min_days_to_expiry: Number(f.min_days_to_expiry), lots: Number(f.lots), start_date: optional(f.start_date), end_date: optional(f.end_date),
    initial_capital_inr: optional(f.initial_capital_inr),
    opening_fee_inr: f.opening_fee_inr.trim() || '0', expiry_fee_inr: f.expiry_fee_inr.trim() || '0', slippage_per_unit: f.slippage_per_unit.trim() || '0',
    cost_source: costsChanged ? 'entered by the user on the draft card' : d.cost_source,
  }
}

export const TERMINAL_JOB = ['completed', 'cancelled', 'failed']

export type ReportSummary = { label: string; value: string }[]
export function summarizeReport(report: unknown): ReportSummary {
  if (!isObject(report)) return []
  const trades = isArray(report.trades) ? report.trades.filter(isObject) : []
  const filled = trades.filter(t => t.status === 'filled').length
  const show = (v: unknown) => {
    if (v === null || v === undefined) return 'Not claimed'
    const n = Number(v)
    if (!Number.isFinite(n)) return String(v)
    return `${n < 0 ? '-' : ''}₹${new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 }).format(Math.abs(n))}`
  }
  return [
    { label: 'Net profit', value: show(report.net_profit) },
    { label: 'Max drawdown', value: report.max_drawdown == null ? '—' : `${Number(report.max_drawdown).toFixed(2)}%` },
    { label: 'Cash change', value: show(report.realised_cash_change) },
    { label: 'Fees', value: show(report.total_fees) },
    { label: 'Entries filled', value: `${filled} of ${trades.length}` },
    { label: 'Performance', value: report.performance_status === 'complete' ? 'Complete' : 'Partial: some marks unavailable' },
  ]
}

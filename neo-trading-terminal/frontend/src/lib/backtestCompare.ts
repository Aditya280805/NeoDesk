import { STRATEGY_NAME, type StrategyDraft } from '@/lib/strategyDraft'

export type RunMetrics = {
  cycles: number; called_away: number; positive_cycles: number; win_rate_percent: string | null
  premium_collected: string | null; net_profit: string | null; return_on_capital_percent: string | null
  max_drawdown_percent: string | null; total_fees: string | null; slippage_cost: string | null; max_exposure: string | null
  initial_capital: string | null; performance_status: string | null; confidence: string | null
}
export type CompareSide = { id: string; draft: StrategyDraft | null; metrics: RunMetrics }
export type CompareResult = {
  read_only: true; evidence_id: string; a: CompareSide; b: CompareSide
  input_differences: { field: string; label: string; a: unknown; b: unknown }[]
  drivers: string[]; warnings: string[]; limitations: string[]
}
export type BacktestJob = { id: string; status: string; created_at?: number; request?: { kind?: string; start?: string; end?: string }; draft?: StrategyDraft | null; report?: unknown }

export function isCompareResult(raw: unknown): raw is CompareResult {
  const r = raw as CompareResult
  return !!r && r.read_only === true && !!r.a?.metrics && !!r.b?.metrics && Array.isArray(r.drivers) && Array.isArray(r.input_differences)
}

const inr = (v: string | null) => v == null ? '—' : new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 }).format(Number(v))

/** Rows of the side-by-side table: label, then how to read the value from a side. */
export const METRIC_ROWS: [string, (m: RunMetrics) => string][] = [
  ['Cycles', m => String(m.cycles)],
  ['Called away', m => String(m.called_away)],
  ['Cycles with a profit', m => m.win_rate_percent == null ? String(m.positive_cycles) : `${m.positive_cycles} (${m.win_rate_percent}%)`],
  ['Premium collected ₹', m => inr(m.premium_collected)],
  ['Net result ₹', m => inr(m.net_profit)],
  ['Return on capital', m => m.return_on_capital_percent == null ? '—' : `${m.return_on_capital_percent}%`],
  ['Max drawdown', m => m.max_drawdown_percent == null ? '—' : `${m.max_drawdown_percent}%`],
  ['Fees ₹', m => inr(m.total_fees)],
  ['Starting capital ₹', m => inr(m.initial_capital)],
]

export function runLabel(job: BacktestJob): string {
  const d = job.draft
  if (d) return `${STRATEGY_NAME[d.kind] ?? d.kind} · ${d.underlying_id} · ${d.kind === 'bull_call_spread' ? `buy ${d.long_call_otm_percent}% / sell ${d.call_otm_percent}%` : d.kind === 'short_put' ? `put ${d.put_otm_percent}% OTM` : `${d.call_otm_percent}% OTM`} · ≥${d.min_days_to_expiry}d`
  const kind = STRATEGY_NAME[(job.request?.kind ?? 'covered_call') as StrategyDraft['kind']] ?? job.request?.kind
  return `${kind} · ${(job.request?.start ?? '').slice(0, 10)} → ${(job.request?.end ?? '').slice(0, 10)}`
}

const shift = (v: string | number, by: number, min = 0) => String(Math.max(min, Math.round((Number(v) + by) * 100) / 100))

/** One-setting changes to try next. Each returns a new draft; nothing runs until the user presses Run. */
export function tweakVariants(d: StrategyDraft): { label: string; draft: StrategyDraft }[] {
  const out: { label: string; draft: StrategyDraft }[] = []
  const otm = Number(d.call_otm_percent)
  if (d.kind === 'short_put' && d.put_otm_percent != null) {
    const put = Number(d.put_otm_percent)
    out.push({ label: `Put ${shift(put, 1)}% OTM`, draft: { ...d, put_otm_percent: shift(put, 1) } })
    if (put >= 1) out.push({ label: `Put ${shift(put, -1)}% OTM`, draft: { ...d, put_otm_percent: shift(put, -1) } })
  } else {
  out.push({ label: `Call ${shift(otm, 1)}% OTM`, draft: { ...d, call_otm_percent: shift(otm, 1) } })
  if (otm >= 1 && (d.kind !== 'bull_call_spread' || otm - 1 > Number(d.long_call_otm_percent ?? 0))) out.push({ label: `Call ${shift(otm, -1)}% OTM`, draft: { ...d, call_otm_percent: shift(otm, -1) } })
  }
  const days = Number(d.min_days_to_expiry)
  const other = days < 14 ? 14 : 7
  out.push({ label: `Enter ≥ ${other} days before expiry`, draft: { ...d, min_days_to_expiry: other } })
  if (d.kind === 'collar' && d.put_otm_percent != null) {
    out.push({ label: `Put ${shift(d.put_otm_percent, 1)}% OTM`, draft: { ...d, put_otm_percent: shift(d.put_otm_percent, 1) } })
  }
  return out
}

export function explainQuestion(r: CompareResult): string {
  const diffs = r.input_differences.map(d => `${d.label}: A ${String(d.a ?? '—')}, B ${String(d.b ?? '—')}`).join('; ')
  return `I compared two covered-call backtests (${diffs || 'same rules'}). ${r.drivers.join(' ')} Explain what drives a difference like this. Do not tell me which one to use.`
}

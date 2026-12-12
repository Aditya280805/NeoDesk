// Payoff lab: the server computes every number; these helpers only check shapes and draw the curve.

export type PayoffLeg = { kind: 'call' | 'put' | 'stock'; side: 'buy' | 'sell'; strike: string | null; premium: string; quantity: number }
export type PayoffAnalysis = {
  net_premium_inr: string; net_premium_type: 'debit' | 'credit' | 'zero'
  max_profit_inr: string | null; max_profit_unlimited: boolean; max_loss_inr: string | null; max_loss_unlimited: boolean
  breakevens: string[]; reward_to_risk: string | null; fees_inr: string
  curve: { price: number; profit: number }[]
  probability_of_profit_percent: number | null
  expected_move: { one_sigma_inr: number; low: number; high: number; iv_percent: number; days_to_expiry: number } | null
  assumptions: string[]
}
export type TemplateInfo = { id: string; name: string; view: string; legs: number }
export type BuiltTemplate = { template: string; name: string; view: string; atm_strike: string; reference_price?: string; reference_source?: string; legs: PayoffLeg[]; notes: string[]; analysis: PayoffAnalysis }
export type ChainRow = { strike: number; side: 'CALL' | 'PUT'; ltp: number | null }

const isObject = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)

export function isAnalysis(v: unknown): v is PayoffAnalysis {
  return isObject(v) && typeof v.net_premium_inr === 'string' && Array.isArray(v.breakevens) && Array.isArray(v.curve)
    && Array.isArray(v.assumptions) && typeof v.max_profit_unlimited === 'boolean' && typeof v.max_loss_unlimited === 'boolean'
}

export function isBuilt(v: unknown): v is BuiltTemplate {
  return isObject(v) && typeof v.name === 'string' && Array.isArray(v.legs) && isAnalysis(v.analysis)
}

/** Indian digit grouping for a rupee string or number, keeping up to 2 decimals. */
export function inr(value: string | number | null): string {
  if (value === null) return '—'
  const n = Number(value)
  if (!Number.isFinite(n)) return String(value)
  return `₹${n.toLocaleString('en-IN', { maximumFractionDigits: 2 })}`
}

export function legLabel(l: PayoffLeg): string {
  const qty = `${l.quantity}`
  if (l.kind === 'stock') return `${l.side === 'buy' ? 'Buy' : 'Sell'} ${qty} shares at ${inr(l.premium)}`
  return `${l.side === 'buy' ? 'Buy' : 'Sell'} ${qty} × ${l.strike} ${l.kind} at ${inr(l.premium)}`
}

export type ChartGeometry = { path: string; zeroY: number | null; x: (p: number) => number; y: (v: number) => number; minP: number; maxP: number; minV: number; maxV: number }

/** Scale the payoff curve into a width × height box (SVG y grows downwards). */
export function chartGeometry(curve: PayoffAnalysis['curve'], width: number, height: number, pad = 8): ChartGeometry | null {
  if (curve.length < 2) return null
  const minP = curve[0].price, maxP = curve[curve.length - 1].price
  let minV = Math.min(...curve.map(c => c.profit)), maxV = Math.max(...curve.map(c => c.profit))
  if (minV === maxV) { minV -= 1; maxV += 1 }
  const x = (p: number) => pad + (p - minP) / (maxP - minP || 1) * (width - 2 * pad)
  const y = (v: number) => pad + (maxV - v) / (maxV - minV) * (height - 2 * pad)
  const path = curve.map((c, i) => `${i ? 'L' : 'M'}${x(c.price).toFixed(1)},${y(c.profit).toFixed(1)}`).join(' ')
  return { path, zeroY: minV <= 0 && maxV >= 0 ? y(0) : null, x, y, minP, maxP, minV, maxV }
}

/** Snapshot rows to the chain the template endpoint accepts (drops rows with no traded price). */
export function chainRows(rows: unknown): ChainRow[] {
  if (!Array.isArray(rows)) return []
  return rows.flatMap(r => isObject(r) && typeof r.strike === 'number' && (r.side === 'CALL' || r.side === 'PUT') && typeof r.ltp === 'number' && r.ltp > 0
    ? [{ strike: r.strike, side: r.side, ltp: r.ltp }] : [])
}

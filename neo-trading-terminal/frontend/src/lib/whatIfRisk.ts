// Pre-trade what-if risk: proposed legs are checked on a copy of the live portfolio. No orders are placed.

export type LegKind = 'stock' | 'call' | 'put' | 'future'
export type LegForm = { kind: LegKind; side: 'BUY' | 'SELL'; symbol: string; quantity: string; price: string; expiry: string; strike: string }
export type ProposedLeg = { kind: LegKind; side: 'BUY' | 'SELL'; symbol: string; quantity: number; price?: string; expiry?: string; strike?: string }
export type CheckChange = {
  code: 'concentration' | 'expiry' | 'margin' | 'loss'; change: 'new_breach' | 'resolved' | 'worse' | 'better' | 'unchanged' | 'not_modelled'
  enabled: boolean; limit: string | null; unit: string
  before: { outcome: string; measured: string | null; reason_codes: string[] }; after: { outcome: string; measured: string | null; reason_codes: string[] }
}
export type WhatIfResult = {
  read_only: true; answer: string; changes: CheckChange[]; notes: string[]
  exposure: { stock_cash: string; option_premium: string; net_cash: string; symbol_shares: { symbol: string; before_percent: string | null; after_percent: string | null }[]; missing_prices: string[] }
}

export const emptyLeg = (kind: LegKind = 'stock', symbol = '', price = ''): LegForm =>
  ({ kind, side: kind === 'stock' ? 'BUY' : 'SELL', symbol, quantity: '', price, expiry: '', strike: '' })

/** Covered call on a stock you already hold: one short call leg to complete (expiry, strike, quantity, premium). */
export const coveredCallSeed = (symbol: string): LegForm[] => [emptyLeg('call', symbol)]

export function toLegs(forms: LegForm[]): ProposedLeg[] {
  return forms.map((f, i) => {
    const symbol = f.symbol.trim().toUpperCase(), quantity = Number(f.quantity)
    if (!/^[A-Z0-9&_.-]{1,40}$/.test(symbol)) throw new Error(`Leg ${i + 1}: enter an NSE symbol.`)
    if (!Number.isInteger(quantity) || quantity < 1) throw new Error(`Leg ${i + 1}: quantity must be a whole number above 0.`)
    const leg: ProposedLeg = { kind: f.kind, side: f.side, symbol, quantity }
    if (f.price.trim()) { if (!(Number(f.price) >= 0)) throw new Error(`Leg ${i + 1}: price must be a number.`); leg.price = f.price.trim() }
    if (f.kind !== 'stock') {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(f.expiry.trim())) throw new Error(`Leg ${i + 1}: expiry must be YYYY-MM-DD.`)
      leg.expiry = f.expiry.trim()
    }
    if (f.kind === 'call' || f.kind === 'put') {
      if (!(Number(f.strike) > 0)) throw new Error(`Leg ${i + 1}: enter a strike.`)
      leg.strike = f.strike.trim()
    }
    return leg
  })
}

export const CHANGE_LABEL: Record<CheckChange['change'], string> = {
  new_breach: 'New breach', resolved: 'Resolved', worse: 'Worse', better: 'Better', unchanged: 'No change', not_modelled: 'Not modelled',
}
export const CHECK_LABEL: Record<CheckChange['code'], string> = { concentration: 'Concentration', expiry: 'Expiry window', margin: 'Margin use', loss: 'Daily loss' }

export function isWhatIfResult(raw: unknown): raw is WhatIfResult {
  const r = raw as Record<string, unknown> | null
  return !!r && r.read_only === true && typeof r.answer === 'string' && Array.isArray(r.changes) && typeof r.exposure === 'object'
}

export type CheckSide = { outcome: string; measured: string | null; reason_codes: string[] }

/** Plain label for one side of a check; an unset limit reads as such, not as a failure. */
export function outcomeLabel(side: CheckSide): string {
  if (side.outcome === 'cannot_assess' && side.reason_codes.includes('limit_not_configured')) return 'no limit set'
  const base = side.outcome.replace(/_/g, ' ')
  return side.measured ? `${base} · ${Number(side.measured).toFixed(2)}` : base
}

export function anyLimitMissing(changes: { before: CheckSide }[]): boolean {
  return changes.some(c => c.before.reason_codes.includes('limit_not_configured'))
}

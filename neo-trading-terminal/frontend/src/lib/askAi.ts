// "Ask AI" deep links: open the unified chat with a question drafted and the specialist pinned.
// The question is only prefilled; the user still reviews and sends it.

export type PinnedScope = 'chain' | 'portfolio' | 'risk' | 'ranking' | 'strategy_draft'
export type ReportKind = 'strategy' | 'scan' | 'alert' | 'backtest'
export type AskContext = { underlying: string; exchange: string; expiry: string | null }

export type AskAi =
  | { scope: PinnedScope; question: string; context?: AskContext }
  | { report: { kind: ReportKind; id: string }; question?: string }

export type ParsedAsk = {
  scope: PinnedScope | null
  question: string
  context: AskContext | null
  report: { kind: ReportKind; id: string } | null
}

const scopes: readonly string[] = ['chain', 'portfolio', 'risk', 'ranking', 'strategy_draft']
const reportKinds: readonly string[] = ['strategy', 'scan', 'alert', 'backtest']
const QUESTION_LIMIT = 2000

export const scopeLabel: Record<PinnedScope, string> = {
  chain: 'Options analysis',
  portfolio: 'Portfolio analysis',
  risk: 'Portfolio risk',
  ranking: 'Covered-call rankings',
  strategy_draft: 'Strategy drafting',
}

export function askAiHref(ask: AskAi): string {
  const params = new URLSearchParams()
  if ('report' in ask) {
    params.set('report_kind', ask.report.kind)
    params.set('report_id', ask.report.id)
  } else {
    params.set('ask_scope', ask.scope)
    if (ask.context) {
      params.set('underlying', ask.context.underlying)
      params.set('exchange', ask.context.exchange)
      if (ask.context.expiry) params.set('expiry', ask.context.expiry)
    }
  }
  if (ask.question) params.set('ask', ask.question.slice(0, QUESTION_LIMIT))
  return `/options-chat/?${params.toString()}`
}

export function parseAskParams(search: string): ParsedAsk {
  const params = new URLSearchParams(search)
  const rawScope = params.get('ask_scope')
  const scope = rawScope && scopes.includes(rawScope) ? rawScope as PinnedScope : null
  const kind = params.get('report_kind'), id = params.get('report_id')
  const report = kind && reportKinds.includes(kind) && id ? { kind: kind as ReportKind, id } : null
  const underlying = params.get('underlying')?.trim().toUpperCase()
  const exchange = params.get('exchange')
  const context = scope === 'chain' && underlying && /^[A-Z0-9&_-]{1,32}$/.test(underlying) && (exchange === 'nse_fo' || exchange === 'bse_fo')
    ? { underlying, exchange, expiry: params.get('expiry') || null } : null
  return {
    // A saved report already selects its specialist, so a report link never also pins a scope.
    scope: report ? null : scope,
    question: (params.get('ask') ?? '').slice(0, QUESTION_LIMIT),
    context,
    report,
  }
}

export function hasAskParams(search: string): boolean {
  const params = new URLSearchParams(search)
  return ['ask', 'ask_scope', 'report_kind', 'report_id'].some(key => params.has(key))
}

// Saved chats for the AI chat history panel. Pure helpers, no React.

export type ChatSessionSummary = {
  id: string
  title: string
  created_at: string
  updated_at: string
  turns: number
  scopes: string[]
}

export type SessionState = {
  threads: Partial<Record<'chain' | 'portfolio' | 'risk', string>>
  previous_topic: 'ranking' | 'analytics' | null
  context: { underlying: string; exchange: string; expiry: string | null } | null
}

export type SavedTurn = { question: string; scope: string; created_at: string; reply: Record<string, unknown> }
export type SavedSession = { id: string; title: string; updated_at: string; state: SessionState; turns: SavedTurn[] }

// Short, friendly names for what answered. Shown as a small label, never as agent ids.
export const TOPIC_LABEL: Record<string, string> = {
  chain: 'Options',
  portfolio: 'Portfolio',
  risk: 'Risk',
  ranking: 'Rankings',
  analytics: 'Analytics',
  strategy_draft: 'Backtest draft',
  strategy: 'Saved strategy',
  scan: 'Saved scan',
  alert: 'Alert',
  backtest: 'Backtest',
  report: 'Saved report',
  clarify: 'Question',
}

export function topicLabel(scope: string): string {
  return TOPIC_LABEL[scope] ?? 'Answer'
}

const DAY = 24 * 60 * 60 * 1000

function startOfDay(ms: number) {
  const d = new Date(ms)
  d.setHours(0, 0, 0, 0)
  return d.getTime()
}

export type SessionGroup = { label: string; sessions: ChatSessionSummary[] }

// Newest first, grouped the way chat apps do it.
export function groupSessions(sessions: ChatSessionSummary[], now: number, query = ''): SessionGroup[] {
  const needle = query.trim().toLowerCase()
  const today = startOfDay(now)
  const groups: SessionGroup[] = [
    { label: 'Today', sessions: [] },
    { label: 'Yesterday', sessions: [] },
    { label: 'Previous 7 days', sessions: [] },
    { label: 'Earlier', sessions: [] },
  ]
  const sorted = [...sessions].sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at))
  for (const s of sorted) {
    if (needle && !s.title.toLowerCase().includes(needle)) continue
    const at = Date.parse(s.updated_at)
    const index = at >= today ? 0 : at >= today - DAY ? 1 : at >= today - 7 * DAY ? 2 : 3
    groups[index].sessions.push(s)
  }
  return groups.filter(g => g.sessions.length)
}

// The specialist thread to continue in when a saved chat is reopened: the last one used.
export function lastSpecialist(turns: SavedTurn[]): { scope: 'chain' | 'portfolio' | 'risk'; conversationId: string } | null {
  for (let i = turns.length - 1; i >= 0; i--) {
    const reply = turns[i].reply
    const scope = reply.scope
    if ((scope === 'chain' || scope === 'portfolio' || scope === 'risk') && typeof reply.conversation_id === 'string') {
      return { scope, conversationId: reply.conversation_id }
    }
  }
  return null
}

export function isSavedSession(value: unknown): value is SavedSession {
  if (!value || typeof value !== 'object') return false
  const v = value as Record<string, unknown>
  return typeof v.id === 'string' && Array.isArray(v.turns) && !!v.state && typeof v.state === 'object'
}

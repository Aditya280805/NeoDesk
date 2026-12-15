import { agentStream } from '@/lib/agentStream'
import { FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import { ArrowUp, ArrowUpRight, ChartCandlestick, FlaskConical, History, Plus, ShieldCheck, Wallet } from 'lucide-react'
import { BrandMark } from '@/components/PublicLink'
import { ApiError, api, failure, money } from '@/lib/api'
import PortfolioEvidence from '@/components/PortfolioEvidence'
import HoldingReview from '@/components/chat/HoldingReview'
import type { PortfolioSnapshot } from '@/lib/portfolioEvidence'
import { PortfolioRiskEnvelope, RiskReport, canPublish } from '@/lib/portfolioRisk'
import PortfolioRiskPanel from '@/components/PortfolioRiskPanel'
import PortfolioRiskSettings from '@/components/PortfolioRiskSettings'
import { AnalyticsEvidence, HistoricalInputs, type AnalyticsResult } from '@/components/AnalyticsChat'
import { hasAskParams, parseAskParams, scopeLabel, type PinnedScope } from '@/lib/askAi'
import StrategyDraftCard from '@/components/StrategyDraftCard'
import { isDraftReply, type DraftResolution, type StrategyDraft } from '@/lib/strategyDraft'
import AnswerBody from '@/components/chat/AnswerBody'
import ChatHistory from '@/components/chat/ChatHistory'
import MarketChip from '@/components/chat/MarketChip'
import { isSavedSession, lastSpecialist, topicLabel, type ChatSessionSummary, type SavedTurn } from '@/lib/chatSessions'

type ConcreteScope = 'chain' | 'portfolio' | 'risk'
type Context = { underlying: string; exchange: string; expiry: string | null }
type Leg = { side: string; symbol: string; strike: number; ltp: number | null; close_price?: number | null; volume: number | null; open_interest: number | null }
type Snapshot = {
  snapshot_id: string
  source: string
  session_date?: string
  source_url?: string
  retrieved_at: string
  expiry: string
  underlying: string
  rows: Leg[]
  limitations: string[]
  summary: { call_open_interest: number | null; put_open_interest: number | null; put_call_ratio: number | null }
}
type RiskSnapshot = {
  evidence_id: string
  risk_report?: RiskReport
}
type AgentStatus = {
  fno_dashboard_enabled?: boolean
  analytics_tools_enabled?: boolean
  analytics_composite_enabled?: boolean
  configured: boolean
  model_configured: boolean
  mcp_ready: boolean
  model: string
  read_only: boolean
  provider: string
  api_key_env: string
  setup_error: string | null
}
type Reply =
  | { scope: 'chain'; agent_id: string; conversation_id: string; answer: string; snapshot: Snapshot; created_at: string }
  | { scope: 'portfolio'; agent_id: string; conversation_id: string; answer: string; portfolio_snapshot: PortfolioSnapshot; evidence_ids: string[]; created_at: string }
  | { scope: 'risk'; agent_id: string; conversation_id: string; answer: string; risk_snapshot: RiskSnapshot; evidence_ids: string[]; risk_report_ids: string[]; created_at: string }
  | { scope: 'clarify'; agent_id: string; conversation_id: string | null; answer: string; created_at: string }
type SpecialTurn = { scope: 'ranking' | 'report' | 'analytics' | 'strategy_draft'; agent_id: string; answer: string; analytics?: AnalyticsResult; historicalInput?: unknown; context?: Context; actionId?: string; citations?: string[]; draft?: StrategyDraft | null; resolution?: DraftResolution | null }
type Turn = (Reply | SpecialTurn) & { question: string }
const initialContext: Context = { underlying: 'NIFTY', exchange: 'nse_fo', expiry: null }
const suggestions = [
  { title: 'Portfolio overview', icon: Wallet, question: 'Summarize my portfolio.' },
  { title: 'Options activity', icon: ChartCandlestick, question: 'What is the NIFTY put/call ratio today?' },
  { title: 'Risk check', icon: ShieldCheck, question: 'Is anything in my portfolio breaching a risk limit?' },
  { title: 'Strategy backtest', icon: FlaskConical, question: 'Backtest 2% OTM covered calls on RELIANCE.' },
]

const count = (value: number | null) => value == null ? 'Unavailable' : value.toLocaleString('en-IN', { maximumFractionDigits: 2 })
const timestamp = (value: string) => new Date(value).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', hour12: true })

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every(item => typeof item === 'string')
}

const EXPECTED_AGENT_ID: Record<ConcreteScope | 'clarify', string> = {
  chain: 'options_trading_analysis',
  portfolio: 'portfolio_analysis',
  risk: 'portfolio_risk',
  clarify: 'master_router',
}

function sanitizePortfolioSnapshot(raw: PortfolioRiskEnvelope & { risk_inputs?: unknown }): PortfolioSnapshot {
  const { risk_report: _rr, risk_inputs: _ri, ...evidence } = raw
  return evidence
}

function hasPortfolioSectionsShape(sections: unknown): boolean {
  if (!isRecord(sections)) return false
  for (const name of ['holdings', 'positions', 'orders', 'funds'] as const) {
    const section = sections[name]
    if (section === undefined) continue
    if (
      !isRecord(section) ||
      !Array.isArray(section.issues) ||
      !isRecord(section.values) ||
      !isRecord(section.provenance) ||
      !Array.isArray(section.rows)
    ) {
      return false
    }
  }
  return true
}

function hasRiskReportShape(report: unknown): boolean {
  if (!isRecord(report)) return false
  return (
    typeof report.report_id === 'string' &&
    typeof report.evaluated_at === 'string' &&
    typeof report.calculation_version === 'string' &&
    typeof report.summary === 'string' &&
    typeof report.policy_revision === 'number' &&
    isRecord(report.coverage) &&
    Array.isArray(report.findings) &&
    report.findings.every(
      f =>
        isRecord(f) &&
        typeof f.code === 'string' &&
        typeof f.outcome === 'string' &&
        isStringArray(f.affected_row_ids) &&
        isStringArray(f.reason_codes)
    ) &&
    isRecord(report.observation_times) &&
    isStringArray(report.limitations)
  )
}

function hasChainSnapshotShape(snapshot: unknown): snapshot is Snapshot {
  return (
    isRecord(snapshot) &&
    Array.isArray(snapshot.rows) &&
    (snapshot.source !== 'nse_eod' ||
      (typeof snapshot.session_date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(snapshot.session_date))) &&
    typeof snapshot.underlying === 'string' &&
    typeof snapshot.expiry === 'string' &&
    typeof snapshot.retrieved_at === 'string' &&
    isRecord(snapshot.summary) &&
    isStringArray(snapshot.limitations)
  )
}

function validateReply(
  raw: unknown,
  activeScope: ConcreteScope | null,
  activeConversationId: string | null,
): Reply {
  if (
    !isRecord(raw) ||
    typeof raw.answer !== 'string' ||
    !raw.answer.trim() ||
    typeof raw.agent_id !== 'string' ||
    !raw.agent_id.trim() ||
    raw.read_only === false
  ) {
    throw new Error('Unexpected response format from options agent.')
  }
  const targetScope = raw.scope
  const createdAt = typeof raw.created_at === 'string' ? raw.created_at : ''

  if (targetScope === 'clarify') {
    if (raw.agent_id !== EXPECTED_AGENT_ID.clarify) {
      throw new Error('Unexpected clarification response from server.')
    }
    if (
      'snapshot' in raw ||
      'portfolio_snapshot' in raw ||
      'risk_snapshot' in raw ||
      'evidence_ids' in raw ||
      'snapshot_ids' in raw ||
      'risk_report_ids' in raw ||
      'report_ids' in raw ||
      'report' in raw ||
      'risk_report' in raw
    ) {
      throw new Error('Clarification response must not include specialist evidence.')
    }
    const rawCid = raw.conversation_id
    if (activeConversationId === null) {
      if (rawCid != null) {
        throw new Error('Initial clarification response must not create a specialist conversation.')
      }
    } else if (rawCid != null && (typeof rawCid !== 'string' || !rawCid.trim() || rawCid !== activeConversationId)) {
      throw new Error('Clarification response altered the active conversation.')
    }
    return {
      scope: 'clarify',
      agent_id: raw.agent_id,
      conversation_id: typeof rawCid === 'string' ? rawCid : null,
      answer: raw.answer,
      created_at: createdAt,
    }
  }

  if (targetScope !== 'chain' && targetScope !== 'portfolio' && targetScope !== 'risk') {
    throw new Error('Unsupported specialist scope returned by server.')
  }
  if (activeScope !== null && targetScope !== activeScope && raw.conversation_id === activeConversationId) {
    throw new Error('Conversation scope changed unexpectedly. Start a new chat.')
  }
  if (raw.agent_id !== EXPECTED_AGENT_ID[targetScope]) {
    throw new Error('Unexpected specialist agent returned by server.')
  }
  if (typeof raw.conversation_id !== 'string' || !raw.conversation_id.trim()) {
    throw new Error('Specialist response is missing a conversation identifier.')
  }

  if (targetScope === 'chain') {
    const snap = raw.snapshot
    if (!hasChainSnapshotShape(snap)) {
      throw new Error('Options chain response is missing required snapshot evidence.')
    }
    return {
      scope: 'chain',
      agent_id: raw.agent_id,
      conversation_id: raw.conversation_id,
      answer: raw.answer,
      snapshot: snap as Snapshot,
      created_at: createdAt,
    }
  }

  if (targetScope === 'portfolio') {
    const ps = raw.portfolio_snapshot
    if (
      'risk_report' in raw ||
      'risk_report_ids' in raw ||
      'risk_inputs' in raw ||
      'risk_snapshot' in raw ||
      !isRecord(ps) ||
      'risk_report' in ps ||
      'risk_inputs' in ps ||
      typeof ps.evidence_id !== 'string' ||
      !isRecord(ps.summary) ||
      !hasPortfolioSectionsShape(ps.sections) ||
      !isStringArray(ps.limitations) ||
      !isStringArray(raw.evidence_ids) ||
      raw.evidence_ids.length === 0
    ) {
      throw new Error('Portfolio analysis response is missing or mixed with invalid evidence.')
    }
    return {
      scope: 'portfolio',
      agent_id: raw.agent_id,
      conversation_id: raw.conversation_id,
      answer: raw.answer,
      portfolio_snapshot: sanitizePortfolioSnapshot(ps as PortfolioSnapshot & { risk_inputs?: unknown }),
      evidence_ids: raw.evidence_ids,
      created_at: createdAt,
    }
  }

  const rs = raw.risk_snapshot
  if (
    'portfolio_snapshot' in raw ||
    !isRecord(rs) ||
    'holdings' in rs ||
    'positions' in rs ||
    'funds' in rs ||
    'orders' in rs ||
    'sections' in rs ||
    typeof rs.evidence_id !== 'string' ||
    !hasRiskReportShape(rs.risk_report) ||
    !isStringArray(raw.evidence_ids) ||
    raw.evidence_ids.length === 0 ||
    !isStringArray(raw.risk_report_ids) ||
    raw.risk_report_ids.length === 0
  ) {
    throw new Error('Portfolio risk response is missing required risk report evidence.')
  }
  return {
    scope: 'risk',
    agent_id: raw.agent_id,
    conversation_id: raw.conversation_id,
    answer: raw.answer,
    risk_snapshot: rs as RiskSnapshot,
    evidence_ids: raw.evidence_ids,
    risk_report_ids: raw.risk_report_ids,
    created_at: createdAt,
  }
}
function restoreTurn(saved: SavedTurn): Turn {
  const raw = saved.reply
  const question = saved.question
  if (isDraftReply(raw)) {
    return { scope: 'strategy_draft', agent_id: typeof raw.agent_id === 'string' ? raw.agent_id : 'strategy_draft', answer: raw.answer, question, draft: raw.draft, resolution: raw.resolution }
  }
  if (raw.scope === 'analytics' && Array.isArray(raw.stages) && typeof raw.answer === 'string') {
    return { scope: 'analytics', agent_id: 'analytics', answer: raw.answer, question, analytics: raw as unknown as AnalyticsResult }
  }
  if (raw.scope === 'chain' || raw.scope === 'portfolio' || raw.scope === 'risk' || raw.scope === 'clarify') {
    try {
      return { ...validateReply(raw, null, typeof raw.conversation_id === 'string' ? raw.conversation_id : null), question }
    } catch {
      // Saved evidence no longer matches today's checks: keep the words, drop the evidence.
    }
  }
  return { scope: raw.scope === 'ranking' ? 'ranking' : 'report', agent_id: typeof raw.agent_id === 'string' ? raw.agent_id : '', answer: typeof raw.answer === 'string' ? raw.answer : '', question }
}

function ChainEvidence({ snapshot }: { snapshot: Snapshot }) {
  const historical = snapshot.source === 'nse_eod'
  const strikes = Array.from(new Set(snapshot.rows.map(r => r.strike))).sort((a, b) => a - b)
  return <>
    <div className="options-chain-kpi-bar">
      <div className="chain-kpi-item"><span className="kpi-label">Put/call ratio</span><span className="kpi-value">{snapshot.summary?.put_call_ratio != null ? snapshot.summary.put_call_ratio.toFixed(2) : 'Unavailable'}</span></div>
      <div className="chain-kpi-item"><span className="kpi-label">Call open interest</span><span className="kpi-value">{count(snapshot.summary?.call_open_interest)}</span></div>
      <div className="chain-kpi-item"><span className="kpi-label">Put open interest</span><span className="kpi-value">{count(snapshot.summary?.put_open_interest)}</span></div>
      <div className="chain-kpi-item"><span className="kpi-label">Contracts</span><span className="kpi-value">{snapshot.rows.length}</span></div>
    </div>
    <div className="table-scroll options-snapshot-table">
      <table>
        <thead>
          <tr><th>Call OI</th><th>Call volume</th><th>{historical ? 'Call close' : 'Call price'}</th><th>Strike</th><th>{historical ? 'Put close' : 'Put price'}</th><th>Put volume</th><th>Put OI</th></tr>
        </thead>
        <tbody>
          {strikes.map(strike => {
            const call = snapshot.rows.find(r => r.strike === strike && r.side === 'CALL')
            const put = snapshot.rows.find(r => r.strike === strike && r.side === 'PUT')
            return (
              <tr key={strike}>
                <td>{count(call?.open_interest ?? null)}</td>
                <td>{count(call?.volume ?? null)}</td>
                <td>{money(historical ? call?.close_price : call?.ltp)}</td>
                <td>{count(strike)}</td>
                <td>{money(historical ? put?.close_price : put?.ltp)}</td>
                <td>{count(put?.volume ?? null)}</td>
                <td>{count(put?.open_interest ?? null)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
    {snapshot.limitations.length > 0 && (
      <ul className="options-limitations-list">{snapshot.limitations.map(text => <li key={text}>{text}</li>)}</ul>
    )}
  </>
}

function chainSummary(snapshot: Snapshot) {
  const when = snapshot.source === 'nse_eod' && snapshot.session_date
    ? `closing prices from ${snapshot.session_date}`
    : `as of ${timestamp(snapshot.retrieved_at)}`
  return `${snapshot.underlying} options · expiry ${snapshot.expiry} · ${when}`
}

export default function OptionsChat() {
  const [policyRevision, setPolicyRevision] = useState<number | undefined>(undefined)
  const threads = useRef<Partial<Record<ConcreteScope, string>>>({})
  const [historicalInput, setHistoricalInput] = useState('')
  const [inputKey, setInputKey] = useState(0)
  const [report, setReport] = useState<{kind: string; id: string; conversation?: string} | null>(null)
  const [previousTopic, setPreviousTopic] = useState<'ranking' | 'analytics' | null>(null)
  const [pinnedScope, setPinnedScope] = useState<PinnedScope | null>(null)
  const questionInput = useRef<HTMLTextAreaElement>(null)
  const history = useRef<HTMLDialogElement>(null)
  const [resolvedScope, setResolvedScope] = useState<ConcreteScope | null>(null)
  const [context, setContext] = useState<Context>(initialContext)
  const [status, setStatus] = useState<AgentStatus | null>(null)
  const [turns, setTurns] = useState<Turn[]>([])
  const [conversationId, setConversationId] = useState<string | null>(null)
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [sessions, setSessions] = useState<ChatSessionSummary[] | null>(null)
  const [historyError, setHistoryError] = useState('')
  const [question, setQuestion] = useState('')
  const [busy, setBusy] = useState(false)
  const [pendingQuestion, setPendingQuestion] = useState('')
  const [error, setError] = useState('')
  const [scopeChangeConflict, setScopeChangeConflict] = useState(false)

  const activeChatVersion = useRef<number | null>(null)
  const chatAbort = useRef<AbortController | null>(null)
  const [chatStage, setChatStage] = useState('')
  const mounted = useRef(true)
  const revision = useRef(0)
  const bottom = useRef<HTMLDivElement>(null)

  const loadSessions = useCallback(() => {
    api<{ sessions?: ChatSessionSummary[] }>('/options-agent/chat-sessions')
      .then(result => {
        if (!mounted.current) return
        setSessions(Array.isArray(result?.sessions) ? result.sessions : [])
        setHistoryError('')
      })
      .catch(e => { if (mounted.current) setHistoryError(failure(e)) })
  }, [])

  useEffect(() => {
    mounted.current = true
    const linked = parseAskParams(window.location.search)
    if (hasAskParams(window.location.search)) {
      // Consume the deep link once so a reload does not re-pin or re-draft the question.
      window.history.replaceState(window.history.state, '', window.location.pathname)
      // Deferred (not rAF, which pauses in background tabs) so the link applies after mount.
      setTimeout(() => {
        if (!mounted.current) return
        if (linked.question) setQuestion(linked.question)
        if (linked.scope) setPinnedScope(linked.scope)
        if (linked.context) setContext(linked.context)
        if (linked.question || linked.scope) questionInput.current?.focus()
      }, 0)
    }

    api<AgentStatus>('/options-agent/status')
      .then(s => {
        if (!mounted.current) return
        setStatus(s)
        if (linked.report) setReport(linked.report)
      })
      .catch(e => { if (mounted.current) setError(failure(e)) })
    loadSessions()

    const expired = () => {
      chatAbort.current?.abort()
      revision.current += 1
      activeChatVersion.current = null
      setBusy(false)
      setPolicyRevision(undefined)
      setResolvedScope(null)
      setTurns([])
      threads.current = {}
      setInputKey(key => key + 1)
      setHistoricalInput('')
      setReport(null)
      setPreviousTopic(null)
      setPinnedScope(null)
      setConversationId(null)
      setSessionId(null)
      setSessions(null)
      setQuestion('')
      setScopeChangeConflict(false)
      setError('')
    }
    window.addEventListener('neodesk:session-expired', expired)

    return () => {
      chatAbort.current?.abort()
      mounted.current = false
      revision.current += 1
      activeChatVersion.current = null
      window.removeEventListener('neodesk:session-expired', expired)
    }
  }, [loadSessions])

  useEffect(() => {
    if (turns.length || busy) bottom.current?.scrollIntoView({ block: 'nearest' })
  }, [turns, busy])

  function resetConversationState(clearQuestion: boolean) {
    chatAbort.current?.abort()
    revision.current += 1
    activeChatVersion.current = null
    setBusy(false)
    setResolvedScope(null)
    setTurns([])
    threads.current = {}
    setInputKey(key => key + 1)
    setHistoricalInput('')
    setReport(null)
    setPreviousTopic(null)
    setPinnedScope(null)
    setConversationId(null)
    setSessionId(null)
    setError('')
    setScopeChangeConflict(false)
    if (clearQuestion) setQuestion('')
  }

  function changeContext(next: Context) {
    delete threads.current.chain
    if (resolvedScope === 'chain') {
      setConversationId(null)
      setResolvedScope(null)
    }
    setHistoricalInput('')
    setInputKey(key => key + 1)
    setContext(next)
  }

  function startNewChat() {
    setPolicyRevision(undefined)
    resetConversationState(false)
    questionInput.current?.focus()
  }

  async function openSession(id: string) {
    if (busy || id === sessionId) return
    try {
      const saved = await api<unknown>(`/options-agent/chat-sessions/${encodeURIComponent(id)}`)
      if (!mounted.current) return
      if (!isSavedSession(saved)) throw new Error('This chat could not be opened.')
      resetConversationState(true)
      setTurns(saved.turns.map(restoreTurn))
      threads.current = { ...saved.state.threads }
      setPreviousTopic(saved.state.previous_topic ?? null)
      if (saved.state.context) setContext(saved.state.context)
      const last = lastSpecialist(saved.turns)
      if (last) {
        setConversationId(last.conversationId)
        setResolvedScope(last.scope)
      }
      setSessionId(saved.id)
    } catch (e) {
      if (mounted.current) setError(failure(e))
    }
  }

  async function deleteSession(id: string) {
    try {
      await api(`/options-agent/chat-sessions/${encodeURIComponent(id)}`, 'DELETE')
      if (!mounted.current) return
      if (id === sessionId) startNewChat()
      loadSessions()
    } catch (e) {
      if (mounted.current) setHistoryError(failure(e))
    }
  }

  async function ask(message: string, resumeIndex?: number) {
    const trimmed = message.trim()
    if (!trimmed || activeChatVersion.current !== null || !status?.configured) return

    const version = revision.current
    activeChatVersion.current = version
    const controller = new AbortController()
    chatAbort.current = controller
    setChatStage('Understanding your question…')
    setPendingQuestion(resumeIndex === undefined ? trimmed : '')
    setBusy(true)
    setError('')
    setScopeChangeConflict(false)

    try {
      const path = '/options-agent/unified-chat'
      const prior = resumeIndex === undefined ? undefined : turns[resumeIndex]
      const resume = prior?.scope === 'analytics' ? prior : undefined
      let imported = resume?.historicalInput
      if (!resume && historicalInput.trim()) {
        try { imported = JSON.parse(historicalInput) } catch { throw new Error('Historical input must be valid JSON.') }
      }
      const body: Record<string, unknown> = {
        message: trimmed, workspace_chat: true,
        ...(sessionId ? { session_id: sessionId } : {}),
        ...(resume?.context ? { context: resume.context } : context.underlying.trim() ? { context } : {}),
        ...(resume || imported ? { analytics_mode: true, historical_input: imported } :
          report ? { report_kind: report.kind, report_id: report.id, conversation_id: report.conversation } :
          { ...(conversationId ? { conversation_id: conversationId } : {}), specialist_threads: threads.current, previous_topic: previousTopic,
            ...(pinnedScope ? { pinned_scope: pinnedScope } : {}) }),
        ...(resume ? { continuation_id: resume.analytics?.continuation_id, continuation_action_id: resume.actionId } : {}),
      }

      const raw = await agentStream(path, body, controller.signal, stage => {
          if (canPublish(version, revision.current, mounted.current)) {
            setChatStage(stage === 'model' ? 'Writing your answer…' : stage === 'mcp' ? 'Looking up your data…' : 'Working on it…')
          }
        })
      if (!canPublish(version, revision.current, mounted.current)) return
      if (isRecord(raw) && typeof raw.session_id === 'string') {
        setSessionId(raw.session_id)
        loadSessions()
      }
      // A pin applies to the question it was drafted for; follow-ups route normally.
      if (!resume && !imported && !report) setPinnedScope(null)

      if (isRecord(raw) && raw.scope === 'strategy_draft') {
        if (!isDraftReply(raw)) throw new Error('Unexpected strategy draft response.')
        const turn: Turn = { scope: 'strategy_draft', agent_id: raw.agent_id, answer: raw.answer, question: trimmed, draft: raw.draft, resolution: raw.resolution }
        setTurns(previous => [...previous, turn])
        setQuestion(''); setHistoricalInput(''); setReport(null); setPreviousTopic(null)
        return
      }
      if (isRecord(raw) && (raw.scope === 'analytics' || raw.scope === 'ranking' || (report && raw.scope === report.kind))) {
        if (raw.read_only !== true || typeof raw.answer !== 'string') throw new Error('Unexpected analysis response.')
        let turn: Turn
        if (raw.scope === 'analytics') {
          if (!Array.isArray(raw.stages)) throw new Error('Unexpected analytics response.')
          turn = { scope: 'analytics', answer: raw.answer, question: trimmed, agent_id: 'analytics', analytics: raw as AnalyticsResult,
            historicalInput: imported, context: resume?.context ?? context, actionId: raw.continuation_id ? crypto.randomUUID() : undefined }
          setPreviousTopic('analytics')
        } else {
          const ranking = raw.scope === 'ranking'
          if (raw.agent_id !== 'options_trading_analysis') throw new Error('Unexpected specialist returned by server.')
          turn = { scope: ranking ? 'ranking' : 'report', agent_id: raw.agent_id, answer: raw.answer, question: trimmed }
          if (!ranking && report) {
            if (!isStringArray(raw.report_ids) || !raw.report_ids.includes(report.id) || !isStringArray(raw.evidence_ids) || typeof raw.conversation_id !== 'string') throw new Error('Missing saved report citations.')
            turn.citations = [...raw.report_ids, ...raw.evidence_ids]
            setReport({ ...report, conversation: raw.conversation_id })
          }
          setPreviousTopic(ranking ? 'ranking' : null)
        }
        setTurns(previous => resumeIndex === undefined ? [...previous, turn] : previous.map((t, i) => i === resumeIndex ? turn : t))
        if (!resume) setQuestion('')
        if (!resume) setHistoricalInput('')
        if (turn.scope !== 'report') setReport(null)
        return
      }
      const result = validateReply(raw, resolvedScope, conversationId)

      if (result.scope === 'clarify') {
        if (result.conversation_id) setConversationId(result.conversation_id)
        setTurns(previous => [...previous, { ...result, question: trimmed }])
        setQuestion('')
        return
      }

      setConversationId(result.conversation_id)
      threads.current[result.scope] = result.conversation_id
      setPreviousTopic(null)
      setResolvedScope(result.scope)
      setTurns(previous => [...previous, { ...result, question: trimmed }])
      setQuestion('')
    } catch (e) {
      if (canPublish(version, revision.current, mounted.current)) {
        const isScopeConflict = e instanceof ApiError && e.status === 409 && e.code === 'conversation_scope_changed'
        setScopeChangeConflict(isScopeConflict)
        setError(controller.signal.aborted ? 'Stopped.' : failure(e))
      }
    } finally {
      if (activeChatVersion.current === version) {
        activeChatVersion.current = null
        if (mounted.current) setBusy(false)
      }
    }
  }

  function askAboutFinding(prompt: string) {
    setReport(null)
    setPinnedScope('risk')
    setQuestion(prompt)
    questionInput.current?.focus()
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    void ask(question)
  }

  const lastRiskIndex = turns.map(t => t.scope).lastIndexOf('risk')
  const canAsk = !busy && Boolean(status?.configured)

  return (
    <div className="ai-chat">
      <section className="ai-chat-main" aria-label="Trading and portfolio conversation">
        <header className="ai-chat-header">
          <div className="chat-heading">
            <h1>AI chat</h1>
            <span title="The assistant cannot place orders"><ShieldCheck size={14} aria-hidden="true"/> Read only</span>
          </div>
          <div className="ai-chat-header-actions">
            <button type="button" aria-label="Chat history" aria-haspopup="dialog" onClick={() => history.current?.showModal()}>
              <History size={16} aria-hidden="true"/><span>History</span>
            </button>
            <button type="button" disabled={busy} onClick={startNewChat}><Plus size={16} aria-hidden="true"/>New chat</button>
          </div>
        </header>

        <div className="options-messages" role="log" aria-label="Conversation messages" aria-live="polite">
          {status && !status.mcp_ready && (
            <div className="options-setup-note" role="status">
              <b>The AI chat is temporarily unavailable.</b>
              <p>The data service is not ready. Ask the server operator to check the service configuration.</p>
            </div>
          )}
          {status && !status.model_configured && (
            <div className="options-setup-note" role="status">
              <b>AI replies need server configuration.</b>
              <p>{status.setup_error || `Add ${status.api_key_env} to the server configuration and restart the backend.`}</p>
            </div>
          )}
          {!turns.length && !busy && (
            <div className="options-chat-welcome">
              <span className="options-chat-symbol"><BrandMark/></span>
              <h2>NeoDesk AI</h2>
              <p>Ask about your holdings, explore options or test a strategy.</p>
              <div className="options-suggestions">
                {suggestions.map(({ title, question: prompt, icon: Icon }) => (
                  <button key={title} type="button" disabled={!canAsk} onClick={() => { setQuestion(prompt); void ask(prompt) }}>
                    <strong><Icon size={17} aria-hidden="true"/>{title}<ArrowUpRight size={16} aria-hidden="true"/></strong>
                    <span>{prompt}</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {turns.map((turn, index) => (
            <div className="options-turn" key={index}>
              <div className="options-message options-user"><p>{turn.question}</p></div>
              <div className="options-message options-assistant">
                <span className={`answer-topic topic-${turn.scope}`}>{topicLabel(turn.scope)}</span>
                <div className="options-answer-container">
                  {turn.scope === 'analytics' && turn.analytics
                    ? <AnalyticsEvidence result={turn.analytics} busy={busy} onContinue={() => void ask(turn.question, index)} />
                    : <AnswerBody text={turn.answer} />}
                  {turn.scope === 'strategy_draft' && turn.draft && turn.resolution && <StrategyDraftCard draft={turn.draft} resolution={turn.resolution} />}
                </div>
                {turn.scope === 'portfolio' && (
                  <HoldingReview question={turn.question} snapshot={turn.portfolio_snapshot} />
                )}
                {turn.scope === 'portfolio' && (
                  <details className="options-evidence-disclosure">
                    <summary className="options-evidence-summary">Show the holdings data used</summary>
                    <div className="options-evidence-body"><PortfolioEvidence snapshot={turn.portfolio_snapshot} /></div>
                  </details>
                )}
                {turn.scope === 'risk' && (
                  <details className="options-evidence-disclosure">
                    <summary className="options-evidence-summary">
                      {turn.risk_snapshot.risk_report
                        ? `Show risk checks · ${turn.risk_snapshot.risk_report.coverage.passed} passed · ${turn.risk_snapshot.risk_report.coverage.breached} breached · ${turn.risk_snapshot.risk_report.coverage.cannot_assess} not set`
                        : 'Show risk checks'}
                    </summary>
                    <div className="options-evidence-body">
                      <PortfolioRiskPanel report={turn.risk_snapshot.risk_report} currentRevision={policyRevision} onAsk={index === lastRiskIndex ? askAboutFinding : undefined} />
                      {index === lastRiskIndex && <PortfolioRiskSettings onRevision={setPolicyRevision} />}
                    </div>
                  </details>
                )}
                {turn.scope === 'chain' && (
                  <details className="options-evidence-disclosure">
                    <summary className="options-evidence-summary">Show option chain · {chainSummary(turn.snapshot)}</summary>
                    <div className="options-evidence-body"><ChainEvidence snapshot={turn.snapshot} /></div>
                  </details>
                )}
              </div>
            </div>
          ))}

          {busy && <div className="options-turn">
            {pendingQuestion && <div className="options-message options-user"><p>{pendingQuestion}</p></div>}
            <p className="options-thinking" role="status">{chatStage || 'Working on it…'} <button type="button" onClick={() => chatAbort.current?.abort()}>Stop</button></p>
          </div>}
          <div ref={bottom} />
        </div>

        {error && (
          <div className="error options-chat-error" role="alert">
            <span>{error}</span>
            {scopeChangeConflict && <button type="button" onClick={startNewChat}>New chat</button>}
          </div>
        )}

        <form className="options-composer" onSubmit={submit}>
          <div className="composer-chips">
            <MarketChip context={context} disabled={busy} onChange={changeContext} />
            {report && <span className="composer-chip">About a saved {report.kind} <button type="button" aria-label="Remove saved report" onClick={() => setReport(null)}>×</button></span>}
            {pinnedScope && !report && <span className="composer-chip ask-ai-pin">Asking the {scopeLabel[pinnedScope]} specialist <button type="button" onClick={() => setPinnedScope(null)}>Let AI choose</button></span>}
          </div>
          {status?.analytics_tools_enabled && status.analytics_composite_enabled && <HistoricalInputs key={inputKey} context={context} busy={busy} historicalInput={historicalInput} setHistoricalInput={setHistoricalInput} setError={setError} />}
          <label htmlFor="options-question" className="sr-only">Your question</label>
          <div className="composer-input">
            <textarea
              id="options-question"
              ref={questionInput}
              value={busy && pendingQuestion ? '' : question}
              maxLength={2000}
              rows={2}
              disabled={busy}
              onChange={e => setQuestion(e.target.value)}
              onKeyDown={e => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault()
                  if (canAsk && question.trim()) void ask(question)
                }
              }}
              placeholder="Ask NeoDesk AI…"
            />
          </div>
          <div className="composer-footer">
            <small><kbd>Enter</kbd> to send <span>· Shift + Enter for a new line</span></small>
            <button type="submit" className="chat-send" aria-label="Send question" disabled={!canAsk || !question.trim()}>
              <ArrowUp size={19} aria-hidden="true"/>
            </button>
          </div>
        </form>
      </section>

      <dialog className="history-dialog" ref={history} aria-label="Chat history"
        onClick={event => { if (event.target === event.currentTarget) history.current?.close() }}>
        <ChatHistory sessions={sessions} activeId={sessionId} busy={busy} error={historyError}
          onClose={() => history.current?.close()}
          onOpen={id => { history.current?.close(); void openSession(id) }}
          onNew={() => { history.current?.close(); startNewChat() }}
          onDelete={id => void deleteSession(id)} />
      </dialog>
    </div>
  )
}

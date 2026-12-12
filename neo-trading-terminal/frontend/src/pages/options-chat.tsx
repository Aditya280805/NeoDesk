import Link from 'next/link'
import { agentStream } from '@/lib/agentStream'
import { FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import { MessageCircle, RefreshCw, Send, ShieldCheck } from 'lucide-react'
import { ApiError, api, failure, money } from '@/lib/api'
import { watchVisibleSnapshots } from '@/lib/optionsMonitoring'
import PortfolioEvidence from '@/components/PortfolioEvidence'
import type { PortfolioSnapshot } from '@/lib/portfolioEvidence'
import { PortfolioRiskEnvelope, RiskReport, canPublish } from '@/lib/portfolioRisk'
import PortfolioRiskPanel from '@/components/PortfolioRiskPanel'
import PortfolioRiskSettings from '@/components/PortfolioRiskSettings'
import { AnalyticsEvidence, HistoricalInputs, type AnalyticsResult } from '@/components/AnalyticsChat'
import { hasAskParams, parseAskParams, scopeLabel, type PinnedScope } from '@/lib/askAi'
import StrategyDraftCard from '@/components/StrategyDraftCard'
import { isDraftReply, type DraftResolution, type StrategyDraft } from '@/lib/strategyDraft'

import Markdown from '@/features/chat/Markdown'
import HistoryRail, { type SavedSession } from '@/features/chat/HistoryRail'
import PageHeader from '@/components/PageHeader'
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
type SpecialTurn = { scope: 'ranking' | 'report' | 'analytics' | 'strategy_draft' | 'history'; agent_id: string; answer: string; savedScope?: string; analytics?: AnalyticsResult; historicalInput?: unknown; context?: Context; actionId?: string; citations?: string[]; draft?: StrategyDraft | null; resolution?: DraftResolution | null }
type Turn = (Reply | SpecialTurn) & { question: string }
const initialContext: Context = { underlying: 'NIFTY', exchange: 'nse_fo', expiry: null }
const suggestions = ['Summarize my portfolio.', 'Check my portfolio risk limits.', 'Show NIFTY open interest by strike.', 'Rank covered calls by annualized yield.']
const answerLabels: Record<string, string> = {
  chain: 'Options analysis', portfolio: 'Portfolio analysis', risk: 'Portfolio risk',
  ranking: 'Covered-call rankings', analytics: 'Analytics', report: 'Saved report',
  strategy_draft: 'Strategy drafting', clarify: 'Clarification',
}
const followUps: Record<string, Array<[string, PinnedScope]>> = {
  portfolio: [['Check my risk', 'risk'], ['Covered-call ideas on my holdings', 'ranking']],
  risk: [['Explain the biggest breach', 'risk'], ['What inputs are missing?', 'risk']],
  chain: [['Where are the OI walls?', 'chain'], ['Show Greeks for ATM', 'chain']],
  strategy_draft: [['Try 3% OTM', 'strategy_draft'], ['Compare with a collar', 'strategy_draft']],
}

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

export default function OptionsChat() {
  const [policyRevision, setPolicyRevision] = useState<number | undefined>(undefined)
  const threads = useRef<Partial<Record<ConcreteScope, string>>>({})
  const [historicalInput, setHistoricalInput] = useState('')
  const [inputKey, setInputKey] = useState(0)
  const [report, setReport] = useState<{kind: string; id: string; conversation?: string} | null>(null)
  const [previousTopic, setPreviousTopic] = useState<'ranking' | 'analytics' | null>(null)
  const [pinnedScope, setPinnedScope] = useState<PinnedScope | null>(null)
  const questionInput = useRef<HTMLTextAreaElement>(null)
  const [resolvedScope, setResolvedScope] = useState<ConcreteScope | null>(null)
  const [portfolioEvidence, setPortfolioEvidence] = useState<PortfolioSnapshot | null>(null)
  const [riskSnapshot, setRiskSnapshot] = useState<RiskSnapshot | null>(null)
  const [context, setContext] = useState<Context>(initialContext)
  const [status, setStatus] = useState<AgentStatus | null>(null)
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null)
  const [turns, setTurns] = useState<Turn[]>([])
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [conversationId, setConversationId] = useState<string | null>(null)
  const [question, setQuestion] = useState('')
  const [busy, setBusy] = useState(false)
  const [loadingSnapshot, setLoadingSnapshot] = useState(false)
  const [monitoring, setMonitoring] = useState(false)
  const [visible, setVisible] = useState(true)
  const [error, setError] = useState('')
  const [scopeChangeConflict, setScopeChangeConflict] = useState(false)
  const [snapshotError, setSnapshotError] = useState('')
  const [now, setNow] = useState(0)

  const activeChatVersion = useRef<number | null>(null)
  const activeSnapshotVersion = useRef<number | null>(null)
  const chatAbort = useRef<AbortController | null>(null)
  const [chatStage, setChatStage] = useState('')
  const [stageIndex, setStageIndex] = useState(0)
  const mounted = useRef(true)
  const revision = useRef(0)
  const bottom = useRef<HTMLDivElement>(null)

  const effectiveScope: ConcreteScope | null = resolvedScope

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

    const expired = () => {
      chatAbort.current?.abort()
      revision.current += 1
      activeChatVersion.current = null
      activeSnapshotVersion.current = null
      setBusy(false)
      setLoadingSnapshot(false)
      setPolicyRevision(undefined)
      setMonitoring(false)
      setResolvedScope(null)
      setPortfolioEvidence(null)
      setRiskSnapshot(null)
      setSnapshot(null)
      setSnapshotError('')
      setTurns([])
      setSessionId(null)
      threads.current = {}
      setInputKey(key => key + 1)
      setHistoricalInput('')
      setReport(null)
      setPreviousTopic(null)
      setPinnedScope(null)
      setConversationId(null)
      setQuestion('')
      setScopeChangeConflict(false)
      setError('')
    }
    window.addEventListener('neodesk:session-expired', expired)
    const timer = setInterval(() => setNow(Date.now()), 10000)

    return () => {
      chatAbort.current?.abort()
      mounted.current = false
      revision.current += 1
      activeChatVersion.current = null
      activeSnapshotVersion.current = null
      clearInterval(timer)
      window.removeEventListener('neodesk:session-expired', expired)
    }
  }, [])

  const refresh = useCallback(async () => {
    const targetScope = resolvedScope
    if (!targetScope) return
    if (activeChatVersion.current !== null || activeSnapshotVersion.current !== null) return

    const version = revision.current
    activeSnapshotVersion.current = version
    setLoadingSnapshot(true)

    try {
      if (targetScope === 'portfolio') {
        const result = await api<PortfolioRiskEnvelope & { risk_inputs?: unknown }>('/options-agent/portfolio/snapshot', 'POST', {})
        if (canPublish(version, revision.current, mounted.current)) {
          if (!isRecord(result) || typeof result.evidence_id !== 'string' || !isRecord(result.summary) || !hasPortfolioSectionsShape(result.sections) || !isStringArray(result.limitations)) {
            throw new Error('Portfolio snapshot evidence is incomplete.')
          }
          setPortfolioEvidence(sanitizePortfolioSnapshot(result))
          setSnapshotError('')
          setNow(Date.now())
        }
      } else if (targetScope === 'risk') {
        const result = await api<PortfolioRiskEnvelope>('/options-agent/portfolio/snapshot', 'POST', {})
        if (canPublish(version, revision.current, mounted.current)) {
          if (!isRecord(result) || typeof result.evidence_id !== 'string' || !hasRiskReportShape(result.risk_report)) {
            throw new Error('Portfolio risk snapshot is missing risk report evidence.')
          }
          setRiskSnapshot({ evidence_id: result.evidence_id, risk_report: result.risk_report })
          setSnapshotError('')
          setNow(Date.now())
        }
      } else {
        const result = await api<Snapshot>('/options-agent/snapshot', 'POST', context)
        if (canPublish(version, revision.current, mounted.current)) {
          if (!hasChainSnapshotShape(result)) {
            throw new Error('Options chain snapshot evidence is incomplete.')
          }
          setSnapshot(result)
          setSnapshotError('')
          setNow(Date.now())
        }
      }
    } catch (e) {
      if (canPublish(version, revision.current, mounted.current)) {
        setSnapshotError(failure(e))
        setMonitoring(false)
      }
    } finally {
      if (activeSnapshotVersion.current === version) {
        activeSnapshotVersion.current = null
        if (mounted.current) setLoadingSnapshot(false)
      }
    }
  }, [context, resolvedScope])

  useEffect(() => {
    if (!monitoring) return
    return watchVisibleSnapshots(() => { void refresh() }, setVisible)
  }, [monitoring, refresh])

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }, [turns, busy])

  function resetConversationState(clearQuestion: boolean) {
    chatAbort.current?.abort()
    revision.current += 1
    activeChatVersion.current = null
    activeSnapshotVersion.current = null
    setBusy(false)
    setLoadingSnapshot(false)
    setResolvedScope(null)
    setPortfolioEvidence(null)
    setRiskSnapshot(null)
    setSnapshot(null)
    setSnapshotError('')
    setTurns([])
    setSessionId(null)
    threads.current = {}
    setInputKey(key => key + 1)
    setHistoricalInput('')
    setReport(null)
    setPreviousTopic(null)
    setPinnedScope(null)
    setConversationId(null)
    setMonitoring(false)
    setError('')
    setScopeChangeConflict(false)
    if (clearQuestion) setQuestion('')
  }

  function changeContext(next: Context) {
    setMonitoring(false)
    setSnapshot(null)
    setSnapshotError('')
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
  }

  async function openHistory(id: string) {
    if (activeChatVersion.current !== null || activeSnapshotVersion.current !== null) return
    const version = ++revision.current
    activeChatVersion.current = version
    setBusy(true)
    try {
      const saved = await api<SavedSession>(`/options-agent/chat-sessions/${encodeURIComponent(id)}`)
      if (!canPublish(version, revision.current, mounted.current)) return
      resetConversationState(true)
      setPolicyRevision(undefined)
      threads.current = saved.specialist_threads
      setSessionId(saved.id)
      const lastContext = saved.turns.slice().reverse().find(turn => turn.scope === 'chain')?.citations.market_context
      if (isRecord(lastContext) && typeof lastContext.underlying === 'string' && typeof lastContext.exchange === 'string'
        && (lastContext.expiry === null || typeof lastContext.expiry === 'string')) {
        setContext({ underlying: lastContext.underlying, exchange: lastContext.exchange, expiry: lastContext.expiry })
      }
      setTurns(saved.turns.map(turn => {
        const draft = { ...turn, ...turn.citations, read_only: true }
        if (isDraftReply(draft)) {
          return { scope: 'strategy_draft', question: turn.question, answer: draft.answer, agent_id: draft.agent_id, draft: draft.draft, resolution: draft.resolution }
        }
        const citations = Object.values(turn.citations).flatMap(value =>
          typeof value === 'string' ? [value] : Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : [],
        )
        return { scope: 'history', savedScope: turn.scope, agent_id: turn.agent_id || turn.scope, question: turn.question, answer: turn.answer, citations: Array.from(new Set(citations)) }
      }))
    } catch (cause) {
      if (canPublish(version, revision.current, mounted.current)) setError(failure(cause))
    } finally {
      if (activeChatVersion.current === version) {
        activeChatVersion.current = null
        setBusy(false)
      }
    }
  }

  async function ask(message: string, resumeIndex?: number) {
    const trimmed = message.trim()
    if (
      !trimmed ||
      activeChatVersion.current !== null ||
      activeSnapshotVersion.current !== null ||
      !status?.configured
    ) {
      return
    }

    const version = revision.current
    activeChatVersion.current = version
    const controller = new AbortController()
    chatAbort.current = controller
    setChatStage('Routing your question…')
    setStageIndex(pinnedScope ? 1 : 0)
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
            const phases: Record<string, number | undefined> = { routing: pinnedScope ? 1 : 0, processing: 1, mcp: 2, model: 3 }
            const index = phases[stage]
            if (index !== undefined) setStageIndex(current => Math.max(current, index))
            setChatStage(stage === 'model' ? 'Generating and validating your answer…' : stage === 'mcp' ? 'Reading current evidence…' : 'Request accepted…')
          }
        })
      if (!canPublish(version, revision.current, mounted.current)) return
      if (isRecord(raw) && typeof raw.session_id === 'string') setSessionId(raw.session_id)
      // A pin applies to the question it was drafted for; follow-ups route normally.
      if (!resume && !imported && !report) setPinnedScope(null)

      if (isRecord(raw) && raw.scope === 'strategy_draft') {
        if (!isDraftReply(raw)) throw new Error('Unexpected strategy draft response.')
        const turn: Turn = { scope: 'strategy_draft', agent_id: raw.agent_id, answer: raw.answer, question: trimmed, draft: raw.draft, resolution: raw.resolution }
        setTurns(previous => [...previous, turn])
        setQuestion(''); setHistoricalInput(''); setMonitoring(false); setReport(null); setPreviousTopic(null)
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
        setMonitoring(false)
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
      if (result.scope !== resolvedScope) setMonitoring(false)
      setResolvedScope(result.scope)

      if (result.scope === 'portfolio') {
        setPortfolioEvidence(result.portfolio_snapshot)
      } else if (result.scope === 'risk') {
        setRiskSnapshot(result.risk_snapshot)
      } else {
        setSnapshot(result.snapshot)
      }

      setSnapshotError('')
      setTurns(previous => [...previous, { ...result, question: trimmed }])
      setQuestion('')
    } catch (e) {
      if (canPublish(version, revision.current, mounted.current)) {
        const isScopeConflict = e instanceof ApiError && e.status === 409 && e.code === 'conversation_scope_changed'
        setScopeChangeConflict(isScopeConflict)
        setError(controller.signal.aborted ? 'Analysis stopped.' : failure(e) + (e instanceof ApiError && e.runId ? ` (Run: ${e.runId})` : ''))
        setMonitoring(false)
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

  const historicalChain = effectiveScope === 'chain' && snapshot?.source === 'nse_eod'
  const stale = effectiveScope === 'chain' && snapshot && !historicalChain && now - new Date(snapshot.retrieved_at).getTime() > 90000
  const disabled = busy || loadingSnapshot
  const refreshDisabled = disabled || !effectiveScope
  const strikes = snapshot ? Array.from(new Set(snapshot.rows.map(r => r.strike))).sort((a, b) => a - b) : []
  const hasAsideData =
    effectiveScope === 'portfolio' ? Boolean(portfolioEvidence)
      : effectiveScope === 'risk' ? Boolean(riskSnapshot)
        : effectiveScope === 'chain' ? Boolean(snapshot)
          : false

  const asideTitle =
    effectiveScope === 'portfolio' ? 'Portfolio evidence'
      : effectiveScope === 'risk' ? 'Portfolio risk'
        : 'Market snapshot'

  return <>
    <PageHeader title="AI chat" description="Ask about options, strategies, holdings and risk."
      actions={<span className="badge"><ShieldCheck size={13} /> Read only</span>} />

    <details className="panel options-context-disclosure">
    <summary>Market context · {context.underlying || 'Choose an underlying'}</summary>
    <section className="options-chat-controls" aria-label="Market context">
      <div className="toolbar">
          <label>
            Underlying
            <input
              value={context.underlying}
              maxLength={40}
              disabled={disabled}
              onChange={e => changeContext({ ...context, underlying: e.target.value.toUpperCase() })}
              placeholder="NIFTY or RELIANCE"
            />
          </label>
          <label>
            Exchange
            <select
              value={context.exchange}
              disabled={disabled}
              onChange={e => changeContext({ ...context, exchange: e.target.value, expiry: null })}
            >
              <option value="nse_fo">NSE F&O</option>
              <option value="bse_fo">BSE F&O</option>
            </select>
          </label>
          <label>
            Expiry
            <input
              value={context.expiry || ''}
              maxLength={40}
              disabled={disabled}
              onChange={e => changeContext({ ...context, expiry: e.target.value || null })}
              placeholder="Nearest available"
            />
          </label>

        <button type="button" disabled={refreshDisabled} onClick={() => void refresh()}>
          <RefreshCw size={14} />{loadingSnapshot ? 'Fetching…' : 'Refresh snapshot'}
        </button>

        <label className="options-monitor-toggle">
          <input
            type="checkbox"
            checked={monitoring}
            disabled={refreshDisabled}
            onChange={e => {
              setMonitoring(e.target.checked)
              if (e.target.checked) void refresh()
            }}
          />
          Refresh every minute
        </label>
      </div>
      <p className="options-context-note">Market context applies to new options questions. Refresh runs while this page is open and visible.</p>
      <p className="options-context-note" role="status">Monitoring: {monitoring ? visible ? 'active · refresh every 60 seconds' : 'paused · page hidden' : 'off'}</p>
    </section>
    </details>

    <div className="options-chat-layout">
      <section className="panel options-conversation" aria-label="Trading and portfolio conversation">
        <div className="section-heading">
          <div>
            <h2><MessageCircle size={18} /> Conversation</h2>
            {context.underlying && <p className="options-research-context">{context.underlying} · {context.exchange.startsWith('bse') ? 'BSE F&O' : 'NSE F&O'}{context.expiry ? ' · ' + context.expiry : ''}</p>}
            <a className="text-link options-snapshot-jump" href="#market-snapshot">View evidence</a>
          </div>
          <button
            type="button"
            disabled={disabled || (!turns.length && !scopeChangeConflict && !conversationId)}
            onClick={startNewChat}
          >
            New chat
          </button>
        </div>

        {status && !status.mcp_ready && (
          <div className="options-setup-note" role="status">
            <b>Options monitoring is temporarily unavailable.</b>
            <p>The options data service is not ready. Ask the server operator to check the service configuration.</p>
          </div>
        )}

        {status && !status.model_configured && (
          <div className="options-setup-note" role="status">
            <b>AI replies need server configuration.</b>
            <p>{status.setup_error || `Add ${status.api_key_env} to the server configuration and restart the backend.`} You can still refresh Kotak snapshots here. Your broker key and AI key serve different purposes.</p>
          </div>
        )}

        <div className="options-messages" role="log" aria-label="Conversation messages" aria-live="polite">
          {!turns.length && (
            <div className="options-chat-welcome">
              <h2>What would you like to look at today?</h2>
              <p>Ask about an option chain, your portfolio, or a risk check.</p>
              <div className="options-suggestions">
                {suggestions.map(s => (
                  <button key={s} type="button" disabled={disabled || !status?.configured} onClick={() => { setQuestion(s); void ask(s) }}>
                    {s}
                  </button>
                ))}
              </div>
              <small>Snapshot analysis only. Exchange freshness is unverified. No orders. This page refresh is separate from opt-in platform background alerts.</small>
            </div>
          )}

          {turns.map((turn, index) => (
            <div className="options-turn" key={index}>
              <div className="options-message options-user"><small>YOU</small><p>{turn.question}</p></div>
              <div className="options-message options-assistant">
                <div className="options-assistant-header">
                  <span className="agent-badge" data-agent-id={turn.agent_id} data-scope={turn.scope === 'history' ? turn.savedScope : turn.scope}>
                    <ShieldCheck size={14} className={`agent-icon ${turn.scope}`} />
                    <b>{answerLabels[turn.scope === 'history' ? turn.savedScope || '' : turn.scope] || 'Saved answer'}</b>
                  </span>
                </div>
                <div className="options-answer-container">
                   {turn.scope === 'analytics' && turn.analytics
                    ? <AnalyticsEvidence result={turn.analytics} busy={disabled} onContinue={() => void ask(turn.question, index)} />
                    : <Markdown content={turn.answer} />}
                  {turn.scope === 'report' && <small>Saved report evidence · {turn.citations?.join(', ')}</small>}
                  {turn.scope === 'history' && !!turn.citations?.length && <details><summary>Evidence identifiers</summary><p>{turn.citations.join(', ')}</p></details>}
                  {!!followUps[turn.scope]?.length && <div className="chat-follow-ups">
                    {followUps[turn.scope].map(([label, scope]) => <button type="button" key={label} disabled={disabled} onClick={() => {
                      setReport(null)
                      setHistoricalInput('')
                      setInputKey(key => key + 1)
                      setPinnedScope(scope)
                      setQuestion(label)
                      questionInput.current?.focus()
                    }}>{label}</button>)}
                  </div>}
                  {turn.scope === 'strategy_draft' && turn.draft && turn.resolution && <StrategyDraftCard draft={turn.draft} resolution={turn.resolution} />}
                </div>
                {turn.scope === 'portfolio' && (
                  <div className="options-evidence">
                    <details className="options-evidence-disclosure">
                      <summary className="options-evidence-summary">
                        <span className="evidence-summary-badge">
                          <ShieldCheck size={12} /> Portfolio Evidence
                        </span>
                        <span className="evidence-summary-hint">View deterministic audit trail ▾</span>
                      </summary>
                      <div className="options-evidence-body">
                        <PortfolioEvidence snapshot={turn.portfolio_snapshot} />
                        <p className="options-citation-line">Cited evidence: {turn.evidence_ids.join(', ')}</p>
                      </div>
                    </details>
                  </div>
                )}
                {turn.scope === 'risk' && (
                  <div className="options-evidence">
                    <details className="options-evidence-disclosure">
                      <summary className="options-evidence-summary">
                        <span className="evidence-summary-badge">
                          <ShieldCheck size={12} /> Deterministic Risk Audit
                        </span>
                        <span className="evidence-summary-hint">
                          {turn.risk_snapshot.risk_report ?
                            `Report: ${turn.risk_snapshot.risk_report.coverage.passed} passed · ${turn.risk_snapshot.risk_report.coverage.breached} breached · ${turn.risk_snapshot.risk_report.coverage.cannot_assess} unconfigured ▾` :
                            'View deterministic audit trail ▾'}
                        </span>
                      </summary>
                      <div className="options-evidence-body">
                        <PortfolioRiskPanel report={turn.risk_snapshot.risk_report} currentRevision={policyRevision} />
                        <p className="options-citation-line">Cited evidence: {turn.evidence_ids.join(', ')} · Risk reports: {turn.risk_report_ids.join(', ')}</p>
                      </div>
                    </details>
                  </div>
                )}
                {turn.scope === 'chain' && (
                  <div className="options-evidence">
                    <details className="options-evidence-disclosure">
                      <summary className="options-evidence-summary">
                        <span className="evidence-summary-badge">
                          <ShieldCheck size={12} /> {turn.snapshot.source === 'nse_eod' ? 'NSE closing snapshot' : 'Kotak snapshot'} · {turn.snapshot.underlying} · {turn.snapshot.expiry}
                        </span>
                        <span className="evidence-summary-hint">
                          {turn.snapshot.summary?.put_call_ratio != null ? `PCR: ${turn.snapshot.summary.put_call_ratio.toFixed(2)} · ` : ''}
                          {turn.snapshot.session_date ? 'Session ' + turn.snapshot.session_date : 'Retrieved ' + timestamp(turn.snapshot.retrieved_at) + ' IST'} ▾
                        </span>
                      </summary>
                      <div className="options-evidence-body">
                        <div className="options-chain-kpi-bar">
                          <div className="chain-kpi-item">
                            <span className="kpi-label">Put/Call Ratio</span>
                            <span className="kpi-value">{turn.snapshot.summary?.put_call_ratio != null ? turn.snapshot.summary.put_call_ratio.toFixed(2) : 'Unavailable'}</span>
                          </div>
                          <div className="chain-kpi-item">
                            <span className="kpi-label">Total Call OI</span>
                            <span className="kpi-value">{count(turn.snapshot.summary?.call_open_interest)}</span>
                          </div>
                          <div className="chain-kpi-item">
                            <span className="kpi-label">Total Put OI</span>
                            <span className="kpi-value">{count(turn.snapshot.summary?.put_open_interest)}</span>
                          </div>
                          <div className="chain-kpi-item">
                            <span className="kpi-label">Contracts</span>
                            <span className="kpi-value">{turn.snapshot.rows.length}</span>
                          </div>
                        </div>
                        <p className="options-citation-line">
                          Snapshot {turn.snapshot.snapshot_id} · Retrieved {timestamp(turn.snapshot.retrieved_at)} IST · {turn.snapshot.session_date ? 'historical close' : 'exchange freshness unverified'}
                          {turn.snapshot.source === 'nse_eod' && turn.snapshot.source_url?.startsWith('https://nsearchives.nseindia.com/content/fo/') &&
                            <> · <a href={turn.snapshot.source_url}>NSE source archive</a></>}
                        </p>
                      </div>
                    </details>
                  </div>
                )}
              </div>
            </div>
          ))}

          {busy && chatStage && <div className="options-thinking">
            <ol className="agent-pipeline" aria-label="Analysis progress">
              {['Routing', 'Specialist', 'Evidence', 'Answer'].map((step, i) => <li key={step} aria-current={i === stageIndex ? 'step' : undefined}>{step}</li>)}
            </ol>
            <p role="status">{chatStage} <button type="button" onClick={() => chatAbort.current?.abort()}>Stop</button></p>
          </div>}
          <div ref={bottom} />
        </div>

        {error && (
          <div className="error options-chat-error" role="alert">
            <span>{error}</span>
            {scopeChangeConflict && (
              <button type="button" onClick={startNewChat}>New chat</button>
            )}
          </div>
        )}

        <form className="options-composer" onSubmit={submit}>
          {report && <p>Attached {report.kind} report · {report.id} <button type="button" onClick={() => setReport(null)}>Remove</button></p>}
          {pinnedScope && !report && <p className="ask-ai-pin">Asking the {scopeLabel[pinnedScope]} specialist directly <button type="button" onClick={() => setPinnedScope(null)}>Let AI choose</button></p>}
          {status?.analytics_tools_enabled && status.analytics_composite_enabled && <details><summary>Attach data{historicalInput.trim() ? ' · Input added' : ''}</summary><HistoricalInputs key={inputKey} context={context} busy={disabled} historicalInput={historicalInput} setHistoricalInput={setHistoricalInput} setError={setError} /></details>}
          <label htmlFor="options-question">Your question</label>
          <div>
            <textarea
              id="options-question"
              ref={questionInput}
              value={question}
              maxLength={2000}
              rows={2}
              disabled={busy}
              onChange={e => setQuestion(e.target.value)}
              onKeyDown={event => {
                if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault()
                  event.currentTarget.form?.requestSubmit()
                }
              }}
              placeholder="Ask about a strategy, your portfolio or risk…"
            />
            <button type="submit" className="primary" aria-label="Send question" disabled={disabled || !status?.configured || !question.trim()}>
              <Send size={17} />
            </button>
          </div>
          {question.length > 1800 && <small>{question.length} / 2,000</small>}
        </form>
      <details className="options-latest-evidence" open={!!snapshotError || undefined}>
      <summary>Latest evidence</summary>
      <aside id="market-snapshot" className="panel options-snapshot" aria-label="Latest option snapshot">
        {effectiveScope === 'risk' && <PortfolioRiskSettings onRevision={setPolicyRevision} />}
        <div className="section-heading">
          <h2>{asideTitle}</h2>
          <span className={`badge ${stale || snapshotError ? 'amber' : ''}`}>
            {snapshotError ? 'REFRESH FAILED' : historicalChain ? 'NSE END OF DAY' : stale ? 'OLDER SNAPSHOT' : hasAsideData ? 'KOTAK REST' : 'NO DATA'}
          </span>
        </div>

        {snapshotError && (
          <div className="error options-chat-error" role="alert">
            <span>{snapshotError}{hasAsideData && ' The previous snapshot is retained below.'}</span>
          </div>
        )}

        {effectiveScope === null && (
          <div className="empty-state">Ask a question to see its supporting evidence.</div>
        )}

        {effectiveScope === 'portfolio' && (
          portfolioEvidence
            ? <PortfolioEvidence snapshot={portfolioEvidence} />
            : <div className="empty-state">Refresh to retrieve portfolio evidence. Missing values remain unavailable.</div>
        )}

        {effectiveScope === 'risk' && (
          riskSnapshot
            ? <PortfolioRiskPanel report={riskSnapshot.risk_report} currentRevision={policyRevision} stale={!!snapshotError} onAsk={askAboutFinding} />
            : <div className="empty-state">Refresh or ask a risk question to evaluate your deterministic portfolio risk report.</div>
        )}

        {effectiveScope === 'chain' && (
          !snapshot ? (
            <div className="empty-state">
              Your snapshot will appear here.
              <small>Connect Kotak in <Link href="/connections/" className="text-link">Connections</Link>, then refresh. No sample chain is substituted.</small>
            </div>
          ) : <>
            <div className="options-snapshot-meta">
              <b>{snapshot.underlying} · {snapshot.expiry}</b>
              <span>Retrieved {timestamp(snapshot.retrieved_at)} IST</span>
              <small>{historicalChain ? 'Historical close · ' + snapshot.session_date : 'Exchange freshness unverified'}</small>
            </div>
            <div className="options-summary">
              <div><small>Call OI · returned strikes</small><b>{count(snapshot.summary.call_open_interest)}</b></div>
              <div><small>Put OI · returned strikes</small><b>{count(snapshot.summary.put_open_interest)}</b></div>
              <div><small>Partial-chain put/call ratio</small><b>{count(snapshot.summary.put_call_ratio)}</b></div>
            </div>
            <div className="table-scroll options-snapshot-table">
              <table>
                <caption>Premiums, volume and OI · returned strikes</caption>
                <thead>
                  <tr><th>Call OI</th><th>Call volume</th><th>{historicalChain ? 'Call close' : 'Call LTP'}</th><th>Strike</th><th>{historicalChain ? 'Put close' : 'Put LTP'}</th><th>Put volume</th><th>Put OI</th></tr>
                </thead>
                <tbody>
                  {strikes.map(strike => {
                    const call = snapshot.rows.find(r => r.strike === strike && r.side === 'CALL')
                    const put = snapshot.rows.find(r => r.strike === strike && r.side === 'PUT')
                    return (
                      <tr key={strike}>
                        <td>{count(call?.open_interest ?? null)}</td>
                        <td>{count(call?.volume ?? null)}</td>
                        <td>{money(historicalChain ? call?.close_price : call?.ltp)}</td>
                        <td>{count(strike)}</td>
                        <td>{money(historicalChain ? put?.close_price : put?.ltp)}</td>
                        <td>{count(put?.volume ?? null)}</td>
                        <td>{count(put?.open_interest ?? null)}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
            <details className="options-limitations">
              <summary>Data coverage and limitations</summary>
              <ul>{snapshot.limitations.map(text => <li key={text}>{text}</li>)}</ul>
            </details>
          </>
        )}
      </aside>
      </details>
      </section>
      <HistoryRail active={sessionId} disabled={disabled} onOpen={openHistory} onNew={startNewChat}/>
    </div>
  </>
}

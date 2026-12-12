import { RiskReport, olderPolicy, reportLabel } from '@/lib/portfolioRisk'

const label = (text: string) => text.replaceAll('_', ' ')

type Finding = RiskReport['findings'][number]

export function findingQuestion(finding: Finding) {
  const name = label(finding.code)
  if (!finding.enabled) return `The ${name} check is disabled. What would it measure, and what do I need to configure to enable it?`
  if (finding.outcome === 'cannot_assess') return `Why can't the ${name} check be assessed for my portfolio, and which inputs are missing?`
  const unit = finding.unit ?? ''
  const observed = `${finding.measured ?? 'unavailable'} ${unit}`.trim()
  const limit = `${finding.limit ?? 'unset'} ${unit}`.trim()
  return `Explain the ${name} check (${label(finding.outcome)}): observed ${observed} against a limit of ${limit}. What is driving it, and which holdings or positions are involved?`
}

type Props = {
  report?: RiskReport
  currentRevision?: number
  stale?: boolean
  onAsk?: (question: string) => void
}

function RiskFindingDetails({ finding, onAsk }: { finding: Finding; onAsk?: (question: string) => void }) {
  const hasRatioInputs = finding.numerator !== null || finding.denominator !== null
  const outcomeKey = finding.enabled ? finding.outcome : 'disabled'
  return (
    <article className={`risk-finding-card risk-finding-${outcomeKey}`}>
      <div className="risk-finding-top">
        <h4>{label(finding.code)} · {finding.enabled ? label(finding.outcome) : 'Disabled'}</h4>
        <span className={`risk-finding-badge badge-${outcomeKey}`}>
          {finding.enabled ? label(finding.outcome) : 'Disabled'}
        </span>
      </div>
      <div className="risk-finding-values">
        <p>Observed: {finding.measured ?? 'Unavailable'} {finding.unit} · Limit: {finding.limit ?? 'Unset'} {finding.unit}</p>
        {hasRatioInputs && (
          <p className="risk-ratio-inputs">Ratio inputs: {finding.numerator ?? 'Unavailable'} / {finding.denominator ?? 'Unavailable'} (displayed ratio may be rounded)</p>
        )}
      </div>
      <div className="risk-finding-footer">
        <p className="risk-reasons-text">{finding.reason_codes.map(label).join(' · ')}</p>
        <p className="risk-affected-rows">Affected rows: {finding.affected_row_ids.join(', ') || 'None reported'}</p>
        {onAsk && <button type="button" className="ask-ai-link" onClick={() => onAsk(findingQuestion(finding))}>Ask about this check</button>}
      </div>
    </article>
  )
}

export default function PortfolioRiskPanel({ report, currentRevision, stale = false, onAsk }: Props) {
  if (!report) {
    return (
      <section className="portfolio-risk">
        <h3>Risk assessment</h3>
        <p>No risk report in this historical evidence.</p>
      </section>
    )
  }

  const usesOlderPolicy = olderPolicy(report, currentRevision)
  return (
    <section className="portfolio-risk" aria-label="Portfolio risk assessment">
      <div className="portfolio-risk-header">
        <div className="risk-header-top">
          <h3>Risk assessment · {reportLabel(report)}</h3>
          {stale && <p role="status" className="risk-stale-tag">Stale evidence · refresh failed. Previous report retained.</p>}
        </div>
        <div className="risk-kpi-bar" aria-label="Risk checks summary">
          <span className="risk-kpi-chip pass"><strong>{report.coverage.passed}</strong> passed</span>
          <span className="risk-kpi-chip breach"><strong>{report.coverage.breached}</strong> breached</span>
          <span className="risk-kpi-chip unconfigured"><strong>{report.coverage.cannot_assess}</strong> cannot assess</span>
          <span className="risk-kpi-chip disabled"><strong>{report.coverage.disabled}</strong> disabled</span>
        </div>
      </div>

      <div className="risk-audit-meta">
        <p>
          Evaluated policy revision {report.policy_revision}
          {usesOlderPolicy && (
            <strong> · Evaluated with an older policy; saved revision {currentRevision} applies to the next eligible refresh.</strong>
          )}
          <br />Evaluated {report.evaluated_at}
          <br />Report {report.report_id} · {report.calculation_version}
        </p>
        <p className="risk-coverage-raw">Coverage: {report.coverage.passed} passed · {report.coverage.breached} breached · {report.coverage.cannot_assess} cannot assess · {report.coverage.disabled} disabled</p>
      </div>

      <div className="risk-findings-list">
        {report.findings.map(finding => <RiskFindingDetails key={finding.code} finding={finding} onAsk={onAsk} />)}
      </div>

      <details className="risk-limitations-disclosure">
        <summary>Observation times and limitations</summary>
        <div className="risk-limitations-content">
          {Object.entries(report.observation_times).map(([name, time]) => (
            <p key={name}>{name}: retrieval {time.retrieval_started_at ?? 'Unavailable'} → {time.retrieval_finished_at ?? 'Unavailable'} · source {time.source_timestamp ?? 'Unavailable'}</p>
          ))}
          <ul>{report.limitations.map((text, index) => <li key={index}>{text}</li>)}</ul>
        </div>
      </details>
    </section>
  )
}

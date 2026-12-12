import Link from 'next/link'
import { useRef, useState } from 'react'
import { rows, text } from '@/lib/optionsPlatform'
import { choices, Fields, InputFields } from './Forms'
import { useWorkspace } from './Workspace'

export default function Explanations({ selected }: { selected: { kind: string; id: string } }) {
  const { request, cancel } = useWorkspace()
  const [v, setV] = useState<Fields>({ kind: selected.kind, id: selected.id }), [reports, setReports] = useState<unknown>()
  const revision = useRef(0)
  const change = (next: Fields) => { if (next.kind !== v.kind || next.id !== v.id) { cancel('explanation-reports'); revision.current++; if (next.kind !== v.kind) { next.id = ''; setReports(undefined) } }; setV(next) }
  const paths: Record<string, string> = { strategy: 'analyses', scan: 'scans', alert: 'alerts', backtest: 'backtests' }
  return <section className="op-panel"><h2>Attach a saved report to AI chat</h2><InputFields values={v} onChange={change} specs={[{ key: 'kind', label: 'Saved report type', options: choices('strategy', 'scan', 'alert', 'backtest') }]} /><button type="button" disabled={!v.kind} onClick={async () => { const ticket = revision.current; const result = await request(`/${paths[v.kind]}?limit=100&offset=0`, 'GET', undefined, 'explanation-reports'); if (result !== undefined && ticket === revision.current) setReports(result) }}>Load saved reports of selected type</button><InputFields values={v} onChange={change} specs={[{ key: 'id', label: 'Selected saved report', options: [{ value: v.id, label: v.id }].filter(o => o.value && !rows(reports).some(r => String(r.report_id ?? r.id) === o.value)).concat(rows(reports).filter(r => v.kind !== 'scan' && v.kind !== 'backtest' || ['completed', 'partial'].includes(String(r.status))).map(r => ({ value: String(r.id ?? r.report_id), label: `${text(r.report_id ?? r.id)} · ${text(r.status ?? r.current_outcome)}` }))) }]} />{v.kind && v.id && <Link href={{ pathname: '/options-chat/', query: { report_kind: v.kind, report_id: v.id } }}>Discuss this report in AI chat</Link>}</section>
}

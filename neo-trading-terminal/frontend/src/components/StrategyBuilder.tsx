import { useState } from 'react'
import { api, failure } from '@/lib/api'

type Leg = { instrument: string; side: 'long' | 'short'; units: number }
type Rule = { name: string; legs: Leg[]; max_entry_debit: string | null }
type Choice = { id: string; symbol: string; lot_size: number }
type Result = { matched_minutes: number; signal_at: string | null; entry: [string,string] | null; exit_mark: [string,string] | null; gross_pnl_inr: string | null }
const path = '/options-platform/strategies/builder'

export default function StrategyBuilder() {
  const [rule, setRule] = useState<Rule>({name:'', legs:[], max_entry_debit:null})
  const [symbol, setSymbol] = useState(''), [choices,setChoices] = useState<Choice[]>([])
  const [saved,setSaved] = useState<Rule[]>([]), [start,setStart] = useState(''), [end,setEnd] = useState('')
  const [result,setResult] = useState<Result | null>(null), [message,setMessage] = useState(''), [busy,setBusy] = useState(false)
  async function act(fn: () => Promise<void>) {
    setBusy(true); setMessage(''); setResult(null)
    try { await fn() } catch(e) { setMessage(failure(e)) } finally { setBusy(false) }
  }
  function edit(next: Rule) { setRule(next); setResult(null); setMessage('') }
  return <section className="panel padded"><h2>Strategy builder</h2>
    <fieldset disabled={busy}><button onClick={() => act(async () => {
      const items = await api<Rule[]>(path+'/rules'); setSaved(items); if(!items.length) setMessage('No saved strategies.')
    })}>Load my strategies</button>
    {saved.map(s => <button key={s.name} onClick={() => edit(s)}>{s.name}</button>)}
    <label>Strategy name<input maxLength={80} value={rule.name} onChange={e=>edit({...rule,name:e.target.value})}/></label>
    <label>Stock symbol<input value={symbol} onChange={e=>{setSymbol(e.target.value); setChoices([])}}/></label>
    <button disabled={!symbol.trim()} onClick={()=>act(async()=>{
      const items=await api<Choice[]>(path+'/instruments?symbol='+encodeURIComponent(symbol)); setChoices(items)
      if (!items.length) setMessage('No recorded instruments for this stock.')
    })}>Find recorded instruments</button>
    {!!choices.length && <label>Add instrument<select value="" disabled={rule.legs.length>=8} onChange={e=>{
      const c=choices.find(x=>x.id===e.target.value)
      if(c) edit({...rule,legs:[...rule.legs,{instrument:c.id,side:'long',units:c.lot_size||1}]})
    }}><option value="">Choose a leg</option>{choices.map(c=><option key={c.id} value={c.id} disabled={rule.legs.some(l=>l.instrument===c.id)}>{c.symbol}</option>)}</select></label>}
    {rule.legs.map((leg,i)=><fieldset key={leg.instrument}><legend>{leg.instrument}</legend>
      <label>Side<select value={leg.side} onChange={e=>edit({...rule,legs:rule.legs.map((l,j)=>j===i?{...l,side:e.target.value as Leg['side']}:l)})}><option>long</option><option>short</option></select></label>
      <label>Units<input type="number" min="1" value={leg.units} onChange={e=>edit({...rule,legs:rule.legs.map((l,j)=>j===i?{...l,units:Number(e.target.value)}:l)})}/></label>
      <button onClick={()=>edit({...rule,legs:rule.legs.filter((_,j)=>i!==j)})}>Remove leg</button></fieldset>)}
    <label>Maximum entry debit in ₹ (optional)<input type="number" step="any" value={rule.max_entry_debit??''} onChange={e=>edit({...rule,max_entry_debit:e.target.value||null})}/></label>
    <button disabled={!rule.name.trim()||!rule.legs.length} onClick={()=>act(async()=>{await api(path+'/rules','POST',rule);setSaved(await api<Rule[]>(path+'/rules'));setMessage('Strategy saved.')})}>Save by name</button>
    <button disabled={!rule.name.trim()||!rule.legs.length} onClick={()=>act(async()=>{
      const live=await api<{entry_debit:string|null;triggered:boolean|null}>(path+'/live','POST',rule)
      setMessage(live.triggered===null?'Fresh bid and ask required for every leg.':'Current debit ₹'+live.entry_debit+' · entry rule '+(live.triggered?'met':'unmet'))
    })}>Check live entry rule</button>
    <h3>Backtest on recorded quotes</h3><p>Entry uses the next matched minute after the rule triggers. The final matched minute values the position. Results assume quoted size is available and exclude fees, taxes and settlement.</p>
    <label>Start (IST)<input type="datetime-local" value={start} onChange={e=>{setStart(e.target.value);setResult(null)}}/></label>
    <label>End (IST)<input type="datetime-local" value={end} onChange={e=>{setEnd(e.target.value);setResult(null)}}/></label>
    <button disabled={!start||!end||!rule.name.trim()||!rule.legs.length} onClick={()=>act(async()=>setResult(await api<Result>(path+'/backtest','POST',{rules:rule,start:start+':00+05:30',end:end+':00+05:30'})))}>Run backtest</button></fieldset>
    {message&&<p role="status">{message}</p>}{result&&<p role="status">{result.matched_minutes} matched minutes · {result.gross_pnl_inr===null?'Insufficient matched quotes or entry condition unmet.':'Gross P&L ₹'+result.gross_pnl_inr}</p>}
  </section>
}

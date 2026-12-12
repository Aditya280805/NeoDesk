import { useState } from 'react'
import { api, failure } from '@/lib/api'

type Leg = { instrument: string; side: 'long' | 'short'; units: number }
type Rule = { name: string; legs: Leg[]; max_entry_debit: string | null }
type Choice = { id: string; symbol: string; lot_size: number }
type Result = { matched_minutes: number; signal_at: string | null; entry: [string,string] | null; exit_mark: [string,string] | null; gross_pnl_inr: string | null
  warnings?: string[]; note?: string; first_day?: string | null; last_day?: string | null }
type ArchiveChoice = { id: string; kind: string; expiry: string | null; strike: string | null; lot: number | null }
type Source = 'archive' | 'minutes'
const archiveLabel = (c: ArchiveChoice) => c.kind === 'equity' ? `${c.id} stock` : `${c.kind === 'call' ? 'Call' : 'Put'} ${c.strike} · ${c.expiry}${c.lot ? ` · lot ${c.lot}` : ''}`
const path = '/options-platform/strategies/builder'

export default function StrategyBuilder() {
  const [rule, setRule] = useState<Rule>({name:'', legs:[], max_entry_debit:null})
  const [symbol, setSymbol] = useState(''), [choices,setChoices] = useState<Choice[]>([])
  const [saved,setSaved] = useState<Rule[]>([]), [start,setStart] = useState(''), [end,setEnd] = useState('')
  const [result,setResult] = useState<Result | null>(null), [message,setMessage] = useState(''), [busy,setBusy] = useState(false)
  const [source,setSource] = useState<Source>('archive'), [expiries,setExpiries] = useState<string[]>([]), [archiveChoices,setArchiveChoices] = useState<ArchiveChoice[]>([])
  const archive = source === 'archive'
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
    <label>Data<select value={source} onChange={e=>{setSource(e.target.value as Source); setChoices([]); setExpiries([]); setArchiveChoices([]); setStart(''); setEnd(''); setResult(null)}}>
      <option value="archive">NSE daily archive (5 years, daily closes)</option><option value="minutes">Recorded minute quotes (up to 7 days)</option></select></label>
    <label>Stock symbol<input value={symbol} onChange={e=>{setSymbol(e.target.value); setChoices([]); setExpiries([]); setArchiveChoices([])}}/></label>
    {archive && <button disabled={!symbol.trim()} onClick={()=>act(async()=>{
      const r=await api<{expiries:string[]}>(path+'/archive/instruments?symbol='+encodeURIComponent(symbol)); setExpiries(r.expiries)
      if (!r.expiries.length) setMessage('The archive has no options for this stock.')
    })}>Find archive expiries</button>}
    {archive && !!expiries.length && <label>Expiry<select value="" onChange={e=>{ const expiry=e.target.value; if(expiry) void act(async()=>{
      const r=await api<{instruments:ArchiveChoice[]}>(path+'/archive/instruments?symbol='+encodeURIComponent(symbol)+'&expiry='+expiry); setArchiveChoices(r.instruments)
    })}}><option value="">Choose an expiry</option>{expiries.map(x=><option key={x} value={x}>{x}</option>)}</select></label>}
    {archive && !!archiveChoices.length && <label>Add instrument<select value="" disabled={rule.legs.length>=8} onChange={e=>{
      const c=archiveChoices.find(x=>x.id===e.target.value)
      if(c) edit({...rule,legs:[...rule.legs,{instrument:c.id,side:'long',units:c.lot||1}]})
    }}><option value="">Choose a leg</option>{archiveChoices.map(c=><option key={c.id} value={c.id} disabled={rule.legs.some(l=>l.instrument===c.id)}>{archiveLabel(c)}</option>)}</select></label>}
    {!archive && <button disabled={!symbol.trim()} onClick={()=>act(async()=>{
      const items=await api<Choice[]>(path+'/instruments?symbol='+encodeURIComponent(symbol)); setChoices(items)
      if (!items.length) setMessage('No recorded instruments for this stock.')
    })}>Find recorded instruments</button>}
    {!archive && !!choices.length && <label>Add instrument<select value="" disabled={rule.legs.length>=8} onChange={e=>{
      const c=choices.find(x=>x.id===e.target.value)
      if(c) edit({...rule,legs:[...rule.legs,{instrument:c.id,side:'long',units:c.lot_size||1}]})
    }}><option value="">Choose a leg</option>{choices.map(c=><option key={c.id} value={c.id} disabled={rule.legs.some(l=>l.instrument===c.id)}>{c.symbol}</option>)}</select></label>}
    {rule.legs.map((leg,i)=><fieldset key={leg.instrument}><legend>{leg.instrument}</legend>
      <label>Side<select value={leg.side} onChange={e=>edit({...rule,legs:rule.legs.map((l,j)=>j===i?{...l,side:e.target.value as Leg['side']}:l)})}><option>long</option><option>short</option></select></label>
      <label>Units<input type="number" min="1" value={leg.units} onChange={e=>edit({...rule,legs:rule.legs.map((l,j)=>j===i?{...l,units:Number(e.target.value)}:l)})}/></label>
      <button onClick={()=>edit({...rule,legs:rule.legs.filter((_,j)=>i!==j)})}>Remove leg</button></fieldset>)}
    <label>Maximum entry debit in ₹ (optional)<input type="number" step="any" value={rule.max_entry_debit??''} onChange={e=>edit({...rule,max_entry_debit:e.target.value||null})}/></label>
    <button disabled={!rule.name.trim()||!rule.legs.length} onClick={()=>act(async()=>{await api(path+'/rules','POST',rule);setSaved(await api<Rule[]>(path+'/rules'));setMessage('Strategy saved.')})}>Save by name</button>
    {!archive && <button disabled={!rule.name.trim()||!rule.legs.length} onClick={()=>act(async()=>{
      const live=await api<{entry_debit:string|null;triggered:boolean|null}>(path+'/live','POST',rule)
      setMessage(live.triggered===null?'Fresh bid and ask required for every leg.':'Current debit ₹'+live.entry_debit+' · entry rule '+(live.triggered?'met':'unmet'))
    })}>Check live entry rule</button>}
    {archive ? <><h3>Backtest on the NSE daily archive</h3><p>Each trading day&apos;s close is one sample, with no bid/ask spread. Entry fills at the next close after the rule triggers; the last close every leg shares values the position, so an option is marked on its final traded day, not settled. Excludes fees and taxes. Low confidence.</p>
      <label>Start<input type="date" value={start} onChange={e=>{setStart(e.target.value);setResult(null)}}/></label>
      <label>End<input type="date" value={end} onChange={e=>{setEnd(e.target.value);setResult(null)}}/></label>
      <button disabled={!start||!end||!rule.name.trim()||!rule.legs.length} onClick={()=>act(async()=>setResult(await api<Result>(path+'/archive/backtest','POST',{rules:rule,start,end})))}>Run backtest</button></>
    : <><h3>Backtest on recorded quotes</h3><p>Entry uses the next matched minute after the rule triggers. The final matched minute values the position. Results assume quoted size is available and exclude fees, taxes and settlement.</p>
      <label>Start (IST)<input type="datetime-local" value={start} onChange={e=>{setStart(e.target.value);setResult(null)}}/></label>
      <label>End (IST)<input type="datetime-local" value={end} onChange={e=>{setEnd(e.target.value);setResult(null)}}/></label>
      <button disabled={!start||!end||!rule.name.trim()||!rule.legs.length} onClick={()=>act(async()=>setResult(await api<Result>(path+'/backtest','POST',{rules:rule,start:start+':00+05:30',end:end+':00+05:30'})))}>Run backtest</button></>}
    </fieldset>
    {message&&<p role="status">{message}</p>}{result&&<div role="status"><p>{result.matched_minutes} matched {archive?'trading days':'minutes'}{result.entry?` · entered ${result.entry[0]} at ₹${result.entry[1]}`:''}{result.exit_mark?` · marked ${result.exit_mark[0]} at ₹${result.exit_mark[1]}`:''} · {result.gross_pnl_inr===null?'Insufficient matched quotes or entry condition unmet.':'Gross P&L ₹'+result.gross_pnl_inr}</p>
      {result.warnings?.map(w=><p key={w} className="error">{w}</p>)}</div>}
  </section>
}

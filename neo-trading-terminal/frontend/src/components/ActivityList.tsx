import { useEffect, useState } from 'react'
import { api, failure, Instrument, money, Quote } from '@/lib/api'
import { useTerminal } from './Layout'
import { companyName, exchangeName, shortSymbol } from '@/lib/instruments'

type Activity={items:(Instrument&{quote:Quote;index_name?:string})[];featured:Instrument[];universe:string;tracked:number;quoted:number;source:string;updated_at:string;error:string|null;note:string}
export default function ActivityList({scope,onSelect}:{scope:'stocks'|'indices';onSelect:(i:Instrument)=>void}){
  const {status}=useTerminal(),[metric,setMetric]=useState('volume'),[data,setData]=useState<Activity|null>(null),[error,setError]=useState('')
  useEffect(()=>{let active=true,running=false;async function load(){if(running)return;running=true;try{const r=await api<Activity>(`/market/activity?scope=${scope}&metric=${metric}`);if(active){setData(r);setError('')}}catch(e){if(active){setData(null);setError(failure(e))}}finally{running=false}}void load();const timer=setInterval(load,60000);return()=>{active=false;clearInterval(timer)}},[scope,metric,status?.market_data_source,status?.catalogue.updated_at])
  const [expanded,setExpanded]=useState(false)
  return <section className="panel activity-panel"><div className="section-heading"><div><h2>{data?.items.length?'Most active in our tracked list':scope==='stocks'?'Companies to explore':'Index futures to explore'}</h2></div><select aria-label="Activity ranking" value={metric} onChange={e=>setMetric(e.target.value)}><option value="volume">Reported volume</option><option value="turnover">Estimated traded value</option></select></div>
    {error&&<p className="error">{error}</p>}{data?.error&&<p className="error">{data.error}</p>}
    <div className="activity-grid">{data?.items.length?data.items.slice(0,expanded?8:4).map((i,n)=><button className="activity-card" key={i.id} onClick={()=>onSelect(i)}><span className="rank">{String(n+1).padStart(2,'0')}</span><span><b>{i.index_name||companyName(i)}</b><small>{shortSymbol(i)} · {exchangeName(i.exchange)}{scope==='indices'?` · ${i.expiry}`:''}</small></span><span><strong>{metric==='volume'?(i.quote.volume??0).toLocaleString('en-IN'):money(i.quote.turnover_estimate)}</strong><small className={i.quote.change_pct>=0?'positive':'negative'}>{i.quote.change_pct>0?'+':''}{i.quote.change_pct.toFixed(2)}%</small></span></button>):data?.featured.slice(0,4).map(i=><button className="activity-card" key={i.id} onClick={()=>onSelect(i)}><span><b>{companyName(i)}</b><small>{shortSymbol(i)} · {exchangeName(i.exchange)}</small></span></button>)}</div>
    <div className="activity-footer"><details><summary>Coverage & data details</summary><p className="fine-print">{data?.universe} · {data?.quoted??0}/{data?.tracked??0} with quotes. {data?.items.length?'Ranked within this tracked list, not the entire market. Refreshes every minute. Estimated value uses volume × VWAP.':'Featured examples are unranked until broker activity is available.'}</p></details>{!!data&&data.items.length>4&&<button onClick={()=>setExpanded(!expanded)}>{expanded?'Show less':`View all ${Math.min(8,data.items.length)}`}</button>}</div>
  </section>
}

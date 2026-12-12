import { useMarketBrowse, useMarketScroll } from '@/lib/useMarketBrowse'
import Link from 'next/link'
import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowUpRight, Search, X } from 'lucide-react'
import { api, failure, Instrument } from '@/lib/api'
import { exchangeName } from '@/lib/instruments'
import { useQuotes } from '@/lib/useQuotes'
import { useTerminal } from '@/components/Layout'
import MarketWatchlist from '@/components/MarketWatchlist'
import MarketModeBanner from '@/components/opportunities/MarketModeBanner'
import MarketTable from '@/components/MarketTable'

export default function Markets(){
  const {status}=useTerminal()
  const { q:query, exchange, kind, sort, offset, page, ready, update } = useMarketBrowse()
  const [items,setItems]=useState<Instrument[]>([]),[total,setTotal]=useState(0),[loading,setLoading]=useState(true)
  const [errors,setErrors]=useState<{watch?:string;list?:string;action?:string}>({}),[watch,setWatch]=useState<Instrument[]>([])
  useMarketScroll(ready, loading)
  useEffect(()=>{let active=true;api<Instrument[]>('/watchlist').then(r=>{if(active){setWatch(r);setErrors(prev=>({...prev,watch:''}))}}).catch(e=>{if(active)setErrors(prev=>({...prev,watch:failure(e)}))});return()=>{active=false}},[])
  useEffect(()=>{if(!ready)return;let active=true;const timer=setTimeout(async()=>{setLoading(true);try{const r=await api<{items:Instrument[];total:number}>(`/instruments?q=${encodeURIComponent(query)}&exchange=${exchange}&kind=${kind}&sort=${sort}&offset=${offset}&limit=25`);if(active){setItems(r.items);setTotal(r.total);setErrors(prev=>({...prev,list:''}))}}catch(e){if(active)setErrors(prev=>({...prev,list:failure(e)}))}finally{if(active)setLoading(false)}},250);return()=>{active=false;clearTimeout(timer)}},[ready,query,exchange,kind,sort,offset,status?.catalogue.updated_at])
  const quoteIds=useMemo(()=>Array.from(new Set([...items,...watch].map(i=>i.id))).slice(0,50),[watch,items])
  const {quotes,error:quoteError,updatedAt}=useQuotes(quoteIds, true)
  const error=errors.action||errors.watch||errors.list||quoteError
  const savingWatch = useRef(false)
  const [watchPending,setWatchPending] = useState(false)
  async function star(i:Instrument){if(savingWatch.current)return;savingWatch.current=true;setWatchPending(true);setErrors(prev=>({...prev,action:''}));try{const added=watch.some(w=>w.id===i.id);setWatch(await api<Instrument[]>(added?`/watchlist/${encodeURIComponent(i.id)}`:'/watchlist',added?'DELETE':'POST',added?undefined:{ids:[i.id]}))}catch(e){setErrors(prev=>({...prev,action:failure(e)}))}finally{savingWatch.current=false;setWatchPending(false)}}
  return <div className="market-page market-overview">
    <header className="overview-heading">
      <div className="market-page-heading">
        <h1>Market overview</h1>
        <MarketModeBanner compact />
        <Link className="market-primary-link" href="/trading/">View portfolio <ArrowUpRight size={16} aria-hidden="true"/></Link>
      </div>
    </header>
    <section className="market-list-panel overview-market" aria-label="Market listings">
      <div className="overview-list-controls">
        <div className="market-search overview-search">
          <Search size={19} aria-hidden="true"/>
          <input aria-label="Search Indian stocks" placeholder="Find a company or symbol" value={query} onChange={e=>update({q:e.target.value})}/>
          {query && <button type="button" aria-label="Clear market search" onClick={()=>update({q:''})}><X size={16}/></button>}
        </div>
        {updatedAt && <p className="overview-quote-time">Quotes fetched {updatedAt} IST</p>}
      </div>
      <MarketWatchlist watch={watch} quotes={quotes}/>
      <div className="market-browse-toolbar"><select aria-label="Exchange" value={exchange} onChange={e=>{update({exchange:e.target.value})}}><option value="">All exchanges</option>{['nse_cm','bse_cm','nse_fo','bse_fo'].map(s=><option key={s} value={s}>{exchangeName(s)}</option>)}</select><select aria-label="Instrument type" value={kind} onChange={e=>{update({kind:e.target.value})}}><option value="EQUITY">Shares</option><option value="ETF">ETFs</option><option value="INDEX">Indices</option><option value="OPTION">Options</option><option value="FUTURE">Futures</option><option value="">All instruments</option></select><select aria-label="Sort instruments" value={sort} onChange={e=>{update({sort:e.target.value})}}><option value="name">Company A–Z</option><option value="name_desc">Company Z–A</option><option value="symbol">Stock symbol</option></select></div>
      {error&&<p className="error" role="alert">{error}</p>}<MarketTable items={items} quotes={quotes} watch={watch} onWatch={i=>void star(i)} loading={loading} watchPending={watchPending}/>
      <div className="market-pagination"><span>{total.toLocaleString('en-IN')} results · {total?offset+1:0}–{Math.min(offset+25,total)}</span><div><button disabled={loading||!offset} onClick={()=>update({page:Math.max(1,page-1)})}>Previous</button><button disabled={loading||offset+25>=total} onClick={()=>update({page:page+1})}>Next</button></div></div>
    </section><p className="market-footnote">{status?.market_data_source==='kotak'?'Kotak Neo prices':'Illustrative paper prices'} · Unavailable prices appear as —</p>
  </div>
}

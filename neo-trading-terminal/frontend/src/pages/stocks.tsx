import { useMarketBrowse, useMarketScroll } from '@/lib/useMarketBrowse'
import { useEffect, useRef, useState } from 'react'
import { useRouter } from 'next/router'
import { Search, X } from 'lucide-react'
import { api, failure, Instrument } from '@/lib/api'
import { useQuotes } from '@/lib/useQuotes'
import { useTerminal } from '@/components/Layout'
import ActivityList from '@/components/ActivityList'
import MarketWatchlist from '@/components/MarketWatchlist'
import MarketTable from '@/components/MarketTable'

export default function Stocks(){
  const {status}=useTerminal(),router=useRouter()
  const { q:query, exchange, kind, sort, offset, page, ready, update } = useMarketBrowse(true)
  const [rows,setRows]=useState<Instrument[]>([]),[total,setTotal]=useState(0),[error,setError]=useState(''),[loading,setLoading]=useState(true),[watch,setWatch]=useState<Instrument[]>([])
  const {quotes,error:quoteError,updatedAt}=useQuotes([...rows,...watch].map(i=>i.id), true)
  useMarketScroll(ready, loading)
  useEffect(()=>{let active=true;api<Instrument[]>('/watchlist').then(r=>{if(active)setWatch(r)}).catch(e=>{if(active)setError(failure(e))});return()=>{active=false}},[])
  useEffect(()=>{if(!ready)return;let active=true;const timer=setTimeout(async()=>{setLoading(true);try{const r=await api<{items:Instrument[];total:number}>(`/stocks?q=${encodeURIComponent(query)}&exchange=${exchange}&kind=${kind}&sort=${sort}&offset=${offset}&limit=25`);if(active){setRows(r.items);setTotal(r.total);setError('')}}catch(e){if(active){setRows([]);setError(failure(e))}}finally{if(active)setLoading(false)}},250);return()=>{active=false;clearTimeout(timer)}},[ready,query,exchange,kind,sort,offset,status?.catalogue.updated_at])
  const savingWatch = useRef(false)
  const [watchPending,setWatchPending] = useState(false)
  async function star(i:Instrument){if(savingWatch.current)return;savingWatch.current=true;setWatchPending(true);try{const exists=watch.some(w=>w.id===i.id);setWatch(await api<Instrument[]>(exists?`/watchlist/${encodeURIComponent(i.id)}`:'/watchlist',exists?'DELETE':'POST',exists?undefined:{ids:[i.id]}))}catch(e){setError(failure(e))}finally{savingWatch.current=false;setWatchPending(false)}}
  const open=(i:Instrument)=>void router.push(`/instrument/?instrument=${encodeURIComponent(i.id)}`)
  return <div className="market-page stocks-page">
    <header className="stocks-heading">
      <div><h1>Indian stocks</h1><p>{total.toLocaleString('en-IN')} listings across NSE and BSE{updatedAt && ` · Quotes fetched ${updatedAt} IST`}</p></div>
    <label className="market-search"><Search size={21}/><input aria-label="Search stocks" placeholder="Search a company or stock symbol…" value={query} onChange={e=>{update({q:e.target.value})}}/>{query&&<button aria-label="Clear stock search" onClick={()=>{update({q:''})}}><X size={17}/></button>}</label>
    </header>
    <div className="stock-directory">
    <MarketWatchlist watch={watch} quotes={quotes}/>
    <section className="market-list-panel" aria-label="Indian stock listings">
      <div className="market-filters"><div className="exchange-segments" role="group" aria-label="Stock exchange">{[['','All exchanges'],['nse_cm','NSE'],['bse_cm','BSE']].map(([value,label])=><button key={value} aria-pressed={exchange===value} className={exchange===value?'active':''} onClick={()=>{update({exchange:value})}}>{label}</button>)}</div><div className="market-filter-selects"><label>Show<select aria-label="Stock type" value={kind} onChange={e=>{update({kind:e.target.value})}}><option value="EQUITY">Shares</option><option value="ETF">ETFs</option><option value="">Shares & ETFs</option></select></label><label>Sort by<select aria-label="Sort stocks" value={sort} onChange={e=>{update({sort:e.target.value})}}><option value="name">Company A–Z</option><option value="name_desc">Company Z–A</option><option value="symbol">Stock symbol</option></select></label></div></div>
      {(error||quoteError)&&<p className="error" role="alert">{error||quoteError}</p>}
      <MarketTable items={rows} quotes={quotes} watch={watch} onWatch={i=>void star(i)} loading={loading} watchPending={watchPending}/>
      <div className="market-pagination"><span>Showing {total?offset+1:0}–{Math.min(offset+25,total)} of {total.toLocaleString('en-IN')} listings</span><div><button disabled={loading||!offset} onClick={()=>update({page:Math.max(1,page-1)})}>Previous</button><button disabled={loading||offset+25>=total} onClick={()=>update({page:page+1})}>Next</button></div></div>
    </section></div><ActivityList scope="stocks" onSelect={open}/><p className="market-footnote">Quotes refresh every 5 seconds. After market close, the last available price is shown.</p>
  </div>
}

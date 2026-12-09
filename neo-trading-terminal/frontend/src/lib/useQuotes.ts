import { useEffect, useState } from 'react'
import { api, failure, Quote } from './api'
import { useTerminal } from '@/components/Layout'

export function useQuotes(ids:string[], retainOnError = false):{quotes:Record<string,Quote>;error:string;updatedAt:string} {
  const {status}=useTerminal()
  const key=Array.from(new Set(ids)).sort().join(',')
  const source=status?.market_data_source??''
  const stateKey=`${source}:${key}`
  const [state,setState]=useState<{key:string;quotes:Record<string,Quote>;error:string;updatedAt:string}>({key:'',quotes:{},error:'',updatedAt:''})
  useEffect(()=>{
    if(!source)return
    let active=true,running=false
    async function load(force=false){
      if(running)return
      if(!force&&typeof document!=='undefined'&&document.visibilityState==='hidden')return
      running=true
      try{
        const rows: Quote[] = []
        const instruments = key ? key.split(',') : []
        for (let start = 0; active && start < instruments.length; start += 50) {
          rows.push(...await api<Quote[]>('/market/quotes','POST',{ids:instruments.slice(start, start + 50)}))
        }
        const stamp=key&&rows.length?new Date().toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata'}):''
        if(active)setState(previous => ({key:stateKey,quotes:Object.fromEntries(rows.map(q=>{
          const existing = previous.key === stateKey && previous.quotes[q.id]
          return [q.id, existing && Date.parse(existing.received_at) > Date.parse(q.received_at) ? existing : q]
        })),error:key&&!rows.length?'No quote was returned for this instrument. Check the broker connection or try again shortly.':'',updatedAt:stamp}))
      }catch(e){
        if(active)setState(previous => retainOnError && previous.key === stateKey && previous.updatedAt
          ? {...previous,error:`Showing last available quotes. ${failure(e)}`}
          : {key:stateKey,quotes:{},error:failure(e),updatedAt:''})
      }
      finally{running=false}
    }
    const wanted = new Set(key.split(','))
    const onQuote = (event: Event) => {
      const q = (event as CustomEvent<Quote>).detail
      if (source !== q.source || !wanted.has(q.id)) return
      setState(prev => ({key:stateKey, quotes:{...(prev.key === stateKey ? prev.quotes : {}), [q.id]:q}, error:'', updatedAt:new Date(q.received_at).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata'})}))
    }
    window.addEventListener('neodesk:quote',onQuote)
    void load(true)
    const timer=setInterval(()=>{void load()},5000)
    const onVisibility=()=>{if(typeof document!=='undefined'&&document.visibilityState==='visible')void load(true)}
    if(typeof document!=='undefined')document.addEventListener('visibilitychange',onVisibility)
    return()=>{
      active=false
      window.removeEventListener('neodesk:quote',onQuote)
      clearInterval(timer)
      if(typeof document!=='undefined')document.removeEventListener('visibilitychange',onVisibility)
    }
  },[key,stateKey,source,retainOnError])
  return state.key===stateKey?state:{quotes:{},error:'',updatedAt:''}
}

import { useEffect, useRef } from 'react'
import { useTheme } from 'next-themes'
import { AreaSeries, ColorType, createChart, LineStyle, LogicalRange, UTCTimestamp } from 'lightweight-charts'
import type { History } from './PriceChart'

export default function InstrumentChart({data, previousClose}:{data:History;previousClose?:number}) {
  const host=useRef<HTMLDivElement>(null)
  const viewport=useRef<LogicalRange | null>(null)
  const {resolvedTheme}=useTheme()
  useEffect(()=>{
    if(!host.current)return
    const rising=(data.candles.at(-1)?.close??0)>=(data.candles[0]?.close??0)
    const styles = getComputedStyle(host.current)
    const muted = styles.getPropertyValue('--muted').trim()
    const color = styles.getPropertyValue(rising ? '--green' : '--red').trim()
    const chart=createChart(host.current,{autoSize:true,height:340,layout:{background:{type:ColorType.Solid,color:styles.getPropertyValue('--panel').trim()},textColor:muted,attributionLogo:true},grid:{vertLines:{visible:false},horzLines:{color:styles.getPropertyValue('--line').trim()}},rightPriceScale:{visible:false},leftPriceScale:{visible:true,borderVisible:false},timeScale:{borderVisible:false,timeVisible:data.interval!=='D'},localization:{locale:'en-IN',timeFormatter:(t:number)=>new Date(t*1000).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})},crosshair:{vertLine:{color:muted},horzLine:{color:muted}}})
    const series=chart.addSeries(AreaSeries,{lineColor:color,topColor:rising?'#27965f28':'#b8554d28',bottomColor:'transparent',lineWidth:2,priceLineVisible:false,lastValueVisible:true})
    series.setData(data.candles.map(c=>({time:c.time as UTCTimestamp,value:c.close})))
    if (previousClose != null) series.createPriceLine({price:previousClose,color:muted,lineWidth:1,lineStyle:LineStyle.Dashed,axisLabelVisible:true,title:'Previous close'})
    if (viewport.current) chart.timeScale().setVisibleLogicalRange(viewport.current)
    else chart.timeScale().fitContent()
    return()=>{
      viewport.current=chart.timeScale().getVisibleLogicalRange()
      chart.remove()
    }
  },[data,previousClose,resolvedTheme])
  return <div ref={host} className="instrument-area" aria-label="Historical price chart"/>
}

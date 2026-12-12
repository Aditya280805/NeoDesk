import { useEffect, useRef } from 'react'
import { useTheme } from 'next-themes'
import { CandlestickSeries, ColorType, createChart, LineSeries, LogicalRange, UTCTimestamp } from 'lightweight-charts'
export type Candle = {time:number;open:number;high:number;low:number;close:number;volume:number}
export type History = {partial?:boolean;candles:Candle[];source:string;interval:string;note:string;indicators:{sma20:(number|null)[];sma50:(number|null)[];sma200:(number|null)[];rsi14:(number|null)[]}}
export default function PriceChart({data, instrumentId}:{data:History, instrumentId?: string}){
  const container=useRef<HTMLDivElement>(null)
  const viewport=useRef<{key:string;range:LogicalRange|null} | null>(null)
  const {resolvedTheme}=useTheme()

  useEffect(()=>{
    if(!container.current)return
    const styles = getComputedStyle(container.current)
    const grid = styles.getPropertyValue('--line').trim()
    const up = styles.getPropertyValue('--green').trim()
    const down = styles.getPropertyValue('--red').trim()
    const chart=createChart(container.current,{autoSize:true,height:440,layout:{background:{type:ColorType.Solid,color:styles.getPropertyValue('--panel').trim()},textColor:styles.getPropertyValue('--muted').trim(),attributionLogo:true},grid:{vertLines:{color:grid},horzLines:{color:grid}},timeScale:{timeVisible:data.interval!=='D'},localization:{timeFormatter:(t:number)=>new Date(t*1000).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})}})
    const series=chart.addSeries(CandlestickSeries,{upColor:up,downColor:down,borderVisible:false,wickUpColor:up,wickDownColor:down})
    series.setData(data.candles.map(c=>({...c,time:c.time as UTCTimestamp})))
    const averageColors = ['--gold', '--accent', '--body-text'].map(token => styles.getPropertyValue(token).trim())
    ;(['sma20','sma50','sma200'] as const).forEach((key,n)=>{const line=chart.addSeries(LineSeries,{color:averageColors[n],lineWidth:1,title:key.toUpperCase()});line.setData(data.candles.flatMap((c,i)=>data.indicators[key][i]==null?[]:[{time:c.time as UTCTimestamp,value:data.indicators[key][i]!}]))})
    const rsi=chart.addSeries(LineSeries,{color:styles.getPropertyValue('--muted').trim(),lineWidth:1,title:'RSI 14'},1)
    rsi.setData(data.candles.flatMap((c,i)=>data.indicators.rsi14[i]==null?[]:[{time:c.time as UTCTimestamp,value:data.indicators.rsi14[i]!}]))
    rsi.createPriceLine({price:70,color:'#76444b',lineWidth:1,lineStyle:2,axisLabelVisible:true,title:'70'})
    rsi.createPriceLine({price:30,color:'#376556',lineWidth:1,lineStyle:2,axisLabelVisible:true,title:'30'})
    const key=`${instrumentId ?? ''}:${data.interval}`
    const range=viewport.current?.key===key?viewport.current.range:null
    if (range) chart.timeScale().setVisibleLogicalRange(range)
    else chart.timeScale().fitContent()
    return()=>{
      viewport.current={key,range:chart.timeScale().getVisibleLogicalRange()}
      chart.remove()
    }
  },[data,instrumentId,resolvedTheme])

  return <><div ref={container} className="price-chart"/><div className="chart-credit">Charts by <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer">TradingView Lightweight Charts™</a> · <span className="gold">SMA 20</span> · <span className="blue">SMA 50</span> · SMA 200 · RSI 14</div></>
}

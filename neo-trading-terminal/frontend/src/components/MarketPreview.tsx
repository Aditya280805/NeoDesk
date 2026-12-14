import { useEffect, useRef, useState } from 'react'
import { ArrowUpRight, ChartCandlestick, ChevronDown, Ellipsis, Pause, Play, Star, Wallet } from 'lucide-react'
import styles from './Landing.module.css'

const stocks = [
  ['RELIANCE', '1,412.50', '+1.24%', '#c49342'],
  ['HDFCBANK', '986.30', '+0.86%', '#2055a9'],
  ['INFY', '1,548.90', '−0.42%', '#138ec5'],
  ['TCS', '3,260.45', '+1.18%', '#683ba9'],
  ['ITC', '425.60', '−0.31%', '#17428c'],
]

// Fixed sample series for the illustration. Values are SVG coordinates.
const levels = [195,169,178,124,141,119,156,139,176,150,159,96,111,75,86,58,98,84,121,116,73,86,42,56,28]
const prices = levels.flatMap((level,i) => i ? [
  (levels[i-1]*2+level)/3 + (i%3-1)*9,
  (levels[i-1]+level*2)/3 + (i%2 ? -10 : 10),
  level,
] : [level])
const ticks = [0, -3, 4, 9, 6, -1, -5, 2]

function average(period:number) {
  return prices.map((_,i) => {
    const values = prices.slice(Math.max(0,i-period+1), i+1)
    return [i*9+8, values.reduce((sum,n)=>sum+n,0)/values.length+10].join(',')
  }).join(' ')
}

const fast = average(7)
const slow = average(18)

function Chart({offset}:{offset:number}) {
  const last = prices.length-1
  const current = prices[last]+offset
  const price = (24528-offset*2).toLocaleString('en-IN',{minimumFractionDigits:2})
  return <div className={styles.terminal}>
    <div className={styles.toolbar}>
      <ChartCandlestick size="1.4em" color="var(--brand-blue)"/> NIFTY 50 <ChevronDown size="1em"/>
      <span className={styles.exchange}>NSE</span>
      <span className={styles.interval}>5m</span> 15m <span>1h</span> 1D
    </div>
    <div className={styles.quote}>{price} <span>+{238-offset*2}.00 ({((238-offset*2)/24290*100).toFixed(2)}%)</span></div>
    <svg viewBox="0 0 740 272" className={styles.plot}>
      <defs>
        <pattern id="preview-grid" width="90" height="45" patternUnits="userSpaceOnUse">
          <path d="M90 0H0V45" fill="none" stroke="var(--line)" strokeWidth="1.25"/>
        </pattern>
      </defs>
      <rect width="666" height="270" fill="url(#preview-grid)"/>
      {[2,3,4,5].map(n=><text key={n} x="677" y={n*45+4} fontSize="13" fill="var(--chart-label)">{(24584-n*90).toLocaleString('en-IN')}</text>)}
      {prices.map((v,i)=>{
        const close = i===last ? current : v
        const open = (prices[i-1] ?? 207)+(i%5-2)*2
        const color = close<open ? '#08ac91' : '#f46464'
        const volume = 9 + i*47%21 + Math.abs(open-close)*.65
        return <g key={i} transform={`translate(${8+i*9} 0)`} fill={color}>
          <g className={styles.candle} style={{animationDelay: (380 + i * 12) + 'ms'}}>
            <path d={`M0 ${Math.min(open,close)-5-i%8} V${Math.max(open,close)+4+i%10}`} stroke={color} strokeWidth="1.3"/>
            <rect x="-3" y={Math.min(open,close)} width="6" height={Math.max(2, Math.abs(open-close))} rx=".7"/>
          </g>
          <rect x="-3" y={270-volume} width="6" height={volume} opacity=".32"/>
        </g>
      })}
      <g fill="none" strokeWidth="2.2" strokeLinejoin="round">
        <polyline pathLength="1" points={slow} stroke="#efa638"/>
        <polyline pathLength="1" points={fast} stroke="var(--chart-line)"/>
      </g>
      <path d={`M0 ${current}h666`} stroke="#02a587" strokeDasharray="4 4" opacity=".7"/>
      <circle key={price} className={styles.marker} cx="656" cy={current} r="6" fill="var(--preview-gain)" opacity="0"/>
      <rect x="665" y={current-11} width="74" height="22" rx="3" fill="#007c68"/>
      <text x="702" y={current+4} textAnchor="middle" fill="white" fontSize="13">{price}</text>
    </svg>
    <div className={styles.times}>{['09:15','10:15','11:15','12:15','13:15','14:15'].map(t=><span key={t}>{t}</span>)}</div>
  </div>
}

function Watchlist() {
  return <div className={styles.watch}>
    <div className={styles.cardTitle}><Star size="1.1em"/> Watchlist <Ellipsis size="1.2em"/></div>
    {stocks.map(([name,value,change,color],i)=><div className={styles.stock} key={name}>
      <b style={{background:color}}>{name[0]}</b>{name}
      <svg viewBox="0 0 60 30" style={{color:change.startsWith('+')?'var(--preview-gain)':'var(--preview-loss)'}}>
        <polyline pathLength="1" fill="none" stroke="currentColor" strokeWidth="1.7" points={Array.from({length:18},(_,j)=>
          [j*3.5,(change.startsWith('+')?21-j*.85:7+j*.85)+((i+7)*j*7)%13-6].join(',')).join(' ')}/>
      </svg>
      <div>{value}<span style={{color:change.startsWith('+')?'var(--preview-gain)':'var(--preview-loss)'}}>{change}</span></div>
    </div>)}
  </div>
}

function Portfolio() {
  return <div className={styles.balance}>
    <div className={styles.cardTitle}><Wallet size="1.2em"/> Paper portfolio</div>
    <strong>₹1,08,452.60</strong>
    <span><ArrowUpRight size="1.2em"/> 8.45% <small>All time</small></span>
    <svg viewBox="0 0 250 82">
      <defs><linearGradient id="history" x2="0" y2="1">
        <stop stopColor="var(--chart-line)" stopOpacity=".26"/><stop offset="1" stopColor="var(--chart-line)" stopOpacity="0"/>
      </linearGradient></defs>
      <path d="M0 71L16 62 22 66 34 51 44 58 55 52 61 57 76 32 88 39 101 29 116 46 126 40 134 48 148 38 155 41 169 24 178 30 191 14 204 27 215 22 220 26 237 9 244 13 250 5V82H0Z" fill="url(#history)"/>
      <polyline points="0,71 16,62 22,66 34,51 44,58 55,52 61,57 76,32 88,39 101,29 116,46 126,40 134,48 148,38 155,41 169,24 178,30 191,14 204,27 215,22 220,26 237,9 244,13 250,5" fill="none" stroke="var(--chart-line)" strokeWidth="2.5" strokeLinejoin="round" pathLength="1"/>
    </svg>
  </div>
}

export default function MarketPreview() {
  const [paused,setPaused] = useState(false)
  const [tick,setTick] = useState(0)
  const scene = useRef<HTMLDivElement>(null)

  useEffect(()=>{
    if (paused || !scene.current) return
    const motion = matchMedia('(prefers-reduced-motion: reduce)')
    let timer: number | undefined
    let visible = false
    function sync() {
      window.clearInterval(timer)
      if (visible && !motion.matches) {
        timer = window.setInterval(()=>setTick(t=>(t+1)%ticks.length),1500)
      }
    }
    const observer = new IntersectionObserver(([entry])=>{ visible=entry.isIntersecting; sync() })
    observer.observe(scene.current)
    motion.addEventListener('change',sync)
    return ()=>{observer.disconnect(); motion.removeEventListener('change',sync); window.clearInterval(timer)}
  },[paused])

  return <div className={styles.preview} data-ui data-paused={paused}>
    <div className={styles.scene} aria-hidden="true" ref={scene}>
      <div className={styles.desk}>
        <Chart offset={ticks[tick]}/>
        <Watchlist/>
        <Portfolio/>
      </div>
    </div>
    <div className={styles.previewControls}>
      <span>Simulated market data</span>
      <button type="button" aria-label={paused ? 'Play preview' : 'Pause preview'} onClick={() => setPaused(!paused)}>
        {paused ? <Play size={15}/> : <Pause size={15}/>}
      </button>
    </div>
  </div>
}

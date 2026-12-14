import { useEffect, useId, useRef, useState, type CSSProperties } from 'react'
import { Check, ChartCandlestick, ChartPie, ChartSpline, HandCoins, Layers3, Pause, Play, Star, User, Wallet } from 'lucide-react'
import styles from './Landing.module.css'

// Every figure on the public page is illustrative. The terminal labels its real data source.

const indices = [
  ['NIFTY 50', '24,528.00', '+0.98%'],
  ['SENSEX', '80,742.15', '+0.64%'],
  ['NIFTY BANK', '52,318.40', '−0.23%'],
  ['NIFTY IT', '41,206.75', '+1.12%'],
  ['NIFTY MIDCAP 100', '56,904.30', '+0.41%'],
  ['FINNIFTY', '23,876.55', '−0.18%'],
  ['INDIA VIX', '13.42', '−2.30%'],
  ['RELIANCE', '1,412.50', '+1.24%'],
  ['HDFCBANK', '986.30', '+0.86%'],
  ['INFY', '1,548.90', '−0.42%'],
] as const

const falls = (change: string) => change.startsWith('−')

function TickerItems({ hidden }: { hidden?: boolean }) {
  return <ul aria-hidden={hidden || undefined}>
    {indices.map(([name, value, change]) => <li key={name}>
      <span>{name}</span><strong>{value}</strong>
      <em data-fall={falls(change)}>{change}</em>
    </li>)}
  </ul>
}

export function IndexTicker() {
  const [paused, setPaused] = useState(false)
  return <div className={styles.ticker} data-paused={paused} role="region" aria-label="Index prices, simulated">
    <div className={styles.tickerViewport}>
      <div className={styles.tickerTrack}><TickerItems/><TickerItems hidden/></div>
    </div>
    <div className={styles.tickerMeta}>
      <span>Simulated prices</span>
      <button type="button" onClick={() => setPaused(!paused)} aria-label={paused ? 'Play price ticker' : 'Pause price ticker'}>
        {paused ? <Play size={13} aria-hidden="true"/> : <Pause size={13} aria-hidden="true"/>}
      </button>
    </div>
  </div>
}

function Bars({ title, rows }: { title: string, rows: readonly (readonly [string, string, number])[] }) {
  return <>
    <h3>{title}</h3>
    {rows.map(([name, value, width], i) => <div key={name} className={styles.metric} style={{ '--i': i } as CSSProperties}>
      {name}<strong>{value}</strong>
      <span><i style={{ width: width + '%' }} data-fall={falls(value)}/></span>
    </div>)}
  </>
}

function Payoff() {
  const id = useId().replace(/:/g, '')
  // Bull call spread: buy 24,500 CE at ₹120, sell 24,700 CE at ₹45. Net debit ₹75 per unit.
  const line = '0,144 106.7,144 213.3,16 320,16'
  return <>
    <h3>Bull call spread payoff</h3>
    <p className={styles.sub}>NIFTY 24,500 / 24,700 calls, per unit at expiry</p>
    <svg className={styles.payoff} viewBox="0 0 320 176" role="img"
      aria-label="Loss of ₹75 below 24,500, rising to a profit of ₹125 above 24,700. Breakeven at 24,575.">
      <defs>
        <clipPath id={`gain-${id}`}><rect width="320" height="96"/></clipPath>
        <clipPath id={`loss-${id}`}><rect y="96" width="320" height="80"/></clipPath>
      </defs>
      <polygon className={styles.payoffArea} points={`0,96 ${line} 320,96`} fill="var(--preview-gain)" clipPath={`url(#gain-${id})`}/>
      <polygon className={styles.payoffArea} points={`0,96 ${line} 320,96`} fill="var(--preview-loss)" clipPath={`url(#loss-${id})`}/>
      <line x1="0" x2="320" y1="96" y2="96" stroke="var(--chart-label)" strokeDasharray="3 4"/>
      <polyline className={styles.payoffLine} points={line} pathLength="1" fill="none" stroke="var(--chart-line)" strokeWidth="2.6" strokeLinejoin="round"/>
      <circle className={styles.payoffMark} cx="146.7" cy="96" r="5" fill="var(--panel)" stroke="var(--chart-line)" strokeWidth="2.4"/>
      {[['24,300', 0, 'start'], ['24,500', 106.7, 'middle'], ['24,700', 213.3, 'middle'], ['24,900', 320, 'end']].map(([label, x, anchor]) =>
        <text key={label} x={x} y="172" fontSize="10" fill="var(--chart-label)" textAnchor={anchor as 'start'}>{label}</text>)}
    </svg>
    <dl className={styles.facts}>
      <div><dt>Max loss</dt><dd data-fall="true">₹75</dd></div>
      <div><dt>Max profit</dt><dd data-rise="true">₹125</dd></div>
      <div><dt>Breakeven</dt><dd>24,575</dd></div>
    </dl>
  </>
}

function Income() {
  const rows = [
    ['Covered call', 'RELIANCE 1,480 CE', '1.6% premium'],
    ['Short put', 'HDFCBANK 960 PE', '1.2% premium'],
    ['Collar', 'INFY 1,500 PE · 1,620 CE', '₹4.10 credit'],
  ]
  return <>
    <h3>Ranked income ideas</h3>
    <ol className={styles.ranked}>
      {rows.map(([kind, contract, value], i) => <li key={kind} style={{ '--i': i } as CSSProperties}>
        <span>{kind}<small>{contract}</small></span><strong>{value}</strong>
      </li>)}
    </ol>
  </>
}

function Backtest() {
  return <>
    <h3>Covered call against the index</h3>
    <p className={styles.sub}><i data-key="strategy"/>Strategy <i data-key="index"/>NIFTY 50, one year</p>
    <svg className={styles.payoff} viewBox="0 0 320 150" role="img" aria-label="The strategy line ends above the index line.">
      <polyline className={styles.payoffLine} pathLength="1" fill="none" stroke="var(--chart-label)" strokeWidth="2" opacity=".75"
        points="0,112 24,104 48,116 72,96 96,104 120,84 144,98 168,78 192,92 216,70 240,82 264,66 288,72 320,58"/>
      <polyline className={styles.payoffLine} pathLength="1" fill="none" stroke="var(--chart-line)" strokeWidth="2.6" strokeLinejoin="round"
        points="0,112 24,100 48,104 72,88 96,90 120,74 144,80 168,62 192,66 216,50 240,54 264,40 288,42 320,30"/>
    </svg>
    <dl className={styles.facts}>
      <div><dt>Strategy return</dt><dd data-rise="true">14.2%</dd></div>
      <div><dt>Index return</dt><dd data-rise="true">9.8%</dd></div>
      <div><dt>Worst drawdown</dt><dd data-fall="true">−6.1%</dd></div>
    </dl>
  </>
}

export const tools = [
  { Icon: ChartCandlestick, title: 'Market watch', description: 'Follow NSE and BSE stocks and indices with watchlists and interactive charts.',
    sample: () => <Bars title="Index movement today" rows={[['NIFTY 50', '+0.98%', 98], ['SENSEX', '+0.64%', 64], ['NIFTY BANK', '−0.23%', 23]]}/> },
  { Icon: Layers3, title: 'Options lab', description: 'Read the option chain, build a multi-leg strategy and see its payoff at expiry.', sample: Payoff },
  { Icon: HandCoins, title: 'Income strategies', description: 'Rank covered calls, short puts and collars on stocks you hold, using NSE prices.', sample: Income },
  { Icon: ChartSpline, title: 'Backtests', description: 'Test a strategy on past NSE data and compare it with holding the index.', sample: Backtest },
  { Icon: ChartPie, title: 'Portfolio risk', description: 'See which positions carry the largest share of your portfolio and its risk.',
    sample: () => <Bars title="Portfolio allocation" rows={[['RELIANCE', '46%', 46], ['HDFCBANK', '36%', 36], ['INFY', '18%', 18]]}/> },
] as const

export const steps = [
  { text: 'Create a practice account to get ₹1,00,000 in virtual funds.', sample: () => <>
    <h3><Wallet aria-hidden="true" size={20}/> Practice account ready</h3>
    <dl><div><dt>Virtual cash</dt><dd>₹1,00,000.00</dd></div><div><dt>Open positions</dt><dd>None yet</dd></div><div><dt>Real money at risk</dt><dd>₹0</dd></div></dl>
    <div className={styles.cash}><span>Paper orders stay inside NeoDesk</span></div>
  </> },
  { text: 'Build a watchlist and study a chart or option chain.', sample: () => <>
    <h3><Star aria-hidden="true" size={20}/> Watchlist</h3>
    <dl>{[['RELIANCE', '₹1,412.50', '+1.24%'], ['NIFTY 24,500 CE', '₹118.40', '+6.20%'], ['HDFCBANK', '₹986.30', '+0.86%']].map(([name, price, change]) =>
      <div key={name}><dt>{name}</dt><dd>{price} <em>{change}</em></dd></div>)}</dl>
    <div className={styles.cash}><span>Prices refresh while the market is open</span></div>
  </> },
  { text: 'Place a paper order, then review the position in your portfolio.', sample: () => <>
    <h3><Check aria-hidden="true" size={20}/> Paper order filled</h3>
    <dl><div><dt>Instrument</dt><dd>RELIANCE</dd></div><div><dt>Side and quantity</dt><dd>Buy 10 shares</dd></div><div><dt>Average fill</dt><dd>₹1,412.50</dd></div></dl>
    <div className={styles.cash}><span>Virtual cash remaining</span><strong>₹85,875.00</strong></div>
  </> },
]

/** Nine of ten figures turn red, one after another, the first time the band is seen. */
export function LossFigures() {
  const ref = useRef<HTMLDivElement>(null)
  const [state, setState] = useState<'static' | 'armed' | 'seen'>('static')
  useEffect(() => {
    const node = ref.current
    if (!node || matchMedia('(prefers-reduced-motion: reduce)').matches) return
    setState('armed')
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) { setState('seen'); observer.disconnect() }
    }, { threshold: .6 })
    observer.observe(node)
    return () => observer.disconnect()
  }, [])
  return <div ref={ref} className={styles.figures} data-state={state} aria-hidden="true">
    {Array.from({ length: 10 }, (_, i) => <User key={i} size={34} strokeWidth={1.6} data-loss={i < 9} style={{ '--i': i } as CSSProperties}/>)}
  </div>
}

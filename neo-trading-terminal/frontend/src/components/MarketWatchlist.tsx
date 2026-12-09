import Link from 'next/link'
import { useEffect, useRef } from 'react'
import { Instrument, Quote, money } from '@/lib/api'
import { companyName, exchangeName, shortSymbol } from '@/lib/instruments'

export default function MarketWatchlist({watch,quotes}:{watch:Instrument[];quotes:Record<string,Quote>}) {
  const watchDisclosure = useRef<HTMLDetailsElement>(null)
  useEffect(() => {
    const wide = window.matchMedia('(min-width: 1100px)')
    const sync = () => { if (watchDisclosure.current) watchDisclosure.current.open = wide.matches }
    sync()
    wide.addEventListener('change', sync)
    return () => wide.removeEventListener('change', sync)
  }, [])
  return <details className="overview-watchlist" ref={watchDisclosure}><summary>Watchlist <span>{watch.length}</span></summary>
        <div className="overview-watch-rows">
          {!watch.length && <p>Star a company to add it to your watchlist.</p>}
          {watch.map(i => {
            const quote = quotes[i.id]
            const change = quote?.change_pct
            return <Link href={'/instrument/?instrument=' + encodeURIComponent(i.id)} key={i.id}>
              <span><strong>{companyName(i)}</strong><small>{shortSymbol(i)} · {exchangeName(i.exchange)}</small></span>
              <span><strong>{money(quote?.ltp)}</strong><small className={change == null ? 'muted' : change > 0 ? 'positive' : change < 0 ? 'negative' : 'muted'}>{change == null ? '—' : (change > 0 ? '+' : '') + change.toFixed(2) + '%'}</small></span>
            </Link>
          })}
        </div>
      </details>
}

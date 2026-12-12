import { useState } from 'react'
import { useTerminal } from '@/components/Layout'
import CoveredCalls, { PositionView } from '@/components/CoveredCalls'
import HoldingFitPanel from '@/components/HoldingFitPanel'
import MarketModeBanner from '@/components/opportunities/MarketModeBanner'
import { useMarketStore } from '@/stores/marketStore'

const tabs = ['Whole market', 'My holdings', 'Collars', 'My short calls'] as const

export default function Opportunities() {
  const { user, status } = useTerminal()
  const live = useMarketStore(state => state.tradingMode === 'LIVE')
  const [tab, setTab] = useState<typeof tabs[number]>('Whole market')
  const owned = tab === 'My holdings'
  if (!user) return null
  if (status?.fno_dashboard_enabled === false) return <p>Stored F&amp;O rankings are disabled.</p>
  return <section key={user.id} className="finder">
    <header><h1>Opportunities</h1></header>
    <MarketModeBanner />
    <nav aria-label="Opportunities" className="finder-tabs">
      {tabs.map(name => <button key={name} disabled={name === 'Collars'} aria-pressed={name === tab}
        onClick={() => setTab(name)}>{name}{name === 'Collars' && ' · soon'}</button>)}
    </nav>
    {tab === 'My short calls' ? <section className="panel padded"><PositionView strategy="covered_call" /></section>
      : <CoveredCalls key={tab} owned={owned} />}
    {owned && live && <HoldingFitPanel />}
  </section>
}

import { Activity, ArrowUpRight } from 'lucide-react'
import Link from 'next/link'
import { useEffect, useState } from 'react'
import { api } from '@/lib/api'
import { modeMetric, modeSource } from '@/lib/opportunities'

type Mode = {
  label: string
  vol_source: string | null
  as_of: string | null
  metrics: { adx14: number | null; vix_or_rv_z: number | null; bb_pct: number | null }
}

export default function MarketModeBanner({ compact = false }: { compact?: boolean }) {
  const [mode, setMode] = useState<Mode | null>()
  useEffect(() => {
    let active = true
    let timer: ReturnType<typeof setTimeout>
    async function refresh() {
      const result = await api<Mode>('/market/mode').catch(() => null)
      if (!active) return
      setMode(result)
      timer = setTimeout(refresh, 15 * 60_000)
    }
    void refresh()
    return () => { active = false; clearTimeout(timer) }
  }, [])

  const heading = <>
    <Activity size={16} aria-hidden /> Market mode
    <strong>{mode === undefined ? 'Loading…' : mode?.label || 'Not available'}</strong>
  </>
  if (compact) return <Link className="finder-mode mode-link" href="/opportunities/">
    {heading}<ArrowUpRight size={14} aria-hidden />
  </Link>

  const metrics = mode?.metrics
  return <section className="finder-mode mode-banner" aria-label="Market mode">
    {heading}
    {mode && <>
      <span>{modeSource(mode.vol_source)}</span>
      {mode.as_of && <span>As of <time dateTime={mode.as_of}>{mode.as_of}</time> IST</span>}
      <span>ADX 14 <b>{modeMetric(metrics?.adx14)}</b></span>
      <span>Volatility z-score <b>{modeMetric(metrics?.vix_or_rv_z)}</b></span>
      <span>Bollinger width percentile <b>{modeMetric(metrics?.bb_pct)}</b></span>
    </>}
    <span>Strategy fit not yet validated</span>
  </section>
}

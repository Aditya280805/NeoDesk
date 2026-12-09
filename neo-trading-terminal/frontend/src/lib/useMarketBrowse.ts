import { useRouter } from 'next/router'
import { useEffect, useRef, useState } from 'react'

const defaults = { q: '', exchange: '', kind: 'EQUITY', sort: 'name', page: 1 }
type Browse = typeof defaults
const stockExchanges = ['', 'nse_cm', 'bse_cm']
const scrollByEntry = new Map<string, number>()

export function useMarketScroll(ready: boolean, loading: boolean) {
  const { events } = useRouter()
  const restored = useRef(false)
  useEffect(() => {
    function saveScroll(_url: string, { shallow }: { shallow: boolean }) {
      if (shallow) return
      const key = window.history.state?.key
      if (typeof key !== 'string') return
      if (scrollByEntry.size >= 50) scrollByEntry.delete(scrollByEntry.keys().next().value!)
      scrollByEntry.set(key, window.scrollY)
    }
    events.on('routeChangeStart', saveScroll)
    return () => events.off('routeChangeStart', saveScroll)
  }, [events])
  useEffect(() => {
    if (!ready || loading || restored.current) return
    restored.current = true
    const saved = scrollByEntry.get(window.history.state?.key)
    if (saved != null) window.scrollTo({ top: saved, behavior: 'instant' })
  }, [ready, loading])
}

export function useMarketBrowse(stocksOnly = false) {
  const router = useRouter()
  const [filters, setFilters] = useState(defaults)
  const [ready, setReady] = useState(false)
  const current = useRef(defaults)
  const initial = useRef(false)

  useEffect(() => {
    if (!router.isReady || initial.current) return
    initial.current = true
    const value = (key: string) => router.query[key] as string | undefined
    const exchange = value('exchange') ?? ''
    const kind = value('kind') ?? 'EQUITY'
    const sort = value('sort') ?? 'name'
    const page = Number(value('page') ?? 1)
    const next = {
      q: typeof value('q') === 'string' ? value('q')! : '',
      exchange: (stocksOnly ? stockExchanges : [...stockExchanges, 'nse_fo', 'bse_fo']).includes(exchange) ? exchange : '',
      kind: (stocksOnly ? ['', 'EQUITY', 'ETF'] : ['', 'EQUITY', 'ETF', 'INDEX', 'OPTION', 'FUTURE']).includes(kind) ? kind : 'EQUITY',
      sort: ['name', 'name_desc', 'symbol'].includes(sort) ? sort : 'name',
      page: Number.isSafeInteger(page) && page > 0 && page <= 100000 ? page : 1,
    }
    current.current = next
    setFilters(next)
    setReady(true)
  }, [router.isReady, router.query, stocksOnly])

  function update(patch: Partial<Browse>) {
    const next = { ...current.current, page: 1, ...patch }
    current.current = next
    setFilters(next)
    const query = Object.fromEntries(
      (Object.keys(defaults) as (keyof Browse)[])
        .filter(key => next[key] !== defaults[key])
        .map(key => [key, String(next[key])]),
    )
    void router.replace({ pathname: router.pathname, query }, undefined, { shallow: true, scroll: false })
  }
  return { ...filters, offset: (filters.page - 1) * 25, ready, update }
}

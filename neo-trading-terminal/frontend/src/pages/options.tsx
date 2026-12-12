import { FormEvent, useState, memo } from 'react'
import Link from 'next/link'
import { api, failure, money } from '@/lib/api'
import { useLiveQuote } from '@/stores/marketStore'
import { exchangeName } from '@/lib/instruments'
import AskAiLink from '@/components/AskAiLink'

type Leg = {
  instrument: { neoSymbol: string; symbol: string; strikePrice: string; moneyness: string };
  quote: { ltp: string; volume: number };
  openInterest: { current: number; change: number };
}
type Chain = {
  common_data: { unlSymbol: string; expiryDt: string; mktLot: string };
  call: Leg[];
  put: Leg[];
}

type ContractSide = 'Calls' | 'Puts'
type Selection = { leg: Leg; side: ContractSide }

const OptionRow = memo(function OptionRow({ s, c, p, select, selected }: { s: string, c?: Leg, p?: Leg; select: (selection: Selection) => void; selected?: string }) {
  const cLtpLive = useLiveQuote(c?.instrument.neoSymbol)
  const pLtpLive = useLiveQuote(p?.instrument.neoSymbol)
  const cLtp = cLtpLive ?? (c ? Number(c.quote.ltp) : null)
  const pLtp = pLtpLive ?? (p ? Number(p.quote.ltp) : null)

  const cMoneyness = c?.instrument.moneyness?.toLowerCase() || ''
  const pMoneyness = p?.instrument.moneyness?.toLowerCase() || ''

  return (
    <tr>
      <td className={cMoneyness}>{c?.openInterest.current.toLocaleString('en-IN') ?? '—'}</td>
      <td className={cMoneyness}>{c?.quote.volume?.toLocaleString('en-IN') ?? '—'}</td>
      <td className={`positive ${cMoneyness} ${cLtpLive ? 'live-tick' : ''}`}>{cLtp != null ? money(cLtp) : '—'}</td>
      <td className={cMoneyness}>
        {c && <button type="button" aria-label={`Inspect ${s} call`} aria-pressed={selected === c.instrument.neoSymbol} onClick={() => select({leg:c,side:'Calls'})}>Inspect</button>}
      </td>
      <td className="strike">{s}</td>
      <td className={pMoneyness}>
        {p && <button type="button" aria-label={`Inspect ${s} put`} aria-pressed={selected === p.instrument.neoSymbol} onClick={() => select({leg:p,side:'Puts'})}>Inspect</button>}
      </td>
      <td className={`negative ${pMoneyness} ${pLtpLive ? 'live-tick' : ''}`}>{pLtp != null ? money(pLtp) : '—'}</td>
      <td className={pMoneyness}>{p?.quote.volume?.toLocaleString('en-IN') ?? '—'}</td>
      <td className={pMoneyness}>{p?.openInterest.current.toLocaleString('en-IN') ?? '—'}</td>
    </tr>
  )
})

export default function Options() {
  const [underlying, setUnderlying] = useState('NIFTY')
  const [exchange, setExchange] = useState('nse_fo')
  const [expiry, setExpiry] = useState('')
  const [expiries, setExpiries] = useState<string[]>([])
  const [chain, setChain] = useState<Chain | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [mobileSide, setMobileSide] = useState<ContractSide>('Calls')
  const [selected, setSelected] = useState<Selection | null>(null)

  async function load(e: FormEvent) {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const exp = await api<{ expiries: string[] }>(`/market/expiries?underlying=${encodeURIComponent(underlying)}&exchange=${exchange}`)
      setExpiries(exp.expiries)
      const r = await api<Chain>(`/market/chain?underlying=${encodeURIComponent(underlying)}&exchange=${exchange}${expiry ? `&expiry=${expiry}` : ''}`)
      setChain(r)
      setSelected(null)
    } catch (e) {
      setError(failure(e))
    } finally {
      setBusy(false)
    }
  }

  const strikes = Array.from(new Set([...(chain?.call || []), ...(chain?.put || [])].map(l => l.instrument.strikePrice))).sort((a, b) => Number(a) - Number(b))

  return (
    <>
      <div className="page-heading">
        <div>
          <h1>Option chain</h1>
          <p>Calls, puts, premiums and open interest from Kotak.</p>
        </div>

      </div>
      <section className="panel option-chain-panel">
        <form className="toolbar" onSubmit={load} aria-busy={busy}>
          <label>Underlying
            <input disabled={busy} value={underlying} onChange={e => { setUnderlying(e.target.value.toUpperCase()); setExpiry(''); setExpiries([]); setChain(null); setSelected(null) }} placeholder="NIFTY, BANKNIFTY, RELIANCE" required />
          </label>
          <label>Exchange
            <select disabled={busy} value={exchange} onChange={e => { setExchange(e.target.value); setExpiry(''); setExpiries([]); setChain(null); setSelected(null) }}>
              <option value="nse_fo">NSE F&O</option>
              <option value="bse_fo">BSE F&O</option>
            </select>
          </label>
          <label>Expiry
            <select disabled={busy} value={expiry} onChange={e => { setExpiry(e.target.value); setChain(null); setSelected(null) }}>
              <option value="">Nearest available</option>
              {expiries.map(x => <option key={x}>{x}</option>)}
            </select>
          </label>
          <button className="primary" disabled={busy}>{busy ? 'Loading…' : 'Load chain'}</button>
        </form>
        {error && <p className="error" role="alert">{chain ? 'Showing the last available chain. ' : ''}{error}</p>}
        {chain && (
          <>
            <div className="chain-heading">
              <span>CALLS</span>
              <b>{chain.common_data.unlSymbol} · {exchangeName(exchange)} · {chain.common_data.expiryDt} · Lot {chain.common_data.mktLot}</b>
              <span>PUTS</span>
            </div>
            <div className="chain-mobile-side" role="group" aria-label="Contract side">
              {(['Calls', 'Puts'] as const).map(side => <button type="button" key={side} aria-pressed={mobileSide === side} onClick={() => { setMobileSide(side); setSelected(null) }}>{side}</button>)}
            </div>
            <div className="chain-layout">
            <div className="table-scroll" tabIndex={0} role="region" aria-label="Option chain strikes">
              <table className={mobileSide === 'Calls' ? 'chain-show-calls' : 'chain-show-puts'}>
                <thead>
                  <tr>
                    <th>CALL OI</th>
                    <th>VOLUME</th>
                    <th>CALL LTP</th>
                    <th></th>
                    <th className="strike">STRIKE</th>
                    <th></th>
                    <th>PUT LTP</th>
                    <th>VOLUME</th>
                    <th>PUT OI</th>
                  </tr>
                </thead>
                <tbody>
                  {strikes.map(s => {
                    const c = chain.call.find(l => l.instrument.strikePrice === s)
                    const p = chain.put.find(l => l.instrument.strikePrice === s)
                    return <OptionRow key={s} s={s} c={c} p={p} select={setSelected} selected={selected?.leg.instrument.neoSymbol} />
                  })}
                </tbody>
              </table>
            </div>
            {selected && <aside className="chain-selection" aria-label="Selected contract">
              <div className="chain-selection-heading">
                <h2>{selected.leg.instrument.symbol}</h2>
                <button type="button" onClick={() => setSelected(null)}>Close</button>
              </div>
              <p>{chain.common_data.unlSymbol} · {exchangeName(exchange)} · {chain.common_data.expiryDt}</p>
              <p>{selected.leg.instrument.strikePrice} {selected.side === 'Calls' ? 'call' : 'put'} · Lot {chain.common_data.mktLot}</p>
              <dl className="contract-quote">
                <div><dt>Snapshot price</dt><dd>{money(Number(selected.leg.quote.ltp))}</dd></div>
                <div><dt>Volume</dt><dd>{selected.leg.quote.volume?.toLocaleString('en-IN') ?? '—'}</dd></div>
                <div><dt>Open interest</dt><dd>{selected.leg.openInterest.current.toLocaleString('en-IN')}</dd></div>
              </dl>
              <div className="chain-selection-actions">
                <Link className="text-link" href={`/instrument/?instrument=${encodeURIComponent(selected.leg.instrument.neoSymbol)}`}>Open instrument ↗</Link>
                <AskAiLink
                  description={`Ask AI about the ${selected.leg.instrument.strikePrice} ${selected.side === 'Calls' ? 'call' : 'put'}`}
                  ask={{
                    scope: 'chain',
                    context: { underlying: chain.common_data.unlSymbol || underlying, exchange, expiry: expiry || null },
                    question: `Explain the ${chain.common_data.unlSymbol} ${selected.leg.instrument.strikePrice} ${selected.side === 'Calls' ? 'call' : 'put'} expiring ${chain.common_data.expiryDt}: how do its premium, volume and open interest compare with nearby strikes?`,
                  }}
                />
              </div>
            </aside>}
            </div>
          </>
        )}
        {!chain && !busy && (
          <div className="empty-state">
            Choose an underlying and load its option chain.
            <small>Requires a connected Kotak API key. No sample chain is substituted.</small>
          </div>
        )}
      </section>
    </>
  )
}

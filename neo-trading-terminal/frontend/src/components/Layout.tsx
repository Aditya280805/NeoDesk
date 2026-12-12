import Head from 'next/head'
import Link from 'next/link'
import { useRouter } from 'next/router'
import { createContext, ReactNode, useContext, useEffect, useRef, useState } from 'react'
import { Activity, BarChart3, FlaskConical, Link2, LogOut, Wallet, Moon, Sun, MessageCircle, PanelLeftClose, PanelLeftOpen } from 'lucide-react'
import { api, failure, clearLegacyAuthToken, Status, User } from '@/lib/api'
import { useMarketStore } from '@/stores/marketStore'
import { useTheme } from 'next-themes'
import LoginScreen from '@/components/LoginScreen'
import { wsService } from '@/services/ws'
import IndexTickerStrip from '@/components/IndexTickerStrip'
import OrderDrawer from '@/components/OrderDrawer'

const Terminal = createContext<{status:Status|null;refresh:()=>Promise<void>;user:User|null}>({status:null,refresh:async()=>{},user:null})
export const useTerminal = () => useContext(Terminal)

const routes = [
  ['/', 'Overview', BarChart3],
  ['/stocks/', 'Stocks', BarChart3],
  ['/indices/', 'Indices & F&O', Activity],
  ['/options/', 'Option chain', Activity],
  ['/options-platform/', 'Options workspace', FlaskConical],
  ['/options-chat/', 'AI chat', MessageCircle],
  ['/trading/', 'Current Portfolio', Wallet],
  ['/strategies/', 'Strategy lab', FlaskConical],
  ['/connections/', 'Connections', Link2]
] as const
const routeGroups = [
  { label: 'Markets', links: routes.slice(0, 3) },
  { label: 'Research', links: [...routes.slice(3, 6), routes[7]] },
  { label: 'Account', links: [routes[6], routes[8]] },
]

function WorkspaceNav({ pathname, onNavigate }: { pathname: string; onNavigate?: () => void }) {
  return <nav aria-label="Workspace">
    {routeGroups.map(({ label, links }) => <div className="workspace-nav-group" key={label}>
      <p>{label}</p>
      {links.map(([url, name, Icon]) => {
        const selected = pathname === url || pathname + '/' === url
        return <Link key={url} href={url} className={selected ? 'selected' : ''} aria-label={name} title={name} aria-current={selected ? 'page' : undefined} onClick={onNavigate}>
          <Icon size={17} aria-hidden="true"/><span>{name}</span>
        </Link>
      })}
    </div>)}
  </nav>
}

export default function Layout({children}:{children:ReactNode}){
  const router = useRouter()
  const { tradingMode, setTradingMode } = useMarketStore()
  const { theme, setTheme } = useTheme()
  const [mounted, setMounted] = useState(false)
  const [session, setSession] = useState<boolean|null>(null)
  const [user, setUser] = useState<User|null>(null)
  const [status, setStatus] = useState<Status|null>(null)
  const [error, setError] = useState('')
  const [loginMessage, setLoginMessage] = useState('')
  const restored = useRef(false)
  const [stopBusy, setStopBusy] = useState(false)
  const menu = useRef<HTMLDialogElement>(null)
  const menuButton = useRef<HTMLButtonElement>(null)
  const [menuOpen, setMenuOpen] = useState(false)
  const [railPreference, setRailPreference] = useState<boolean | null>(() => {
    if (typeof window === 'undefined') return null
    try {
      const saved = localStorage.getItem('neodesk.sidebar')
      return saved === 'collapsed' ? true : saved === 'expanded' ? false : null
    } catch { return null }
  })
  const [wide, setWide] = useState(false)
  const rail = railPreference ?? (wide && router.pathname === '/options-chat')

  useEffect(() => {
    const desktop = window.matchMedia('(min-width: 1280px)')
    const sync = () => setWide(desktop.matches)
    sync()
    desktop.addEventListener('change', sync)
    return () => desktop.removeEventListener('change', sync)
  }, [])

  function toggleRail() {
    setRailPreference(!rail)
    try { localStorage.setItem('neodesk.sidebar', rail ? 'expanded' : 'collapsed') } catch {}
  }

  useEffect(() => {
    const desktop = window.matchMedia('(min-width: 1024px)')
    const closeMenu = () => menu.current?.close()
    const closeOnDesktop = () => { if (desktop.matches) closeMenu() }
    desktop.addEventListener('change', closeOnDesktop)
    router.events.on('routeChangeStart', closeMenu)
    return () => {
      desktop.removeEventListener('change', closeOnDesktop)
      router.events.off('routeChangeStart', closeMenu)
    }
  }, [router.events])

  async function refresh(){
    try {
      setStatus(await api<Status>('/status'))
    } catch {
      // ignore transient refresh failure
    }
  }

  async function toggleOrders(){
    setStopBusy(true)
    try {
      await api(status?.orders_stopped ? '/risk/reset-kill-switch' : '/risk/kill-switch', 'POST')
      await refresh()
      setError('')
    } catch(e) {
      setError(failure(e))
    } finally {
      setStopBusy(false)
    }
  }

  useEffect(() => {
    let active = true, running = false
    const read = async () => {
      if (running) return
      running = true
      try {
        const s = await api<{authenticated:boolean;user?:User}>('/session')
        if (!active) return
        setMounted(true)
        if (!s.authenticated || !s.user) {
          setSession(false)
          setUser(null)
          return
        }
        const next = await api<Status>('/status')
        if (!active) return
        if (s.user.email.endsWith('@broker.invalid') && !next.broker_authenticated) {
          setSession(false)
          setLoginMessage('Your Kotak session has expired. Sign in to reconnect your portfolio.')
          return
        }
        setUser(s.user)
        setStatus(next)
        setSession(true)
        if (!restored.current) {
          setTradingMode(s.user.email.endsWith('@broker.invalid') ? 'LIVE' : 'PAPER')
          restored.current = true
        }
      } catch (e) {
        if (active) {
          setMounted(true)
          setSession(false)
          setLoginMessage(failure(e))
        }
      } finally {
        running = false
      }
    }
    const expired = () => {
      if (active) {
        setSession(false)
        setUser(null)
        setLoginMessage('Your session has expired. Please sign in again.')
      }
    }
    window.addEventListener('neodesk:session-expired', expired)
    void read()
    const timer = setInterval(read, 15000)
    return () => {
      active = false
      clearInterval(timer)
      window.removeEventListener('neodesk:session-expired', expired)
    }
  }, [setTradingMode])

  useEffect(() => {
    if (session === true) wsService.connect()
    else wsService.disconnect()
    return () => wsService.disconnect()
  }, [session, user?.id])

  async function signedIn(next:User, kotak:boolean, notice=''){
    clearLegacyAuthToken()
    setUser(next)
    setLoginMessage('')
    setError(notice)
    restored.current = true
    useMarketStore.setState({quotes:{}, signals:[], riskAlerts:[]})
    setTradingMode(kotak ? 'LIVE' : 'PAPER')
    await refresh()
    setSession(true)
    await router.replace('/trading/')
  }

  async function logout(){
    try {
      await api('/auth/logout', 'POST')
    } catch(e) {
      setError(failure(e))
      return
    }
    clearLegacyAuthToken()
    setSession(false)
    setUser(null)
    setStatus(null)
    setTradingMode('PAPER')
    setError('')
    restored.current = false
    useMarketStore.setState({quotes:{}, signals:[], riskAlerts:[]})
    wsService.disconnect()
    await router.replace('/login/')
  }

  const isLogin = router.pathname === '/login'
  useEffect(() => {
    if (session === true && isLogin) void router.replace('/trading/')
  }, [session, isLogin, router])

  const brokerUser = user?.email.endsWith('@broker.invalid')
  const name = user?.display_name || 'Your workspace'
  const initials = brokerUser ? 'KN' : name.trim().split(/\s+/).map(n => n[0]).join('').slice(0, 2).toUpperCase()

  return <Terminal.Provider value={{status, refresh, user}}>
    <Head>
      <title>{session === true ? 'NeoDesk · Indian markets' : 'Sign in · NeoDesk'}</title>
      <meta name="description" content="Connect your Kotak Neo portfolio, explore Indian markets and manage your trades."/>
    </Head>
    {session !== true ? (
      <LoginScreen onSignedIn={signedIn} checking={session === null} message={loginMessage}/>
    ) : (
      <div className={`app-shell${rail ? ' sidebar-collapsed' : ''}`}>
        <aside className="sidebar" id="desktop-sidebar">
          <Link className="brand" href="/">
            <span className="sidebar-brand-full">NeoDesk</span><span className="sidebar-brand-short" aria-hidden="true">N</span>
          </Link>
          <button type="button" className="sidebar-collapse" aria-controls="desktop-sidebar" aria-expanded={!rail} aria-label={rail ? 'Expand sidebar' : 'Collapse sidebar'} onClick={toggleRail}>
            {rail ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
            <span>{rail ? 'Expand' : 'Collapse'}</span>
          </button>
          <WorkspaceNav pathname={router.pathname}/>
          <div className="sidebar-bottom">
            <div className="account-avatar">{initials}</div>
            <div className="sidebar-account-copy">
              <b>{name}</b>
              <small>{brokerUser ? 'Kotak Neo account' : user?.email}</small>
            </div>
            <button className="icon-button" aria-label="Sign out" title="Sign out" onClick={logout}>
              <LogOut size={16}/>
            </button>
          </div>
        </aside>
        <dialog
          ref={menu}
          id="workspace-menu"
          className="workspace-menu"
          aria-labelledby="workspace-menu-title"
          onClose={() => { setMenuOpen(false); menuButton.current?.focus() }}
          onClick={event => { if (event.target === event.currentTarget) event.currentTarget.close() }}
        >
          <div className="workspace-menu-body">
            <div className="workspace-menu-heading">
              <h2 id="workspace-menu-title">NeoDesk</h2>
              <button type="button" autoFocus onClick={() => menu.current?.close()}>Close</button>
            </div>
            <WorkspaceNav pathname={router.pathname} onNavigate={() => menu.current?.close()}/>
            <button type="button" onClick={() => { menu.current?.close(); void logout() }}>Sign out</button>
          </div>
        </dialog>
        <div className="workspace">
          <header className={`topbar ${tradingMode === 'LIVE' ? 'live-mode' : ''}`}>
            <button type="button" className="workspace-menu-toggle" ref={menuButton} aria-controls="workspace-menu" aria-expanded={menuOpen} onClick={() => {
              menu.current?.showModal()
              setMenuOpen(true)
            }}>Menu</button>
            <div className="topbar-status">
              <span className={`dot ${status?.market_data_source === 'kotak' ? 'green' : 'amber'}`}/>
              {status?.market_data_source === 'kotak' ? (status.market_error ? 'Kotak · quotes unavailable' : 'Kotak · connected') : 'Paper workspace'}
            </div>
            <div className="topbar-actions">
              {mounted && (
                <button className="icon-button" aria-label="Toggle Theme" onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')} style={{ color: 'var(--muted)' }}>
                  {theme === 'dark' ? <Sun size={18} /> : <Moon size={18} />}
                </button>
              )}
              {tradingMode === 'LIVE' && (
                <button className="danger" onClick={toggleOrders} disabled={stopBusy}>
                  {stopBusy ? 'Updating…' : status?.orders_stopped ? 'Resume orders' : 'Stop orders'}
                </button>
              )}
              <div className="mode-pills">
                <button onClick={() => setTradingMode('PAPER')} aria-pressed={tradingMode === 'PAPER'} className={tradingMode === 'PAPER' ? 'selected' : ''}>Paper</button>
                <button onClick={() => setTradingMode('LIVE')} aria-pressed={tradingMode === 'LIVE'} className={`live-btn ${tradingMode === 'LIVE' ? 'selected' : ''}`}>Kotak account</button>
              </div>
            </div>
          </header>
          <div className="ticker-bar"><IndexTickerStrip /></div>
          <main className="page-content" key={user?.id}>
            {error && <p className="error" role="alert">{error}</p>}
            {status?.market_data_source === 'demo' && (
              <div className="demo-banner">
                Demo prices are synthetic. <button onClick={() => { setSession(false); setLoginMessage('Sign in with Kotak to connect your real portfolio.') }}>Connect Kotak Neo</button>
              </div>
            )}
            {tradingMode === 'LIVE' && (
              <div className="demo-banner live-notice">
                <strong>Live trading</strong> · Real money at risk
              </div>
            )}
            {children}
          </main>
          <footer>
            NeoDesk · NSE and BSE · Times shown in IST
          </footer>
        </div>
        <OrderDrawer />
      </div>
    )}
  </Terminal.Provider>
}

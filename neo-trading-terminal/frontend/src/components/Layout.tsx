import Head from 'next/head'
import Link from 'next/link'
import { flushSync } from 'react-dom'
import { useRouter } from 'next/router'
import { createContext, ReactNode, useContext, useEffect, useRef, useState } from 'react'
import { Target, Activity, BarChart3, FlaskConical, Link2, LogOut, Wallet, MessageCircle, Menu, Settings,
  LayoutDashboard, Layers3, CircleStop, CirclePlay, Landmark, NotebookPen } from 'lucide-react'
import { api, failure, clearLegacyAuthToken, Status, User } from '@/lib/api'
import { useMarketStore } from '@/stores/marketStore'
import ThemeToggle from '@/components/ThemeToggle'
import LoginScreen from '@/components/LoginScreen'
import { Wordmark } from '@/components/PublicLink'
import { transitionBetweenViews } from '@/lib/viewTransition'
import { wsService } from '@/services/ws'
import IndexTickerStrip from '@/components/IndexTickerStrip'
import OrderDrawer from '@/components/OrderDrawer'

const Terminal = createContext<{status:Status|null;refresh:()=>Promise<void>;user:User|null}>({status:null,refresh:async()=>{},user:null})
export const useTerminal = () => useContext(Terminal)

const routes = [
  ['/dashboard/', 'Overview', LayoutDashboard],
  ['/stocks/', 'Stocks', BarChart3],
  ['/indices/', 'Indices & F&O', Activity],
  ['/options/', 'Option chain', Layers3],
  ['/opportunities/', 'Opportunities', Target],
  ['/strategies/', 'Strategy lab', FlaskConical],
  ['/options-chat/', 'AI chat', MessageCircle],
  ['/trading/', 'Portfolio', Wallet],
  ['/connections/', 'Connections', Link2],
  ['/settings/', 'Settings', Settings]
] as const
const routeGroups = [
  { label: 'Markets', links: routes.slice(0, 4) },
  { label: 'Strategies', links: routes.slice(4, 6) },
  { label: 'AI', links: routes.slice(6, 7) },
  { label: 'Account', links: routes.slice(7) },
]

function WorkspaceNav({ onNavigate }: { onNavigate?: () => void }) {
  const router = useRouter()
  const { pathname } = router
  return <nav aria-label="Workspace">
    {routeGroups.map(({ label, links }) => <div className="workspace-nav-group" key={label}>
      <p>{label}</p>
      {links.map(([url, name, Icon]) => {
        const selected = pathname === url || pathname + '/' === url
        return <Link key={url} href={url} className={selected ? 'selected' : ''} aria-current={selected ? 'page' : undefined} onNavigate={event => {
          onNavigate?.()
          if (selected || !CSS.supports('selector(:active-view-transition-type(workspace-navigation))')) return
          event.preventDefault()
          void transitionBetweenViews(async () => { await router.push(url) }, 'workspace-navigation')
        }}>
          <Icon size={18} strokeWidth={1.9} aria-hidden="true"/>{name}
        </Link>
      })}
    </div>)}
  </nav>
}

export default function Layout({children}:{children:ReactNode}){
  const router = useRouter()
  const landing = router.pathname === '/'
  const isLogin = router.pathname === '/login'
  const signup = router.pathname === '/signup'
  const isAccountPage = isLogin || signup
  const { tradingMode, setTradingMode } = useMarketStore()
  const [session, setSession] = useState<boolean|null>(null)
  const [user, setUser] = useState<User|null>(null)
  const [status, setStatus] = useState<Status|null>(null)
  const [error, setError] = useState('')
  const [loginMessage, setLoginMessage] = useState('')
  const restored = useRef(false)
  const signingIn = useRef(false)
  const sessionVersion = useRef(0)
  const [stopBusy, setStopBusy] = useState(false)
  const menu = useRef<HTMLDialogElement>(null)
  const menuButton = useRef<HTMLButtonElement>(null)
  const [menuOpen, setMenuOpen] = useState(false)

  useEffect(() => {
    const desktop = window.matchMedia('(min-width: 768px)')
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
      const version = sessionVersion.current
      const current = () => active && version === sessionVersion.current
      try {
        const s = await api<{authenticated:boolean;user?:User}>('/session')
        if (!current()) return
        if (!s.authenticated || !s.user) {
          setSession(false)
          setUser(null)
          return
        }
        const next = await api<Status>('/status').catch(() => null)
        if (!current()) return
        if (s.user.email.endsWith('@broker.invalid') && next && !next.broker_authenticated) {
          setSession(false)
          setLoginMessage('Your Kotak session has expired. Sign in to reconnect your portfolio.')
          return
        }
        setUser(s.user)
        if (next) setStatus(next)
        setLoginMessage('')
        setSession(true)
        if (!restored.current) {
          setTradingMode(s.user.email.endsWith('@broker.invalid') ? 'LIVE' : 'PAPER')
          restored.current = true
        }
      } catch (e) {
        if (current()) {
          setSession(previous => previous ?? false)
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
    sessionVersion.current++
    clearLegacyAuthToken()
    setUser(next)
    setLoginMessage('')
    setError(notice)
    restored.current = true
    useMarketStore.setState({quotes:{}, signals:[], riskAlerts:[]})
    setTradingMode(kotak ? 'LIVE' : 'PAPER')
    signingIn.current = true
    try {
      await transitionBetweenViews(async () => {
        flushSync(() => setSession(true))
        await router.replace(kotak ? '/trading/' : '/dashboard/')
      })
    } finally {
      signingIn.current = false
    }
    void refresh()
  }

  async function logout(){
    try {
      await api('/auth/logout', 'POST')
    } catch(e) {
      setError(failure(e))
      return
    }
    sessionVersion.current++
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

  useEffect(() => {
    if (!router.isReady || landing || signingIn.current) return
    if (session === true && isAccountPage) {
      void router.replace(user?.email.endsWith('@broker.invalid') ? '/trading/' : '/dashboard/')
    } else if (isLogin && router.query.mode === 'signup') {
      void router.replace('/signup/')
    } else if (session === false && !isAccountPage) {
      void router.replace('/login/')
    }
  }, [session, landing, isAccountPage, isLogin, router, user])

  const brokerUser = user?.email.endsWith('@broker.invalid')
  const name = user?.display_name || 'Your workspace'
  const initials = brokerUser ? 'KN' : name.trim().split(/\s+/).map(n => n[0]).join('').slice(0, 2).toUpperCase()

  return <Terminal.Provider value={{status, refresh, user}}>
    <Head>
      <title>{signup ? 'Create a practice account · NeoDesk' : isLogin ? 'Sign in · NeoDesk' : 'NeoDesk · Indian markets'}</title>
      <meta name="description" content="Connect your Kotak Neo portfolio, explore Indian markets and manage your trades."/>
    </Head>
    {landing ? children : isAccountPage ? (
      <LoginScreen key={signup ? 'signup' : 'signin'} signup={signup} onSignedIn={signedIn} message={loginMessage}/>
    ) : session !== true ? (
      <main className="workspace-loading" role="status">Opening your workspace…</main>
    ) : (
      <div className="app-shell">
        <aside className="sidebar">
          <Link className="brand workspace-brand" href="/">
            <Wordmark/>
          </Link>
          <WorkspaceNav />
          <div className="sidebar-bottom">
            <div className="account-avatar">{initials}</div>
            <div>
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
            <WorkspaceNav onNavigate={() => menu.current?.close()}/>
            <button type="button" onClick={() => { menu.current?.close(); void logout() }}>Sign out</button>
          </div>
        </dialog>
        <div className="workspace">
          <header className="topbar">
            <button type="button" className="workspace-menu-toggle" ref={menuButton} aria-label="Workspace menu" aria-controls="workspace-menu" aria-expanded={menuOpen} onClick={() => {
              menu.current?.showModal()
              setMenuOpen(true)
            }}>
              <Menu size={17} aria-hidden="true"/>
              <span className="workspace-brand"><Wordmark/></span>
            </button>
            <div className="topbar-status">
              <span className={`dot ${status?.market_data_source === 'kotak' ? 'green' : 'amber'}`}/>
              {status?.market_data_source === 'kotak'
                ? (status.market_error ? 'Quotes unavailable' : 'Kotak connected')
                : tradingMode === 'LIVE' ? 'Kotak offline' : 'Paper workspace'}
              <span className="top-separator">/</span>
              <span className="muted">NSE & BSE</span>
            </div>
            <div className="topbar-actions">
              <ThemeToggle/>
              <div className="account-switch" role="group" aria-label="Trading account">
                <button type="button" onClick={() => setTradingMode('PAPER')} aria-pressed={tradingMode === 'PAPER'}>
                  <NotebookPen size={15} aria-hidden="true"/> Paper
                </button>
                <button type="button" onClick={() => setTradingMode('LIVE')} aria-pressed={tradingMode === 'LIVE'}>
                  <Landmark size={15} aria-hidden="true"/> Kotak <span>Live</span>
                </button>
              </div>
              {tradingMode === 'LIVE' && (
                <button type="button" className="order-switch" onClick={toggleOrders} disabled={stopBusy}
                  data-stopped={Boolean(status?.orders_stopped)} aria-busy={stopBusy}>
                  {status?.orders_stopped ? <CirclePlay size={16} aria-hidden="true"/> : <CircleStop size={16} aria-hidden="true"/>}
                  {stopBusy ? 'Updating…' : status?.orders_stopped ? 'Resume orders' : 'Stop orders'}
                </button>
              )}
            </div>
          </header>
          <div className="ticker-bar"><IndexTickerStrip /></div>
          <main className="page-content" id="workspace-content" key={user?.id}>
            {error && <p className="error" role="alert">{error}</p>}
            {status?.market_data_source === 'demo' && (
              <div className="demo-banner">
                Demo prices are synthetic. <Link href="/connections/">Connect Kotak Neo</Link>
              </div>
            )}
            <div className="workspace-page" key={router.pathname}>{children}</div>
          </main>
          <footer>
            NeoDesk / Personal trading workspace <span>Exchange data: Kotak Neo · Times shown in IST</span>
          </footer>
        </div>
        <OrderDrawer />
      </div>
    )}
  </Terminal.Provider>
}

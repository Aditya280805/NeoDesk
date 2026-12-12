import { useEffect, useRef, useState } from 'react'
import { api, failure } from '@/lib/api'

const endpoint = '/options-agent/chat-sessions'
type Session = { id: string; title: string; updated_at: string; scopes: string | null }
export type SavedTurn = { id: number; question: string; scope: string; agent_id?: string; answer: string; citations: Record<string, unknown> }
export type SavedSession = Session & {
  turns: SavedTurn[]
  specialist_threads: Partial<Record<'portfolio' | 'risk' | 'chain', string>>
}

function historyGroup(iso: string) {
  const date = new Date(iso)
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  if (date >= today) return 'Today'
  today.setDate(today.getDate() - 1)
  if (date >= today) return 'Yesterday'
  today.setDate(today.getDate() - 6)
  return date >= today ? 'Previous 7 days' : 'Earlier'
}

export default function HistoryRail({ active, disabled, onOpen, onNew }: {
  active: string | null
  disabled: boolean
  onOpen: (id: string) => Promise<void>
  onNew: () => void
}) {
  const [query, setQuery] = useState('')
  const [sessions, setSessions] = useState<Session[]>([])
  const [error, setError] = useState('')
  const [editing, setEditing] = useState<Session | null>(null)
  const [deleting, setDeleting] = useState<Session | null>(null)
  const [pending, setPending] = useState(false)
  const [generation, refresh] = useState(0)
  const drawer = useRef<HTMLDialogElement>(null)
  const drawerButton = useRef<HTMLButtonElement>(null)
  const [wide, setWide] = useState(false)

  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return
    const media = window.matchMedia('(min-width: 1280px)')
    const sync = () => {
      if (media.matches) drawer.current?.close()
      setWide(media.matches)
    }
    sync()
    media.addEventListener('change', sync)
    return () => media.removeEventListener('change', sync)
  }, [])

  useEffect(() => {
    let alive = true
    const timer = window.setTimeout(() => {
      api<Session[]>(`${endpoint}?q=${encodeURIComponent(query)}`)
        .then(result => { if (alive && Array.isArray(result)) setSessions(result) })
        .catch(cause => { if (alive) setError(failure(cause)) })
    }, 250)
    return () => { alive = false; window.clearTimeout(timer) }
  }, [query, active, disabled, generation])

  async function mutate(path: string, method: string, body?: unknown) {
    setPending(true)
    setError('')
    try {
      await api(path, method, body)
      if (method === 'DELETE' && deleting?.id === active) onNew()
      setEditing(null)
      setDeleting(null)
      refresh(value => value + 1)
    } catch (cause) {
      setError(failure(cause))
    } finally {
      setPending(false)
    }
  }

  const groups = ['Today', 'Yesterday', 'Previous 7 days', 'Earlier']
  const list = <div className="chat-history-body">
      <button type="button" onClick={() => { onNew(); drawer.current?.close() }} disabled={disabled || pending}>New chat</button>
      <input type="search" aria-label="Search chats" placeholder="Search chats" maxLength={200} value={query} onChange={event => setQuery(event.target.value)} />
      {error && <p role="alert">{error}</p>}
      {!sessions.length && !error && <p>{query ? 'No matching chats.' : 'Your saved chats will appear here.'}</p>}
      {groups.map(group => {
        const rows = sessions.filter(session => historyGroup(session.updated_at) === group)
        return rows.length > 0 && <section key={group}>
          <h3>{group}</h3>
          {rows.map(session => <div className="chat-history-row" key={session.id}>
            {editing?.id === session.id ? <form onSubmit={event => {
              event.preventDefault()
              if (editing.title.trim()) void mutate(`${endpoint}/${session.id}`, 'PATCH', { title: editing.title })
            }}>
              <input aria-label="Chat title" maxLength={80} value={editing.title} onChange={event => setEditing({ ...editing, title: event.target.value })} />
              <button type="submit" disabled={pending}>Save</button>
              <button type="button" onClick={() => setEditing(null)} disabled={pending}>Cancel</button>
            </form> : <>
              <button type="button" className="chat-history-title" aria-current={active === session.id ? 'true' : undefined} disabled={disabled || pending} onClick={() => {
                void onOpen(session.id)
                drawer.current?.close()
              }}>
                {session.title}
              </button>
              {deleting?.id === session.id ? <div className="chat-history-actions">
                <button type="button" disabled={pending} onClick={() => void mutate(`${endpoint}/${session.id}`, 'DELETE')}>Delete chat</button>
                <button type="button" disabled={pending} onClick={() => setDeleting(null)}>Cancel</button>
              </div> : <div className="chat-history-actions">
                <button type="button" disabled={disabled || pending} onClick={() => setEditing(session)}>Rename</button>
                <button type="button" disabled={disabled || pending} onClick={() => setDeleting(session)}>Delete</button>
              </div>}
            </>}
          </div>)}
        </section>
      })}
    </div>
  return wide
    ? <aside className="panel chat-history" aria-labelledby="history-rail-title">
        <h2 id="history-rail-title">Chat history</h2>
        {list}
      </aside>
    : <div className="chat-history">
        <button ref={drawerButton} type="button" aria-haspopup="dialog" onClick={() => drawer.current?.showModal()}>History</button>
        <dialog ref={drawer} className="chat-history-drawer" aria-labelledby="history-drawer-title"
          onClose={() => drawerButton.current?.focus()}
          onKeyDown={event => {
            if (event.key === 'Escape') {
              event.preventDefault()
              drawer.current?.close()
            }
          }}>
          <header>
            <h2 id="history-drawer-title">Chat history</h2>
            <button type="button" autoFocus onClick={() => drawer.current?.close()}>Close</button>
          </header>
          {list}
        </dialog>
      </div>
}

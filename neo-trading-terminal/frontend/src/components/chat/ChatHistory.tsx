import { useState } from 'react'
import { Plus, Search, Trash2, X } from 'lucide-react'
import { groupSessions, topicLabel, type ChatSessionSummary } from '@/lib/chatSessions'

type Props = {
  sessions: ChatSessionSummary[] | null
  activeId: string | null
  busy: boolean
  error: string
  onOpen: (id: string) => void
  onNew: () => void
  onClose: () => void
  onDelete: (id: string) => void
}

export default function ChatHistory({ sessions, activeId, busy, error, onOpen, onNew, onClose, onDelete }: Props) {
  const [query, setQuery] = useState('')
  const [confirming, setConfirming] = useState<string | null>(null)
  const [now] = useState(() => Date.now())
  const groups = groupSessions(sessions ?? [], now, query)

  return (
    <aside className="chat-history" aria-label="Chat history">
      <div className="chat-history-heading">
        <h2>Chat history</h2>
        <button type="button" aria-label="Close history" onClick={onClose}><X size={18}/></button>
      </div>
      <button type="button" className="chat-history-new" disabled={busy} onClick={onNew}><Plus size={16}/>New chat</button>
      <div className="chat-history-search">
        <Search size={16} aria-hidden="true"/>
        <input type="search" value={query} placeholder="Search chats" aria-label="Search chats"
          onChange={e => setQuery(e.target.value)} />
      </div>
      <nav className="chat-history-list">
        {error && <p className="chat-history-empty">{error}</p>}
        {!error && sessions === null && <p className="chat-history-empty">Loading chats…</p>}
        {!error && sessions !== null && !groups.length && (
          <p className="chat-history-empty">{query ? 'No chats match.' : 'Your chats will appear here.'}</p>
        )}
        {groups.map(group => (
          <section key={group.label}>
            <h3>{group.label}</h3>
            <ul>
              {group.sessions.map(s => (
                <li key={s.id} className={s.id === activeId ? 'active' : undefined}>
                  {confirming === s.id ? (
                    <div className="chat-history-confirm">
                      <span>Delete this chat?</span>
                      <button type="button" onClick={() => { setConfirming(null); onDelete(s.id) }}>Delete</button>
                      <button type="button" onClick={() => setConfirming(null)}>Keep</button>
                    </div>
                  ) : <>
                    <button type="button" className="chat-history-item" disabled={busy} onClick={() => onOpen(s.id)} title={s.title}>
                      <span className="chat-history-title">{s.title}</span>
                      <span className="chat-history-topics">{s.scopes.filter(t => t !== 'clarify').map(topicLabel).join(' · ') || 'Chat'}</span>
                    </button>
                    <button type="button" className="chat-history-delete" aria-label={`Delete chat: ${s.title}`} disabled={busy} onClick={() => setConfirming(s.id)}><Trash2 size={15}/></button>
                  </>}
                </li>
              ))}
            </ul>
          </section>
        ))}
      </nav>
    </aside>
  )
}

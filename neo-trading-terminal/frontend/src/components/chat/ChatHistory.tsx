import { useState } from 'react'
import { groupSessions, topicLabel, type ChatSessionSummary } from '@/lib/chatSessions'

type Props = {
  sessions: ChatSessionSummary[] | null
  activeId: string | null
  busy: boolean
  error: string
  onOpen: (id: string) => void
  onNew: () => void
  onDelete: (id: string) => void
}

export default function ChatHistory({ sessions, activeId, busy, error, onOpen, onNew, onDelete }: Props) {
  const [query, setQuery] = useState('')
  const [confirming, setConfirming] = useState<string | null>(null)
  const [now] = useState(() => Date.now())
  const groups = groupSessions(sessions ?? [], now, query)

  return (
    <aside className="chat-history" aria-label="Chat history">
      <button type="button" className="chat-history-new primary" disabled={busy} onClick={onNew}>+ New chat</button>
      <input
        className="chat-history-search"
        type="search"
        value={query}
        placeholder="Search chats"
        aria-label="Search chats"
        onChange={e => setQuery(e.target.value)}
      />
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
                    <button type="button" className="chat-history-delete" aria-label={`Delete chat: ${s.title}`} disabled={busy} onClick={() => setConfirming(s.id)}>×</button>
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

"""Saved chat sessions for the unified AI chat.

One session is what the user sees as one chat in the history panel. It can span several
specialists, so it remembers each specialist's own conversation thread to continue in
the right place when the chat is reopened. Rows are scoped to the signed-in user.
"""
import json
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import UUID, uuid4

MAX_PAYLOAD = 1_000_000
SPECIALISTS = ('chain', 'portfolio', 'risk')


def _now():
    return datetime.now(timezone.utc).isoformat()


def _title(message):
    text = ' '.join(message.split())
    return text if len(text) <= 80 else text[:77].rstrip() + '…'


class ChatSessionStore:
    def __init__(self, store):
        self.store = store
        with self._db() as db:
            db.executescript('''
              CREATE TABLE IF NOT EXISTS chat_sessions (
                id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, title TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, state TEXT NOT NULL);
              CREATE INDEX IF NOT EXISTS chat_sessions_owner ON chat_sessions(user_id, updated_at);
              CREATE TABLE IF NOT EXISTS chat_session_turns (
                id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, user_id INTEGER NOT NULL,
                question TEXT NOT NULL, scope TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL);
              CREATE INDEX IF NOT EXISTS chat_session_turns_owner ON chat_session_turns(user_id, session_id, id);
            ''')

    @contextmanager
    def _db(self):
        with self.store.connect() as db:
            db.execute('PRAGMA busy_timeout=1000')
            yield db

    def _owned(self, db, user_id, session_id):
        return db.execute('SELECT * FROM chat_sessions WHERE id=? AND user_id=?',
                          (str(session_id), user_id)).fetchone()

    def record(self, user_id, session_id, message, context, result):
        """Append one answered turn; returns the session id (a new one when needed)."""
        if not isinstance(result, dict) or not isinstance(result.get('answer'), str):
            return str(session_id) if session_id else None
        payload = json.dumps(result, default=str)
        if len(payload) > MAX_PAYLOAD:
            payload = json.dumps({k: result.get(k) for k in ('scope', 'agent_id', 'answer', 'conversation_id')})
        scope = str(result.get('scope') or 'clarify')
        now = _now()
        with self._db() as db:
            row = self._owned(db, user_id, session_id) if session_id else None
            if row is None:
                session_id = str(uuid4())
                state = {'threads': {}, 'previous_topic': None, 'context': context}
                db.execute('INSERT INTO chat_sessions VALUES (?,?,?,?,?,?)',
                           (session_id, user_id, _title(message), now, now, json.dumps(state)))
            else:
                session_id = row['id']
                state = json.loads(row['state'])
            if scope in SPECIALISTS and result.get('conversation_id'):
                state['threads'][scope] = str(result['conversation_id'])
            state['previous_topic'] = scope if scope in ('ranking', 'analytics') else None
            if context:
                state['context'] = context
            db.execute('INSERT INTO chat_session_turns (session_id,user_id,question,scope,payload,created_at) VALUES (?,?,?,?,?,?)',
                       (session_id, user_id, message, scope, payload, now))
            db.execute('UPDATE chat_sessions SET updated_at=?, state=? WHERE id=?', (now, json.dumps(state), session_id))
        return session_id

    def list(self, user_id, limit=100):
        with self._db() as db:
            rows = db.execute('''
              SELECT s.id, s.title, s.created_at, s.updated_at,
                     (SELECT COUNT(*) FROM chat_session_turns t WHERE t.session_id=s.id) AS turns,
                     (SELECT GROUP_CONCAT(DISTINCT t.scope) FROM chat_session_turns t WHERE t.session_id=s.id) AS scopes
              FROM chat_sessions s WHERE s.user_id=? ORDER BY s.updated_at DESC LIMIT ?''', (user_id, limit)).fetchall()
        return [{'id': r['id'], 'title': r['title'], 'created_at': r['created_at'], 'updated_at': r['updated_at'],
                 'turns': r['turns'], 'scopes': sorted(set((r['scopes'] or '').split(',')) - {''})} for r in rows]

    def get(self, user_id, session_id):
        with self._db() as db:
            row = self._owned(db, user_id, session_id)
            if row is None:
                return None
            turns = db.execute('SELECT question, scope, payload, created_at FROM chat_session_turns WHERE session_id=? AND user_id=? ORDER BY id',
                               (row['id'], user_id)).fetchall()
        return {'id': row['id'], 'title': row['title'], 'updated_at': row['updated_at'], 'state': json.loads(row['state']),
                'turns': [{'question': t['question'], 'scope': t['scope'], 'created_at': t['created_at'],
                           'reply': json.loads(t['payload'])} for t in turns]}

    def rename(self, user_id, session_id, title):
        with self._db() as db:
            return db.execute('UPDATE chat_sessions SET title=? WHERE id=? AND user_id=?',
                              (_title(title), str(session_id), user_id)).rowcount > 0

    def delete(self, user_id, session_id):
        with self._db() as db:
            if self._owned(db, user_id, session_id) is None:
                return False
            db.execute('DELETE FROM chat_session_turns WHERE session_id=? AND user_id=?', (str(session_id), user_id))
            db.execute('DELETE FROM chat_sessions WHERE id=? AND user_id=?', (str(session_id), user_id))
            return True


def parse_session_id(value):
    try:
        return str(UUID(str(value))) if value else None
    except ValueError:
        return None

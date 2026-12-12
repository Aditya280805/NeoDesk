"""Persist owner-scoped workspace transcripts above specialist conversations."""
import json
from uuid import uuid4

from .store import now

SCHEMA = '''
CREATE TABLE IF NOT EXISTS chat_sessions (
    id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, title TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT);
CREATE INDEX IF NOT EXISTS chat_sessions_owner ON chat_sessions(user_id, deleted_at, updated_at);
CREATE TABLE IF NOT EXISTS chat_session_turns (
    id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, user_id INTEGER NOT NULL,
    question TEXT NOT NULL, scope TEXT NOT NULL, agent_id TEXT, answer TEXT NOT NULL,
    citations TEXT NOT NULL, specialist_conversation_id TEXT, run_id TEXT, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS chat_session_turns_owner ON chat_session_turns(user_id, session_id, id);
'''

EVIDENCE_FIELDS = (
    'evidence_ids', 'report_ids', 'risk_report_ids', 'snapshot_id', 'evidence_id',
    'report_id', 'risk_report_id', 'draft', 'resolution', 'market_context',
)
SPECIALISTS = {'chain', 'portfolio', 'risk'}


class SessionNotFound(Exception):
    pass


def title_from(question):
    title = ' '.join(question.split())
    if len(title) > 60:
        clipped = title[:61].rsplit(' ', 1)[0] if ' ' in title[:61] else title[:60]
        title = clipped[:60]
    return title or 'New chat'


class ChatSessionStore:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.executescript(SCHEMA)

    def exists(self, user_id, session_id):
        with self.store.connect() as db:
            return db.execute(
                'SELECT 1 FROM chat_sessions WHERE user_id=? AND id=? AND deleted_at IS NULL',
                (user_id, str(session_id)),
            ).fetchone() is not None

    def append(self, user_id, session_id, question, reply):
        stamp = now()
        citations = {key: reply[key] for key in EVIDENCE_FIELDS if key in reply}
        with self.store.connect() as db:
            if session_id is None:
                session_id = str(uuid4())
                db.execute(
                    'INSERT INTO chat_sessions(id, user_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)',
                    (session_id, user_id, title_from(question), stamp, stamp),
                )
            else:
                session_id = str(session_id)
                saved = db.execute(
                    'UPDATE chat_sessions SET updated_at=? WHERE user_id=? AND id=? AND deleted_at IS NULL',
                    (stamp, user_id, session_id),
                )
                if saved.rowcount != 1:
                    raise SessionNotFound
            db.execute(
                '''INSERT INTO chat_session_turns
                   (session_id, user_id, question, scope, agent_id, answer, citations,
                    specialist_conversation_id, run_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (session_id, user_id, question, reply['scope'], reply.get('agent_id'), reply['answer'],
                 json.dumps(citations, default=str),
                 str(reply['conversation_id']) if reply.get('conversation_id') else None,
                 str(reply.get('run_id') or reply.get('parent_run_id') or '') or None, stamp),
            )
        return session_id

    def list(self, user_id, *, limit=50, before=None, query=None):
        conditions = ['s.user_id=?', 's.deleted_at IS NULL']
        args = [user_id]
        if before:
            conditions.append('s.updated_at < ?')
            args.append(before)
        if query:
            pattern = '%' + query.replace('!', '!!').replace('%', '!%').replace('_', '!_') + '%'
            conditions.append("""(s.title LIKE ? ESCAPE '!' OR EXISTS (
                SELECT 1 FROM chat_session_turns t WHERE t.user_id=s.user_id AND t.session_id=s.id
                AND t.question LIKE ? ESCAPE '!'))""")
            args.extend((pattern, pattern))
        with self.store.connect() as db:
            return [dict(row) for row in db.execute(
                '''SELECT s.id, s.title, s.created_at, s.updated_at,
                   (SELECT group_concat(DISTINCT t.scope) FROM chat_session_turns t
                    WHERE t.user_id=s.user_id AND t.session_id=s.id) AS scopes
                   FROM chat_sessions s WHERE ''' + ' AND '.join(conditions) +
                ' ORDER BY s.updated_at DESC, s.id DESC LIMIT ?',
                (*args, limit),
            )]

    def get(self, user_id, session_id):
        with self.store.connect() as db:
            session = db.execute(
                'SELECT id, title, created_at, updated_at FROM chat_sessions WHERE user_id=? AND id=? AND deleted_at IS NULL',
                (user_id, str(session_id)),
            ).fetchone()
            if session is None:
                return None
            turns = [dict(row) for row in db.execute(
                '''SELECT t.id, t.question, t.scope, t.agent_id, t.answer, t.citations,
                          t.specialist_conversation_id, t.run_id, t.created_at
                   FROM chat_session_turns t JOIN chat_sessions s
                   ON t.session_id=s.id AND t.user_id=s.user_id
                   WHERE t.user_id=? AND t.session_id=? AND s.deleted_at IS NULL ORDER BY t.id''',
                (user_id, str(session_id)),
            )]
        threads = {}
        for turn in turns:
            turn['citations'] = json.loads(turn['citations'])
            if turn['scope'] in SPECIALISTS and turn['specialist_conversation_id']:
                threads[turn['scope']] = turn['specialist_conversation_id']
        return {**dict(session), 'turns': turns, 'specialist_threads': threads}

    def rename(self, user_id, session_id, title):
        with self.store.connect() as db:
            return db.execute(
                'UPDATE chat_sessions SET title=? WHERE user_id=? AND id=? AND deleted_at IS NULL',
                (title, user_id, str(session_id)),
            ).rowcount == 1

    def soft_delete(self, user_id, session_id):
        with self.store.connect() as db:
            return db.execute(
                'UPDATE chat_sessions SET deleted_at=? WHERE user_id=? AND id=? AND deleted_at IS NULL',
                (now(), user_id, str(session_id)),
            ).rowcount == 1

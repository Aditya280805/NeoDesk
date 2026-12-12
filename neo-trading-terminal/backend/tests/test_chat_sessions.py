from app.terminal.chat_sessions import ChatSessionStore
from app.terminal.store import Store


def test_history_is_owner_scoped_and_restores_specialist_threads(tmp_path):
    history = ChatSessionStore(Store(tmp_path / 'neodesk.sqlite', 0))
    session = history.append(7, None, 'Review my holdings', {
        'scope': 'portfolio', 'answer': 'Current positions', 'conversation_id': 'portfolio-thread',
    })
    history.append(7, session, 'Check expiry exposure', {
        'scope': 'risk', 'answer': 'No expiry breaches.', 'conversation_id': 'risk-thread',
    })
    assert history.get(8, session) is None
    assert not history.rename(8, session, 'Other title')
    assert not history.soft_delete(8, session)
    assert history.list(7, query='expiry')[0]['id'] == session
    assert history.get(7, session)['specialist_threads'] == {
        'portfolio': 'portfolio-thread', 'risk': 'risk-thread',
    }
    assert history.rename(7, session, 'Portfolio review')
    assert history.list(7)[0]['title'] == 'Portfolio review'
    assert history.soft_delete(7, session)
    assert history.get(7, session) is None
    assert history.list(7) == []


def test_title_does_not_end_with_a_truncated_word(tmp_path):
    history = ChatSessionStore(Store(tmp_path / 'neodesk.sqlite', 0))
    question = 'A detailed summary ' + 'positions ' * 12
    session = history.append(7, None, question, {'scope': 'clarify', 'answer': 'Choose a position.'})
    title = history.get(7, session)['title']
    assert len(title) <= 60
    assert title.endswith('positions')

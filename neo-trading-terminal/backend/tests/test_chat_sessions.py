from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.terminal.answer_text import tidy_answer
from app.terminal.chat_sessions import ChatSessionStore
from app.terminal.store import Store
from app.terminal.routers import options_agent as router_module

EVIDENCE = '69aaa511-a253-4ffa-be91-e35d1e4c0a11'


def test_tidy_removes_ids_and_source_bookkeeping_but_keeps_figures():
    raw = '\n'.join([
        'Based **exclusively** on the provided snapshot evidence:',
        'your portfolio is up **₹302.24** overall.',
        '',
        '### Data',
        f'* **Evidence ID:** `{EVIDENCE}`',
        '* **Data Source:** Kotak (Source: provider_reported)',
        '* **Data Freshness**: Recorded at 2026-12-12T08:31:14Z (Cache age: 0s)',
        f'| **Evidence ID** | `{EVIDENCE}` |',
        f'The holdings value is ₹56,802.20 (evidence {EVIDENCE}).',
        'Prices last updated 2026-12-12T08:31:14Z.',
    ])
    out = tidy_answer(raw)
    assert EVIDENCE not in out and 'Evidence ID' not in out and 'Cache age' not in out
    assert 'Data Source' not in out and 'provided snapshot' not in out
    assert out.startswith('Your portfolio is up **₹302.24**')
    assert '₹56,802.20' in out
    assert '12 Dec 2026, 2:01 PM IST' in out
    assert '### Data' in out  # heading kept: its section still has content


def test_tidy_leaves_plain_answers_unchanged():
    text = 'NIFTY looks range-bound.\n\n- Most call OI sits at 26,000.\n- Put/call ratio: 0.92.'
    assert tidy_answer(text) == text


@pytest.fixture
def client(tmp_path: Path, monkeypatch):
    app = FastAPI()
    store = Store(tmp_path / 't.sqlite3', 100000)
    app.state.chat_sessions = ChatSessionStore(store)
    app.state.options_agent = object()
    user = {'id': 1}

    @app.middleware('http')
    async def auth(request: Request, call_next):
        request.state.user = dict(user)
        return await call_next(request)

    app.include_router(router_module.options_agent_router)
    replies = iter([
        {'scope': 'portfolio', 'agent_id': 'portfolio_analysis', 'conversation_id': 'c-port',
         'answer': f'You are up ₹302.\n* Evidence ID: {EVIDENCE}', 'read_only': True},
        {'scope': 'chain', 'agent_id': 'options_trading_analysis', 'conversation_id': 'c-chain',
         'answer': 'NIFTY is calm.', 'read_only': True},
    ])
    monkeypatch.setattr(router_module, 'dispatch_unified', AsyncMock(side_effect=lambda *a: next(replies)))
    c = TestClient(app)
    c.user = user
    return c


def test_answers_are_tidied_saved_and_continue_in_one_session(client):
    first = client.post('/api/options-agent/unified-chat', json={'message': 'Summarize my portfolio', 'workspace_chat': True}).json()
    assert EVIDENCE not in first['answer'] and first['answer'] == 'You are up ₹302.'
    session = first['session_id']
    second = client.post('/api/options-agent/unified-chat', json={
        'message': 'And NIFTY?', 'workspace_chat': True, 'session_id': session,
        'context': {'underlying': 'NIFTY', 'exchange': 'nse_fo', 'expiry': None}}).json()
    assert second['session_id'] == session

    listed = client.get('/api/options-agent/chat-sessions').json()['sessions']
    assert [s['id'] for s in listed] == [session]
    assert listed[0]['title'] == 'Summarize my portfolio' and listed[0]['turns'] == 2
    assert listed[0]['scopes'] == ['chain', 'portfolio']

    saved = client.get(f'/api/options-agent/chat-sessions/{session}').json()
    assert [t['question'] for t in saved['turns']] == ['Summarize my portfolio', 'And NIFTY?']
    assert saved['turns'][0]['reply']['answer'] == 'You are up ₹302.'
    assert saved['state']['threads'] == {'portfolio': 'c-port', 'chain': 'c-chain'}
    assert saved['state']['context']['underlying'] == 'NIFTY'

    assert client.post(f'/api/options-agent/chat-sessions/{session}/rename', json={'title': 'My chat'}).status_code == 200
    assert client.get('/api/options-agent/chat-sessions').json()['sessions'][0]['title'] == 'My chat'


def test_sessions_are_private_to_their_owner(client):
    session = client.post('/api/options-agent/unified-chat', json={'message': 'Hi', 'workspace_chat': True}).json()['session_id']
    client.user['id'] = 2
    assert client.get('/api/options-agent/chat-sessions').json()['sessions'] == []
    assert client.get(f'/api/options-agent/chat-sessions/{session}').status_code == 404
    assert client.delete(f'/api/options-agent/chat-sessions/{session}').status_code == 404
    # A foreign session id starts a fresh chat instead of writing into someone else's.
    reply = client.post('/api/options-agent/unified-chat', json={'message': 'Hi', 'workspace_chat': True, 'session_id': session}).json()
    assert reply['session_id'] != session
    client.user['id'] = 1
    assert client.delete(f'/api/options-agent/chat-sessions/{session}').status_code == 200
    assert client.get(f'/api/options-agent/chat-sessions/{session}').status_code == 404


def test_tidy_drops_sentences_that_only_name_the_data_source():
    text = ('The NIFTY put/call ratio is about 1.23.\n\n'
            'The data comes from the NSE Fyers exchange and covers options expiring on 15 Dec. Put OI peaks at 25,000.')
    out = tidy_answer(text)
    assert 'Fyers' not in out and 'data comes from' not in out
    assert out.endswith('Put OI peaks at 25,000.')
    assert 'Data is unavailable for INFY.' in tidy_answer('Data is unavailable for INFY.')

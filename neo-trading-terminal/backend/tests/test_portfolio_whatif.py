"""Pre-trade what-if risk: proposed legs on a copy of the snapshot, same deterministic checks."""
from datetime import date
from decimal import Decimal
import pytest
from pydantic import ValidationError
from test_portfolio_risk import NOW, policy, row, snapshot
from app.terminal.portfolio_contracts import PortfolioRow
from app.terminal.portfolio_whatif import ProposedLeg, what_if

KEYED = lambda: snapshot([row('a', '50', symbol='TCS', underlying_key='NSE:TCS', last_price='5'),
                          row('b', '50', symbol='INFY', underlying_key='NSE:INFY', last_price='5')])


def by_code(result):
    return {c['code']: c for c in result['changes']}


def test_buying_more_stock_creates_a_concentration_breach():
    result = what_if(KEYED(), policy(), [dict(kind='stock', side='BUY', symbol='TCS', quantity=10, price='5')], NOW)
    c = by_code(result)['concentration']
    assert c['before']['outcome'] == 'pass' and c['after']['outcome'] == 'breach' and c['change'] == 'new_breach'
    assert c['before']['measured'] == '50' and c['after']['measured'] == '66.66666667'
    assert result['exposure']['symbol_shares'][0]['after_percent'] == '66.67'
    assert '1 new breach(es)' in result['answer'] and 'No order was placed' in result['answer']


def test_new_stock_mirrors_key_style_and_uses_given_price():
    result = what_if(KEYED(), policy(concentration_max_percent='40'), [dict(kind='stock', side='BUY', symbol='HDFCBANK', quantity=1, price='20')], NOW)
    c = by_code(result)['concentration']
    assert c['before']['outcome'] == 'breach' and c['after']['outcome'] == 'breach'
    assert c['change'] == 'better'  # 50% -> 41.67% largest share


def test_short_call_inside_the_expiry_window_is_a_new_expiry_breach():
    leg = dict(kind='call', side='SELL', symbol='TCS', quantity=175, price='12', expiry=date(2026, 10, 30), strike='4000')
    result = what_if(KEYED(), policy(), [leg], NOW)
    e = by_code(result)['expiry']
    assert e['before']['outcome'] == 'pass' and e['change'] == 'new_breach' and e['proposed_rows']
    assert result['exposure']['option_premium'] == '2100'
    far = what_if(KEYED(), policy(), [{**leg, 'expiry': date(2026, 11, 26)}], NOW)
    assert by_code(far)['expiry']['change'] == 'unchanged'


def test_margin_is_never_claimed_and_loss_is_unchanged():
    result = what_if(KEYED(), policy(), [dict(kind='future', side='BUY', symbol='TCS', quantity=175, expiry=date(2026, 11, 26))], NOW)
    assert by_code(result)['margin']['change'] == 'not_modelled' and 'not modelled' in result['answer']
    assert by_code(result)['loss']['change'] == 'unchanged'


def test_live_style_unkeyed_holdings_stay_cannot_assess():
    live = snapshot([PortfolioRow(row_id='1', symbol='TCS', quantity='1', market_value='60', currency='INR', identity_verified=True, contract_type='EQUITY')])
    result = what_if(live, policy(), [dict(kind='stock', side='BUY', symbol='TCS', quantity=1, price='60')], NOW)
    c = by_code(result)['concentration']
    assert c['before']['outcome'] == c['after']['outcome'] == 'cannot_assess' and c['change'] == 'unchanged'
    assert 'cannot assess before or after (unverified underlying)' in result['answer']
    assert result['exposure']['symbol_shares'][0] == dict(symbol='TCS', before_percent='100.00', after_percent='100.00', before_value='60', after_value='120')


def test_overselling_and_missing_prices_are_refused():
    with pytest.raises(ValueError, match='You hold 1 TCS'):
        what_if(KEYED(), policy(), [dict(kind='stock', side='SELL', symbol='TCS', quantity=5)], NOW)
    with pytest.raises(ValueError, match='Give a price'):
        what_if(KEYED(), policy(), [dict(kind='stock', side='BUY', symbol='WIPRO', quantity=5)], NOW)
    with pytest.raises(ValidationError):
        ProposedLeg(kind='call', side='SELL', symbol='TCS', quantity=1)
    with pytest.raises(ValidationError):
        ProposedLeg(kind='stock', side='BUY', symbol='TCS; DROP', quantity=1)


def test_original_snapshot_is_not_modified():
    s = KEYED()
    what_if(s, policy(), [dict(kind='stock', side='BUY', symbol='TCS', quantity=10, price='5')], NOW)
    assert [str(r.quantity) for r in s.sections['holdings'].rows] == ['1', '1']


def fake_agent(snapshot_value):
    import threading
    from types import SimpleNamespace
    from unittest.mock import Mock
    fetch = Mock(return_value=snapshot_value)
    return SimpleNamespace(guard=threading.Lock(), refresh_active=set(), active=set(), deadline_seconds=10,
                           mcp=SimpleNamespace(pending=set(), portfolio_service=SimpleNamespace(fetch=fetch)),
                           risk_store=SimpleNamespace(get_policy=lambda user: policy()), _generation=lambda user, scope: 'gen-1'), fetch


def test_service_reads_live_snapshot_with_session_generation_and_frees_the_slot(monkeypatch):
    import asyncio
    from fastapi import HTTPException
    from app.terminal.options_agent import OptionsAgent
    from app.terminal.portfolio_whatif import WhatIfRequest
    monkeypatch.setattr('app.terminal.portfolio_whatif.evaluate_portfolio_risk',
                        lambda s, p, t, _real=__import__('app.terminal.portfolio_risk', fromlist=['x']).evaluate_portfolio_risk: _real(s, p, NOW))
    agent, fetch = fake_agent(KEYED())
    body = WhatIfRequest(legs=[dict(kind='stock', side='BUY', symbol='TCS', quantity=10, price='5')])
    result = asyncio.run(OptionsAgent.whatif_risk(agent, 7, body))
    assert result['read_only'] is True and by_code(result)['concentration']['change'] == 'new_breach'
    assert fetch.call_args.kwargs['expected_generation'] == 'gen-1' and agent.refresh_active == set()
    oversell = WhatIfRequest(legs=[dict(kind='stock', side='SELL', symbol='TCS', quantity=50)])
    with pytest.raises(HTTPException) as error:
        asyncio.run(OptionsAgent.whatif_risk(agent, 7, oversell))
    assert error.value.status_code == 422 and agent.refresh_active == set()
    agent.refresh_active.add(7)
    with pytest.raises(HTTPException) as busy:
        asyncio.run(OptionsAgent.whatif_risk(agent, 7, body))
    assert busy.value.status_code == 409

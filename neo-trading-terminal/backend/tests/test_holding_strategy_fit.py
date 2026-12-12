import asyncio
import sys
import threading
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

sys.path.insert(0, 'tests')
from test_portfolio_risk import row, snapshot
from test_strategy_drafts import FakeArchive as _FakeArchive


class FakeArchive(_FakeArchive):
    def summary(self):
        return {'first_day': '2025-01-01', 'last_day': '2025-03-31'}
from app.terminal.holding_strategy_fit import FitRequest, eligible_holdings, holding_fit, overlay


def entry(spot, strike, premium, call_id, lot=100):
    return dict(expiry='2025-01-30', decision_at='2025-01-10T15:30:00+05:30', spot_mid=spot, call_strike=strike,
                call_bid=premium, call_contract_id=call_id, lot_size=lot)


def test_overlay_keeps_premium_and_subtracts_upside_given_up():
    dataset = {'rows': [dict(row_type='settlement', contract_id='A', price='95'), dict(row_type='settlement', contract_id='B', price='130')]}
    stats = overlay(dataset, {'entries': [entry('100', '102', '2', 'A'), entry('100', '102', '3', 'B')]}, Decimal('250'))
    assert [c['called_away'] for c in stats['detail']] == [False, True]
    assert stats['detail'][1]['upside_given_up'] == '28.00' and stats['detail'][1]['result_per_share'] == '-25.00'
    assert stats['result_per_share'] == '-23.00' and stats['premium_per_share'] == '5.00'
    assert stats['lots_coverable'] == 2 and stats['result_for_coverable_lots_inr'] == '-4600.00'


def test_only_verified_nse_keyed_holdings_are_eligible():
    s = snapshot([row('a', '1', symbol='ABC', underlying_key='NSE:ABC', quantity='10'),
                  row('b', '1', symbol='ABC', underlying_key='NSE:ABC', quantity='5'),
                  row('c', '1', symbol='X', identity_verified=False, underlying_key='NSE:X'),
                  row('d', '1', symbol='Y', underlying_key='other')])
    rows, excluded = eligible_holdings(s)
    assert rows == [('ABC', Decimal('15'))]
    assert sorted(e['reason'] for e in excluded) == ['unverified_identity', 'unverified_identity']


def test_holding_fit_runs_the_draft_resolver_on_the_archive():
    archive = FakeArchive()
    symbol = archive.symbols()[0]
    s = snapshot([row('a', '1', symbol=symbol, underlying_key=f'NSE:{symbol}', quantity='1000'),
                  row('b', '1', symbol='GONE', underlying_key='NSE:GONE')])
    result = holding_fit(s, archive, {'call_otm_percent': '2'})
    assert result['read_only'] is True and result['confidence'] == 'low'
    assert {'symbol': 'GONE', 'reason': 'not_in_archive'} in result['excluded']
    [h] = result['holdings']
    assert h['symbol'] == symbol and h['cycles'] == 2 and len(h['detail']) == 2 and result['unavailable'] == []


def test_service_requires_archive_and_frees_the_slot():
    from app.terminal.options_agent import OptionsAgent
    fetch = Mock(return_value=snapshot([]))
    agent = SimpleNamespace(guard=threading.Lock(), refresh_active=set(), active=set(), deadline_seconds=10, strategy_archive=None,
                            mcp=SimpleNamespace(pending=set(), portfolio_service=SimpleNamespace(fetch=fetch)), _generation=lambda u, s: 'g')
    with pytest.raises(HTTPException) as missing:
        asyncio.run(OptionsAgent.holding_strategy_fit(agent, 1, FitRequest()))
    assert missing.value.status_code == 503 and not fetch.called
    agent.strategy_archive = FakeArchive()
    result = asyncio.run(OptionsAgent.holding_strategy_fit(agent, 1, FitRequest()))
    assert result['holdings'] == [] and agent.refresh_active == set()
    assert fetch.call_args.kwargs['expected_generation'] == 'g'

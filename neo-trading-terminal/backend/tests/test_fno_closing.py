from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.terminal import fno_closing, fno_ranking_read
from app.terminal.fno_live_rankings import page
from app.terminal.routers.fno_strategies import router
from app.terminal.store import Store

NOW = datetime(2026, 12, 14, 15, tzinfo=UTC)


def option(side, strike, price, **changes):
    return dict({'FinInstrmTp': 'STO', 'TckrSymb': 'TEST', 'TradDt': '2026-12-14',
                 'XpryDt': '2026-12-29', 'UndrlygPric': '100', 'OptnTp': side, 'NewBrdLotQty': '50',
                 'TtlTradgVol': '2', 'StrkPric': str(strike), 'ClsPric': str(price)}, **changes)


def test_closing_comparison_preserves_prices_lots_and_ban_checks(monkeypatch):
    rows = [option('CE', 105, 3), option('PE', 90, 1), option('PE', 95, 2),
            option('PE', 98, 3, NewBrdLotQty='25'), option('PE', 99, 4, TtlTradgVol='0'),
            option('CE', 110, 1, TckrSymb='BLOCKED'), option('CE', 110, 2, XpryDt='2026-12-14')]
    monkeypatch.setattr(fno_closing, 'archive_rows', lambda *a, **kw: rows)
    monkeypatch.setattr(fno_closing, 'fetch_ban_report', lambda *a, **kw: {'banned_symbols': ['BLOCKED']})
    archive = MagicMock(directory=None)
    service = fno_closing.ClosingRankings(archive)
    calls = service.get('covered_call', NOW)
    assert calls['session_date'] == '2026-12-14'
    assert calls['coverage']['blocked'] == 1
    assert service.get('covered_call', NOW, calls['id']) is calls
    assert service.get('covered_call', NOW, since='2026-12-15') is None
    pairs = service.get('collar', NOW)
    assert archive._download.call_count == 1
    assert len(pairs['opportunities']) == 1
    m = pairs['opportunities'][0]['metrics']
    assert (m['put_strike'], m['net_credit'], m['floor_pct'], m['cap_pct']) == ('95', '1', '-4.00', '6.00')
    assert 'call_bid' not in m and 'put_ask' not in m and 'liquidity_score' not in m
    assert page(calls, 0, 10, None, None, 'annualized_yield_pct', False)['total'] == 1
    unverified = fno_closing.closing_runs(b'', NOW.date(), None, NOW, deadline=0)['covered_call']
    assert page(unverified, 0, 10, None, None, 'annualized_yield_pct', False)['total'] == 0


def test_fresh_quotes_take_precedence_over_closes(monkeypatch):
    monkeypatch.setattr(fno_ranking_read, 'connect', MagicMock())
    monkeypatch.setattr(fno_ranking_read, 'list_definitions', lambda db: [{'strategy_key': 'collar'}])
    monkeypatch.setattr(fno_ranking_read.FnoReadService, 'metadata', lambda *a: {'state': 'live'})
    monkeypatch.setattr(fno_ranking_read.fno_live_rankings, 'snapshot', lambda *a: None)
    closing = MagicMock()
    assert fno_ranking_read.query_saved_rankings('fixture', 'collar', closing=closing)['run'] is None
    closing.get.assert_not_called()


def test_strategy_builder_rules_survive_reopen_without_postgres(tmp_path):
    app = FastAPI()
    app.include_router(router)
    app.state.config = SimpleNamespace(database_url=None)
    app.state.store = Store(tmp_path / 'local.sqlite3', 100000)
    owner = 8

    @app.middleware('http')
    async def account(request, call_next):
        request.state.user = {'id': owner}
        return await call_next(request)

    api = TestClient(app)
    path = '/strategies/builder/rules'
    rule = {'name': 'Example', 'legs': [{'instrument': 'ABC', 'side': 'long', 'units': 1}],
            'max_entry_debit': None}
    assert api.get(path).json() == []
    assert api.post(path, json=rule).json() == rule
    rule['legs'][0]['units'] = 2
    assert api.post(path, json=rule).status_code == 200
    app.state.store = Store(tmp_path / 'local.sqlite3', 100000)
    assert api.get(path).json() == [rule]
    owner = 9
    assert api.get(path).json() == []
    app.state.config.fno_dashboard_enabled = False
    assert api.get(path).status_code == 404

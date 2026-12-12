from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.terminal.fno_replay import ArchiveReplay
from app.terminal.routers.fno_strategies import router


class FakeArchive:
    def __init__(self):
        self.closes = {'STK': {date(2026, 1, d): c for d, c in ((1, 100), (2, 104), (5, 110), (6, 108))},
                       'STK:2026-01-29:C105': {date(2026, 1, d): c for d, c in ((1, 2), (2, 3), (5, 7))}}

    def option_expiries(self, symbol):
        return [date(2026, 1, 29)]

    def replay_instruments(self, symbol, expiry):
        return [{'id': symbol, 'kind': 'equity'}, {'id': 'STK:2026-01-29:C105', 'kind': 'call'}]

    def replay_rows(self, ids, start, end):
        if any(id not in self.closes for id in ids):
            raise ValueError('Unknown archive instrument')
        return sorted(({'instrument_id': id, 'sampled_at': d, 'payload': {'bid': c, 'ask': c}}
                       for id in ids for d, c in self.closes[id].items() if start <= d <= end), key=lambda r: r['sampled_at'])

    def adjustment_days(self, symbol):
        return [date(2026, 1, 5)]


def client(archive=FakeArchive()):
    app = FastAPI()
    app.include_router(router, prefix='/api/fno')
    app.state.nse_archive = archive
    @app.middleware('http')
    async def user(request, call_next):
        request.state.user = {'id': 7}
        return await call_next(request)
    return TestClient(app)


def body(legs, start='2026-01-01', end='2026-01-31', **rules):
    return {'rules': {'name': 'r', 'legs': legs, **rules}, 'start': start, 'end': end}


def test_daily_replay_enters_the_close_after_the_signal_and_marks_the_last_shared_close():
    r = client().post('/api/fno/strategies/builder/archive/backtest',
                      json=body([{'instrument': 'STK', 'side': 'long', 'units': 10}, {'instrument': 'STK:2026-01-29:C105', 'side': 'short', 'units': 10}]))
    assert r.status_code == 200, r.text
    j = r.json()
    # Covered call: day 1 signals, day 2 fills at 104*10 - 3*10, day 5 is the last close both legs share.
    assert j['signal_at'] == '2026-01-01' and j['entry'][0] == '2026-01-02' and j['exit_mark'][0] == '2026-01-05'
    assert float(j['gross_pnl_inr']) == (110 - 7) * 10 - (104 - 3) * 10
    assert j['source'] == 'nse_daily_archive' and 'split or bonus on 2026-01-05' in j['warnings'][0]


def test_entry_limit_and_windows_are_enforced():
    r = client().post('/api/fno/strategies/builder/archive/backtest',
                      json=body([{'instrument': 'STK', 'side': 'long', 'units': 10}], start='2026-01-02', max_entry_debit='1050'))
    assert r.json()['signal_at'] == '2026-01-02'  # 1040 is under the limit
    r = client().post('/api/fno/strategies/builder/archive/backtest',
                      json=body([{'instrument': 'STK', 'side': 'long', 'units': 10}], start='2026-01-02', max_entry_debit='1000'))
    assert r.json()['signal_at'] is None and r.json()['entry'] is None  # never at or under 1000 from day 2
    with pytest.raises(ValidationError):
        ArchiveReplay.model_validate(body([{'instrument': 'STK', 'side': 'long', 'units': 1}], start='2020-01-01', end='2026-01-31'))
    with pytest.raises(ValidationError):
        ArchiveReplay.model_validate(body([{'instrument': 'STK:bad', 'side': 'long', 'units': 1}]))
    assert client().post('/api/fno/strategies/builder/archive/backtest',
                         json=body([{'instrument': 'OTHER', 'side': 'long', 'units': 1}])).status_code == 422


def test_instrument_listing_and_missing_archive():
    c = client()
    assert c.get('/api/fno/strategies/builder/archive/instruments', params={'symbol': 'stk'}).json()['expiries'] == ['2026-01-29']
    assert len(c.get('/api/fno/strategies/builder/archive/instruments', params={'symbol': 'STK', 'expiry': '2026-01-29'}).json()['instruments']) == 2
    assert client(None).get('/api/fno/strategies/builder/archive/instruments', params={'symbol': 'STK'}).status_code == 503

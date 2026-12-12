"""End-of-day strategy watches: picking, alert de-duplication, owner scope."""
from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.terminal import strategy_watch
from app.terminal.options_platform_store import OptionsPlatformStore
from app.terminal.routers.options_platform import options_platform_router
from app.terminal.strategy_watch import WatchBody, WatchService, pick_setup
from test_options_platform_api import DB

D = date(2026, 12, 11)
CALLS = [(date(2026, 12, 29), 1300, 24.0, 500), (date(2026, 12, 29), 1310, 19.05, 500), (date(2026, 12, 29), 1320, 15.0, 500),
         (date(2027, 1, 27), 1310, 40.0, 500)]
WATCH = dict(underlying_id='RELIANCE', call_otm_percent='2', min_days_to_expiry=7, min_premium_yield_percent='1')


def test_pick_uses_the_first_expiry_and_the_strike_nearest_the_otm_target():
    r = pick_setup(D, 1284.7, CALLS, WATCH)
    assert (r['expiry'], r['strike'], r['premium'], r['premium_yield_percent'], r['triggered']) == ('2026-12-29', '1310', '19.05', '1.48', True)
    assert r['days_to_expiry'] == 18 and r['lot_size'] == 500
    assert pick_setup(D, 1284.7, CALLS, {**WATCH, 'min_premium_yield_percent': '2'})['triggered'] is False
    assert pick_setup(D, None, CALLS, WATCH)['status'] == 'no_stock_price'
    assert pick_setup(D, 1284.7, [], WATCH)['status'] == 'no_eligible_calls'


class FakeArchive:
    def __init__(self):
        self.day = D

    def symbols(self):
        return ['RELIANCE', 'INFY']

    def summary(self):
        return {'first_day': '2021-12-13', 'last_day': self.day.isoformat()}


def service(tmp_path, monkeypatch, archive):
    monkeypatch.setattr(strategy_watch, 'evaluate', lambda a, w, day=None: pick_setup(a.day, 1284.7, CALLS, w))
    return WatchService(OptionsPlatformStore(DB(tmp_path / 'watch.db')), archive)


def test_one_alert_per_watch_per_archived_day(tmp_path, monkeypatch):
    archive = FakeArchive()
    svc = service(tmp_path, monkeypatch, archive)
    w = svc.create(7, WatchBody(**WATCH))
    assert w['last_day'] == '2026-12-11' and w['last_result']['triggered'] is True
    assert len(svc.alerts(7)) == 1 and 'at or above your 1% threshold' in svc.alerts(7)[0]['message']
    assert svc.check() == 0 and svc.check(force=True) == 0, 'the same day never alerts twice'
    archive.day = date(2026, 12, 14)
    assert svc.check() == 1 and len(svc.alerts(7)) == 2
    assert svc.alerts(8) == [] and svc.list(8) == []
    svc.mark_read(7)
    assert all(a['read'] for a in svc.alerts(7))
    svc.delete(7, w['id'])
    assert svc.list(7) == [] and svc.alerts(7) == []


def test_routes_are_owner_scoped_and_refuse_unknown_symbols(tmp_path, monkeypatch):
    app = FastAPI()
    app.include_router(options_platform_router)
    app.state.strategy_watches = service(tmp_path, monkeypatch, FakeArchive())

    @app.middleware('http')
    async def owner(req, call_next):
        if req.headers.get('Owner'):
            req.state.user = {'id': int(req.headers['Owner'])}
        return await call_next(req)
    c = TestClient(app)
    base = '/api/options-platform/strategy-watches'
    assert c.get(base).status_code == 401
    assert c.post(base, json={**WATCH, 'underlying_id': 'ZZZ'}, headers={'Owner': '7'}).status_code == 422
    assert c.post(base, json={**WATCH, 'extra': 1}, headers={'Owner': '7'}).status_code == 422
    made = c.post(base, json=WATCH, headers={'Owner': '7'})
    assert made.status_code == 200
    assert len(c.get(base, headers={'Owner': '7'}).json()['alerts']) == 1
    assert c.get(base, headers={'Owner': '8'}).json() == {'watches': [], 'alerts': [], 'archive': FakeArchive().summary()}
    assert c.delete(f"{base}/{made.json()['id']}", headers={'Owner': '8'}).status_code == 404
    assert c.post(f'{base}/check', headers={'Owner': '7'}).json()['new_alerts'] == 0
    app.state.strategy_watches = WatchService(OptionsPlatformStore(DB(tmp_path / 'none.db')), None)
    assert c.get(base, headers={'Owner': '7'}).status_code == 503

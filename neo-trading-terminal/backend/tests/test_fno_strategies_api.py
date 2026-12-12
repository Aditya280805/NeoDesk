import json
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.terminal.catalogue import IST
from app.terminal.fno_ban import save_ban_report
from app.terminal.fno_ranking import run_covered_call
from app.terminal.fno_store import connect, health, migrate, save_catalogue, save_quotes
from app.terminal.fno_positions import broker_inventory, reconcile_positions
from app.terminal.options_platform_store import OptionsPlatformStore
from app.terminal.portfolio_contracts import PortfolioSnapshot
from app.terminal.routers.options_platform import options_platform_router
from app.terminal.store import Store

DSN = os.getenv("FNO_TEST_DATABASE_URL")
BASE = "/api/options-platform/strategies"
COVERED = BASE + "/covered_call"


def test_stale_broker_snapshot_does_not_claim_coverage_with_live_quotes():
    now = datetime.now(UTC)
    fresh = now - timedelta(seconds=1)
    stale = now - timedelta(minutes=5)
    contract = dict(id="call", symbol="PROBE-CE", underlying="PROBE", option_type="CE",
                    expiry=now.date() + timedelta(days=7), lot_size=100, order_at=fresh,
                    payload={"bid": "20", "ask": "22"})
    snapshot = PortfolioSnapshot.model_validate(dict(
        retrieval_started_at=stale, retrieval_finished_at=fresh, source_observed_at=fresh,
        sections={
            "holdings": dict(state="available", provider_timestamp=stale, rows=[
                dict(row_id="h", currency="INR", exchange="nse_cm", token="1", symbol="PROBE",
                     quantity="100", available_quantity="100")
            ]),
            "positions": dict(state="available", provider_timestamp=fresh, rows=[
                dict(row_id="p", currency="INR", exchange="nse_fo", token="2", symbol="PROBE-CE",
                     quantity="-100")
            ])
        }
    ))
    market = dict(state="live", freshness_seconds=120, last_quote_received_at=fresh.isoformat())
    data = reconcile_positions("broker", broker_inventory(
        snapshot, {("nse_cm", "1"): dict(symbol="PROBE", underlying="PROBE"),
                   ("nse_fo", "2"): contract}
    ), market, now)
    assert data["portfolio_state"] == "stale" and data["market"]["state"] == "live"
    assert data["holdings"][0]["free_shares"] is None
    assert data["positions"][0]["uncovered_units"] is None
    assert Decimal(data["positions"][0]["estimated_buyback"]) == Decimal(2200)


@pytest.mark.skipif(not DSN, reason="requires disposable PostgreSQL database")
def test_pinned_rankings_and_independent_account_coverage(tmp_path, monkeypatch):
    from app.terminal.routers import fno_strategies
    store = Store(tmp_path / "terminal.sqlite3", 1000)
    now = datetime.now(UTC)
    day = now.astimezone(IST).date()
    app = FastAPI()
    app.include_router(options_platform_router)
    app.state.config = SimpleNamespace(database_url=SecretStr(DSN))
    app.state.store = store
    app.state.options_platform_store = OptionsPlatformStore(store)

    @app.middleware("http")
    async def owner(request, call_next):
        if request.headers.get("Owner"):
            request.state.user = {"id": int(request.headers["Owner"])}
        return await call_next(request)

    base = dict(underlying="PROBE")
    items = [dict(base, id="proof-stock", segment="nse_cm", token="91", symbol="PROBE",
                  kind="EQUITY", option_type=None, expiry=None, strike=None, lot_size=1)]
    for days, token in [(7, "92"), (35, "93"), (0, "94")]:
        items.append(dict(base, id="proof-" + token, segment="nse_fo", token=token, symbol="PROBE-" + token,
                          kind="OPTION", instrument_type="OPTSTK", option_type="CE",
                          expiry=day + timedelta(days=days), strike=Decimal(1050), lot_size=100))
    with connect(DSN) as db:
        migrate(db)
        save_catalogue(db, items)
        books = [{"ltp": "1000", "ask": "1001"}, {"bid": "20", "ask": "22"},
                 {"bid": "40", "ask": "44"}, {"bid": "10", "ask": "11"}]
        save_quotes(db, [dict(instrument_id=item["id"], source="stream", observed_at=now, received_at=now,
                              payload={**book, "bid_quantity": "100", "depth_quantity_unit": "units"})
                         for item, book in zip(items, books)])
        save_ban_report(db, dict(effective_session=day, source_url="https://archives.nseindia.com/mock",
                                retrieved_at=now, content_sha256="a"*64, banned_symbols=[]))
        health(db, "collecting", dict(contracts=4, fresh_contracts=4, freshness_seconds=120,
                                      last_quote_received_at=now.isoformat()))
        first = run_covered_call(DSN, day, now+timedelta(hours=1), timedelta(seconds=120))
    with store.connect() as db:
        for item in items:
            identifier = item["segment"] + "|" + item["token"]
            instrument = dict(item, exchange=item["segment"])
            db.execute("INSERT INTO instruments (id,payload) VALUES (?,?)", (identifier, json.dumps(instrument, default=str)))
        db.executemany("INSERT INTO positions(user_id,instrument_id,quantity,cost) VALUES (?,?,?,?)", [
            (7, "nse_cm|91", 100, 10_000_000), (7, "nse_fo|92", -100, 200_000),
            (7, "nse_fo|93", -100, 400_000), (8, "nse_cm|91", 500, 50_000_000),
        ])

    async def broker_snapshot(request, owner):
        assert owner == 7
        return PortfolioSnapshot.model_validate(dict(
            retrieval_started_at=now, retrieval_finished_at=now, source_observed_at=now, sections={
                "holdings": dict(state="available", rows=[
                    dict(row_id="h", exchange="nse_cm", token="91", symbol="PROBE", currency="INR",
                         quantity="200", available_quantity="200")
                ]),
                "positions": dict(state="available", rows=[
                    dict(row_id="p", exchange="nse_fo", token="92", symbol="PROBE-92", currency="INR",
                         quantity="-100", average_price="20")
                ]),
            }
        ))
    monkeypatch.setattr(fno_strategies, "_broker_snapshot", broker_snapshot)
    api = TestClient(app)
    auth = {"Owner": "7"}
    assert api.get(BASE).status_code == 401
    assert any(row["strategy_key"] == "covered_call" for row in api.get(BASE, headers=auth).json())
    query = dict(run_id=str(first), underlying="probe", limit=1, min_days=0, sort_by="gross_premium_yield_pct")
    owned = api.get(COVERED + "/yields", headers=auth, params={
        "run_id": str(first), "underlying": "PROBE", "holdings_only": True, "max_days": 30,
    }).json()["run"]
    opportunity, = owned["opportunities"]
    assert (opportunity["held_shares"], opportunity["free_shares"], opportunity["lots_coverable"]) == ("200", "100", 1)
    assert owned["filter_exclusions"]["max_days"] == owned["filter_exclusions"]["min_days"] == 1
    gross = api.get(COVERED + "/yields", headers=auth, params=query).json()["run"]
    assert gross["total"] == 3 and gross["opportunities"][0]["metrics"]["days_remaining"] == 35
    annualized = api.get(COVERED + "/yields", headers=auth,
                         params={**query, "sort_by": "annualized_yield_pct"}).json()["run"]
    row, = annualized["opportunities"]
    assert row["metrics"]["days_remaining"] == 7
    assert Decimal(row["metrics"]["gross_premium_yield_pct"]) == Decimal(20) / 1000 * 100
    assert Decimal(row["metrics"]["if_called_return_pct"]) == Decimal(7)
    last = api.get(COVERED + "/yields", headers=auth,
                   params={**query, "sort_by": "annualized_yield_pct", "offset": 2}).json()["run"]
    assert last["opportunities"][0]["metrics"]["annualized_yield_pct"] is None
    newer = run_covered_call(DSN, day, now+timedelta(hours=1), timedelta(seconds=120))
    assert newer != first
    reread = api.get(COVERED + "/yields", headers=auth, params=query).json()["run"]
    assert reread["opportunities"] == gross["opportunities"]
    detail = api.post(f'{COVERED}/runs/{first}/opportunities/{row["id"]}/evidence', headers=auth)
    assert detail.status_code == 200, detail.text
    evidence = detail.json()["evidence"]
    assert api.post(f'{COVERED}/runs/{newer}/opportunities/{row["id"]}/evidence', headers=auth).status_code == 404
    assert app.state.options_platform_store.get_market_evidence(8, evidence["evidence_id"]) is None
    assert Decimal(evidence["quotes"][1]["bid"]) == Decimal(20)
    paper = api.get(COVERED + "/positions", headers=auth).json()
    assert [pos["covered_units"] for pos in paper["positions"]] == ["100", "0"]
    assert paper["holdings"][0]["uncovered_shares"] == "100"
    with store.connect() as db:
        db.execute("UPDATE positions SET quantity=150 WHERE user_id=7 AND instrument_id='nse_cm|91'")
    partial = api.get(COVERED + "/positions", headers=auth).json()
    assert [pos["covered_units"] for pos in partial["positions"]] == ["100", "50"]
    assert partial["holdings"][0]["free_shares"] == "0"
    other = api.get(COVERED + "/positions", headers={"Owner": "8"}).json()
    assert other["holdings"][0]["free_shares"] == "500"
    broker = api.get(COVERED + "/positions?account=broker", headers=auth).json()
    assert broker["holdings"][0]["free_shares"] == "100"
    assert broker["holdings"][0]["additional_lots"] == 1
    assert broker["portfolio_state"] == "fresh" and broker["market"]["state"] == "live"

import os
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.terminal.fno_store import connect, health, migrate, save_catalogue, save_quotes
from app.terminal.routers.options_platform import options_platform_router

PREFIX = "/api/options-platform/market"
DSN = os.getenv("FNO_TEST_DATABASE_URL")


def client(dsn, authenticated=True, store=None):
    app = FastAPI()
    app.include_router(options_platform_router)
    app.state.config = SimpleNamespace(database_url=SecretStr(dsn) if dsn else None)
    if store is not None:
        from app.terminal.options_platform_service import OptionsPlatformService
        from test_options_platform_api import agent_stub

        app.state.options_platform_store = store
        app.state.options_platform_service = OptionsPlatformService(agent_stub(), store)
    if authenticated:
        @app.middleware("http")
        async def owner(request, call_next):
            request.state.user = {"id": int(request.headers.get("Owner", "7"))}
            return await call_next(request)
    return TestClient(app)


def test_market_endpoints_require_authentication_and_database():
    assert client(None, authenticated=False).get(f"{PREFIX}/status").status_code == 401
    assert client(None).get(f"{PREFIX}/status").status_code == 503


@pytest.mark.skipif(not DSN, reason="requires disposable PostgreSQL database")
def test_chain_reads_saved_quotes_without_broker(tmp_path):
    from app.terminal.options_platform_store import OptionsPlatformStore
    from test_options_platform_api import DB

    store = OptionsPlatformStore(DB(tmp_path / "stored-evidence.db"))
    now = datetime.now(UTC)
    expiry = now.date().replace(year=now.year + 1)
    common = dict(segment="nse_fo", underlying="TEST", kind="OPTION",
                  expiry=expiry, strike=Decimal(120), lot_size=10)
    with connect(DSN) as db:
        migrate(db)
        save_catalogue(db, [
            dict(common, id="task08-ce", token="901", symbol="TESTCE", option_type="CE"),
            dict(common, id="task08-pe", token="902", symbol="TESTPE", option_type="PE"),
            dict(id="cash", segment="nse_cm", token="900", symbol="TEST", underlying="TEST",
                 kind="EQUITY", expiry=None, strike=None, option_type=None, lot_size=1),
        ])
        save_quotes(db, [dict(instrument_id="task08-ce", source="stream",
                              observed_at=now, received_at=now, payload={"bid": "10"}),
                         dict(instrument_id="cash", source="stream", observed_at=now,
                              received_at=now, payload={"ask": "100", "ask_quantity": "50"})])
        health(db, "collecting", {"contracts": 2, "fresh_contracts": 1, "freshness_seconds": 120})
        api = client(DSN, store=store)
        assert api.get(f"{PREFIX}/expiries", params={"underlying": "test"}).json()["expiries"] == [str(expiry)]
        response = api.get(f"{PREFIX}/chain", params={"underlying": "TEST", "expiry": str(expiry)})
        assert response.status_code == 200
        result = response.json()
        assert result["state"] == "partial"
        assert result["coverage"] == {"eligible": 2, "fresh": 1}
        assert result["contracts"][0]["quote"]["bid"] == "10"
        assert result["contracts"][1]["quote"] is None
        assert response.headers["Cache-Control"] == "no-store"
        assert api.get(f"{PREFIX}/status").json()["source"] == "kotak"
        evidence = api.post(f"{PREFIX}/evidence", json={"underlying": "test"})
        assert evidence.status_code == 200, evidence.text
        snapshot = evidence.json()
        assert snapshot["source"] == "kotak-postgresql"
        assert snapshot["contracts"][0]["instrument_id"] == "nse_cm|900"
        assert snapshot["contracts"][0]["identity_verified"] is True
        assert snapshot["contracts"][1]["settlement_verified"] is False
        assert snapshot["quotes"][0]["exchange_timestamp"] == snapshot["quotes"][0]["observed_at"]
        selection = dict(kind="covered_call", mode="hypothetical", stock_contract_id="nse_cm|900",
                         call_contract_id="nse_fo|901", quantity=10, evidence_id=snapshot["evidence_id"],
                         quote_max_age_seconds=120)
        assert api.post("/api/options-platform/analyses", json=selection,
                        headers={"Owner": "8"}).status_code == 404
        report = api.post("/api/options-platform/analyses", json=selection)
        assert report.status_code == 200, report.text
        assert report.json()["analysis_label"] == "theoretical"
        assert "settlement_unverified" in report.json()["reasons"]


def test_stored_evidence_requires_owner():
    response = client(None, authenticated=False).post(f"{PREFIX}/evidence", json={"underlying": "TEST"})
    assert response.status_code == 401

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


def client(dsn, authenticated=True):
    app = FastAPI()
    app.include_router(options_platform_router)
    app.state.config = SimpleNamespace(database_url=SecretStr(dsn) if dsn else None)
    if authenticated:
        @app.middleware("http")
        async def owner(request, call_next):
            request.state.user = {"id": 7}
            return await call_next(request)
    return TestClient(app)


def test_market_endpoints_require_authentication_and_database():
    assert client(None, authenticated=False).get(f"{PREFIX}/status").status_code == 401
    assert client(None).get(f"{PREFIX}/status").status_code == 503


@pytest.mark.skipif(not DSN, reason="requires disposable PostgreSQL database")
def test_chain_reads_saved_quotes_without_broker():
    now = datetime.now(UTC)
    expiry = now.date().replace(year=now.year + 1)
    common = dict(segment="nse_fo", underlying="TEST", kind="OPTION",
                  expiry=expiry, strike=Decimal(120), lot_size=10)
    with connect(DSN) as db:
        migrate(db)
        save_catalogue(db, [
            dict(common, id="task08-ce", token="901", symbol="TESTCE", option_type="CE"),
            dict(common, id="task08-pe", token="902", symbol="TESTPE", option_type="PE"),
        ])
        save_quotes(db, [dict(instrument_id="task08-ce", source="stream",
                              observed_at=now, received_at=now, payload={"bid": "10"})])
        health(db, "collecting", {"contracts": 2, "fresh_contracts": 1, "freshness_seconds": 120})
        api = client(DSN)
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

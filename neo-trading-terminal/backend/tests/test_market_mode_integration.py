from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.terminal.market_regime import MarketModeService
from app.terminal.routers.market import market_router
from app.terminal.routers import fno_strategies
from app.terminal.routers.fno_market import market_reader
from app.terminal.store import Store


def test_owner_mode_and_visible_stock_identity(tmp_path, monkeypatch):
    app = FastAPI()
    app.include_router(market_router)
    app.include_router(fno_strategies.router)
    app.dependency_overrides[market_reader] = lambda: SimpleNamespace(dsn="fixture")
    store = Store(tmp_path / "test.db", 1000)
    market = Mock()
    start = datetime.now(timezone.utc) - timedelta(days=110)
    candles = [dict(time=int((start+timedelta(days=i)).timestamp()), open=i+100, high=i+101,
                    low=i+99, close=i+100) for i in range(100)]
    market.history.return_value = dict(source="kotak", candles=candles)
    app.state.market_modes = MarketModeService(store, market)
    with store.connect() as db:
        db.execute("INSERT INTO instruments VALUES (?,?,?,?,?,?,?)",
                   ("nse_cm|123", "ABC-EQ", "ABC", "nse_cm", "EQUITY", "ABC", '{"isin":"ABC123"}'))

    @app.middleware("http")
    async def owner(request, call_next):
        if request.headers.get("owner") == "7":
            request.state.user = {"id": 7}
        return await call_next(request)

    client = TestClient(app)
    assert client.get("/api/market/mode").status_code == 401
    headers = {"owner": "7"}
    mode = client.get("/api/market/mode", headers=headers).json()
    assert mode["regime"] == "LOW_VOL_TREND" and mode["fit"] is None
    market.history.assert_called_once_with("nse_cm|26000", "D", 260, user_id=7)
    rows = [dict(underlying="ABC", metrics={"stock_contract_id": '["nse_cm","ABC","ABC123"]'}) for _ in range(2)]
    rows.append(dict(underlying="ABC", metrics={"stock_contract_id": '["nse_cm","ABC","OLD"]'}))
    monkeypatch.setattr(fno_strategies, "query_saved_rankings", lambda *a, **kw: {"run": {"opportunities": rows}})
    result = client.get("/strategies/covered_call/yields", headers=headers).json()
    assert [row["stock_regime"] for row in result["run"]["opportunities"]] == [
        "LOW_VOL_TREND", "LOW_VOL_TREND", "UNAVAILABLE"]
    assert market.history.call_count == 2
    market.history.assert_called_with("nse_cm|123", "D", 260, user_id=7)


def test_mode_answer_is_grounded_even_without_rankings():
    from app.terminal.fno_ranking_answer import ranking_answer, assert_numbers_grounded
    from app.terminal.fno_ranking_read import RankingQuery, METRICS
    result = dict(run=None, metric_definitions=METRICS,
                  market_mode=dict(label="Sideways, calm", as_of="2026-12-11", vol_source="india_vix",
                                   regime="LOW_VOL_RANGE", fit=None, validated=False))
    answer = ranking_answer(RankingQuery(), result)
    assert answer.startswith("Market mode") and "India VIX" in answer and "2026-12-11" in answer
    assert "not yet validated" in answer.lower()
    assert not assert_numbers_grounded(answer, result)
    assert assert_numbers_grounded(answer.replace("2026-12-11", "2030-01-01"), result)

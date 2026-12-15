from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.terminal import fno_ranking_read as rankings
from app.terminal import options_evals
from app.terminal.options_mcp import Capability
from app.terminal.routers.fno_market import market_reader
from app.terminal.routers.options_platform import options_platform_router


def test_ranking_scope_has_one_tool():
    capability = Capability(7, None, "test", 100, scope="ranking")
    assert capability.allowed_tools == {rankings.RANKING_TOOL}


def test_default_yields_response(monkeypatch):
    app = FastAPI()
    app.include_router(options_platform_router)
    app.dependency_overrides[market_reader] = lambda: SimpleNamespace(dsn="fixture")
    monkeypatch.setattr(rankings, "connect", MagicMock())
    monkeypatch.setattr(rankings, "list_definitions", lambda db: [{"strategy_key": "covered_call"}])
    monkeypatch.setattr(rankings.FnoReadService, "metadata",
                        lambda db, now: {"state": "stale", "freshness_seconds": 120})
    run = options_evals.load_ranking_run()
    run["input_cutoff"] = datetime.fromisoformat(run["input_cutoff"])
    monkeypatch.setattr(rankings.fno_live_rankings, "snapshot", lambda *args: run)
    response = TestClient(app).get("/api/options-platform/strategies/covered_call/yields")
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {"strategy", "run", "offset", "limit", "ranking_state", "metric_definitions", "filters"}
    assert (data["offset"], data["limit"], data["ranking_state"]) == (0, 50, "stale")
    assert data["run"]["total"] == 2
    # Default sort is premium to expiry: BETA 4% before ALPHA 2%.
    assert [row["underlying"] for row in data["run"]["opportunities"]] == ["BETA", "ALPHA"]
    assert data["metric_definitions"] == rankings.METRICS


def test_ranking_replay_and_number_guard():
    from app.terminal.fno_ranking_answer import assert_numbers_grounded

    report = options_evals.ranking_replay()
    assert report["passed"] == report["total"] == 15, report
    assert report["model_evaluated"] is False
    result = {"run": options_evals.load_ranking_run()}
    assert assert_numbers_grounded("Yield 4.00%, invented 9876.54%", result) == ["9876.54"]


def test_top_five_grounding_with_soft_flags():
    from app.terminal.fno_ranking_answer import assert_numbers_grounded, ranking_answer

    query = rankings.RankingQuestion(message="best covered calls under 30 days on my holdings").ranking_query()
    run = options_evals.load_ranking_run()
    row = run["opportunities"][0]
    run["opportunities"] = [dict(row, underlying=name, flags=["wide_spread"])
                            for name in ("ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX")]
    result = dict(run=run, filters=query.model_dump(mode="json"), ranking_state="partial",
                  metric_definitions=rankings.METRICS)
    answer = ranking_answer(query, result)
    assert "FIVE," in answer and "SIX," not in answer
    assert "40.00%" in answer and "32.00%" in answer and "wide spread" in answer
    assert "30" in answer and "holdings" in answer
    assert not assert_numbers_grounded(answer, result)
    assert assert_numbers_grounded(answer.replace("40.00%", "99.87%"), result) == ["99.87"] * 5

"""Dashboard/MCP parity and agent answers from saved PostgreSQL runs."""
import asyncio
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from app.terminal import options_mcp
from app.terminal.fno_ranking_read import RANKING_TOOL, RankingQuery
from app.terminal.fno_store import connect, health, migrate
from app.terminal.fno_strategy_store import publish_run, start_run
from app.terminal.options_agent import OptionsAgent
from app.terminal.options_snapshot import OptionsContext, SnapshotService
from app.terminal.routers.options_agent import options_agent_router
from app.terminal.routers.options_platform import options_platform_router

DSN = os.getenv("FNO_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="requires disposable PostgreSQL database")
CHAT = "/api/options-agent/covered-call-rankings/chat"
DASH = "/api/options-platform/strategies/covered_call/yields"


def test_rankings_agent_uses_one_scoped_mcp_query_and_matches_dashboard(monkeypatch):
    now = datetime.now(UTC)
    suffix = uuid4().hex
    stock = "RANK" + suffix[:8].upper()
    with connect(DSN) as db:
        migrate(db)
        db.execute("""
            INSERT INTO fno.instruments (id, segment, token, underlying, symbol, kind, lot_size)
            VALUES (%s, 'nse_cm', %s, %s, %s, 'EQUITY', 1)
            """, (suffix, suffix, stock, stock))
        base = {"underlying": stock, "legs": [{"instrument_id": suffix, "side": "long", "quantity": 1}]}
        rows = [
            {**base, "expiry": now.date()+timedelta(days=7),
             "metrics": {"days_remaining": 7, "lot_size": 100, "prob_called": "0.35", "strike": "1050", "gross_premium_yield_pct": "2", "annualized_yield_pct": "104.29"}},
            {**base, "expiry": now.date()+timedelta(days=35),
             "metrics": {"days_remaining": 35, "lot_size": 100, "prob_called": "0.25", "strike": "1100", "gross_premium_yield_pct": "4", "annualized_yield_pct": "41.71"}},
            {**base, "expiry": now.date()+timedelta(days=7), "flags": ["call_stale"],
             "metrics": {"strike": "1000", "gross_premium_yield_pct": "90", "annualized_yield_pct": "900"}},
        ]
        run = start_run(db, "covered_call", now, "test")
        stale = start_run(db, "covered_call", now-timedelta(minutes=10), "test")
        coverage = {"ranked": 2, "candidates": 3, "flagged": 1, "mwpl_evidence": {"effective_session": str(now.date())}}
        publish_run(db, run, rows, coverage, {"call_stale": 1})
        publish_run(db, stale, rows, coverage, {"call_stale": 1})
        health(db, "collecting", {"contracts": 10, "fresh_contracts": 8,
                                  "last_quote_received_at": now.isoformat(), "freshness_seconds": 120})

    reads = []
    query = options_mcp.query_saved_rankings

    def counted(*args, **kwargs):
        reads.append(kwargs)
        return query(*args, **kwargs)

    monkeypatch.setattr(options_mcp, "query_saved_rankings", counted)

    async def scenario():
        market = Mock()
        agent = object.__new__(OptionsAgent)
        agent.mcp = options_mcp.OptionsMCP(SnapshotService(market), port=0, ranking_dsn=DSN)
        agent.mcp.market_modes = Mock()
        agent.mcp.market_modes.observe.return_value = dict(regime="LOW_VOL_RANGE", label="Sideways, calm",
            vol_source="india_vix", as_of="2026-12-11", validated=False, fit=None)
        app = FastAPI()
        app.include_router(options_agent_router)
        app.include_router(options_platform_router)
        app.state.options_agent = agent
        app.state.config = SimpleNamespace(database_url=SecretStr(DSN))

        @app.middleware("http")
        async def owner(request, call_next):
            if request.headers.get("Owner") == "7":
                request.state.user = {"id": 7}
            return await call_next(request)

        async with agent.mcp.lifespan():
            assert agent.mcp.ready
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                assert (await client.post(CHAT, json={"message": "highest yield"})).status_code == 401
                auth = {"Owner": "7"}
                filters = {"run_id": str(run), "underlying": stock, "limit": 1}
                for message, sort, strike in [
                    ("Which covered call has the highest gross yield?", "gross_premium_yield_pct", "1100"),
                    ("What is the highest annualized yield?", "annualized_yield_pct", "1050"),
                ]:
                    prior = len(reads)
                    response = await client.post(CHAT, headers=auth, json={**filters, "message": message})
                    assert response.status_code == 200, response.text
                    agent_result = response.json()
                    agent.mcp.market_modes.observe.assert_called_with(7)
                    assert "Sideways, calm" in agent_result["answer"]
                    dashboard = (await client.get(DASH, headers=auth, params={**filters, "sort_by": sort})).json()
                    assert len(reads) == prior + 1 and reads[-1]["sort_by"] == sort
                    assert agent_result["run"] == dashboard["run"]
                    assert agent_result["ranking_state"] == dashboard["ranking_state"] == "partial"
                    assert f"₹{strike}" in agent_result["answer"]
                    assert "Saved as of" in agent_result["answer"] and "IST" in agent_result["answer"]
                    assert "2 of 3 candidates ranked" in agent_result["answer"]
                    assert "Coverage is partial" in agent_result["answer"]
                    if sort.startswith("annualized"):
                        assert "scales the observed premium yield" in agent_result["answer"]

                async def available_shares(owner):
                    assert owner == 7
                    return {stock: dict(held_shares="300", free_shares="100", additional_lots=1)}

                monkeypatch.setattr(agent, "_ranking_holdings", available_shares)
                owned = await client.post(CHAT, headers=auth, json={
                    **filters, "message": "best covered calls under 30 days on my holdings",
                    "max_prob_called": "0.4",
                })
                assert owned.status_code == 200, owned.text
                owned_row, = owned.json()["run"]["opportunities"]
                assert owned_row["lots_coverable"] == 1
                assert "35.00%" in owned.json()["answer"]
                assert owned.json()["run"]["filter_exclusions"]["max_days"] == 1
                by_probability = await client.get(DASH, headers=auth, params={**filters, "sort_by": "prob_called"})
                first, = by_probability.json()["run"]["opportunities"]
                assert first["metrics"]["strike"] == "1100"
                assert "free_shares" not in first

                old = await client.post(CHAT, headers=auth, json={**filters, "run_id": str(stale), "message": "highest yield"})
                assert old.json()["ranking_state"] == "stale"
                assert "ranking is stale" in old.json()["answer"]
                empty = await client.post(CHAT, headers=auth, json={**filters, "underlying": "ABSENT", "message": "highest yield"})
                assert "No eligible calls" in empty.json()["answer"]
                assert empty.json()["run"]["opportunities"] == []
                missing = await client.post(CHAT, headers=auth,
                                            json={**filters, "run_id": str(uuid4()), "message": "highest yield"})
                assert "No completed Covered Call ranking" in missing.json()["answer"]

                # Seed saved live evidence after the completed-run assertions above.
                from psycopg.types.json import Jsonb

                expiry = now.date() + timedelta(days=21)
                quotes = [
                    (suffix, {"ltp": "1000"}),
                    (suffix + "-CE", {"bid": "20", "ask": "22", "bid_quantity": "1", "depth_quantity_unit": "lots"}),
                    (suffix + "-PE", {"bid": "9", "ask": "10", "ask_quantity": "1", "depth_quantity_unit": "lots"}),
                ]
                with connect(DSN) as db:
                    for side, strike in [("CE", 1050), ("PE", 950)]:
                        token = suffix + "-" + side
                        db.execute("""
                            INSERT INTO fno.instruments
                            (id, token, segment, underlying, symbol, kind, instrument_type, expiry, strike, option_type, lot_size)
                            VALUES (%s, %s, 'nse_fo', %s, %s, 'OPTION', 'OPTSTK', %s, %s, %s, 100)
                        """, (token, token, stock, stock, expiry, strike, side))
                    for token, payload in quotes:
                        db.execute("""
                            INSERT INTO fno.quotes_latest (instrument_id, source, observed_at, received_at, order_at, payload)
                            VALUES (%s, 'test', %s, %s, %s, %s)
                        """, (token, now, now, now, Jsonb(payload)))
                monkeypatch.setattr("app.terminal.fno_live_rankings.load_ban_report", lambda db, day: {
                    "banned_symbols": [], "source_url": "fixture", "effective_session": day,
                    "retrieved_at": now, "content_sha256": "fixture",
                })
                collar_chat = await client.post(CHAT, headers=auth, json={
                    "message": f"Rank collars on {stock} with expiry {expiry} and max loss 4%",
                })
                assert collar_chat.status_code == 200, collar_chat.text
                evidence = collar_chat.json()
                collar_dash = await client.get(DASH.replace("/covered_call/", "/collar/"), headers=auth, params={
                    "underlying": stock, "expiry": str(expiry), "max_loss_pct": "4", "limit": 10,
                    "run_id": evidence["run"]["id"],
                })
                assert collar_dash.status_code == 200, collar_dash.text
                assert evidence["run"] == collar_dash.json()["run"]
                collar, = evidence["run"]["opportunities"]
                assert collar["metrics"]["put_contract_id"] == suffix + "-PE"
                assert "expiry floor -4.00%" in evidence["answer"]
                assert reads[-1]["max_loss_pct"] == 4
                from app.terminal.fno_ranking_answer import assert_numbers_grounded
                assert not assert_numbers_grounded(evidence["answer"], evidence)

            collar_query = RankingQuery(strategy_key="collar", underlying=stock)
            async with agent.mcp.connection(7, None, "ranking", scope="ranking",
                                            ranking_query=collar_query) as connection:
                args = collar_query.model_dump(mode="json", exclude_none=True, exclude={"sort_by"})
                assert list(connection.tools.functions) == [RANKING_TOOL]
                result = await connection.tools.session.call_tool(RANKING_TOOL, args, raise_on_error=False)
                assert not result.is_error and connection.capability.calls == 1

            bound = RankingQuery(underlying=stock, run_id=run)
            async with agent.mcp.connection(7, None, "ranking", scope="ranking", ranking_query=bound) as connection:
                assert list(connection.tools.functions) == [RANKING_TOOL]
                args = bound.model_dump(mode="json", exclude_none=True)
                rejected = await connection.tools.session.call_tool(RANKING_TOOL, {**args, "underlying": "DIFFERENT"},
                                                                     raise_on_error=False)
                assert rejected.is_error
                assert connection.capability.calls == 0
                assert (await connection.ranking(bound))["run"]["id"] == str(run)
                repeated = await connection.tools.session.call_tool(RANKING_TOOL, args, raise_on_error=False)
                assert repeated.is_error and connection.capability.calls == 1
            async with agent.mcp.connection(7, OptionsContext(), "chain") as connection:
                assert list(connection.tools.functions) == ["get_option_snapshot"]
                refused = await connection.tools.session.call_tool(RANKING_TOOL, {}, raise_on_error=False)
                assert refused.is_error
        market.call.assert_not_called()

    asyncio.run(scenario())

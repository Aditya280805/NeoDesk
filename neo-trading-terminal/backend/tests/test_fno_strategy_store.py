import os
from datetime import UTC, datetime
from decimal import Decimal

import psycopg
import pytest

from app.terminal.fno_store import connect, migrate, save_catalogue
from app.terminal.fno_strategy_store import list_definitions, read_run, stage_opportunities, start_run

DSN = os.getenv("FNO_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="requires disposable PostgreSQL database")


def test_registry_and_generic_multileg_strategy_storage():
    now = datetime.now(UTC)
    with connect(DSN) as db:
        migrate(db)
        with db.transaction(force_rollback=True):
            assert any(row["strategy_key"] == "covered_call" for row in list_definitions(db))
            db.execute("""
                INSERT INTO fno.strategy_definitions VALUES ('test_multileg', 'Test multileg', 'test.v2')
                """)
            save_catalogue(db, [
                dict(id=str(i), segment="nse_fo", token=str(i), underlying="TEST", symbol=f"TEST{i}",
                     kind="OPTION", expiry=now.date(), strike=Decimal(100+i), option_type="CE",
                     lot_size=10) for i in range(1, 5)
            ])
            db.execute("SET LOCAL ROLE neodesk_collector")
            run_id = start_run(db, "test_multileg", now, "fixture")
            opportunity = dict(underlying="TEST", expiry=now.date(), metrics={"net_premium": "0.125"},
                               legs=[dict(instrument_id=str(i), side=side, quantity=10)
                                     for i, side in enumerate(["long", "short", "short", "long"], 1)])
            stage_opportunities(db, run_id, [opportunity], {"eligible": 1}, {"wide_spread": 2})
            with pytest.raises(psycopg.errors.ForeignKeyViolation):
                stage_opportunities(db, run_id, [{**opportunity, "legs": [
                    dict(instrument_id="unknown", side="short", quantity=10)
                ]}], {}, {})
            assert db.execute("SELECT count(*) AS n FROM fno.strategy_opportunity_legs l JOIN fno.strategy_opportunities o ON o.id=l.opportunity_id WHERE o.run_id=%s", (run_id,)).fetchone()["n"] == 4
            stage_opportunities(db, run_id, [opportunity], {"eligible": 1}, {"wide_spread": 2})
            assert db.execute("SELECT count(*) AS n FROM fno.strategy_opportunity_legs l JOIN fno.strategy_opportunities o ON o.id=l.opportunity_id WHERE o.run_id=%s", (run_id,)).fetchone()["n"] == 4
            db.execute("RESET ROLE")
            db.execute("SET LOCAL ROLE neodesk_reader")
            row = read_run(db, run_id)
            assert (row["calculator_version"], row["input_cutoff"], row["status"]) == ("test.v2", now, "RUNNING")
            assert row["coverage"] == {"eligible": 1}
            assert row["exclusion_counts"] == {"wide_spread": 2}
            saved, = row["opportunities"]
            assert saved["metrics"] == {"net_premium": "0.125"}
            assert [leg["side"] for leg in saved["legs"]] == ["long", "short", "short", "long"]
        assert read_run(db, run_id) is None


def test_publication_is_atomic_and_pages_stay_pinned():
    from datetime import timedelta
    from uuid import uuid4

    from app.terminal.fno_strategy_store import publish_run, read_completed_opportunity, read_completed_page

    now = datetime.now(UTC)
    suffix = uuid4().hex
    key = "test_publish_" + suffix
    instrument = "leg-" + suffix
    with connect(DSN) as writer, connect(DSN) as reader:
        migrate(writer)
        writer.execute("""
            INSERT INTO fno.strategy_definitions VALUES (%s, 'Fixture', 'fixture.v1')
            """, (key,))
        writer.execute("""
            INSERT INTO fno.instruments (id, segment, token, underlying, symbol, kind, lot_size)
            VALUES (%s, 'nse_cm', %s, 'FIX', 'FIX', 'EQUITY', 1)
            """, (instrument, suffix))
        older = start_run(writer, key, now, "test")
        newer = start_run(writer, key, now + timedelta(seconds=1), "test")
        candidate = dict(underlying="FIX", legs=[dict(instrument_id=instrument, side="long", quantity=1)])
        old_rows = [{**candidate, "metrics": {"value": i}} for i in (1, 2)]
        publish_run(writer, older, old_rows + [{**candidate, "metrics": {}, "flags": ["wide_spread"]}],
                    {"eligible": 2}, {"wide_spread": 1})
        page_one = read_completed_page(reader, key, limit=1)
        assert page_one["id"] == older and len(page_one["opportunities"]) == 1
        assert len(read_completed_page(reader, key, include_flagged=True)["opportunities"]) == 3
        with writer.transaction(force_rollback=True):
            publish_run(writer, newer, [{**candidate, "metrics": {"value": 3}}], {"eligible": 1}, {})
            assert read_completed_page(reader, key)["id"] == older
        assert read_completed_page(reader, key, run_id=newer) is None
        with writer.transaction():
            publish_run(writer, newer, [{**candidate, "metrics": {"value": 3}}], {"eligible": 1}, {})
            assert read_completed_page(reader, key)["id"] == older
        assert read_completed_page(reader, key)["id"] == newer
        page_two = read_completed_page(reader, key, run_id=page_one["id"], offset=1, limit=1)
        assert page_two["id"] == older
        assert page_two["opportunities"][0]["id"] != page_one["opportunities"][0]["id"]
        opportunity_id = page_one["opportunities"][0]["id"]
        assert read_completed_opportunity(reader, key, older, opportunity_id)["id"] == older
        assert read_completed_opportunity(reader, key, newer, opportunity_id) is None
        slow = start_run(writer, key, now - timedelta(seconds=1), "test")
        publish_run(writer, slow, [], {}, {})
        assert read_completed_page(reader, key)["id"] == newer


def test_worker_publishes_consistent_covered_call_inputs():
    from datetime import timedelta

    from app.terminal.catalogue import IST
    from app.terminal.fno_ban import save_ban_report
    from app.terminal.fno_ranking import run_covered_call
    from app.terminal.fno_store import save_quotes
    from app.terminal.fno_strategy_store import read_completed_page

    now = datetime.now(UTC)
    day = now.astimezone(IST).date()
    with connect(DSN) as db:
        migrate(db)
        save_catalogue(db, [
            dict(id="rank-eq", segment="nse_cm", token="rank-eq", underlying="RANK", symbol="RANK",
                 kind="EQUITY", expiry=None, strike=None, option_type=None, lot_size=1),
            dict(id="rank-ce", segment="nse_fo", token="rank-ce", underlying="RANK", symbol="RANKCE",
                 kind="OPTION", expiry=day + timedelta(days=30), strike=Decimal(1050), option_type="CE",
                 lot_size=100, instrument_type="OPTSTK"),
        ])
        save_quotes(db, [
            dict(instrument_id="rank-eq", source="stream", observed_at=now, received_at=now,
                 payload={"ltp": "1000"}),
            dict(instrument_id="rank-ce", source="stream", observed_at=now, received_at=now,
                 payload={"bid": "20", "ask": "23", "bid_quantity": "100", "depth_quantity_unit": "units"}),
        ])
        save_ban_report(db, dict(effective_session=day, source_url="https://archives.nseindia.com/fixture",
                               retrieved_at=now, content_sha256="a"*64, banned_symbols=[]))
        run_id = run_covered_call(DSN, day, now + timedelta(hours=1), timedelta(seconds=120))
        run = read_completed_page(db, "covered_call", run_id=run_id)
        assert run["status"] == "COMPLETED"
        assert run["coverage"]["ranked"] == 1
        assert run["coverage"]["mwpl_evidence"]["effective_session"] == day.isoformat()
        result, = run["opportunities"]
        assert Decimal(result["metrics"]["gross_premium_yield_pct"]) == Decimal("2")
        assert [leg["instrument_id"] for leg in result["legs"]] == ["rank-eq", "rank-ce"]

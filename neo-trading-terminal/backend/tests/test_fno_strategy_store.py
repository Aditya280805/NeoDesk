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
            assert db.execute("SELECT count(*) AS n FROM fno.strategy_opportunity_legs").fetchone()["n"] == 4
            stage_opportunities(db, run_id, [opportunity], {"eligible": 1}, {"wide_spread": 2})
            assert db.execute("SELECT count(*) AS n FROM fno.strategy_opportunity_legs").fetchone()["n"] == 4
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

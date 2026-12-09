import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.terminal.fno_store import connect, migrate, save_catalogue, save_quotes, sample_history

DSN = os.environ.get("FNO_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="requires disposable PostgreSQL database")


def test_migration_catalogue_and_quote_replay():
    with connect(DSN) as db:
        migrate(db)
        migrate(db)
        with db.transaction(force_rollback=True):
            stock = dict(id="nse_cm:TEST", segment="nse_cm", token="900", underlying="TEST",
                         symbol="TEST", kind="EQUITY", expiry=None, strike=None,
                         option_type=None, lot_size=1)
            save_catalogue(db, [stock])
            now = datetime.now(UTC)
            latest = dict(instrument_id=stock["id"], source="stream",
                          observed_at=now, received_at=now, payload={"ltp": "120", "bid": "119"})
            save_quotes(db, [latest])
            save_quotes(db, [{**latest, "source": "rest", "observed_at": now - timedelta(seconds=2),
                              "payload": {"ltp": "100"}}])
            assert db.execute("SELECT payload FROM fno.quotes_latest WHERE instrument_id=%s",
                              (stock["id"],)).fetchone()["payload"] == latest["payload"]
            sample_history(db, now)
            sample_history(db, now)
            assert db.execute("SELECT count(*) AS n FROM fno.quotes_history WHERE instrument_id=%s",
                              (stock["id"],)).fetchone()["n"] == 1
            save_catalogue(db, [{**stock, "id": "nse_cm:OTHER"}])
            old = db.execute("SELECT active FROM fno.instruments WHERE id=%s", (stock["id"],)).fetchone()
            assert old["active"] is False


def test_history_retention_removes_only_expired_samples():
    import psycopg
    from app.terminal import fno_store
    from app.terminal.fno_collector import Collector

    with connect(DSN) as db:
        migrate(db)
        with db.transaction(force_rollback=True):
            fno_store.configure_roles(db, "disposable-reader", "disposable-collector")
            stock = dict(id="nse_cm:RETENTION", segment="nse_cm", token="901", underlying="RETENTION",
                         symbol="RETENTION", kind="EQUITY", expiry=None, strike=None,
                         option_type=None, lot_size=1)
            save_catalogue(db, [stock])
            cutoff = datetime(2026, 11, 16, 9, tzinfo=UTC)
            for when in (cutoff - timedelta(minutes=1), cutoff, cutoff + timedelta(minutes=1)):
                save_quotes(db, [dict(instrument_id=stock["id"], source="stream", observed_at=when,
                                      received_at=when, payload={"ltp": "120"})])
                sample_history(db, when)
            db.execute("SET LOCAL ROLE neodesk_reader")
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute("DELETE FROM fno.quotes_history WHERE sampled_at < %s", (cutoff,))
            db.execute("SET LOCAL ROLE neodesk_collector")
            collector = Collector(db, None, None, 0, 2)
            collector.maintain_history(cutoff + timedelta(days=7))
            assert collector.counters["history_samples_pruned"] == 1
            assert fno_store.prune_history(db, cutoff) == 0
            assert [r["sampled_at"] for r in db.execute("""
                SELECT sampled_at FROM fno.quotes_history WHERE instrument_id=%s ORDER BY sampled_at
                """, (stock["id"],))] == [cutoff, cutoff + timedelta(minutes=1)]
            assert db.execute("SELECT received_at FROM fno.quotes_latest WHERE instrument_id=%s",
                              (stock["id"],)).fetchone()["received_at"] == cutoff + timedelta(minutes=1)


def test_collector_lock_and_database_roles():
    import psycopg
    from app.terminal.fno_store import COLLECTOR_LOCK, configure_roles, health

    with connect(DSN) as db, connect(DSN) as other:
        migrate(db)
        assert db.execute("SELECT pg_try_advisory_lock(%s) AS acquired",
                          (COLLECTOR_LOCK,)).fetchone()["acquired"]
        assert not other.execute("SELECT pg_try_advisory_lock(%s) AS acquired",
                                 (COLLECTOR_LOCK,)).fetchone()["acquired"]
        with db.transaction(force_rollback=True):
            configure_roles(db, "disposable-reader", "disposable-collector")
            db.execute("SET LOCAL ROLE neodesk_collector")
            health(db, "unavailable", {"reason": "missing_consumer_key"})
            db.execute("RESET ROLE")
            db.execute("SET LOCAL ROLE neodesk_reader")
            assert db.execute("SELECT state FROM fno.collector_health").fetchone()["state"] == "unavailable"
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                health(db, "stopped", {})


def test_cli_records_missing_collector_credentials(monkeypatch, tmp_path):
    from app.terminal.fno_collector import main

    calendar = tmp_path / "calendar.json"
    calendar.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["collector", "--calendar", str(calendar)])
    monkeypatch.setenv("DATABASE_URL", DSN)
    monkeypatch.delenv("FNO_KOTAK_CONSUMER_KEY", raising=False)
    with pytest.raises(SystemExit, match="FNO_KOTAK_CONSUMER_KEY"):
        main()
    with connect(DSN) as db:
        result = db.execute("SELECT state, details FROM fno.collector_health").fetchone()
        assert result == {"state": "unavailable", "details": {"reason": "missing_consumer_key"}}


def test_refresh_relay_emits_only_committed_updates():
    import asyncio

    from app.terminal.fno_store import health
    from app.websocket.fno_refresh import relay_fno_refresh

    class Manager:
        def __init__(self):
            self.events = asyncio.Queue()

        async def broadcast_fno_refresh(self):
            self.events.put_nowait(True)

    async def run():
        manager = Manager()
        relay = asyncio.create_task(relay_fno_refresh(DSN, manager))
        try:
            await asyncio.wait_for(manager.events.get(), 5)
            with connect(DSN) as db:
                migrate(db)
                with db.transaction(force_rollback=True):
                    health(db, "market_closed", {})
                    with pytest.raises(TimeoutError):
                        await asyncio.wait_for(manager.events.get(), .1)
                with pytest.raises(TimeoutError):
                    await asyncio.wait_for(manager.events.get(), .1)
                health(db, "market_closed", {})
                await asyncio.wait_for(manager.events.get(), 5)
        finally:
            relay.cancel()
            await asyncio.gather(relay, return_exceptions=True)

    asyncio.run(run())

"""Persistence and versioned setup for the market-data collector."""
import argparse
import os
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

COLLECTOR_LOCK = 491703213
MIGRATION_LOCK = 491703214
REFRESH_CHANNEL = "neodesk_fno_refresh"


def connect(dsn):
    return psycopg.connect(dsn, autocommit=True, row_factory=dict_row, connect_timeout=5)


def migrate(db):
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
        db.execute("CREATE SCHEMA IF NOT EXISTS fno")
        db.execute("CREATE TABLE IF NOT EXISTS fno.migrations (version text PRIMARY KEY)")
        installed = {r["version"] for r in db.execute("SELECT version FROM fno.migrations")}
        pending = [path for path in sorted(Path(__file__).with_name("fno_migrations").glob("*.sql"))
                   if path.name not in installed]
        for migration in pending:
            db.execute(migration.read_text(encoding="utf-8"))
            db.execute("INSERT INTO fno.migrations VALUES (%s)", (migration.name,))
        if pending:
            grant_permissions(db)


def configure_roles(db, reader_password, collector_password):
    if not reader_password or not collector_password or reader_password == collector_password:
        raise ValueError("Set two distinct non-empty market database passwords")
    with db.transaction():
        for role, password in (
            ("neodesk_reader", reader_password), ("neodesk_collector", collector_password)
        ):
            name = sql.Identifier(role)
            if not db.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone():
                db.execute(sql.SQL("CREATE ROLE {} LOGIN").format(name))
            db.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(name, sql.Literal(password)))
        grant_permissions(db)


def grant_permissions(db):
    roles = {row["rolname"] for row in db.execute("""
        SELECT rolname FROM pg_roles WHERE rolname IN ('neodesk_reader', 'neodesk_collector')
        """)}
    for role in roles:
        name = sql.Identifier(role)
        db.execute(sql.SQL("GRANT USAGE ON SCHEMA fno TO {}").format(name))
        db.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA fno TO {}").format(name))
    if "neodesk_collector" in roles:
        db.execute("""GRANT INSERT, UPDATE ON fno.instruments, fno.quotes_latest,
                      fno.quotes_history, fno.collector_health, fno.strategy_runs, fno.ban_reports TO neodesk_collector""")
        db.execute("""GRANT INSERT, DELETE ON fno.strategy_opportunities TO neodesk_collector""")
        db.execute("""GRANT INSERT ON fno.strategy_opportunity_legs TO neodesk_collector""")
        db.execute("""GRANT DELETE ON fno.quotes_history TO neodesk_collector""")


def save_catalogue(db, instruments):
    if not instruments:
        raise ValueError("Refusing to replace the catalogue with no instruments")
    with db.transaction(), db.cursor() as cursor:
        db.execute("UPDATE fno.instruments SET active=false WHERE active")
        cursor.executemany("""
            INSERT INTO fno.instruments
            (id, segment, token, underlying, symbol, kind, expiry, strike, option_type, lot_size, instrument_type)
            VALUES (%(id)s, %(segment)s, %(token)s, %(underlying)s, %(symbol)s,
                    %(kind)s, %(expiry)s, %(strike)s, %(option_type)s, %(lot_size)s, %(instrument_type)s)
            ON CONFLICT (id) DO UPDATE SET
                token=excluded.token, lot_size=excluded.lot_size,
                instrument_type=excluded.instrument_type, active=true
            """, [{"instrument_type": None, **row} for row in instruments])


def save_quotes(db, rows):
    if not rows:
        return
    with db.transaction(), db.cursor() as cursor:
        cursor.executemany("""
            INSERT INTO fno.quotes_latest AS q VALUES
                (%(instrument_id)s, %(source)s, %(observed_at)s, %(received_at)s, %(order_at)s, %(payload)s)
            ON CONFLICT (instrument_id) DO UPDATE SET
                source=excluded.source, observed_at=excluded.observed_at,
                received_at=excluded.received_at, order_at=excluded.order_at, payload=excluded.payload
            WHERE (excluded.order_at,
                   excluded.source='stream', excluded.received_at)
                > (q.order_at, q.source='stream', q.received_at)
            """, [{**row, "order_at": row.get("order_at") or row["observed_at"] or row["received_at"],
               "payload": Jsonb(row["payload"])} for row in rows])
        if cursor.rowcount:
            db.execute("SELECT pg_notify(%s, '')", (REFRESH_CHANNEL,))


def sample_history(db, now):
    db.execute("""
        INSERT INTO fno.quotes_history
        SELECT q.instrument_id, date_trunc('minute', q.received_at), q.source,
               q.observed_at, q.received_at, q.order_at, q.payload
        FROM fno.quotes_latest q JOIN fno.instruments i ON i.id=q.instrument_id
        WHERE i.active AND q.received_at > %s::timestamptz - interval '2 minutes'
        ON CONFLICT (instrument_id, sampled_at) DO UPDATE SET
            source=excluded.source, observed_at=excluded.observed_at,
            received_at=excluded.received_at, order_at=excluded.order_at, payload=excluded.payload
        WHERE excluded.received_at > fno.quotes_history.received_at
        """, (now,))


def prune_history(db, cutoff):
    """Delete one bounded batch of quote samples older than the cutoff."""
    return db.execute("""
        WITH expired AS MATERIALIZED (
            SELECT ctid FROM fno.quotes_history
            WHERE sampled_at < %s ORDER BY sampled_at LIMIT 20000
        )
        DELETE FROM fno.quotes_history WHERE ctid = ANY(ARRAY(SELECT ctid FROM expired))
        """, (cutoff,)).rowcount


def health(db, state, details):
    with db.transaction():
        db.execute("""
            INSERT INTO fno.collector_health (state, details) VALUES (%s, %s)
            ON CONFLICT (id) DO UPDATE SET
               state=excluded.state,
               details=CASE WHEN excluded.state IN ('market_closed', 'stopped', 'degraded')
                   THEN fno.collector_health.details || excluded.details ELSE excluded.details END,
               updated_at=now()
            """, (state, Jsonb(details)))
        db.execute("SELECT pg_notify(%s, '')", (REFRESH_CHANNEL,))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configure-roles", action="store_true")
    args = parser.parse_args()
    with connect(os.environ["DATABASE_URL"]) as db:
        migrate(db)
        if args.configure_roles:
            configure_roles(db, os.environ["FNO_READER_PASSWORD"], os.environ["FNO_COLLECTOR_PASSWORD"])


if __name__ == "__main__":
    main()

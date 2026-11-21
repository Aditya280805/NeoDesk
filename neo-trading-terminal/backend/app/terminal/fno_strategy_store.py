"""Persistence for versioned strategy runs and their ordered contract legs."""
from uuid import uuid4

from psycopg.types.json import Jsonb


def list_definitions(db):
    return db.execute("""
        SELECT strategy_key, display_name, calculator_version FROM fno.strategy_definitions
        WHERE enabled ORDER BY strategy_key
        """).fetchall()


def start_run(db, strategy_key, cutoff, source):
    run_id = uuid4()
    row = db.execute("""
        INSERT INTO fno.strategy_runs (id, strategy_key, calculator_version, input_cutoff, source)
        SELECT %s, strategy_key, calculator_version, %s, %s
        FROM fno.strategy_definitions WHERE strategy_key=%s AND enabled
        RETURNING id
        """, (run_id, cutoff, source, strategy_key)).fetchone()
    if row is None:
        raise ValueError("Strategy is not registered or enabled")
    return row["id"]


def stage_opportunities(db, run_id, opportunities, coverage, exclusion_counts):
    opportunity_rows, leg_rows = [], []
    for opportunity in opportunities:
        identifier = uuid4()
        legs = opportunity["legs"]
        if not legs:
            raise ValueError("A strategy opportunity requires at least one leg")
        opportunity_rows.append((
            identifier, run_id, opportunity["underlying"], opportunity.get("expiry"),
            Jsonb(opportunity["metrics"]), list(opportunity.get("flags", ())),
        ))
        leg_rows.extend((identifier, index, leg["instrument_id"], leg["side"], leg["quantity"])
                        for index, leg in enumerate(legs))
    with db.transaction(), db.cursor() as cursor:
        run = db.execute("SELECT status FROM fno.strategy_runs WHERE id=%s FOR UPDATE", (run_id,)).fetchone()
        if run is None or run["status"] != "RUNNING":
            raise ValueError("Only a running strategy run can receive candidates")
        db.execute("DELETE FROM fno.strategy_opportunities WHERE run_id=%s", (run_id,))
        cursor.executemany("""
            INSERT INTO fno.strategy_opportunities (id, run_id, underlying, expiry, metrics, flags)
            VALUES (%s, %s, %s, %s, %s, %s)
            """, opportunity_rows)
        cursor.executemany("""
            INSERT INTO fno.strategy_opportunity_legs (opportunity_id, leg_index, instrument_id, side, quantity)
            VALUES (%s, %s, %s, %s, %s)
            """, leg_rows)
        db.execute("""
            UPDATE fno.strategy_runs SET coverage=%s, exclusion_counts=%s WHERE id=%s
            """, (Jsonb(coverage), Jsonb(exclusion_counts), run_id))


def read_run(db, run_id):
    return db.execute("""
        SELECT r.*, coalesce((
            SELECT jsonb_agg(to_jsonb(op) ORDER BY op.id)
            FROM (
                SELECT o.id, o.underlying, o.expiry, o.metrics, o.flags,
                       coalesce(jsonb_agg(jsonb_build_object(
                           'instrument_id', l.instrument_id, 'side', l.side, 'quantity', l.quantity::text
                       ) ORDER BY l.leg_index) FILTER (WHERE l.opportunity_id IS NOT NULL), '[]') AS legs
                FROM fno.strategy_opportunities o
                LEFT JOIN fno.strategy_opportunity_legs l ON l.opportunity_id=o.id
                WHERE o.run_id=r.id GROUP BY o.id
            ) op
        ), '[]') AS opportunities
        FROM fno.strategy_runs r WHERE r.id=%s
        """, (run_id,)).fetchone()

"""Persistence for versioned strategy runs and their ordered contract legs."""
from uuid import uuid4

from app.terminal.fno_store import REFRESH_CHANNEL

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


def publish_run(db, run_id, opportunities, coverage, exclusion_counts):
    """All rows and the completion marker become visible in the same commit."""
    with db.transaction():
        stage_opportunities(db, run_id, opportunities, coverage, exclusion_counts)
        db.execute("""
            UPDATE fno.strategy_runs SET status='COMPLETED', completed_at=clock_timestamp() WHERE id=%s
            """, (run_id,))
        db.execute("SELECT pg_notify(%s, '')", (REFRESH_CHANNEL,))


def fail_run(db, run_id):
    db.execute("""
        UPDATE fno.strategy_runs SET status='FAILED', completed_at=clock_timestamp()
        WHERE id=%s AND status='RUNNING'
        """, (run_id,))


def read_run(db, run_id):
    return _read_run(db, run_id)


from app.terminal.fno_covered_call import BLOCKING_FLAGS

RETURN_METRICS = ("gross_premium_yield_pct", "annualized_yield_pct", "if_called_return_pct")


def read_completed_page(db, strategy_key, *, run_id=None, offset=0, limit=50,
                        include_flagged=False, underlying=None, expiry=None, sort_by=RETURN_METRICS[0]):
    if not 1 <= limit <= 100 or offset < 0:
        raise ValueError("Invalid strategy page bounds")
    if sort_by not in RETURN_METRICS:
        raise ValueError("Invalid strategy return sort")
    return _read_run(db, run_id, strategy_key, offset=offset, limit=limit,
                     include_flagged=include_flagged, underlying=underlying, expiry=expiry, sort_by=sort_by)


def read_completed_opportunity(db, strategy_key, run_id, opportunity_id):
    if run_id is None or opportunity_id is None:
        raise ValueError("A completed run and opportunity ID are required")
    run = _read_run(db, run_id, strategy_key, opportunity_id=opportunity_id)
    return run if run and run["opportunities"] else None


def _read_run(db, run_id, strategy_key=None, *, offset=0, limit=None, include_flagged=True,
              opportunity_id=None, underlying=None, expiry=None, sort_by=RETURN_METRICS[0]):
    return db.execute("""
        WITH selected AS (
            SELECT * FROM fno.strategy_runs
            WHERE (%(run_id)s::uuid IS NULL OR id=%(run_id)s)
              AND (%(strategy_key)s::text IS NULL OR (strategy_key=%(strategy_key)s AND status='COMPLETED'))
            ORDER BY input_cutoff DESC, id DESC LIMIT 1
        ), classified AS (
            SELECT o.*, CASE WHEN selected.strategy_key='covered_call'
                THEN o.flags && %(blocking)s::text[] ELSE cardinality(o.flags)>0 END AS blocked
            FROM fno.strategy_opportunities o JOIN selected ON selected.id=o.run_id
        ), filtered AS (
            SELECT o.* FROM classified o
            WHERE (%(include_flagged)s OR NOT o.blocked)
              AND (%(opportunity_id)s::uuid IS NULL OR o.id=%(opportunity_id)s)
              AND (%(underlying)s::text IS NULL OR o.underlying=%(underlying)s)
              AND (%(expiry)s::date IS NULL OR o.expiry=%(expiry)s)
        )
        SELECT r.*, (SELECT count(*) FROM filtered) AS total, coalesce((
            SELECT jsonb_agg(to_jsonb(op) ORDER BY op.blocked,
                             CASE WHEN r.strategy_key='covered_call'
                                  THEN (op.metrics->>%(sort_by)s)::numeric END DESC NULLS LAST,
                             op.metrics->>'call_contract_id', op.id)
            FROM (
                SELECT o.id, o.underlying, o.expiry,
                       CASE WHEN %(summary_only)s THEN o.metrics - 'analysis_quotes' ELSE o.metrics END AS metrics,
                       o.flags, o.blocked,
                       coalesce(jsonb_agg(jsonb_build_object(
                           'instrument_id', l.instrument_id, 'side', l.side, 'quantity', l.quantity::text
                       ) ORDER BY l.leg_index) FILTER (WHERE l.opportunity_id IS NOT NULL), '[]') AS legs
                FROM filtered o
                LEFT JOIN fno.strategy_opportunity_legs l ON l.opportunity_id=o.id
                GROUP BY o.id, o.underlying, o.expiry, o.metrics, o.flags, o.blocked ORDER BY o.blocked,
                    CASE WHEN r.strategy_key='covered_call'
                         THEN (o.metrics->>%(sort_by)s)::numeric END DESC NULLS LAST,
                    o.metrics->>'call_contract_id', o.id
                LIMIT %(limit)s OFFSET %(offset)s
            ) op
        ), '[]') AS opportunities
        FROM selected r
        """, dict(blocking=list(BLOCKING_FLAGS), run_id=run_id, strategy_key=strategy_key, offset=offset, limit=limit,
                  include_flagged=include_flagged, opportunity_id=opportunity_id,
                  underlying=underlying, expiry=expiry, sort_by=sort_by,
                  summary_only=strategy_key is not None and opportunity_id is None)).fetchone()

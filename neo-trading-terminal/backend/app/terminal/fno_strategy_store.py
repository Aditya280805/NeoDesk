"""Persistence for versioned strategy runs and their ordered contract legs."""
from decimal import Decimal
from uuid import uuid4

from psycopg.types.json import Jsonb

from app.terminal.fno_covered_call import BLOCKING_FLAGS
from app.terminal.fno_store import REFRESH_CHANNEL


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


RETURN_METRICS = ("annualized_yield_pct", "gross_premium_yield_pct", "if_called_return_pct",
                  "downside_cushion_pct", "prob_called", "risk_adjusted_yield")


def read_completed_page(db, strategy_key, *, run_id=None, offset=0, limit=50,
                        include_flagged=False, underlying=None, expiry=None, sort_by=RETURN_METRICS[0],
                         min_days=7, max_days=None, min_cushion_pct=None, max_prob_called=None,
                         min_liquidity=None, holdings_only=False, holdings=None):
    if not 1 <= limit <= 100 or offset < 0:
        raise ValueError("Invalid strategy page bounds")
    if sort_by not in RETURN_METRICS:
        raise ValueError("Invalid strategy return sort")
    return _read_run(db, run_id, strategy_key, offset=offset, limit=limit,
                     include_flagged=include_flagged, underlying=underlying, expiry=expiry, sort_by=sort_by,
                     min_days=min_days, max_days=max_days, min_cushion_pct=min_cushion_pct,
                     max_prob_called=max_prob_called, min_liquidity=min_liquidity,
                     holdings_only=holdings_only, holdings=holdings)


def read_completed_opportunity(db, strategy_key, run_id, opportunity_id):
    if run_id is None or opportunity_id is None:
        raise ValueError("A completed run and opportunity ID are required")
    run = _read_run(db, run_id, strategy_key, opportunity_id=opportunity_id)
    return run if run and run["opportunities"] else None


def _read_run(db, run_id, strategy_key=None, *, offset=0, limit=None, include_flagged=True,
              opportunity_id=None, underlying=None, expiry=None, sort_by=RETURN_METRICS[0],
              min_days=7, max_days=None, min_cushion_pct=None, max_prob_called=None,
              min_liquidity=None, holdings_only=False, holdings=None):
    run = db.execute("""
        WITH selected AS (
            SELECT * FROM fno.strategy_runs
            WHERE (%(run_id)s::uuid IS NULL OR id=%(run_id)s)
              AND (%(strategy_key)s::text IS NULL OR (strategy_key=%(strategy_key)s AND status='COMPLETED'))
            ORDER BY input_cutoff DESC, id DESC LIMIT 1
        ), classified AS (
            SELECT o.*, CASE WHEN selected.strategy_key='covered_call'
                THEN o.flags && %(blocking)s::text[] ELSE cardinality(o.flags)>0 END AS blocked
            FROM fno.strategy_opportunities o JOIN selected ON selected.id=o.run_id
        ), evaluated AS (
            SELECT o.*, CASE
                WHEN %(underlying)s::text IS NOT NULL AND o.underlying<>%(underlying)s THEN 'underlying'
                WHEN %(expiry)s::date IS NOT NULL AND o.expiry<>%(expiry)s THEN 'expiry'
                WHEN NOT %(apply_filters)s THEN NULL
                WHEN ((metrics->>'days_remaining')::int >= %(min_days)s) IS NOT TRUE THEN 'min_days'
                WHEN %(max_days)s::int IS NOT NULL AND ((metrics->>'days_remaining')::int <= %(max_days)s) IS NOT TRUE THEN 'max_days'
                WHEN %(cushion)s::numeric IS NOT NULL AND ((metrics->>'downside_cushion_pct')::numeric >= %(cushion)s) IS NOT TRUE THEN 'min_cushion_pct'
                WHEN %(prob)s::numeric IS NOT NULL AND ((metrics->>'prob_called')::numeric <= %(prob)s) IS NOT TRUE THEN 'max_prob_called'
                WHEN %(liquidity)s::int IS NOT NULL AND ((metrics->>'liquidity_score')::numeric >= %(liquidity)s) IS NOT TRUE THEN 'min_liquidity'
                WHEN %(owned)s AND (%(unknown)s OR (h.item IS NOT NULL AND
                    (h.item->>'additional_lots' IS NULL OR h.item->>'free_shares' IS NULL))) THEN 'coverage_unknown'
                WHEN %(owned)s AND (h.item IS NULL OR (h.item->>'additional_lots')::int <= 0
                    OR (metrics->>'lot_size') IS NULL OR (metrics->>'lot_size')::int <= 0
                    OR (h.item->>'free_shares')::numeric < (metrics->>'lot_size')::int) THEN 'insufficient_shares'
            END AS reason
            FROM classified o
            CROSS JOIN LATERAL (SELECT %(holdings)s::jsonb -> o.underlying AS item) h
            WHERE (%(include_flagged)s OR NOT o.blocked)
              AND (%(opportunity_id)s::uuid IS NULL OR o.id=%(opportunity_id)s)
        ), filtered AS (
            SELECT * FROM evaluated WHERE reason IS NULL
        )
        SELECT r.*, coalesce((SELECT jsonb_object_agg(reason, n) FROM (
            SELECT reason, count(*) AS n FROM evaluated WHERE reason IS NOT NULL GROUP BY reason
        ) counts), '{}'::jsonb) AS filter_exclusions, (SELECT count(*) FROM filtered) AS total, coalesce((
            SELECT jsonb_agg(to_jsonb(op) ORDER BY op.blocked, cardinality(op.flags) > 0,
                             CASE WHEN r.strategy_key='covered_call'
                                  THEN %(direction)s * (op.metrics->>%(sort_by)s)::numeric END DESC NULLS LAST,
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
                GROUP BY o.id, o.underlying, o.expiry, o.metrics, o.flags, o.blocked ORDER BY o.blocked, cardinality(o.flags) > 0,
                    CASE WHEN r.strategy_key='covered_call'
                         THEN %(direction)s * (o.metrics->>%(sort_by)s)::numeric END DESC NULLS LAST,
                    o.metrics->>'call_contract_id', o.id
                LIMIT %(limit)s OFFSET %(offset)s
            ) op
        ), '[]') AS opportunities
        FROM selected r
        """, dict(blocking=list(BLOCKING_FLAGS), run_id=run_id, strategy_key=strategy_key, offset=offset, limit=limit,
                  include_flagged=include_flagged, opportunity_id=opportunity_id,
                  underlying=underlying, expiry=expiry, sort_by=sort_by,
                  direction=-1 if sort_by == "prob_called" else 1,
                  apply_filters=strategy_key == "covered_call" and opportunity_id is None,
                  min_days=min_days, max_days=max_days, cushion=min_cushion_pct, prob=max_prob_called,
                  liquidity=min_liquidity, owned=holdings_only, unknown=holdings is None,
                  holdings=Jsonb(holdings or {}),
                  summary_only=strategy_key is not None and opportunity_id is None)).fetchone()
    if run and holdings_only:
        for row in run["opportunities"]:
            item = holdings[row["underlying"]]
            row.update(held_shares=item["held_shares"], free_shares=item["free_shares"],
                       lots_coverable=min(item["additional_lots"], int(Decimal(item["free_shares"]) // row["metrics"]["lot_size"])))
    return run

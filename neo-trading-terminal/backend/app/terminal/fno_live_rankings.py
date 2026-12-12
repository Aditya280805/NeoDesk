"""Read-only strategy calculations with a bounded, process-local page cache."""
from collections import deque
from datetime import datetime, time, timedelta
from decimal import Decimal
from threading import Lock
from time import monotonic
from uuid import uuid4

from app.terminal.catalogue import IST
from app.terminal.fno_ban import load_ban_report
from app.terminal.fno_covered_call import BLOCKING_FLAGS, covered_call_candidates

_recent = deque(maxlen=3)
_lock = Lock()


def snapshot(db, dsn, definition, now, market, run_id=None, rate_percent=None):
    with _lock:
        if definition["strategy_key"] != "covered_call":
            return None
        for source, created, run in reversed(_recent):
            if source == dsn and (run["id"] == run_id or (run_id is None and run.get("rate_percent") == rate_percent and monotonic() - created < 60)):
                return run
        if run_id:
            return None
        saved_at = db.execute("SELECT max(received_at) AS saved_at FROM fno.quotes_latest").fetchone()["saved_at"]
        if saved_at is None:
            return None
        rows = db.execute("""
            SELECT i.*, q.order_at, q.observed_at, q.payload, q.source AS quote_source
            FROM fno.instruments i LEFT JOIN fno.quotes_latest q ON i.id=q.instrument_id
            WHERE i.active AND (i.kind='EQUITY' OR i.option_type='CE')
        """).fetchall()
        calculated_at = now
        input_cutoff = min(calculated_at, saved_at)
        if market["state"] in {"stale", "market_closed"}:
            now = input_cutoff
        session = now.astimezone(IST).date()
        ban = load_ban_report(db, session)
        close = datetime.combine(session, time(15, 30), IST)
        if market.get("session_close"):
            reported_close = datetime.fromisoformat(market["session_close"])
            if reported_close.astimezone(IST).date() == session:
                close = reported_close
        candidates, coverage, exclusions = covered_call_candidates(
            rows, ban["banned_symbols"] if ban else None, now, close,
            timedelta(seconds=market["freshness_seconds"]), rate_percent)
        coverage["mwpl_evidence"] = {k: ban[k] for k in ("source_url", "effective_session", "retrieved_at", "content_sha256")} if ban else None
        for row in candidates:
            row.update(id=str(uuid4()), expiry=row["expiry"].isoformat())
            for leg in row["legs"]:
                leg["quantity"] = str(leg["quantity"])
        run = dict(rate_percent=rate_percent, id=uuid4(), strategy_key="covered_call", calculator_version=definition["calculator_version"],
                   input_cutoff=input_cutoff, started_at=calculated_at, completed_at=datetime.now(calculated_at.tzinfo), status="COMPLETED",
                   source="kotak-postgresql", coverage=coverage, exclusion_counts=exclusions, opportunities=candidates)
        _recent.append((dsn, monotonic(), run))
        return run


def page(run, offset, limit, underlying, expiry, sort_by, include_flagged):
    rows = [r for r in run["opportunities"] if (include_flagged or BLOCKING_FLAGS.isdisjoint(r["flags"]))
            and (not underlying or r["underlying"] == underlying) and (not expiry or r["expiry"] == str(expiry))]
    def order(row):
        value = row["metrics"][sort_by]
        return bool(BLOCKING_FLAGS.intersection(row["flags"])), value is None, -Decimal(value or "0"), row["metrics"]["call_contract_id"]
    rows.sort(key=order)
    return dict(run, total=len(rows), opportunities=[
        dict(row, blocked=bool(BLOCKING_FLAGS.intersection(row["flags"])), metrics={k: v for k, v in row["metrics"].items() if k != "analysis_quotes"})
        for row in rows[offset:offset + limit]])

"""Collect consistent ranking inputs and publish a complete Covered Call run."""
import csv
import logging
from datetime import datetime

import httpx

from app.terminal.catalogue import IST
from app.terminal.fno_ban import fetch_ban_report, load_ban_report, save_ban_report
from app.terminal.fno_covered_call import covered_call_candidates
from app.terminal.fno_store import connect
from app.terminal.fno_strategy_store import fail_run, publish_run, start_run

log = logging.getLogger(__name__)


def run_covered_call(dsn, session_date, expiry_session_close, max_age, rate_percent=None):
    with connect(dsn) as db:
        if load_ban_report(db, session_date) is None:
            try:
                save_ban_report(db, fetch_ban_report(session_date))
            except (httpx.HTTPError, csv.Error, ValueError):
                log.warning("NSE F&O ban evidence is unavailable for session %s.", session_date)
        with db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            cutoff = db.execute("SELECT transaction_timestamp() AS at").fetchone()["at"]
            if cutoff.astimezone(IST).date() != session_date or cutoff >= expiry_session_close:
                return None
            ban = load_ban_report(db, session_date)
            health = db.execute("SELECT details FROM fno.collector_health").fetchone()
            stream_budget = health["details"].get("stream_budget") if health else None
            rows = db.execute("""
                SELECT i.*, q.order_at, q.observed_at, q.payload, q.source AS quote_source
                FROM fno.instruments i LEFT JOIN fno.quotes_latest q
                  ON q.instrument_id=i.id AND q.order_at <= %s
                WHERE i.active AND (i.kind='EQUITY' OR i.option_type IN ('CE','PE'))
                """, (cutoff,)).fetchall()
        run_id = start_run(db, "covered_call", cutoff, "kotak-postgresql")
        try:
            banned_symbols = ban["banned_symbols"] if ban else None
            opportunities, coverage, exclusions = covered_call_candidates(
                rows, banned_symbols, cutoff, expiry_session_close, max_age, rate_percent, stream_budget
            )
            coverage["mwpl_evidence"] = ({
                "source_url": ban["source_url"], "effective_session": ban["effective_session"].isoformat(),
                "retrieved_at": ban["retrieved_at"].isoformat(), "sha256": ban["content_sha256"],
            } if ban else None)
            publish_run(db, run_id, opportunities, coverage, exclusions)
        except Exception:
            fail_run(db, run_id)
            raise
        return run_id

"""Read-only strategy calculations with a bounded, process-local page cache."""
from collections import Counter, deque
from datetime import datetime, time, timedelta
from decimal import Decimal
from threading import Lock
from time import monotonic
from uuid import uuid4

from app.terminal.catalogue import IST
from app.terminal.fno_collar import COLLAR_BLOCKING_FLAGS, collar_candidates
from app.terminal.fno_ban import load_ban_report
from app.terminal.fno_covered_call import BLOCKING_FLAGS, covered_call_candidates

_recent = {key: deque(maxlen=3) for key in ("covered_call", "collar")}
_lock = Lock()


def snapshot(db, dsn, definition, now, market, run_id=None, rate_percent=None):
    with _lock:
        key = definition["strategy_key"]
        calculate = {"covered_call": covered_call_candidates, "collar": collar_candidates}.get(key)
        if calculate is None:
            return None
        for source, created, run in reversed(_recent[key]):
            reusable = run_id is None and run.get("rate_percent") == rate_percent and monotonic() - created < 60
            if source == dsn and (run["id"] == run_id or reusable):
                return run
        if run_id:
            return None
        saved_at = db.execute("SELECT max(received_at) AS saved_at FROM fno.quotes_latest").fetchone()["saved_at"]
        if saved_at is None:
            return None
        rows = db.execute("""
            SELECT i.*, q.order_at, q.observed_at, q.payload, q.source AS quote_source
            FROM fno.instruments i LEFT JOIN fno.quotes_latest q ON i.id=q.instrument_id
            WHERE i.active AND (i.kind='EQUITY' OR i.option_type IN ('CE','PE'))
        """).fetchall()
        calculated_at = now
        input_cutoff = min(calculated_at, saved_at)
        if market["state"] in {"stale", "market_closed"}:
            # For historical replay only, account for small exchange/local clock
            # differences without admitting future timestamps to a live ranking.
            input_cutoff = max([input_cutoff] + [
                r["order_at"] for r in rows if r.get("order_at")
                and input_cutoff < r["order_at"] <= min(calculated_at, saved_at + timedelta(seconds=2))
                and r["order_at"].astimezone(IST).date() == input_cutoff.astimezone(IST).date()
            ])
            now = input_cutoff
        session = now.astimezone(IST).date()
        ban = load_ban_report(db, session)
        close = datetime.combine(session, time(15, 30), IST)
        if market.get("session_close"):
            reported_close = datetime.fromisoformat(market["session_close"])
            if reported_close.astimezone(IST).date() == session:
                close = reported_close
        candidates, coverage, exclusions = calculate(
            rows, ban["banned_symbols"] if ban else None, now, close,
            timedelta(seconds=market["freshness_seconds"]), rate_percent, market.get("stream_budget"))
        coverage["mwpl_evidence"] = {k: ban[k] for k in ("source_url", "effective_session", "retrieved_at", "content_sha256")} if ban else None
        for row in candidates:
            row.update(id=str(uuid4()), expiry=row["expiry"].isoformat())
            for leg in row["legs"]:
                leg["quantity"] = str(leg["quantity"])
        run = dict(rate_percent=rate_percent, id=uuid4(), strategy_key=key, calculator_version=definition["calculator_version"],
                   input_cutoff=input_cutoff, started_at=calculated_at, completed_at=datetime.now(calculated_at.tzinfo), status="COMPLETED",
                   source="kotak-postgresql", coverage=coverage, exclusion_counts=exclusions, opportunities=candidates)
        _recent[key].append((dsn, monotonic(), run))
        return run


def page(run, offset, limit, underlying, expiry, sort_by, include_flagged, *,
         min_days=7, max_days=None, min_cushion_pct=None, max_prob_called=None,
         min_liquidity=None, holdings_only=False, holdings=None, max_loss_pct=None):
    excluded = Counter()
    rows = []
    limits = [
        ("max_loss_pct", "max_loss_pct", max_loss_pct, False),
        ("min_days", "days_remaining", min_days, True),
        ("max_days", "days_remaining", max_days, False),
        ("min_cushion_pct", "downside_cushion_pct", min_cushion_pct, True),
        ("max_prob_called", "prob_called", max_prob_called, False),
        ("min_liquidity", "liquidity_score", min_liquidity, True),
    ]
    blocking_flags = COLLAR_BLOCKING_FLAGS if run.get("strategy_key") == "collar" else BLOCKING_FLAGS
    for row in run["opportunities"]:
        m = row["metrics"]
        if (run.get("strategy_key") == "collar" and m.get("net_credit_pct") is None
                and m.get("annualized_net_yield") is not None and m.get("days_remaining")):
            # Runs saved before net premium existed: undo the 365 ÷ days scaling.
            row = dict(row, metrics=dict(m, net_credit_pct=str(
                Decimal(m["annualized_net_yield"]) * int(m["days_remaining"]) / 365)))
        blocked = not blocking_flags.isdisjoint(row["flags"])
        if blocked and not include_flagged:
            continue
        if underlying and row["underlying"] != underlying:
            excluded["underlying"] += 1
            continue
        if expiry and row["expiry"] != str(expiry):
            excluded["expiry"] += 1
            continue
        metrics = row["metrics"]
        for name, key, bound, minimum in limits:
            if bound is None:
                continue
            value = metrics.get(key)
            if value is None or (Decimal(value) < Decimal(bound) if minimum else Decimal(value) > Decimal(bound)):
                excluded[name] += 1
                break
        else:
            item = dict(row, blocked=blocked)
            if holdings_only:
                holding = (holdings or {}).get(row["underlying"], {})
                lots = holding.get("additional_lots", 0)
                if holdings is None or lots is None or (holding and holding.get("free_shares") is None):
                    excluded["coverage_unknown"] += 1
                    continue
                lot = metrics.get("lot_size")
                if not lots or not lot or Decimal(holding["free_shares"]) < lot:
                    excluded["insufficient_shares"] += 1
                    continue
                item.update(held_shares=holding["held_shares"], free_shares=holding["free_shares"],
                            lots_coverable=min(lots, int(Decimal(holding["free_shares"]) // lot)))
            rows.append(item)

    def order(row):
        value = row["metrics"].get(sort_by)
        direction = 1 if sort_by == "prob_called" else -1
        # Clean rows first, then soft-flagged (shown with warnings), then blocked.
        return row["blocked"], bool(row["flags"]), value is None, direction * Decimal(value or "0"), row["metrics"]["call_contract_id"], row["metrics"].get("put_contract_id", "")

    rows.sort(key=order)
    return dict(run, total=len(rows), filter_exclusions=dict(excluded), opportunities=[
        dict(row, metrics={k: v for k, v in row["metrics"].items() if k != "analysis_quotes"})
        for row in rows[offset:offset + limit]])

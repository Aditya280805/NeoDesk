"""Read the collector's saved market data without accessing broker sessions."""
from datetime import UTC, datetime, timedelta

from app.terminal.catalogue import IST
from app.terminal.fno_store import connect


class FnoReadService:
    def __init__(self, dsn):
        self.dsn = dsn

    @staticmethod
    def metadata(db, now):
        row = db.execute("SELECT state, updated_at, details FROM fno.collector_health").fetchone()
        details = row["details"] if row else {}
        state = row["state"] if row else "unavailable"
        freshness = details.get("freshness_seconds", 120)
        last_quote_at = details.get("last_quote_received_at")
        cutoff = now - timedelta(seconds=freshness)
        session_state = "unknown"
        if row and row["updated_at"] >= cutoff:
            if state == "market_closed":
                session_state = "closed"
            elif state in {"collecting", "degraded", "stale"}:
                session_state = "open"
        if state != "unavailable" and (session_state == "unknown" or state == "degraded"):
            state = "stale" if last_quote_at else "unavailable"
        elif state == "collecting":
            eligible = details.get("contracts", 0)
            fresh = details.get("fresh_contracts", 0)
            if last_quote_at and datetime.fromisoformat(last_quote_at) < cutoff:
                state = "stale"
            elif not fresh:
                state = "stale" if last_quote_at else "unavailable"
            else:
                state = "live" if fresh == eligible else "partial"
        return {
            "source": "kotak",
            "stream_budget": details.get("stream_budget"),
            "state": state,
            "session_state": session_state,
              "session_close": details.get("session_close"),
            "updated_at": row["updated_at"] if row else None,
            "freshness_seconds": freshness,
            "last_quote_received_at": details.get("last_quote_received_at"),
            "coverage": {
                "eligible": details.get("contracts", 0),
                "fresh": details.get("fresh_contracts", 0) if state in {"live", "partial"} else 0,
            },
        }

    def status(self):
        with connect(self.dsn) as db:
            return self.metadata(db, datetime.now(UTC))

    def expiries(self, underlying):
        now = datetime.now(UTC)
        with connect(self.dsn) as db, db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            rows = db.execute("""
                SELECT DISTINCT expiry FROM fno.instruments
                WHERE active AND segment='nse_fo' AND kind='OPTION'
                  AND underlying=%s AND expiry >= %s ORDER BY expiry
                """, (underlying, now.astimezone(IST).date())).fetchall()
            return {**self.metadata(db, now), "underlying": underlying,
                    "expiries": [row["expiry"] for row in rows]}

    def chain(self, underlying, expiry):
        now = datetime.now(UTC)
        with connect(self.dsn) as db, db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            result = self.metadata(db, now)
            rows = db.execute("""
                SELECT i.id, i.symbol, i.option_type, i.strike, i.lot_size,
                       q.source AS quote_source, q.observed_at, q.received_at, q.order_at, q.payload AS quote
                FROM fno.instruments i LEFT JOIN fno.quotes_latest q ON q.instrument_id=i.id
                WHERE i.active AND i.segment='nse_fo' AND i.kind='OPTION' AND i.underlying=%s
                  AND i.expiry=%s AND i.expiry >= %s
                ORDER BY i.strike, i.option_type, i.id
                """, (underlying, expiry, now.astimezone(IST).date())).fetchall()
            spot = db.execute("""
                SELECT q.received_at, q.payload->>'ltp' AS price
                FROM fno.instruments i JOIN fno.quotes_latest q ON q.instrument_id=i.id
                WHERE i.active AND i.segment='nse_cm' AND i.kind='EQUITY' AND i.underlying=%s
                ORDER BY i.id LIMIT 2
                """, (underlying,)).fetchall()
        equity = spot[0] if len(spot) == 1 else None
        cutoff = now - timedelta(seconds=result["freshness_seconds"])
        for row in rows:
            order_at = row.pop("order_at")
            row["fresh"] = result["state"] in {"live", "partial"} and order_at is not None and order_at >= cutoff
        fresh = sum(row["fresh"] for row in rows)
        if result["state"] in {"live", "partial"}:
            result["state"] = ("unavailable" if not rows else "stale" if not fresh
                               else "live" if fresh == len(rows) else "partial")
        timestamps = [row["received_at"] for row in rows if row["received_at"]]
        if equity:
            timestamps.append(equity["received_at"])
        return {**result, "underlying": underlying, "expiry": expiry, "equity_quote": equity,
                "coverage": {"eligible": len(rows), "fresh": fresh},
                "latest_quote_at": max(timestamps, default=None),
                "contracts": rows}

    def evidence(self, underlying, expiry):
        from pydantic import ValidationError
        from app.terminal.options_market_contracts import MarketContract, MarketQuote, StrategyMarketEvidence

        now = datetime.now(UTC)
        today = now.astimezone(IST).date()
        with connect(self.dsn) as db, db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            rows = db.execute("""
                WITH chosen AS (
                    SELECT min(expiry) AS expiry FROM fno.instruments
                    WHERE active AND segment='nse_fo' AND kind='OPTION' AND underlying=%s
                      AND expiry >= %s AND (%s::date IS NULL OR expiry=%s)
                )
                SELECT i.segment, i.token, i.kind, i.option_type, i.expiry, i.strike, i.lot_size,
                       q.source, q.observed_at, q.received_at, q.order_at, q.payload
                FROM fno.instruments i CROSS JOIN chosen
                LEFT JOIN fno.quotes_latest q ON q.instrument_id=i.id
                WHERE i.active AND i.underlying=%s AND chosen.expiry IS NOT NULL
                  AND ((i.segment='nse_cm' AND i.kind='EQUITY')
                    OR (i.segment='nse_fo' AND i.kind='OPTION' AND i.expiry=chosen.expiry))
                ORDER BY i.expiry NULLS FIRST, i.strike, i.option_type, i.token
                LIMIT 501
                """, (underlying, today, expiry, expiry, underlying)).fetchall()
        if not rows:
            return None
        if len(rows) > 500:
            raise ValueError("Stored chain exceeds the strategy evidence limit.")

        stock_matches = sum(row["kind"] == "EQUITY" for row in rows)
        contracts, quotes, received = [], [], []
        invalid_quotes = 0
        for row in rows:
            identifier = f'{row["segment"]}|{row["token"]}'
            kind = {"CE": "call", "PE": "put"}.get(row["option_type"], "equity")
            lot = row["lot_size"]
            lot = lot if lot is not None and 0 < lot <= 1_000_000 else None
            contracts.append(MarketContract(
                instrument_id=identifier, underlying_id=f"NSE:{underlying}", kind=kind,
                expiry=row["expiry"], strike=row["strike"], lot_size=lot,
                identity_verified=stock_matches == 1 and lot is not None,
                basis="NSE cash and derivatives instrument-master match",
                provenance=("kotak-scrip-master", "PostgreSQL saved catalogue"),
            ))
            payload = row["payload"]
            if payload is None:
                continue
            try:
                quotes.append(MarketQuote(
                    contract_id=identifier, observed_at=row["order_at"],
                    exchange_timestamp=row["observed_at"], last=payload.get("ltp"),
                    bid=payload.get("bid"), ask=payload.get("ask"),
                    bid_quantity=payload.get("bid_quantity"), ask_quantity=payload.get("ask_quantity"),
                    volume=payload.get("volume"), open_interest=payload.get("open_interest"),
                    source=f'kotak-{row["source"]}', provenance=("PostgreSQL saved quote",),
                ))
                received.append(row["received_at"])
            except ValidationError:
                invalid_quotes += 1
        limitations = ["Settlement and contract deliverables are unverified.",
                       "REST retrieval time is not a verified exchange timestamp."]
        if invalid_quotes:
            limitations.append(f"{invalid_quotes} invalid quotes were omitted.")
        return StrategyMarketEvidence(
            observed_at=max(received, default=now), contracts=tuple(contracts), quotes=tuple(quotes),
            source="kotak-postgresql",
            completeness="complete" if len(quotes) == len(contracts) else "partial" if quotes else "unavailable",
            limitations=tuple(limitations),
        )

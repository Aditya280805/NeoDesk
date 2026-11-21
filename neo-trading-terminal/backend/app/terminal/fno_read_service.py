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
        if row and now - row["updated_at"] > timedelta(seconds=freshness):
            state = "stale"
        elif state == "collecting":
            state = "live" if details.get("fresh_contracts") == details.get("contracts") else "partial"
        return {
            "source": "kotak",
            "state": state,
            "updated_at": row["updated_at"] if row else None,
            "freshness_seconds": freshness,
            "last_quote_received_at": details.get("last_quote_received_at"),
            "coverage": {
                "eligible": details.get("contracts", 0),
                "fresh": details.get("fresh_contracts", 0) if state in {"live", "partial", "degraded"} else 0,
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
        cutoff = now - timedelta(seconds=result["freshness_seconds"])
        for row in rows:
            order_at = row.pop("order_at")
            row["fresh"] = order_at is not None and order_at >= cutoff
        fresh = sum(row["fresh"] for row in rows)
        if result["state"] in {"live", "partial"}:
            result["state"] = ("unavailable" if not rows else "stale" if not fresh
                               else "live" if fresh == len(rows) else "partial")
        return {**result, "underlying": underlying, "expiry": expiry,
                "coverage": {"eligible": len(rows), "fresh": fresh}, "contracts": rows}

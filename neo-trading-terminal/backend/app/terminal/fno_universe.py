"""NSE contract identities and deterministic stream allocation."""
import json
from collections import defaultdict, deque
from datetime import date
from decimal import Decimal


def catalogue(cash, derivatives, as_of: date):
    result = []
    keys = set()
    underlyings = set()
    for raw in derivatives:
        if raw["kind"] not in {"OPTION", "FUTURE"} or not raw.get("expiry"):
            continue
        expiry = date.fromisoformat(raw["expiry"])
        underlying = raw.get("underlying", "").strip().upper()
        if expiry < as_of or not underlying:
            continue
        option_type = raw.get("option_type", "").upper() if raw["kind"] == "OPTION" else None
        strike = Decimal(str(raw.get("strike", 0))) if option_type else None
        if raw["kind"] == "OPTION" and (option_type not in {"CE", "PE"} or strike <= 0):
            continue
        key = ("nse_fo", underlying, raw["kind"], expiry.isoformat(),
               option_type, str(strike.normalize()) if strike else None)
        if key in keys:
            raise ValueError("Duplicate derivative contract identity")
        keys.add(key)
        underlyings.add(underlying)
        raw_lot = raw.get("source_metadata", {}).get("lLotSize", "")
        lot = int(raw_lot) if raw_lot.isascii() and raw_lot.isdecimal() and len(raw_lot) <= 7 else 0
        result.append(dict(id=json.dumps(key), segment="nse_fo", token=raw["token"],
                           underlying=underlying, symbol=raw["symbol"], kind=raw["kind"],
                           expiry=expiry, strike=strike, option_type=option_type,
                           lot_size=lot or None, instrument_type=raw.get("instrument_type")))
    if not result:
        raise ValueError("No active NSE derivatives in catalogue")
    equities = []
    for raw in cash:
        symbol = raw.get("underlying", "").strip().upper()
        if (raw["kind"] != "EQUITY" or symbol not in underlyings or not raw.get("isin")
                or raw.get("identity_source_fields", {}).get("pGroup") != "EQ"):
            continue
        key = ("nse_cm", symbol, raw["isin"])
        if key in keys:
            raise ValueError("Duplicate cash instrument identity")
        keys.add(key)
        equities.append(dict(id=json.dumps(key), segment="nse_cm", token=raw["token"],
                             underlying=symbol, symbol=raw["symbol"], kind="EQUITY",
                             expiry=None, strike=None, option_type=None, lot_size=raw["lot_size"]))
    if not equities:
        raise ValueError("No matching NSE cash equities in catalogue")
    return equities + result


def stream_plan(rows, spots, entitlement):
    """Cash first, then take one eligible call per equity in each round."""
    budget = min(3000, max(0, entitlement))
    cash = sorted((r for r in rows if r["kind"] == "EQUITY"),
                  key=lambda r: (r["underlying"], r["id"]))
    selected = cash[:budget]
    equity_symbols = {r["underlying"] for r in cash}
    calls = defaultdict(list)
    for row in rows:
        if row.get("option_type") == "CE" and row["underlying"] in equity_symbols:
            calls[row["underlying"]].append(row)
    queues = deque()
    for symbol, candidates in sorted(calls.items()):
        expiries = sorted({r["expiry"] for r in candidates})[:2]
        spot = spots.get(symbol)
        if spot is None or spot <= 0:
            continue
        eligible = [r for r in candidates if r["expiry"] in expiries
                    and spot <= r["strike"] <= spot * Decimal("1.15")]
        if eligible:
            queues.append(deque(sorted(eligible, key=lambda r: (r["expiry"], r["strike"], r["id"]))))
    while queues and len(selected) < budget:
        queue = queues.popleft()
        selected.append(queue.popleft())
        if queue:
            queues.append(queue)
    ids = {r["id"] for r in selected}
    return selected, [r for r in rows if r["id"] not in ids]

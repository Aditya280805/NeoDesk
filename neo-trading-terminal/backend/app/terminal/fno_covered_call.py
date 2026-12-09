"""Deterministic Covered Call calculations over saved NSE observations."""
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal, InvalidOperation, localcontext

from app.terminal.catalogue import IST
from app.terminal.quant_compliance import published_mwpl_status

SPREAD_LIMIT = Decimal("0.15")


def _number(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() and 0 <= number <= Decimal("1e18") else None


def covered_call_returns(spot, bid, strike, lot, days):
    with localcontext() as ctx:
        ctx.prec = 38
        gross = bid / spot * 100
        return {
            "gross_premium_yield_pct": str(gross),
            "annualized_yield_pct": str(gross * 365 / days) if days else None,
            "if_called_return_pct": str((strike - spot + bid) / spot * 100),
            "gross_premium_per_lot": str(bid * lot),
        }


def _fresh(row, cutoff, age):
    stamp = row.get("order_at")
    return stamp is not None and timedelta() <= cutoff - stamp <= age


def _analysis_quote(row):
    token = row.get("token")
    identifier = f'{row["segment"]}|{token}' if token else row["id"]
    return dict(instrument_id=identifier, payload=row.get("payload"), source=row.get("quote_source"),
                observed_at=row['order_at'].isoformat() if row.get('order_at') else None,
                exchange_timestamp=row['observed_at'].isoformat() if row.get('observed_at') else None)


def covered_call_candidates(instruments, banned_symbols, cutoff, expiry_session_close, max_age):
    stocks = defaultdict(list)
    for row in instruments:
        if row["kind"] == "EQUITY" and row["segment"] == "nse_cm":
            stocks[row["underlying"]].append(row)
    banned = None if banned_symbols is None else set(banned_symbols)
    session = cutoff.astimezone(IST).date()
    exclusions = Counter()
    coverage = Counter(stock_calls=0, candidates=0, ranked=0, flagged=0)
    opportunities = []
    for call in instruments:
        if call["segment"] != "nse_fo" or call["kind"] != "OPTION" or call["option_type"] != "CE":
            continue
        symbol = call["underlying"]
        matches = stocks.get(symbol, [])
        if not matches:
            continue
        coverage["stock_calls"] += 1
        if len(matches) != 1 or call.get("instrument_type") != "OPTSTK":
            exclusions["contract_identity_unverified"] += 1
            continue
        stock = matches[0]
        expiry = call["expiry"]
        if expiry is not None and (expiry < session or (expiry == session and cutoff >= expiry_session_close)):
            exclusions["expired"] += 1
            continue
        lot = call["lot_size"]
        strike = _number(call["strike"])
        if expiry is None or lot is None or lot <= 0 or not strike:
            exclusions["contract_terms_unverified"] += 1
            continue
        stock_fresh = _fresh(stock, cutoff, max_age)
        spot = _number((stock.get("payload") or {}).get("ltp"))
        if stock_fresh and spot and strike < spot:
            exclusions["in_the_money"] += 1
            continue
        coverage["candidates"] += 1
        payload = call.get("payload") or {}
        bid = _number(payload.get("bid"))
        ask = _number(payload.get("ask"))
        qty = _number(payload.get("bid_quantity"))
        unit = payload.get("depth_quantity_unit")
        quantity_units = None
        if qty is not None and qty == qty.to_integral_value():
            if unit == "units":
                quantity_units = qty
            elif unit == "lots":
                quantity_units = qty * lot

        ban_status = published_mwpl_status(None if banned is None else symbol in banned)
        flags = []
        if ban_status != "clear":
            flags.append(f"mwpl_{ban_status}")
        if not spot:
            flags.append("spot_unavailable")
        elif not stock_fresh:
            flags.append("spot_stale")
        if not _fresh(call, cutoff, max_age):
            flags.append("call_stale" if payload else "call_unavailable")
        spread = None
        if not bid:
            flags.append("no_usable_bid")
        if not ask:
            flags.append("no_usable_ask")
        if bid and ask:
            if ask < bid:
                flags.append("crossed_quote")
            else:
                spread = (ask - bid) / bid
                if ask - bid > SPREAD_LIMIT * bid:
                    flags.append("wide_spread")
        if quantity_units is None:
            flags.append("bid_size_unverified")
        elif quantity_units < lot:
            flags.append("bid_size_shortfall")

        days = (expiry - session).days
        metrics = {
            "ban_status": ban_status, "days_remaining": days, "lot_size": lot,
            "call_contract_id": call["id"], "stock_contract_id": stock["id"],
            "analysis_quotes": {"stock": _analysis_quote(stock), "call": _analysis_quote(call)},
            "stock_price": str(spot) if spot is not None else None, "strike": str(strike),
            "call_bid": str(bid) if bid is not None else None, "call_ask": str(ask) if ask is not None else None,
            "spread_ratio": str(spread) if spread is not None else None,
            "bid_quantity_units": str(quantity_units) if quantity_units is not None else None,
            "stock_quote_at": stock["order_at"].isoformat() if stock.get("order_at") else None,
            "call_quote_at": call["order_at"].isoformat() if call.get("order_at") else None,
            "stock_quote_source": stock.get("quote_source"), "call_quote_source": call.get("quote_source"),
        }
        if spot and bid:
            metrics.update(covered_call_returns(spot, bid, strike, lot, days))
        else:
            metrics.update(dict.fromkeys(("gross_premium_yield_pct", "annualized_yield_pct",
                                         "if_called_return_pct", "gross_premium_per_lot")))
        exclusions.update(flags)
        coverage["flagged" if flags else "ranked"] += 1
        opportunities.append(dict(
            underlying=symbol, expiry=expiry, metrics=metrics, flags=flags,
            legs=[dict(instrument_id=stock["id"], quantity=lot, side="long"),
                  dict(instrument_id=call["id"], quantity=lot, side="short")],
        ))
    return opportunities, dict(coverage), dict(exclusions)

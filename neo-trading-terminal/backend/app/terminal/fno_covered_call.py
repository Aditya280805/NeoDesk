"""Deterministic Covered Call calculations over saved NSE observations."""
import math
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal, InvalidOperation, localcontext

from app.terminal.catalogue import IST
from app.terminal.fno_universe import stream_plan
from app.terminal.quant_pricing import _cdf, black76, implied_volatility
from app.terminal.quant_compliance import published_mwpl_status

BLOCKING_FLAGS = frozenset({
    "mwpl_unknown", "mwpl_banned", "spot_unavailable", "spot_stale", "call_stale",
    "call_unavailable", "no_usable_bid", "crossed_quote", "bid_size_shortfall",
})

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


def covered_call_risk(spot, bid, ask, strike, days, rate_percent):
    risk = dict.fromkeys(("iv", "delta", "prob_called", "iv_reason", "iv_price_basis",
                          "breakeven", "downside_cushion_pct", "upside_to_strike_pct",
                          "liquidity_score", "reason", "limitations"))
    if days <= 0:
        return dict(risk, reason="expiring_today")
    spot, bid, ask, strike = map(_number, (spot, bid, ask, strike))
    if not spot or not bid or not strike:
        return dict(risk, reason="price_unavailable")
    risk.update(breakeven=str(spot - bid), downside_cushion_pct=str(100 * bid / spot),
                upside_to_strike_pct=str(100 * (strike - spot) / spot), iv_price_basis="bid",
                limitations="No dividend adjustment. Probability is risk-neutral.")
    premium = bid
    if ask and ask >= bid:
        premium = (ask + bid) / 2
        risk["iv_price_basis"] = "mid"
        risk["liquidity_score"] = str(100 * max(Decimal(0), 1 - (ask - bid) / bid / SPREAD_LIMIT))
    if rate_percent is None:
        return dict(risk, reason="risk_free_rate_unconfigured")
    rate = float(rate_percent) / 100
    tau = days / 365
    forward = float(spot) * math.exp(rate * tau)
    iv = implied_volatility(premium, forward, strike, tau, rate, "CALL")
    if iv is None:
        return dict(risk, iv_reason="no_iv_solution")
    risk["iv"] = str(iv)
    if iv == 0:
        return dict(risk, reason="zero_volatility")
    width = iv * math.sqrt(tau)
    d2 = math.log(forward / float(strike)) / width - width / 2
    greeks = black76(forward, strike, tau, iv, rate, "CALL")
    return dict(risk, delta=str(greeks["delta_forward"]), prob_called=str(_cdf(d2)))


def _fresh(row, cutoff, age):
    stamp = row.get("order_at")
    return stamp is not None and timedelta() <= cutoff - stamp <= age


def _analysis_quote(row):
    token = row.get("token")
    identifier = f'{row["segment"]}|{token}' if token else row["id"]
    return dict(instrument_id=identifier, payload=row.get("payload"), source=row.get("quote_source"),
                observed_at=row['order_at'].isoformat() if row.get('order_at') else None,
                exchange_timestamp=row['observed_at'].isoformat() if row.get('observed_at') else None)


def covered_call_candidates(instruments, banned_symbols, cutoff, expiry_session_close, max_age, rate_percent=None, stream_budget=None):
    stocks = defaultdict(list)
    for row in instruments:
        if row["kind"] == "EQUITY" and row["segment"] == "nse_cm":
            stocks[row["underlying"]].append(row)
    banned = None if banned_symbols is None else set(banned_symbols)
    session = cutoff.astimezone(IST).date()
    exclusions = Counter()
    coverage = Counter(stock_calls=0, candidates=0, ranked=0, flagged=0, blocked=0, soft_flagged=0)
    opportunities = []
    for call in instruments:
        if call["segment"] != "nse_fo" or call["kind"] != "OPTION" or call["option_type"] != "CE":
            continue
        symbol = call["underlying"]
        matches = stocks.get(symbol, [])
        if not matches:
            if call.get("instrument_type") == "OPTSTK":
                exclusions["stock_unavailable"] += 1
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
        metrics.update(covered_call_risk(spot, bid, ask, strike, days, rate_percent))
        metrics.update(earnings_in_window=None, earnings_reason="no_corporate_calendar_source")
        metrics["risk_adjusted_yield"] = None
        if metrics["prob_called"] is not None and metrics["liquidity_score"] is not None:
            metrics["risk_adjusted_yield"] = str(Decimal(metrics["annualized_yield_pct"])
                * (1 - Decimal(metrics["prob_called"])) * Decimal(metrics["liquidity_score"]) / 100)
        exclusions.update(flags)
        coverage["flagged" if flags else "ranked"] += 1
        blocked = bool(BLOCKING_FLAGS.intersection(flags))
        if flags:
            coverage["blocked" if blocked else "soft_flagged"] += 1
        opportunities.append(dict(blocked=blocked,
            underlying=symbol, expiry=expiry, metrics=metrics, flags=flags,
            legs=[dict(instrument_id=stock["id"], quantity=lot, side="long"),
                  dict(instrument_id=call["id"], quantity=lot, side="short")],
        ))
    # REST also sweeps contracts outside the stream priority set.
    observed = [row for row in opportunities if row["metrics"]["call_quote_at"]]
    universe = dict(budget=stream_budget, budget_cap=3000, expiries=2, strike_band="spot..+15%",
                    symbols_covered=None, contracts_covered=None, observed_calls=len(observed))
    if stream_budget is not None:
        spots = {symbol: _number((items[0].get("payload") or {}).get("ltp"))
                 for symbol, items in stocks.items() if len(items) == 1 and _fresh(items[0], cutoff, max_age)}
        valid_calls = {row["metrics"]["call_contract_id"] for row in opportunities}
        stream_inputs = [row for row in instruments if row["kind"] == "EQUITY"
                         or row.get("option_type") == "PE" or row["id"] in valid_calls]
        selected, _ = stream_plan(stream_inputs, spots, stream_budget)
        ids = {item["id"] for item in selected}
        priority = [row for row in observed if row["metrics"]["call_contract_id"] in ids]
        universe["puts_covered"] = sum(item.get("option_type") == "PE" and bool(item.get("order_at"))
                                       for item in selected)
        universe.update(symbols_covered=len({row["underlying"] for row in priority}),
                        contracts_covered=len(priority))
    else:
        universe["reason"] = "stream_budget_unavailable"
    coverage["universe"] = universe
    return opportunities, dict(coverage), dict(exclusions)

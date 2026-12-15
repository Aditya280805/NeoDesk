"""Rank stock collars using saved executable-side option quotes."""
from collections import Counter, defaultdict
from decimal import Decimal, localcontext

from app.terminal.fno_covered_call import (
    BLOCKING_FLAGS, SPREAD_LIMIT, _fresh, _number, covered_call_candidates,
)

COLLAR_BLOCKING_FLAGS = BLOCKING_FLAGS | {
    "put_stale", "put_no_usable_ask", "put_crossed_quote", "put_ask_size_shortfall",
}


def _put_quote(put, cutoff, max_age):
    payload = put["payload"]
    bid, ask = (_number(payload.get(side)) for side in ("bid", "ask"))
    quantity = _number(payload.get("ask_quantity"))
    unit = payload.get("depth_quantity_unit")
    flags = []
    if not _fresh(put, cutoff, max_age):
        flags.append("put_stale")
    if not ask:
        flags.append("put_no_usable_ask")
    if not bid:
        flags.append("put_no_usable_bid")
    if bid and ask:
        if ask < bid:
            flags.append("put_crossed_quote")
        elif ask - bid > SPREAD_LIMIT * bid:
            flags.append("put_wide_spread")
    if quantity is None or quantity != quantity.to_integral_value() or unit not in {"units", "lots"}:
        flags.append("put_ask_size_unverified")
    elif (quantity * put["lot_size"] if unit == "lots" else quantity) < put["lot_size"]:
        flags.append("put_ask_size_shortfall")
    return ask, flags


def _returns(spot, call_strike, put_strike, bid, ask, days):
    metrics = dict.fromkeys(("net_credit", "net_credit_pct", "floor_pct", "cap_pct", "max_loss_pct", "annualized_net_yield"))
    if not (bid and ask):
        return metrics
    with localcontext() as ctx:
        ctx.prec = 38
        credit = bid - ask
        floor = (put_strike - spot + credit) / spot * 100
        cap = (call_strike - spot + credit) / spot * 100
        return dict(net_credit=str(credit), net_credit_pct=str(credit / spot * 100), floor_pct=str(floor), cap_pct=str(cap),
                    max_loss_pct=str(max(Decimal(0), -floor)),
                    annualized_net_yield=str(credit / spot * 100 * 365 / days) if days else None)


def collar_candidates(instruments, banned_symbols, cutoff, expiry_session_close, max_age,
                      rate_percent=None, stream_budget=None):
    calls, call_coverage, call_exclusions = covered_call_candidates(
        instruments, banned_symbols, cutoff, expiry_session_close, max_age, rate_percent, stream_budget)
    puts = defaultdict(list)
    for put in instruments:
        strike = _number(put["strike"]) if put.get("option_type") == "PE" else None
        if (strike and put["segment"] == "nse_fo" and put["kind"] == "OPTION"
                and put.get("instrument_type") == "OPTSTK" and put.get("payload")):
            key = (put["underlying"], put["expiry"], put["lot_size"])
            puts[key].append((put, strike, *_put_quote(put, cutoff, max_age)))

    coverage = Counter(candidates=0, ranked=0, flagged=0, blocked=0, soft_flagged=0)
    exclusions = Counter()
    rows = []
    for call in calls:
        m = call["metrics"]
        spot = _number(m["stock_price"])
        if not spot or not m["call_quote_at"]:
            exclusions["call_or_stock_unavailable"] += 1
            continue
        matches = puts[call["underlying"], call["expiry"], m["lot_size"]]
        matched = False
        for put, strike, ask, put_flags in matches:
            if strike > spot:
                continue
            matched = True
            flags = call["flags"] + put_flags
            blocked = not COLLAR_BLOCKING_FLAGS.isdisjoint(flags)
            metrics = dict(m, put_contract_id=put["id"], put_strike=str(strike),
                           put_ask=str(ask) if ask is not None else None,
                           put_quote_at=put["order_at"].isoformat() if put.get("order_at") else None)
            metrics.update(_returns(spot, Decimal(m["strike"]), strike, _number(m["call_bid"]),
                                    ask, m["days_remaining"]))
            rows.append(dict(call, metrics=metrics, flags=flags, blocked=blocked,
                             legs=[*call["legs"], dict(instrument_id=put["id"], quantity=m["lot_size"], side="long")]))
            coverage["candidates"] += 1
            coverage["flagged" if flags else "ranked"] += 1
            if flags:
                coverage["blocked" if blocked else "soft_flagged"] += 1
            exclusions.update(flags)
        if not matched:
            exclusions["no_observed_same_expiry_put"] += 1
    return rows, dict(coverage, universe=call_coverage["universe"], call_candidates=len(calls),
                      call_exclusion_counts=call_exclusions), dict(exclusions)

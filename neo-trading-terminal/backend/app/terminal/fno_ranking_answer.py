"""Render a saved ranking answer without inventing numbers or recalculating returns."""
import re
from datetime import datetime
from decimal import Decimal

from app.terminal.catalogue import IST
from app.terminal.fno_collar import COLLAR_BLOCKING_FLAGS
from app.terminal.fno_covered_call import BLOCKING_FLAGS

STATE = {
    "live": "The saved ranking is within the freshness window.",
    "partial": "Coverage is partial. The result applies only to eligible calls in this saved run.",
    "stale": "This ranking is stale. The figures describe the saved run.",
    "market_closed": "The market is closed. These are the last saved results.",
}


def _display(metrics, key):
    value = metrics.get(key)
    if value is None:
        return "unavailable"
    number = Decimal(value)
    if key in {"prob_called", "iv"}:
        number *= 100
    suffix = "" if key in {"liquidity_score", "net_credit"} else "%"
    return f"{number:.2f}{suffix}"


def _filters(filters):
    names = {"min_days": "minimum days", "max_days": "maximum days",
             "min_cushion_pct": "minimum cushion (%)", "max_prob_called": "maximum ITM probability (fraction)",
             "max_loss_pct": "maximum loss (%)", "min_liquidity": "minimum liquidity", "underlying": "stock", "expiry": "expiry"}
    parts = [f"{label} {_filter_value(key, filters[key])}" for key, label in names.items() if filters.get(key) is not None]
    if filters.get("holdings_only"):
        parts.append("my holdings")
    if filters.get("include_flagged"):
        parts.append("including blocked rows")
    return ", ".join(parts)


def _filter_value(key, value):
    return format(Decimal(str(value)), "f") if key == "max_loss_pct" else str(value)


def _cutoff(run):
    if run.get("session_date"):
        return run["session_date"]
    return datetime.fromisoformat(run["input_cutoff"]).astimezone(IST).strftime("%d %b %Y, %H:%M:%S")


def assert_numbers_grounded(answer: str, result: dict) -> list[str]:
    """Allow exact evidence dates, raw counts and metrics at their display precision."""
    run = result.get("run") or {}
    allowed = set()
    mode = result.get("market_mode") or {}
    if mode.get("as_of"):
        answer = answer.replace(mode["as_of"], "")
    if run.get("input_cutoff"):
        answer = answer.replace(_cutoff(run), "")
    filters = result.get("filters", {})
    for key in ("expiry", "underlying"):
        if filters.get(key):
            answer = answer.replace(str(filters[key]), "")
    for key in ("min_days", "max_days", "min_cushion_pct", "max_prob_called", "min_liquidity", "max_loss_pct"):
        if filters.get(key) is not None:
            allowed.add(_filter_value(key, filters[key]))
    coverage = run.get("coverage", {})
    for key in ("ranked", "candidates", "flagged", "soft_flagged", "blocked"):
        if coverage.get(key) is not None:
            allowed.add(str(coverage[key]))
    allowed.update(map(str, run.get("filter_exclusions", {}).values()))
    for row in run.get("opportunities", []):
        answer = answer.replace(str(row["expiry"]), "").replace(row["underlying"], "")
        metrics = row["metrics"]
        allowed.add(str(metrics["strike"]))
        if metrics.get("put_strike") is not None:
            allowed.add(str(metrics["put_strike"]))
        for key in ("gross_premium_yield_pct", "annualized_yield_pct", "if_called_return_pct",
                    "risk_adjusted_yield", "downside_cushion_pct", "prob_called", "iv", "liquidity_score",
                    "annualized_net_yield", "net_credit_pct", "net_credit", "floor_pct", "cap_pct", "max_loss_pct"):
            if metrics.get(key) is not None:
                allowed.add(_display(metrics, key).rstrip("%"))
    return [token for token in re.findall(r"[-+]?\d+(?:\.\d+)?", answer) if token not in allowed]


def ranking_answer(query, result):
    answer = _ranking_body(query, result)
    mode = result.get("market_mode")
    if not mode:
        return answer
    if mode["regime"] == "UNAVAILABLE":
        return "Market mode unavailable. Strategy fit is not yet validated.\n" + answer
    source = {"india_vix": "India VIX", "nifty_realised_vol": "NIFTY realised volatility"}
    observation = f"Market mode · {mode['label']} · {source.get(mode['vol_source'], 'unknown source')} · {mode['as_of']}."
    return observation + " Strategy fit is not yet validated.\n" + answer


def _ranking_body(query, result):
    metric = result["metric_definitions"][query.sort_by]["label"].lower()
    run = result["run"]
    collar = query.strategy_key == "collar"
    strategy = "collar" if collar else "call"
    if not run:
        return f"No completed {'Collar' if collar else 'Covered Call'} ranking is available for {metric}."
    coverage = run["coverage"]
    status = STATE.get(result["ranking_state"], "Current ranking freshness is unavailable.")
    historical = result["ranking_state"] == "historical_close"
    if historical:
        status = "Historical NSE closing prices only. Live quotes, spreads and depth are unavailable."
    lines = [status.replace("eligible calls", "eligible collars") if collar else status,
             f"Saved as of {_cutoff(run)} IST. {coverage.get('ranked', 'Unknown')} of "
             f"{coverage.get('candidates', 'unknown')} candidates ranked, "
             f"{coverage.get('soft_flagged', 'unknown')} with warnings, "
             f"{coverage.get('blocked', 'unknown')} blocked across the run."]
    filters = _filters(result.get("filters", {}))
    if filters:
        lines.append(f"Filters: {filters}.")
    excluded = run.get("filter_exclusions", {})
    if excluded:
        lines.append("Filtered out: " + ", ".join(f"{key.replace('_', ' ')} {n}" for key, n in excluded.items()) + ".")
    direction = "Lowest" if query.sort_by == "prob_called" else "Highest"
    blocking_flags = COLLAR_BLOCKING_FLAGS if collar else BLOCKING_FLAGS
    rows = [row for row in run["opportunities"] if not row.get("blocked") and blocking_flags.isdisjoint(row["flags"])
            and row["metrics"].get(query.sort_by) is not None]
    if not rows:
        lines.append(f"No eligible {strategy}s with a usable {metric} matched the requested filters.")
    else:
        lines.append(f"{direction} {metric} before costs:")
    for row in rows[:5]:
        metrics = row["metrics"]
        if collar:
            lines.append(_collar_row(row))
            continue
        facts = [f"{row['underlying']}, ₹{metrics['strike']} strike, {row['expiry']} expiry",
                 _display(metrics, query.sort_by)]
        for key, label in (("annualized_yield_pct", "annualized yield"), ("downside_cushion_pct", "cushion"),
                           ("prob_called", "risk-neutral ITM probability"), ("iv", "IV"), ("liquidity_score", "liquidity")):
            if key != query.sort_by and (not historical or metrics.get(key) is not None):
                facts.append(f"{label} {_display(metrics, key)}")
        reason = metrics.get("iv_reason") or metrics.get("reason")
        if reason:
            facts.append(reason.replace("_", " "))
        facts.extend(flag.replace("_", " ") for flag in row["flags"])
        lines.append(", ".join(facts) + ".")
    if rows and historical:
        lines.append("Compare closing prices before costs. Check current quotes and trading restrictions before acting.")
        if collar:
            lines.append("Each call is paired with the nearest traded put at or below the stock close.")
    elif rows and collar:
        lines.append("Floor and cap are expiry returns before costs. Net yield uses the saved call bid and put ask.")
    elif rows:
        lines.append("Simple annualization scales the observed premium yield to a year. The model excludes dividends.")
    return "\n".join(lines)


def _collar_row(row):
    m = row["metrics"]
    fields = [f"{row['underlying']}, ₹{m['strike']} call, ₹{m['put_strike']} put, {row['expiry']} expiry",
              f"{_display(m, 'net_credit_pct')} net premium to expiry",
              f"{_display(m, 'annualized_net_yield')} annualized net yield",
              f"net credit ₹{_display(m, 'net_credit')}",
              f"expiry floor {_display(m, 'floor_pct')}", f"expiry cap {_display(m, 'cap_pct')}",
              f"maximum loss {_display(m, 'max_loss_pct')}"]
    fields.extend(flag.replace("_", " ") for flag in row["flags"])
    return ", ".join(fields) + "."

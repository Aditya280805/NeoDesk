"""Research-only comparison of prior-close regimes with 30-day call overlays."""
import argparse
import hashlib
import json
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from statistics import mean, median

import httpx

from app.core.config import Settings
from .holding_strategy_fit import overlay
from .market_regime import STRATEGY_FIT, market_mode, session
from .nse_archive_history import NseArchive

REPORT = Path(__file__).resolve().parents[3] / "docs/superpowers/specs/2026-12-regime-validation.md"
BASE = "https://query1.finance.yahoo.com/v8/finance/chart/"
PERIOD = "?period1=1609459200&period2=1797033600&interval=1d"


def index_data(symbol, file):
    url = BASE + "%5E" + symbol + PERIOD
    if file:
        raw = file.read_bytes()
    else:
        response = httpx.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
        response.raise_for_status()
        raw = response.content
    chart = json.loads(raw)["chart"]["result"][0]
    if chart["meta"]["symbol"] != "^" + symbol:
        raise ValueError("Index symbol mismatch")
    quotes = chart["indicators"]["quote"][0]
    bars = []
    for i, stamp in enumerate(chart["timestamp"]):
        values = {key: quotes[key][i] for key in ("open", "high", "low", "close")}
        if all(v is not None and v > 0 for v in values.values()):
            bars.append(dict(time=stamp, **values))
    if not bars or any(session(a["time"]) >= session(b["time"]) for a, b in zip(bars, bars[1:])):
        raise ValueError("Expected ordered daily index data")
    return bars, f"[^{symbol}]({url}) SHA-256 `{hashlib.sha256(raw).hexdigest()}`"


def daily_modes(bars, vix):
    dates = [session(bar["time"]) for bar in vix]
    sessions = [session(bar["time"]) for bar in bars]
    result = {}
    for end, day in enumerate(sessions, 1):
        last = bisect_right(dates, day)
        start = bisect_right(sessions, day - timedelta(days=260), hi=end)
        result[day] = market_mode(bars[start:end], vix[max(0, last-20):last])
    return result


def schedule(days, expiries):
    windows = []
    for expiry in expiries:
        i = bisect_right(days, expiry - timedelta(days=30)) - 1
        if i >= 1 and expiry in days and (expiry - days[i]).days <= 35:
            windows.append((days[i-1], days[i], expiry))
    return windows


def overlay_return(spot, strike, premium, settlement):
    # One share, normalized by fill-day spot. Lot size cancels in this comparison.
    entry = dict(call_contract_id="call", spot_mid=spot, call_strike=strike,
                 call_bid=premium, expiry="", decision_at="", lot_size=1)
    dataset = {"rows": [dict(row_type="settlement", contract_id="call", price=settlement)]}
    stats = overlay(dataset, {"entries": [entry]}, 1)
    return Decimal(stats["result_per_share"]) * 100 / Decimal(spot)


def summarize(groups):
    averages = [mean(values) for values in groups.values()]
    return dict(cycles=sum(map(len, groups.values())), expiries=len(averages),
                average=mean(averages), median=median(averages),
                positive=sum(value > 0 for value in averages))


# Choose the strike before joining any fill or settlement data.
CYCLES = """
WITH chosen AS (
    SELECT DISTINCT ON (s.symbol) s.symbol, c.strike, s.isin
    FROM nse_daily_history.stocks s
    LEFT JOIN nse_daily_history.calls c ON c.symbol=s.symbol AND c.day=s.day
        AND c.expiry=%(expiry)s AND c.strike BETWEEN s.close AND s.close*1.25 AND c.close>0
    WHERE s.day=%(decision)s AND s.close>0
    ORDER BY s.symbol, abs(c.strike-s.close*1.02), c.strike DESC
)
SELECT t.symbol, t.strike, f.close, c.close, c.volume, e.close, t.isin, f.isin, e.isin
FROM chosen t
LEFT JOIN nse_daily_history.stocks f ON f.day=%(fill)s AND f.symbol=t.symbol
LEFT JOIN nse_daily_history.calls c ON c.day=%(fill)s AND c.symbol=t.symbol
    AND c.expiry=%(expiry)s AND c.strike=t.strike
LEFT JOIN nse_daily_history.stocks e ON e.day=%(expiry)s AND e.symbol=t.symbol
"""


def compare(archive, modes):
    exclusions = Counter()
    results = []
    with archive._conn() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        days = [row[0] for row in db.execute(
            "SELECT day FROM nse_daily_history.sessions WHERE status='loaded' ORDER BY day")]
        expiries = [row[0] for row in db.execute(
            "SELECT DISTINCT expiry FROM nse_daily_history.calls WHERE expiry BETWEEN %s AND %s ORDER BY expiry",
            (days[0], days[-1]))]
        events = defaultdict(list)
        for symbol, day in db.execute("""
            SELECT symbol, day FROM nse_daily_history.stocks WHERE previous_close>0
            AND (close/previous_close < 0.65 OR close/previous_close > 1.6)
        """):
            events[symbol].append(day)
        windows = schedule(days, expiries)
        for decision, fill, expiry in windows:
            mode = modes.get(decision)
            for row in db.execute(CYCLES, dict(decision=decision, fill=fill, expiry=expiry)):
                symbol, strike, spot, premium, volume, settlement, *isins = row
                if not mode or mode["regime"] == "UNAVAILABLE":
                    exclusions["missing decision regime"] += 1
                elif not strike:
                    exclusions["no eligible decision strike"] += 1
                elif not spot or not premium or premium <= 0 or not volume or volume <= 0:
                    exclusions["missing fill or zero volume"] += 1
                elif not settlement or settlement <= 0:
                    exclusions["missing expiry close"] += 1
                elif len(set(isins)) > 1 or any(decision < d <= expiry for d in events[symbol]):
                    exclusions["identity change or adjustment screen"] += 1
                else:
                    results.append((expiry, (expiry-fill).days, mode["regime"], mode["vol_source"],
                                    overlay_return(spot, strike, premium, settlement)))
    decisions = {expiry: decision for decision, _, expiry in windows}
    return days, sorted(set(expiries) - set(decisions)), results, exclusions, decisions


def regroup(results, decisions, modes):
    alternative = []
    for expiry, length, _, _, value in results:
        mode = modes[decisions[expiry]]
        alternative.append((expiry, length, mode["regime"], mode["vol_source"], value))
    return alternative


def table(results):
    groups = defaultdict(lambda: defaultdict(list))
    for expiry, _, regime, _, value in results:
        groups[regime][expiry].append(value)
        groups["All"][expiry].append(value)
    lines = ["| Regime | Stock cycles | Expiries | Mean | Median | Positive expiries |",
             "|---|---:|---:|---:|---:|---:|"]
    for key, label in [(k, v["label"]) for k, v in STRATEGY_FIT.items()] + [("All", "All")]:
        if not groups[key]:
            lines.append(f"| {label} | 0 | 0 | — | — | — |")
            continue
        stats = summarize(groups[key])
        lines.append(f"| {label} | {stats['cycles']:,} | {stats['expiries']} | {stats['average']:+.3f}% "
                     f"| {stats['median']:+.3f}% | {stats['positive']} |")
    return "\n".join(lines)


def report(archive, bars, vix, sources):
    modes = daily_modes(bars, vix)
    days, omitted, results, excluded, decisions = compare(archive, modes)
    if not results:
        raise ValueError("No overlapping completed cycles")
    alternative = regroup(results, decisions, daily_modes(bars, []))
    changed = {row[0] for row, other in zip(results, alternative) if row[2] != other[2]}
    counts = Counter(modes[d]["regime"] if d in modes else "MISSING" for d in days)
    windows = {(expiry, length, source) for expiry, length, _, source, _ in results}
    def breakdown(items):
        return ", ".join(f"{key} ({value:,})" for key, value in sorted(items.items()))
    return f"""# NIFTY market regime and covered-call overlays

**Not yet validated.** This retrospective comparison measures the incremental return of selling one call against held shares. A negative result means the stock alone earned more. Each expiry gets equal weight after averaging returns across eligible stocks.

## Target of 30 calendar days

{table(results)}

## Exact 30-day fills only

{table([row for row in results if row[1] == 30])}

## Realised volatility on the same trades

Replacing India VIX with NIFTY realised volatility throughout changed the classification of {len(changed)} of {len(windows)} expiries. The trades and their returns remain fixed.

{table(alternative)}

## Method and coverage

- The local NSE stock and call archive covers {days[0]} through {days[-1]} across {len(days):,} loaded sessions. Daily classifications by session were {breakdown(counts)}.
- Each signal uses the prior trading close and up to 260 calendar days of NIFTY OHLC. Volatility uses the aligned India VIX window or the realised-volatility fallback. Expiries by source were {breakdown(Counter(source for _, _, source in windows))}.
- Fill at the last trading close on or before the 30-day target. Days held by expiry were {breakdown(Counter(length for _, length, _ in windows))}. Expiries without a full window or settlement session were {", ".join(map(str, omitted)) or "none"}.
- Select the nearest quoted strike to 2% above decision spot within the 0–25% band, breaking ties upward. Require a positive fill close and volume on that same contract. Calculate 100 × (premium − max(expiry stock close − strike, 0)) ÷ fill-day stock close.
- Excluded stock windows by first reason were {breakdown(excluded)}.
- Each stock contributes a per-share return, including dates before the archive recorded lot sizes. Actual lot affordability is outside this test.
- Daily closes approximate fills. Fees, spreads, depth, slippage and dividends are omitted. The adjustment screen checks ISIN changes and large price discontinuities and can miss corporate actions. Cycles may overlap. Stocks share market shocks, so the number of expiries limits inference.
- This study tests a single strike rule. Collar performance, alternative strikes, portfolio drawdowns and out-of-sample performance remain untested. Strategy guidance stays disabled.

## Reproduction

Run `.venv/Scripts/python -m app.terminal.regime_backtest` from backend with the local read-only archive configured. The CLI also accepts saved Yahoo Finance chart responses through `--nifty` and `--vix`.

{chr(10).join('- ' + source for source in sources)}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nifty", type=Path)
    parser.add_argument("--vix", type=Path)
    parser.add_argument("--output", type=Path, default=REPORT)
    args = parser.parse_args()
    dsn = Settings().nse_archive_dsn
    if not dsn:
        parser.error("NSE_ARCHIVE_DSN is required")
    bars, nifty_source = index_data("NSEI", args.nifty)
    vix, vix_source = index_data("INDIAVIX", args.vix)
    content = report(NseArchive(dsn), bars, vix, [nifty_source, vix_source])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(content, encoding="utf-8")
    print(args.output)


if __name__ == "__main__":
    main()

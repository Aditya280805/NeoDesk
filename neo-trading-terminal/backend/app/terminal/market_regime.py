"""Daily market observations. Strategy hypotheses require explicit validation."""
import json
import math
import sqlite3
from time import monotonic
from datetime import datetime, time
from threading import Lock

import numpy as np

from app.brokers.base_broker import BrokerError
from .catalogue import IST
from .quant_technical import classify_regime, technical_regime

NIFTY = "nse_cm|26000"
VERSION = "market_mode.1"
STRATEGY_FIT = {
    "LOW_VOL_RANGE": dict(label="Sideways, calm", fit="covered_call", validated=False),
    "HIGH_VOL_MEAN_REVERTING": dict(label="Choppy, volatile", fit="collar", validated=False),
    "LOW_VOL_TREND": dict(label="Trending, calm", fit="covered_call_far_otm", validated=False),
    "HIGH_VOL_BREAKOUT": dict(label="Breakout, volatile", fit="wait_or_collar", validated=False),
    "TRANSITIONAL": dict(label="Unclear", fit="covered_call_caution", validated=False),
    "UNAVAILABLE": dict(label="Not available", fit=None, validated=False),
}


def session(stamp):
    if isinstance(stamp, (float, int)):
        return datetime.fromtimestamp(stamp, IST).date()
    value = datetime.fromisoformat(str(stamp))
    return value.astimezone(IST).date() if value.tzinfo else value.date()


def _result(regime, reasons, day=None, source=None, adx=None, z=None, pct=None):
    rule = STRATEGY_FIT[regime]
    return dict(regime=regime, label=rule["label"], validated=rule["validated"],
                fit=rule["fit"] if rule["validated"] else None,
                note="Insufficient data" if regime == "UNAVAILABLE" else "Not yet validated",
                metrics=dict(adx14=adx, vix_or_rv_z=z, bb_pct=pct), vol_source=source,
                vix_source="india_vix" if source == "india_vix" else None, as_of=day,
                calculator_version=VERSION, unavailable_reasons=reasons)


def _realised_z(bars):
    if len(bars) < 40:
        return None
    returns = np.diff(np.log([float(bar["close"]) for bar in bars[-40:]]))
    windows = np.lib.stride_tricks.sliding_window_view(returns, 20)
    vol = np.std(windows, axis=1, ddof=1) * math.sqrt(252)
    deviation = np.std(vol)
    return float((vol[-1] - np.mean(vol)) / deviation) if deviation > 1e-12 else None


def _aligned_vix(days, bars):
    closes = {}
    try:
        for row in bars:
            day = session(row["time"])
            if day in closes:
                return []
            closes[day] = float(row["close"])
        values = [closes[day] for day in days[-20:]]
        if all(math.isfinite(v) and v > 0 for v in values) and len(set(values)) > 1:
            return values
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        pass
    return []


def _mode(bars, vix_bars, fallback):
    if len(bars) < 39:
        return _result("UNAVAILABLE", {"bars": "insufficient_history"})
    bars = bars[-260:]
    try:
        days = [session(bar["time"]) for bar in bars]
        if any(a >= b for a, b in zip(days, days[1:])):
            raise ValueError("Duplicate or unordered sessions")
        daily = [dict(bar, time=datetime.combine(day, time(15, 30), IST).isoformat())
                 for bar, day in zip(bars, days)]
        vix = _aligned_vix(days, vix_bars or [])
        technical = technical_regime(daily)
        # The technical helper requires equal-length inputs for its 20-session VIX statistic.
        z = technical_regime(daily[-20:], vix_history=vix)["metrics"]["vix_zscore20"] if vix else None
        source = "india_vix" if z is not None else fallback
        if z is None:
            z = _realised_z(daily)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return _result("UNAVAILABLE", {"bars": "invalid_daily_history"})
    metrics = technical["metrics"]
    adx = metrics["adx14"]
    pct = metrics["bbands_width_percentile20"]
    reasons = {}
    if source == "nifty_realised_vol":
        reasons["india_vix"] = "missing_or_invalid_aligned_window"
    if z is None:
        reasons["volatility"] = "insufficient_or_constant_history"
    if adx is None:
        reasons["adx14"] = technical["unavailable_reasons"]["adx14"]
    regime = classify_regime(adx, z, pct, adx_rise_3bars=metrics["adx_rise_3bars"],
                             prior_squeeze_percentile=metrics["bbands_width_percentile20_3bars_ago"])
    return _result(regime, reasons, days[-1].isoformat(), source, adx, z, pct)


def market_mode(bars, vix_bars=None):
    return _mode(bars, vix_bars, "nifty_realised_vol")


def stock_mode(bars):
    return _mode(bars, None, "stock_realised_vol")


class MarketModeService:
    """Synchronous history adapter for use in an admitted worker."""

    def __init__(self, store, market):
        self.store = store
        self.market = market
        self.cache = {}
        self.lock = Lock()

    def observe(self, user_id, identifier=NIFTY):
        """Keep optional daily evidence from interrupting a saved ranking."""
        try:
            return self.get(user_id, identifier)
        except (sqlite3.Error, TimeoutError, json.JSONDecodeError):
            return _result("UNAVAILABLE", {"bars": "daily_evidence_unavailable"})

    def annotate_page(self, user_id, rows):
        """Resolve the F&O cash identity against the broker catalogue for this page only."""
        identities = {}
        keys = []
        for row in rows:
            keys.append(None)
            try:
                segment, symbol, isin = json.loads(row["metrics"].get("stock_contract_id") or "null")
            except (TypeError, ValueError):
                continue
            if segment == "nse_cm" and symbol == row["underlying"] and isinstance(isin, str) and isin:
                keys[-1] = (symbol, isin)
                identities[(symbol, isin)] = None
        if identities:
            with self.store.connect() as db:
                for symbol, isin in identities:
                    matches = db.execute("""
                        SELECT id FROM instruments
                        WHERE exchange='nse_cm' AND kind='EQUITY' AND underlying=?
                          AND json_extract(payload,'$.isin')=? LIMIT 2
                    """, (symbol, isin)).fetchall()
                    if len(matches) == 1:
                        identities[symbol, isin] = matches[0][0]
        observed = {}
        deadline = monotonic() + 4
        for row, key in zip(rows, keys):
            identifier = identities.get(key)
            if identifier and identifier not in observed and monotonic() < deadline:
                observed[identifier] = self.observe(user_id, identifier)
            mode = observed.get(identifier)
            row.update(stock_regime=mode["regime"] if mode else "UNAVAILABLE",
                       stock_regime_label=mode["label"] if mode else "Not available",
                       stock_regime_as_of=mode["as_of"] if mode else None,
                       stock_regime_source=mode["vol_source"] if mode else None)

    def _history(self, identifier, user_id, now):
        data = self.market.history(identifier, "D", 260, user_id=user_id)
        if data.get("source") != "kotak" or data.get("partial"):
            return []
        return [bar for bar in data["candles"] if session(bar["time"]) < now.date()
                or (session(bar["time"]) == now.date() and now.time() >= time(15, 30))]

    def _calculate(self, identifier, user_id, now):
        try:
            bars = self._history(identifier, user_id, now)
        except (BrokerError, KeyError, ValueError, TypeError, OSError, OverflowError):
            bars = []
        if not bars:
            return _result("UNAVAILABLE", {"bars": "no_complete_broker_history"})
        if identifier != NIFTY:
            return stock_mode(bars)
        matches = self.store.search("INDIA VIX", exchange="nse_cm")["items"]
        ids = {item["id"] for item in matches if "INDIA VIX" in
               (str(item.get("symbol")).upper(), str(item.get("name")).upper())}
        vix = []
        if len(ids) == 1:
            try:
                vix = self._history(ids.pop(), user_id, now)
            except (BrokerError, KeyError, ValueError, TypeError, OSError, OverflowError):
                pass
        return market_mode(bars, vix)

    def get(self, user_id, identifier=NIFTY, *, now=None):
        now = (now or datetime.now(IST)).astimezone(IST)
        day = now.date().isoformat()
        key = (day, user_id, identifier)
        with self.lock:
            if self.cache and next(iter(self.cache))[0] != day:
                self.cache.clear()
            payload = self.cache.get(key)
            if payload is None:
                with self.store.connect() as db:
                    row = db.execute("SELECT payload_json FROM market_mode WHERE day=? AND owner=? AND identifier=?", key).fetchone()
                payload = row[0] if row else None
            if payload:
                saved = json.loads(payload)
                if saved["calculator_version"] == VERSION and (now.time() < time(15, 30) or saved.get("checked_after_close")):
                    self.cache[key] = payload
                    return saved
            result = self._calculate(identifier, user_id, now)
            if result["regime"] != "UNAVAILABLE":
                result["checked_after_close"] = now.time() >= time(15, 30)
                payload = json.dumps(result, allow_nan=False)
                with self.store.connect() as db:
                    db.execute("INSERT OR REPLACE INTO market_mode(day, owner, identifier, payload_json) VALUES (?,?,?,?)",
                               (*key, payload))
                self.cache[key] = payload
            return result

import math
from datetime import datetime, timedelta, timezone

import pytest

from app.terminal.market_regime import MarketModeService, STRATEGY_FIT, market_mode, stock_mode
from app.terminal.store import Store


def series(prices):
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    return [dict(time=int((start + timedelta(days=i)).timestamp()), open=p, high=p+1, low=p-1, close=p)
            for i, p in enumerate(prices)]


def test_trend_range_breakout_and_unknown():
    trend = series([100+i for i in range(100)])
    assert market_mode(trend)["regime"] == "LOW_VOL_TREND"
    assert market_mode(trend)["vol_source"] == "nifty_realised_vol"
    assert stock_mode(trend)["vol_source"] == "stock_realised_vol"
    flat = series([100+math.sin(i) for i in range(100)])
    assert market_mode(flat)["regime"] == "TRANSITIONAL"  # width at its 20-session high
    assert market_mode(flat[:98])["regime"] == "LOW_VOL_RANGE"  # narrow width, low ADX
    assert market_mode(flat + [dict(flat[-1], time=flat[-1]["time"]+86400, high=141, close=140)])["regime"].startswith("HIGH_VOL_")
    assert market_mode(flat[:20])["regime"] == "UNAVAILABLE"
    assert market_mode(flat[::-1])["unavailable_reasons"]
    assert market_mode(series([100]*60))["regime"] == "UNAVAILABLE"
    assert set(STRATEGY_FIT) == {"LOW_VOL_TREND", "LOW_VOL_RANGE", "HIGH_VOL_BREAKOUT",
                                 "HIGH_VOL_MEAN_REVERTING", "TRANSITIONAL", "UNAVAILABLE"}
    assert not any(rule["validated"] for rule in STRATEGY_FIT.values())


def test_align_sessions_and_gate_advice():
    bars = series(range(100, 200))
    vix = series(range(10, 110))
    result = market_mode(bars, vix[-20:])
    assert result["metrics"]["vix_or_rv_z"] == pytest.approx(9.5/math.sqrt(33.25))
    assert result["vol_source"] == "india_vix"
    assert result["fit"] is None and result["note"] == "Not yet validated"
    assert market_mode(bars, vix[:-1])["vol_source"] == "nifty_realised_vol"


def test_daily_cache_and_demo_isolation(tmp_path):
    store = Store(tmp_path / "test.db", 1000)
    store.search = lambda *args, **kwargs: {"items": [{"id": "vix", "symbol": "INDIA VIX"}]}
    calls = []

    class Market:
        def history(self, identifier, interval, days, user_id):
            calls.append((identifier, interval, days, user_id))
            return dict(source="demo" if user_id == 8 else "kotak", candles=series(range(100, 200)))

    now = datetime(2025, 4, 10, 12, tzinfo=timezone.utc)
    service = MarketModeService(store, Market())
    assert service.get(8, now=now)["regime"] == "UNAVAILABLE"
    first = service.get(7, now=now)
    assert first["vol_source"] == "india_vix"
    assert calls[-2:] == [("nse_cm|26000", "D", 260, 7), ("vix", "D", 260, 7)]
    assert MarketModeService(store, Market()).get(7, now=now) == first
    assert len(calls) == 3
    service.get(7, "nse_cm|123", now=now)
    service.get(7, "nse_cm|123", now=now)
    assert len(calls) == 4


def test_forming_candle_is_excluded_and_close_invalidates_cache(tmp_path):
    store = Store(tmp_path / "test.db", 1000)
    calls = []

    class Market:
        def history(self, identifier, interval, days, user_id):
            calls.append(identifier)
            return dict(source="kotak", candles=series(range(100, 200)))

    now = datetime(2025, 4, 10, 9, tzinfo=timezone.utc)
    service = MarketModeService(store, Market())
    morning = service.get(7, now=now)
    assert morning["as_of"] == "2025-04-09"
    assert morning["vol_source"] == "nifty_realised_vol"
    assert morning["vix_source"] is None
    assert service.get(7, now=now)["as_of"] == "2025-04-09"
    assert service.get(7, now=now+timedelta(hours=2))["as_of"] == "2025-04-10"
    assert len(calls) == 2

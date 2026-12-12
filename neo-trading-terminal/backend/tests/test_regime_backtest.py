from datetime import date, timedelta
from decimal import Decimal

from app.terminal.regime_backtest import schedule, overlay_return, daily_modes, summarize


def test_calendar_uses_only_previous_session_signal():
    expiry = date(2026, 1, 27)
    days = [expiry - timedelta(days=i) for i in (33, 32, 29, 0)]
    assert schedule(days, [expiry]) == [(days[0], days[1], expiry)]
    assert not schedule(days[:-1], [expiry])


def test_overlay_is_incremental_and_expiry_weighted():
    assert overlay_return(100, 102, 2, 110) == Decimal("-6")
    assert overlay_return(100, 102, 2, 95) == Decimal("2")
    summary = summarize({"first": [Decimal(2), Decimal(2)], "second": [Decimal(-6)]})
    assert summary["average"] == -2
    assert summary["cycles"] == 3


def test_no_future_bar_can_change_past_mode():
    start = date(2024, 1, 1)
    bars = [dict(time=str(start + timedelta(days=i)), open=100+i, high=101+i, low=99+i, close=100+i)
            for i in range(65)]
    day = start + timedelta(days=63)
    assert daily_modes(bars, [])[day] == daily_modes(bars[:-1], [])[day]
    assert daily_modes(bars, [])[day]["regime"] == "LOW_VOL_TREND"


def test_volatility_comparison_holds_trades_fixed():
    from app.terminal.regime_backtest import regroup

    expiry = date(2025, 1, 30)
    signal = date(2024, 12, 30)
    outcomes = [(expiry, 30, "LOW_VOL_RANGE", "india_vix", Decimal("2"))]
    alternative = {signal: {"regime": "TRANSITIONAL", "vol_source": "nifty_realised_vol"}}
    assert regroup(outcomes, {expiry: signal}, alternative) == [
        (expiry, 30, "TRANSITIONAL", "nifty_realised_vol", Decimal("2"))]

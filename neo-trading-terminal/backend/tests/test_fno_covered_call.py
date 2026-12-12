from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.terminal.fno_ban import parse_ban_csv
from app.terminal.fno_covered_call import covered_call_candidates, covered_call_returns

NOW = datetime(2026, 11, 23, 5, tzinfo=UTC)
DAY = date(2026, 11, 23)
CLOSE = NOW + timedelta(hours=5)
AGE = timedelta(seconds=120)
VALID = {"bid": "20", "ask": "23", "bid_quantity": "1", "depth_quantity_unit": "lots"}


def fixtures(payload, *, expiry=DAY + timedelta(days=30), stock_time=NOW, call_time=NOW):
    stock = dict(id="eq", segment="nse_cm", kind="EQUITY", underlying="TEST",
                 payload={"ltp": "1000"}, order_at=stock_time)
    call = dict(id="ce", segment="nse_fo", kind="OPTION", option_type="CE", underlying="TEST",
                instrument_type="OPTSTK", expiry=expiry, strike=Decimal(1050), lot_size=100,
                payload=payload, order_at=call_time)
    return [stock, call]


def test_decimal_returns_and_expiry_boundary():
    result = covered_call_returns(Decimal(1000), Decimal(20), Decimal(1050), 100, 30)
    assert [Decimal(result[key]).quantize(Decimal("0.01")) for key in (
        "gross_premium_yield_pct", "annualized_yield_pct", "if_called_return_pct"
    )] == list(map(Decimal, ("2.00", "24.33", "7.00")))
    assert result["gross_premium_per_lot"] == "2000"
    rows, _, _ = covered_call_candidates(fixtures(VALID, expiry=DAY), [], NOW, CLOSE, AGE)
    assert rows[0]["metrics"]["annualized_yield_pct"] is None
    rows, _, excluded = covered_call_candidates(fixtures(VALID, expiry=DAY), [], CLOSE, CLOSE, AGE)
    assert not rows and excluded == {"expired": 1}


@pytest.mark.parametrize(("changes", "banned", "flag"), [
    ({}, ["TEST"], "mwpl_banned"),
    ({}, None, "mwpl_unknown"),
    ({"ask": "23.01"}, [], "wide_spread"),
    ({"ask": "19.99"}, [], "crossed_quote"),
    ({"bid": "0"}, [], "no_usable_bid"),
    ({"ask": None}, [], "no_usable_ask"),
    ({"bid_quantity": None}, [], "bid_size_unverified"),
    ({"depth_quantity_unit": None}, [], "bid_size_unverified"),
    ({"bid_quantity": "99", "depth_quantity_unit": "units"}, [], "bid_size_shortfall"),
])
def test_exclusions_are_flagged_and_auditable(changes, banned, flag):
    rows, coverage, excluded = covered_call_candidates(fixtures({**VALID, **changes}), banned, NOW, CLOSE, AGE)
    assert rows[0]["flags"] == [flag]
    assert coverage["ranked"] == 0 and coverage["flagged"] == 1
    assert excluded[flag] == 1


def test_candidate_contract():
    rows, _, _ = covered_call_candidates(fixtures(VALID), [], NOW, CLOSE, AGE)
    row, = rows
    assert set(row) == {"underlying", "expiry", "metrics", "flags", "legs", "blocked"}
    assert row["flags"] == []
    assert set(row["metrics"]) == {
        "risk_adjusted_yield", "iv", "delta", "prob_called", "iv_reason", "iv_price_basis", "breakeven",
        "downside_cushion_pct", "upside_to_strike_pct", "liquidity_score", "reason",
        "limitations", "earnings_in_window", "earnings_reason",
        "ban_status", "days_remaining", "lot_size", "call_contract_id", "stock_contract_id",
        "analysis_quotes", "stock_price", "strike", "call_bid", "call_ask", "spread_ratio",
        "bid_quantity_units", "stock_quote_at", "call_quote_at", "stock_quote_source",
        "call_quote_source", "gross_premium_yield_pct", "annualized_yield_pct",
        "if_called_return_pct", "gross_premium_per_lot",
    }


def test_exact_spread_and_freshness_boundaries():
    rows, coverage, excluded = covered_call_candidates(
        fixtures(VALID, stock_time=NOW-AGE, call_time=NOW-AGE), [], NOW, CLOSE, AGE
    )
    assert excluded == {} and coverage["ranked"] == 1
    assert rows[0]["metrics"]["ban_status"] == "clear"
    assert rows[0]["metrics"]["spread_ratio"] == "0.15"
    assert rows[0]["metrics"]["bid_quantity_units"] == "100"
    rows, _, _ = covered_call_candidates(
        fixtures(VALID, stock_time=NOW-AGE-timedelta(microseconds=1), call_time=NOW+timedelta(seconds=1)),
        [], NOW, CLOSE, AGE,
    )
    assert set(rows[0]["flags"]) == {"spot_stale", "call_stale"}


def test_ban_parser_requires_the_effective_session():
    header = b"Securities in Ban For Trade Date 23-NOV-2026:\r\n"
    assert parse_ban_csv(header + b"1,TEST\r\n2,M&M\r\n", DAY) == ["M&M", "TEST"]
    assert parse_ban_csv(header, DAY) == []
    for invalid in (b"", b"<html>access denied</html>", header + b"1,TEST\n3,TEST", header + b"1,"):
        with pytest.raises(ValueError):
            parse_ban_csv(invalid, DAY)
    with pytest.raises(ValueError):
        parse_ban_csv(header, DAY - timedelta(days=1))


def test_risk_reprices_mid_and_preserves_bid_facts():
    import math
    from app.terminal.fno_covered_call import covered_call_risk
    from app.terminal.quant_pricing import black76

    risk = covered_call_risk(1000, 20, 22, 1050, 30, 6.5)
    tau = 30 / 365
    price = black76(1000 * math.exp(.065 * tau), 1050, tau, risk["iv"], .065, "CALL")
    assert price["price"] == pytest.approx(21, abs=1e-6)
    assert 0 < float(risk["prob_called"]) < float(risk["delta"]) < .5
    assert Decimal(risk["breakeven"]) == 980
    assert Decimal(risk["downside_cushion_pct"]) == 2
    assert risk["iv_price_basis"] == "mid"
    assert covered_call_risk(1000, 20, 19, 1050, 30, 6)["iv_price_basis"] == "bid"
    assert covered_call_risk(1000, 20, 22, 1050, 30, None)["reason"] == "risk_free_rate_unconfigured"
    assert covered_call_risk(1000, 20, 22, 1050, 0, 6)["iv"] is None


def test_blocked_and_soft_rows():
    from app.terminal.fno_live_rankings import page

    rows = []
    for banned, blocked in [(None, True), (["TEST"], True), ([], False)]:
        candidates, counts, _ = covered_call_candidates(fixtures(dict(VALID, ask="24")), banned, NOW, CLOSE, AGE)
        assert candidates[0]["blocked"] is blocked
        assert counts["ranked"] + counts["soft_flagged"] + counts["blocked"] == counts["candidates"]
        rows.extend(candidates)
    view = page({"opportunities": rows}, 0, 5, None, None, "annualized_yield_pct", False)
    assert [row["flags"] for row in view["opportunities"]] == [["wide_spread"]]


def test_adjusted_yield_and_missing_inputs():
    rows, _, _ = covered_call_candidates(fixtures(dict(VALID, ask="21.5")), [], NOW, CLOSE, AGE, 6.5)
    metrics = rows[0]["metrics"]
    assert Decimal(metrics["liquidity_score"]) == 50
    expected = Decimal(metrics["annualized_yield_pct"]) * (1 - Decimal(metrics["prob_called"])) / 2
    assert Decimal(metrics["risk_adjusted_yield"]) == expected
    rows, _, _ = covered_call_candidates(fixtures(VALID), [], NOW, CLOSE, AGE)
    assert rows[0]["metrics"]["risk_adjusted_yield"] is None


def test_stream_priority_is_distinct_from_observed_rest_quotes():
    stock, call = fixtures(VALID)
    other = dict(call, id="other", strike=Decimal("1200"), quote_source="rest")
    rows, coverage, _ = covered_call_candidates([stock, call, other], [], NOW, CLOSE, AGE, stream_budget=2)
    assert len(rows) == 2
    assert coverage["universe"]["budget"] == 2
    assert coverage["universe"]["contracts_covered"] == 1
    assert coverage["universe"]["symbols_covered"] == 1
    assert coverage["universe"]["observed_calls"] == 2

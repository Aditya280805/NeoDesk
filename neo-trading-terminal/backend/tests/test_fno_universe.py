from datetime import date
from decimal import Decimal

from app.terminal.fno_universe import catalogue, stream_plan


def instrument(symbol, kind, token, **fields):
    return dict(symbol=symbol, underlying=symbol, kind=kind, token=token,
                exchange="nse_cm" if kind == "EQUITY" else "nse_fo", lot_size=10, **fields)


def test_subscription_budget_and_token_reuse():
    now = date(2026, 11, 23)
    cash = [instrument(s, "EQUITY", str(i), isin=s, identity_source_fields={"pGroup": "EQ"})
            for i, s in enumerate(("ALPHA", "BETA"))]
    def call(symbol, token, expiry, strike):
        return {**instrument(symbol, "OPTION", token, expiry=expiry, strike=strike, option_type="CE"),
                "symbol": f"{symbol}{expiry}{strike}"}
    near = call("ALPHA", "3", "2026-11-25", 100)
    later = call("ALPHA", "3", "2026-12-30", 100)
    assert catalogue(cash, [near], now)[-1]["id"] != catalogue(cash, [later], now)[-1]["id"]
    rows = catalogue(cash, [near, call("ALPHA", "4", "2026-11-25", 105),
                            call("BETA", "5", "2026-11-25", 110),
                            call("BETA", "6", "2026-11-25", 116)], now)
    selected, rest = stream_plan(rows, {"ALPHA": Decimal(100), "BETA": Decimal(100)}, 4)
    assert [r["token"] for r in selected] == ["0", "1", "3", "5"]
    assert {r["token"] for r in rest} == {"4", "6"}


def test_maximum_stream_subscription_budget():
    today = date(2026, 11, 23)
    equity = dict(id="stock", kind="EQUITY", underlying="ALPHA", option_type=None)
    calls = [
        dict(id=str(i), kind="OPTION", underlying="ALPHA", option_type="CE",
             expiry=today, strike=Decimal(100) + Decimal(i) / 1000)
        for i in range(3500)
    ]
    selected, overflow = stream_plan([equity, *calls], {"ALPHA": Decimal(100)}, 4000)
    assert len(selected) == 3000 and selected[0] == equity
    assert len(overflow) == 501
    assert {r["id"] for r in selected}.isdisjoint(r["id"] for r in overflow)

def test_puts_share_symbol_slots_without_using_itm_strikes():
    expiry = date(2026, 12, 24)
    stock = dict(id="cash", kind="EQUITY", underlying="ALPHA", option_type=None)
    rows = [stock, *[
        dict(id=side + str(strike), kind="OPTION", underlying="ALPHA",
             option_type=side, expiry=expiry, strike=Decimal(strike))
        for side, strike in [("CE", 100), ("CE", 105), ("CE", 110), ("PE", 95), ("PE", 90), ("PE", 105)]
    ]]
    selected, overflow = stream_plan(rows, {"ALPHA": Decimal(100)}, 5)
    assert [row["id"] for row in selected] == ["cash", "CE100", "PE95", "CE105", "PE90"]
    assert {row["id"] for row in overflow} == {"CE110", "PE105"}

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.terminal.fno_replay import Replay, simulate


def test_rule_replay_enters_after_signal_and_skips_unmatched_minutes():
    start = datetime(2026, 11, 23, 6, tzinfo=UTC)
    body = Replay(start=start, end=start + timedelta(minutes=6), rules={
        "name": "covered call", "max_entry_debit": 95, "legs": [
            {"instrument": "stock", "side": "long", "units": 1},
            {"instrument": "call", "side": "short", "units": 1}]})
    rows = []
    for i, quotes in enumerate([[(99, 101), (4, 5)], [(99, 100), (5, 6)],
                                [(100, 102)], [(101, 103), (5, 7)], [(105, 107), (5, 6)]]):
        for instrument, (bid, ask) in zip(("stock", "call"), quotes):
            rows.append(dict(sampled_at=start+timedelta(minutes=i), instrument_id=instrument,
                             payload={"bid": bid, "ask": ask}))
    result = simulate(body, rows)
    assert result["matched_minutes"] == 4
    assert result["signal_at"] == start + timedelta(minutes=1)
    assert result["entry"] == (start + timedelta(minutes=3), Decimal(98))
    assert result["gross_pnl_inr"] == Decimal(1)

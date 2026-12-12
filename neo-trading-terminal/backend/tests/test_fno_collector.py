from datetime import UTC, datetime, time
from decimal import Decimal

from app.terminal.fno_collector import SessionCalendar, rest_payload, rest_batch


def test_holiday_and_special_session():
    calendar = SessionCalendar({"2026-11-24": [], "2026-11-22": [["18:00", "19:00"]]})
    assert not calendar.is_open(datetime(2026, 11, 24, 5, tzinfo=UTC))
    assert calendar.is_open(datetime(2026, 11, 22, 13, tzinfo=UTC))
    assert not calendar.is_open(datetime(2026, 11, 22, 13, 30, tzinfo=UTC))


def test_rest_never_guesses_missing_quote_fields():
    payload = rest_payload({"ltp": "100", "depth": {"buy": [
        {"price": 5, "quantity": 10}, {"price": 8, "quantity": 20}]}})
    assert payload == {"ltp": "100", "bid": "8", "bid_quantity": "20"}


def test_put_ask_only_retains_configured_quantity_unit():
    from unittest.mock import Mock

    from app.terminal.fno_collector import rest_quotes

    broker = Mock()
    broker.quotes.return_value = [{"exchange": "nse_fo", "exchange_token": "42",
                                   "depth": {"sell": [{"price": 10, "quantity": 2}]}}]
    quote, = rest_quotes(broker, [{"segment": "nse_fo", "token": "42", "id": "put"}], "lots")
    assert quote["payload"] == {"ask": "10", "ask_quantity": "2", "depth_quantity_unit": "lots"}


def test_oldest_batch_excludes_not_due_and_caps_size():
    rows = [{"id": str(i)} for i in range(60)]
    due = {"0": 100, "1": 2}
    batch = rest_batch(rows, due, 10)
    assert len(batch) == 50
    assert {"0", "1"}.isdisjoint(r["id"] for r in batch)


def test_reconnect_bootstraps_and_removes_before_adding():
    import asyncio
    from types import SimpleNamespace

    from app.terminal.fno_collector import Collector

    events = []

    class Feed:
        def __init__(self):
            self.trading_symbols = {}

        async def connect(self):
            events.append("connect")

        async def close(self):
            events.append("close")

        async def __aiter__(self):
            await asyncio.Future()
            yield

        async def subscribe_depth(self, tokens):
            self.trading_symbols.update({token.inputtoken: "STOCK" for token in tokens})
            events.extend(("subscribe", token.instrument_token) for token in tokens)

        async def unsubscribe_depth(self, tokens):
            events.extend(("unsubscribe", token.instrument_token) for token in tokens)

        async def snapshot(self, tokens, intent):
            assert intent == "depth"
            events.extend(("snapshot", token.instrument_token) for token in tokens)

    def row(token):
        return dict(segment="nse_cm", token=token, id=token)

    async def run():
        c = Collector(None, SimpleNamespace(create_websocket=lambda **_: Feed()),
                      SessionCalendar({}), 1, 2)
        await c.rebalance([row("1")])
        await c.rebalance([row("2")])
        c.on_disconnect()
        await c.rebalance([row("2")])
        await c.close_feed()

    asyncio.run(run())
    assert events == ["connect", ("subscribe", "1"), ("snapshot", "1"),
                      ("unsubscribe", "1"), ("subscribe", "2"), ("snapshot", "2"),
                      "close", "connect", ("subscribe", "2"), ("snapshot", "2"), "close"]


def test_never_updated_stream_frame_cannot_replace_valid_quote():
    from app.terminal.fno_collector import Collector, SFeedScrip

    collector = Collector(None, None, SessionCalendar({}), 1, 2)
    collector.selected[("nse_cm", "123")] = "stock"
    message = SFeedScrip.model_construct(
        exchange_segment="nse_cm", instrument_token="123", last_traded_price=100,
        volume_traded_today=50, open_interest=0, buy=[], sell=[],
        last_update_time=int(datetime.now(UTC).timestamp()))
    collector.on_message(message)
    collector.on_message(message.model_copy(update={"last_update_time": 0, "last_traded_price": 99}))
    assert collector.pending["stock"]["payload"]["ltp"] == "100"


def test_report_separates_priority_from_universe_coverage():
    from datetime import timedelta
    from app.terminal.fno_collector import report

    now = datetime.now(UTC)
    rows = [
        dict(id="s", underlying="ABC", kind="EQUITY", option_type=None),
        dict(id="c1", underlying="ABC", kind="OPTION", option_type="CE", strike=Decimal(105)),
        dict(id="c2", underlying="ABC", kind="OPTION", option_type="CE", strike=Decimal(110)),
    ]
    def quote(at, payload):
        return dict(received_at=at, observed_at=at, order_at=at, payload=payload)
    quotes = {"s": quote(now, {"ltp": "100"}),
              "c1": quote(now, {"bid": "2", "ask": "3"}),
              "c2": quote(now - timedelta(seconds=121), {"bid": "1", "ask": "2"})}
    result = report(rows, {"s", "c1"}, quotes, now)["coverage"]
    assert result["priority"] == {"eligible_calls": 1, "fresh_two_sided": 1}
    assert result["universe"] == {"eligible_calls": 2, "fresh_two_sided": 1}

    rows.append(dict(id="p", underlying="ABC", kind="OPTION", option_type="PE", strike=Decimal(95)))
    quotes["p"] = quote(now, {"bid": "2", "ask": "3"})
    with_put = report(rows, {"s", "c1", "p"}, quotes, now)["coverage"]["priority"]
    assert with_put == {"eligible_calls": 1, "fresh_two_sided": 1, "eligible_puts": 1, "fresh_two_sided_puts": 1}


def test_service_login_renews_expired_session_and_backs_off(monkeypatch):
    from datetime import date
    from types import SimpleNamespace
    import pytest

    from app.terminal import fno_collector

    stamp = [100.0]
    monkeypatch.setattr(fno_collector, "monotonic", lambda: stamp[0])
    login = fno_collector.ServiceLogin("fixtures-only", "FIX", "JBSWY3DPEHPK3PXP", "123456")
    attempts = []
    rejected = [False]

    def begin(**kwargs):
        attempts.append("login")
        return {"data": {"status": "success", "kType": "View"}}

    def validate(**kwargs):
        attempts.append("validate")
        return {"data": {"status": "failed" if rejected[0] else "success", "kType": "Trade"}}

    sdk = SimpleNamespace(totp_login=begin, totp_validate=validate)
    day = date(2026, 11, 23)
    login.ensure(sdk, day)
    login.ensure(sdk, day)
    assert attempts == ["login", "validate"]
    stamp[0] += 61
    login.invalidate()
    rejected[0] = True
    with pytest.raises(fno_collector.AuthenticationError):
        login.ensure(sdk, day)
    stamp[0] += 60
    with pytest.raises(fno_collector.AuthenticationError):
        login.ensure(sdk, day)
    assert attempts.count("login") == 2
    stamp[0] += 241
    rejected[0] = False
    login.ensure(sdk, day)
    assert attempts.count("login") == 3 and login.session_date == day

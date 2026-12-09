"""A broker tick reaches the website without another REST quote call."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from app.terminal.feed import MarketFeeds


def test_quote_feed_pushes_and_reuses_one_session_subscription():
    async def scenario():
        ticks = asyncio.Queue()

        class Socket:
            subscribe_scrips = AsyncMock()

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                pass

            def __aiter__(self):
                return self

            async def __anext__(self):
                return await ticks.get()

        socket = Socket()
        client = Mock()
        client.create_websocket.return_value = socket
        broker = Mock(is_authenticated=True)
        broker._sdk.return_value = client
        session = SimpleNamespace(broker=broker, source='kotak', generation='g')
        item = dict(id='nse_cm|1', exchange='nse_cm', token='1', symbol='ABC', kind='EQUITY')
        market = Mock(user_sessions={7:session})
        market.get_session.return_value = session
        market.store.instrument.return_value = item
        market.quotes.return_value = [dict(id=item['id'], ltp=90)]
        delivered = asyncio.Event()
        manager = Mock(user_ids={'socket':7})
        manager.broadcast = AsyncMock(side_effect=lambda _: delivered.set())
        feeds = MarketFeeds(market, manager)
        try:
            assert (await feeds.quotes([item['id']], 7))[0]['ltp'] == 90
            await ticks.put(SimpleNamespace(type='scrip', exchange_segment='nse_cm', instrument_token='1',
                last_traded_price=100, net_change_percent=1, open_price=99, high_price=101, low_price=98,
                close_price=99, volume_traded_today=5, average_trade_price=99, total_traded_value=495))
            await asyncio.wait_for(delivered.wait(), 3)
            assert manager.broadcast.await_args.args[0]['user_id'] == 7
            assert (await feeds.quotes([item['id']], 7))[0]['ltp'] == 100
            market.quotes.assert_called_once()
            socket.subscribe_scrips.assert_awaited_once()
        finally:
            await feeds.close()
    asyncio.run(scenario())

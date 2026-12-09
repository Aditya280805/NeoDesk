"""One demand-driven Kotak SFeed per active broker session."""
import asyncio
import logging
from datetime import UTC, datetime
from math import isfinite
from time import monotonic

from neo_api_client.websocket.feed import WsToken
from starlette.concurrency import run_in_threadpool

from app.terminal.catalogue import quote_token


class QuoteFeed:
    def __init__(self, broker, uid, manager):
        self.broker, self.uid, self.manager = broker, uid, manager
        self.wanted = {}
        self.latest = {}
        self.pending = {}

    def request(self, items):
        now = monotonic()
        for item in items:
            key = item['id']
            if key in self.wanted or len(self.wanted) < 200:
                self.wanted[key] = (now, item)

    async def read(self, socket, mapping):
        async for tick in socket:
            if tick.type not in ('scrip', 'index'):
                continue
            token = tick.name if tick.type == 'index' else tick.instrument_token
            item = mapping.get((tick.exchange_segment, token.casefold()))
            if not item or not isfinite(tick.last_traded_price) or tick.last_traded_price <= 0 or not isfinite(tick.net_change_percent):
                continue
            row = dict(id=item['id'], symbol=item['symbol'], source='kotak',
                       ltp=tick.last_traded_price, change_pct=tick.net_change_percent,
                       received_at=datetime.now(UTC).isoformat(),
                       ohlc=dict(open=tick.open_price, high=tick.high_price, low=tick.low_price, close=tick.close_price))
            if tick.type == 'scrip':
                row.update(volume=tick.volume_traded_today, vwap=tick.average_trade_price,
                           turnover_estimate=tick.total_traded_value)
            self.latest[item['id']] = (monotonic(), row)
            self.pending[item['id']] = row

    async def run(self):
        mapping = {}
        async with self.broker._sdk().create_websocket() as socket:
            reader = asyncio.create_task(self.read(socket, mapping))
            subscribed = {False: set(), True: set()}
            try:
                while self.wanted and not reader.done():
                    self.wanted = {k:v for k,v in self.wanted.items() if monotonic()-v[0] < 20}
                    desired = {False: set(), True: set()}
                    mapping.clear()
                    for _, item in self.wanted.values():
                        token = WsToken(item['exchange'], str(quote_token(item)))
                        desired[item['kind']=='INDEX'].add(token)
                        mapping[(token.exchange_segment, token.instrument_token.casefold())] = item
                    for key in self.latest.keys() - self.wanted.keys():
                        self.latest.pop(key)
                    for index, tokens in desired.items():
                        remove = subscribed[index] - tokens
                        add = tokens - subscribed[index]
                        if remove:
                            await (socket.unsubscribe_index if index else socket.unsubscribe_scrips)(list(remove))
                        if add:
                            await (socket.subscribe_index if index else socket.subscribe_scrips)(list(add))
                        subscribed[index] = tokens
                    pending, self.pending = self.pending, {}
                    for key, row in pending.items():
                        if key in self.wanted:
                            await self.manager.broadcast(dict(type='QUOTE', data=row, user_id=self.uid))
                    await asyncio.sleep(.2)
                if reader.done():
                    reader.result()
            finally:
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
                self.latest.clear()
                self.pending.clear()


class MarketFeeds:
    def __init__(self, market, manager):
        self.market, self.manager = market, manager
        self.feeds = {}

    async def quotes(self, ids, uid):
        session = await run_in_threadpool(self.market.get_session, uid)
        if not ids or session.source != 'kotak' or not session.broker.is_authenticated:
            return await run_in_threadpool(self.market.quotes, ids, user_id=uid)
        generation = session.generation
        items = await run_in_threadpool(lambda: [self.market.store.instrument(i) for i in dict.fromkeys(ids)])
        entry = self.feeds.get(uid)
        if not entry or generation != entry[0]:
            if entry:
                entry[2].cancel()
            feed = QuoteFeed(session.broker, uid, self.manager)
            task = asyncio.create_task(self.serve(uid, session, generation, feed))
            self.feeds[uid] = generation, feed, task
        else:
            feed = entry[1]
        feed.request(items)
        fresh = {k:r for k,(t,r) in feed.latest.items() if monotonic()-t < 15}
        missing = [i for i in dict.fromkeys(ids) if i not in fresh]
        if missing:
            rows = await run_in_threadpool(self.market.quotes, missing, user_id=uid)
            fresh.update({r['id']:r for r in rows})
            for key in ids:
                tick = feed.latest.get(key)
                if tick and monotonic()-tick[0] < 15 and (key not in fresh or tick[1]['received_at'] > fresh[key].get('received_at', '')):
                    fresh[key] = tick[1]
        return [fresh[k] for k in dict.fromkeys(ids) if k in fresh]

    async def serve(self, uid, session, generation, feed):
        try:
            while self.market.user_sessions.get(uid) is session and session.generation == generation:
                if not any(monotonic()-t < 20 for t,_ in feed.wanted.values()):
                    break
                if uid in self.manager.user_ids.values():
                    worker = asyncio.create_task(feed.run())
                    try:
                        while not worker.done() and uid in self.manager.user_ids.values() and self.market.user_sessions.get(uid) is session and session.generation == generation:
                            await asyncio.sleep(.2)
                        if worker.done():
                            worker.result()
                    except Exception as exc:
                        logging.getLogger(__name__).warning('Market feed interrupted (%s)', type(exc).__name__)
                    finally:
                        worker.cancel()
                        await asyncio.gather(worker, return_exceptions=True)
                    await asyncio.sleep(5)
                else:
                    await asyncio.sleep(1)
        finally:
            if self.feeds.get(uid, (None,))[0] == generation:
                self.feeds.pop(uid, None)

    async def close(self):
        tasks = [entry[2] for entry in self.feeds.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

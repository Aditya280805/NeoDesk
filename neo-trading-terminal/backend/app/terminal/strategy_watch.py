"""End-of-day strategy watches: check covered-call setups against the NSE daily archive and record alerts.

Read-only over market data. A watch never places an order; an alert only says a setup met the user's threshold
on the latest archived close.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

log = logging.getLogger(__name__)
MAX_WATCHES = 25
CHECK_INTERVAL_SECONDS = 1800
LIMITATIONS = [
    'Uses the latest NSE daily close: the premium is the call\'s closing price, not a price you could trade at now.',
    'Strike and expiry follow the same rules as strategy drafts (nearest strike to the OTM target, first expiry at least N days away).',
    'An alert is information, not a recommendation, and no order is placed.',
]


class WatchBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: Literal['covered_call'] = 'covered_call'
    underlying_id: str = Field(min_length=1, max_length=40, pattern=r'^[A-Z0-9&_-]+$')
    call_otm_percent: Decimal = Field(default=Decimal('2'), ge=0, le=50, max_digits=6, decimal_places=2)
    min_days_to_expiry: int = Field(default=7, ge=1, le=90)
    min_premium_yield_percent: Decimal = Field(ge=Decimal('0.01'), le=50, max_digits=6, decimal_places=2)


def _text(v: Decimal | None) -> str | None:
    return None if v is None else format(v.quantize(Decimal('0.01')).normalize(), 'f')


def evaluate(archive, watch: dict, day: date | None = None) -> dict:
    """The setup a draft would pick on `day` (default: latest archived day) and whether it meets the threshold."""
    symbol = watch['underlying_id']
    min_days = int(watch['min_days_to_expiry'])
    with archive._conn() as c:
        if day is None:
            row = c.execute('SELECT max(day) FROM nse_daily_history.stocks WHERE symbol = %s', [symbol]).fetchone()
            day = row[0] if row else None
        if day is None:
            return {'status': 'not_in_archive', 'day': None}
        spot_row = c.execute('SELECT close FROM nse_daily_history.stocks WHERE symbol = %s AND day = %s', [symbol, day]).fetchone()
        calls = c.execute('''SELECT expiry, strike, close, lot FROM nse_daily_history.calls
                             WHERE symbol = %s AND day = %s AND close IS NOT NULL AND close > 0 AND expiry >= %s::date + %s
                             ORDER BY expiry, strike''', [symbol, day, day, min_days]).fetchall()
    return pick_setup(day, spot_row[0] if spot_row else None, calls, watch)


def pick_setup(day: date, spot, calls, watch: dict) -> dict:
    """Pure part of `evaluate`: calls are (expiry, strike, close, lot) rows already at least N days out, sorted by expiry."""
    otm = Decimal(str(watch['call_otm_percent']))
    out = {'status': 'ok', 'day': day.isoformat()}
    if spot is None:
        return {**out, 'status': 'no_stock_price'}
    spot = Decimal(str(spot))
    if not calls:
        return {**out, 'status': 'no_eligible_calls', 'spot': _text(spot)}
    expiry = calls[0][0]
    pool = [r for r in calls if r[0] == expiry]
    target = spot * (1 + otm / 100)
    # Same tie-break as strategy drafts: nearest strike to the target, the higher one on a tie.
    exp, strike, premium, lot = min(pool, key=lambda r: (abs(Decimal(str(r[1])) - target), -Decimal(str(r[1]))))
    strike, premium = Decimal(str(strike)), Decimal(str(premium))
    yield_pct = premium * 100 / spot
    threshold = Decimal(str(watch['min_premium_yield_percent']))
    return {**out, 'spot': _text(spot), 'expiry': exp.isoformat(), 'days_to_expiry': (exp - day).days, 'strike': _text(strike),
            'strike_otm_percent': _text((strike / spot - 1) * 100), 'premium': _text(premium), 'lot_size': lot,
            'premium_yield_percent': _text(yield_pct), 'threshold_percent': _text(threshold), 'triggered': yield_pct >= threshold}


def alert_text(watch: dict, r: dict) -> str:
    return (f"{watch['underlying_id']} {r['expiry']} {r['strike']} call closed at ₹{r['premium']} on {r['day']}: "
            f"{r['premium_yield_percent']}% of the ₹{r['spot']} stock close, at or above your {r['threshold_percent']}% threshold "
            f"({r['days_to_expiry']} days to expiry, strike {r['strike_otm_percent']}% above spot).")


class WatchService:
    def __init__(self, platform, archive, *, clock=time.time):
        self.platform, self.archive, self.clock = platform, archive, clock
        self.task = None
        with platform._db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS strategy_watches(id TEXT PRIMARY KEY,owner INTEGER NOT NULL,body TEXT NOT NULL,created_at REAL NOT NULL,
                    last_day TEXT,last_result TEXT);
                CREATE TABLE IF NOT EXISTS strategy_watch_alerts(id TEXT PRIMARY KEY,owner INTEGER NOT NULL,watch_id TEXT NOT NULL,day TEXT NOT NULL,
                    payload TEXT NOT NULL,created_at REAL NOT NULL,read_at REAL,UNIQUE(watch_id,day));''')

    # -- storage -----------------------------------------------------------------------------------------------------
    def _row(self, r):
        return {'id': r[0], **json.loads(r[1]), 'created_at': r[2], 'last_day': r[3], 'last_result': json.loads(r[4]) if r[4] else None}

    def list(self, owner):
        with self.platform._db() as db:
            rows = db.execute('SELECT id,body,created_at,last_day,last_result FROM strategy_watches WHERE owner=? ORDER BY created_at', (owner,)).fetchall()
        return [self._row(r) for r in rows]

    def create(self, owner, body: WatchBody):
        if self.archive is None:
            raise LookupError('archive_unavailable')
        if body.underlying_id not in set(self.archive.symbols()):
            raise ValueError('not_in_archive')
        with self.platform._db() as db:
            if db.execute('SELECT count(*) FROM strategy_watches WHERE owner=?', (owner,)).fetchone()[0] >= MAX_WATCHES:
                raise OverflowError('too_many_watches')
            id = str(uuid4())
            db.execute('INSERT INTO strategy_watches VALUES(?,?,?,?,NULL,NULL)', (id, owner, body.model_dump_json(), self.clock()))
        self.check(owner=owner, watch_id=id)
        return next(w for w in self.list(owner) if w['id'] == id)

    def delete(self, owner, id):
        with self.platform._db() as db:
            gone = db.execute('DELETE FROM strategy_watches WHERE owner=? AND id=?', (owner, str(id))).rowcount
            db.execute('DELETE FROM strategy_watch_alerts WHERE owner=? AND watch_id=?', (owner, str(id)))
        if not gone:
            raise KeyError('watch')

    def alerts(self, owner, *, limit=50):
        with self.platform._db() as db:
            rows = db.execute('SELECT id,watch_id,day,payload,created_at,read_at FROM strategy_watch_alerts WHERE owner=? ORDER BY day DESC, created_at DESC LIMIT ?',
                              (owner, limit)).fetchall()
        return [{'id': r[0], 'watch_id': r[1], 'day': r[2], **json.loads(r[3]), 'created_at': r[4], 'read': r[5] is not None} for r in rows]

    def mark_read(self, owner):
        with self.platform._db() as db:
            db.execute('UPDATE strategy_watch_alerts SET read_at=? WHERE owner=? AND read_at IS NULL', (self.clock(), owner))

    # -- checking ----------------------------------------------------------------------------------------------------
    def check(self, *, owner=None, watch_id=None, force=False):
        """Evaluate watches whose latest archived day is newer than their last check. Returns new alert count."""
        if self.archive is None:
            return 0
        where, args = '1=1', []
        if owner is not None:
            where += ' AND owner=?'; args.append(owner)
        if watch_id is not None:
            where += ' AND id=?'; args.append(watch_id)
        with self.platform._db() as db:
            rows = db.execute(f'SELECT id,owner,body,last_day FROM strategy_watches WHERE {where}', args).fetchall()
        new = 0
        for id, wowner, body, last_day in rows:
            watch = json.loads(body)
            try:
                result = evaluate(self.archive, watch)
            except Exception:  # one bad symbol must not stop the others
                log.exception('strategy watch %s failed', id)
                continue
            if not force and last_day and result.get('day') and result['day'] <= last_day:
                continue
            with self.platform._db() as db:
                db.execute('UPDATE strategy_watches SET last_day=?,last_result=? WHERE id=?', (result.get('day'), json.dumps(result), id))
                if result.get('triggered'):
                    payload = {'watch': watch, 'result': result, 'message': alert_text(watch, result), 'limitations': LIMITATIONS}
                    new += db.execute('INSERT OR IGNORE INTO strategy_watch_alerts VALUES(?,?,?,?,?,?,NULL)',
                                      (str(uuid4()), wowner, id, result['day'], json.dumps(payload), self.clock())).rowcount
        return new

    async def _loop(self):
        while True:
            try:
                await asyncio.to_thread(self.check)
            except Exception:
                log.exception('strategy watch check failed')
            await asyncio.sleep(CHECK_INTERVAL_SECONDS)

    async def start(self):
        if self.archive is not None and self.task is None:
            self.task = asyncio.create_task(self._loop())

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

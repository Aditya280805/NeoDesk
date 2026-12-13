"""Read-only adapter: the local NSE daily archive (nse_daily_history) as an options-history.1 dataset.

The archive has daily closes for stocks and stock calls, plus settlement prices and optional puts; no bid/ask.
So each daily close becomes a zero-width quote (bid = ask = close) at 15:30 IST with no depth, every
backtest runs with fill_policy='assume_unlimited_depth' (the engine marks that low confidence), and an
expiry settles physically at the stock's close on expiry day. Optional put history uses the same
(symbol, day, expiry, strike, close, lot) columns as calls. Strikes are limited to a band around
that day's stock close to keep a 5-year dataset small enough to resolve in memory.
"""
import hashlib
import json
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

IST = timezone(timedelta(hours=5, minutes=30))
SOURCE = 'nse-daily-archive'
STRIKE_BAND = Decimal('0.25')
ARCHIVE_LIMITATIONS = [
    'NSE daily archive: fills use daily closing prices as both bid and ask; real spreads and depth are unknown.',
    'Entries fill at the next trading day\'s close after the decision; expiries settle at the stock\'s close on expiry day.',
]


def _close_stamp(day):
    return datetime.combine(day, time(15, 30), IST).astimezone(timezone.utc).isoformat()


def _text(value):
    return format(Decimal(value).normalize(), 'f') if value is not None else None


class NseArchive:
    def __init__(self, dsn, *, connect=None):
        self.dsn = dsn
        self._connect = connect

    def _conn(self):
        if self._connect:
            return self._connect()
        import psycopg
        conn = psycopg.connect(self.dsn, connect_timeout=5)
        conn.read_only = True
        return conn

    def symbols(self):
        with self._conn() as c:
            return [r[0] for r in c.execute('SELECT DISTINCT symbol FROM nse_daily_history.stocks ORDER BY 1').fetchall()]

    def summary(self):
        with self._conn() as c:
            first, last = c.execute('SELECT min(day), max(day) FROM nse_daily_history.stocks').fetchone()
        return {'first_day': first.isoformat() if first else None, 'last_day': last.isoformat() if last else None}

    def adjustment_days(self, symbol):
        """Days with a one-day move beyond -35% / +60%: for F&O stocks that is a split or bonus (prices are unadjusted)."""
        with self._conn() as c:
            rows = c.execute('''SELECT day FROM nse_daily_history.stocks WHERE symbol = %s AND previous_close > 0
                                AND (close / previous_close < 0.65 OR close / previous_close > 1.6) ORDER BY day''', [symbol]).fetchall()
        return [r[0] for r in rows]

    def first_lot_day(self, symbol):
        """First day the archive records a lot size for this symbol's calls (older rows have none)."""
        with self._conn() as c:
            row = c.execute('SELECT min(day) FROM nse_daily_history.calls WHERE symbol = %s AND lot IS NOT NULL', [symbol]).fetchone()
        return row[0] if row else None

    def has_puts(self):
        with self._conn() as c:
            return bool(c.execute("SELECT to_regclass('nse_daily_history.puts')").fetchone()[0])

    def option_expiries(self, symbol):
        """Every expiry the archive has calls (or puts) for, newest first."""
        with self._conn() as c:
            if c.execute("SELECT to_regclass('nse_daily_history.puts')").fetchone()[0]:
                sql = ('SELECT expiry FROM nse_daily_history.calls WHERE symbol = %s '
                       'UNION SELECT expiry FROM nse_daily_history.puts WHERE symbol = %s ORDER BY 1 DESC')
                return [r[0] for r in c.execute(sql, [symbol, symbol]).fetchall()]
            sql = 'SELECT DISTINCT expiry FROM nse_daily_history.calls WHERE symbol = %s ORDER BY 1 DESC'
            return [r[0] for r in c.execute(sql, [symbol]).fetchall()]

    def replay_instruments(self, symbol, expiry):
        """The stock plus every call/put strike quoted for one expiry, as replay instrument ids."""
        with self._conn() as c:
            out = [{'id': symbol, 'kind': 'equity', 'expiry': None, 'strike': None, 'lot': None}]
            tables = [('call', 'C', 'calls')]
            if c.execute("SELECT to_regclass('nse_daily_history.puts')").fetchone()[0]:
                tables.append(('put', 'P', 'puts'))
            for kind, prefix, table in tables:
                sql = (f'SELECT strike, max(lot) FROM nse_daily_history.{table} '
                       'WHERE symbol = %s AND expiry = %s GROUP BY strike ORDER BY strike')
                for strike, lot in c.execute(sql, [symbol, expiry]).fetchall():
                    out.append({'id': f'{symbol}:{expiry.isoformat()}:{prefix}{_text(strike)}', 'kind': kind,
                                'expiry': expiry.isoformat(), 'strike': _text(strike), 'lot': lot})
        return out

    def replay_rows(self, ids, start, end):
        """Daily closes for replay instrument ids: {instrument_id, sampled_at, payload: {bid, ask}}, bid = ask = close."""
        from decimal import Decimal, InvalidOperation
        rows = []
        with self._conn() as c:
            has_puts = bool(c.execute("SELECT to_regclass('nse_daily_history.puts')").fetchone()[0])
            for id in ids:
                parts = id.split(':')
                if len(parts) == 1:
                    sql = ('SELECT day, close FROM nse_daily_history.stocks WHERE symbol = %s '
                           'AND day BETWEEN %s AND %s AND close > 0 ORDER BY day')
                    found = c.execute(sql, [parts[0], start, end]).fetchall()
                elif len(parts) == 3 and parts[2][:1] in ('C', 'P'):
                    try:
                        expiry, strike = date.fromisoformat(parts[1]), Decimal(parts[2][1:])
                    except (ValueError, InvalidOperation):
                        raise ValueError(f'Unknown archive instrument {id}') from None
                    table = 'calls' if parts[2][0] == 'C' else 'puts'
                    found = []
                    if table == 'calls' or has_puts:
                        sql = (f'SELECT day, close FROM nse_daily_history.{table} WHERE symbol = %s AND expiry = %s '
                               'AND strike = %s AND day BETWEEN %s AND %s AND close > 0 ORDER BY day')
                        found = c.execute(sql, [parts[0], expiry, strike, start, end]).fetchall()
                else:
                    raise ValueError(f'Unknown archive instrument {id}')
                rows += [{'instrument_id': id, 'sampled_at': day, 'payload': {'bid': close, 'ask': close}} for day, close in found]
        return sorted(rows, key=lambda r: r['sampled_at'])

    def dataset(self, symbol, start=None, end=None):
        """Build an in-memory dataset for one symbol. Returns None if the symbol has no stock rows."""
        with self._conn() as c:
            where, args = 'symbol = %s', [symbol]
            if start:
                where += ' AND day >= %s'; args.append(start)
            if end:
                where += ' AND day <= %s'; args.append(end)
            stocks = c.execute(f'SELECT day, close FROM nse_daily_history.stocks WHERE {where} AND close IS NOT NULL ORDER BY day', args).fetchall()
            if not stocks:
                return None
            calls = c.execute(
                f'''SELECT c.day, c.expiry, c.strike, c.close, c.lot FROM nse_daily_history.calls c
                    JOIN nse_daily_history.stocks s ON s.day = c.day AND s.symbol = c.symbol
                    WHERE {' AND '.join('c.' + part for part in where.split(' AND '))} AND c.close IS NOT NULL AND c.close > 0
                      AND c.strike BETWEEN s.close * %s AND s.close * %s
                    ORDER BY c.expiry, c.strike, c.day''',
                [*args, 1 - STRIKE_BAND, 1 + STRIKE_BAND]).fetchall()
            puts = []
            if c.execute("SELECT to_regclass('nse_daily_history.puts')").fetchone()[0]:
                puts = c.execute(
                    f"""SELECT p.day, p.expiry, p.strike, p.close, p.lot FROM nse_daily_history.puts p
                        JOIN nse_daily_history.stocks s ON s.day = p.day AND s.symbol = p.symbol
                        WHERE {' AND '.join('p.' + part for part in where.split(' AND '))}
                          AND p.close > 0 AND p.strike BETWEEN s.close * %s AND s.close
                        ORDER BY p.expiry, p.strike, p.day""", [*args, 1 - STRIKE_BAND]).fetchall()
            expiries = sorted({r[1] for r in (*calls, *puts)})
            settle = dict(c.execute('SELECT day, close FROM nse_daily_history.stocks WHERE symbol = %s AND day = ANY(%s) AND close IS NOT NULL',
                                    [symbol, expiries]).fetchall()) if expiries else {}
        return build_dataset(symbol, stocks, calls, settle, puts=puts)


def build_dataset(symbol, stocks, calls, settle, *, puts=()):
    """stocks: [(day, close)], calls: [(day, expiry, strike, close, lot)], settle: {expiry_day: stock_close}."""
    stock_id = symbol  # the resolver looks the stock up by its plain NSE symbol
    first = _close_stamp(stocks[0][0])
    rows, windows = [], []

    def contract(id, kind, lot, at, expiry=None, strike=None):
        row = dict(row_type='contract', record_id=f'c:{id}', contract_id=id, timestamp=at, effective_at=at, known_at=at, source=SOURCE,
                   kind=kind, underlying_id=stock_id, exchange='NSE', currency='INR', lot_size=str(lot), deliverable_quantity='1',
                   adjustment_id='original', settlement_rule='physical-european.1')
        if expiry:
            row.update(expiry=expiry.isoformat(), strike=_text(strike))
        rows.append(row)

    def quote(id, day, close):
        at = _close_stamp(day)
        price = _text(close)
        rows.append(dict(row_type='quote', record_id=f'q:{id}:{day}', contract_id=id, timestamp=at, effective_at=at, known_at=at,
                         source=SOURCE, bid=price, ask=price))
        windows.append(dict(contract_id=id, start=at, end=at, interval_seconds=86400))

    contract(stock_id, 'equity', 1, first)
    for day, close in stocks:
        quote(stock_id, day, close)
    seen = {}
    for kind, prefix, observations in (('call', 'C', calls), ('put', 'P', puts)):
        for day, expiry, strike, close, lot in observations:
            if kind == 'put' and (lot is None or lot <= 0):
                continue
            id = f'{stock_id}:{expiry.isoformat()}:{prefix}{_text(strike)}'
            if id not in seen:
                seen[id] = (expiry, strike)
                contract(id, kind, lot or 1, _close_stamp(day), expiry, strike)
            quote(id, day, close)
    for id, (expiry, _strike) in seen.items():
        if expiry in settle:
            at = _close_stamp(expiry)
            rows.append(dict(row_type='settlement', record_id=f's:{id}', contract_id=id, timestamp=at, effective_at=at, known_at=at,
                             source=SOURCE, price=_text(settle[expiry]), settlement_rule='physical-european.1', verified='true'))
    rows.sort(key=lambda r: (r['effective_at'], r['row_type'], r['contract_id'], r['record_id']))
    return _dataset(rows, windows)


def _dataset(rows, windows):
    declaration = dict(provenance='NSE daily bhavcopy archive (local)', source=SOURCE, licence='NSE public archive; personal research use',
                       dataset_status='nse_daily_archive', expected_intervals=windows)
    content_hash = hashlib.sha256(json.dumps(dict(rows=rows, declaration=declaration), sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    times = [r['timestamp'] for r in rows]
    return dict(rows=rows, content_hash=content_hash, declaration=declaration, schema_version='options-history.1',
                coverage=dict(expected_quotes=len(windows), gaps=[], status='declared_complete'), range=dict(start=min(times), end=max(times)))


def trim_dataset(dataset, contract_ids):
    """Keep only the contracts a schedule uses, so the saved run snapshot stays small."""
    keep = set(contract_ids)
    rows = [r for r in dataset['rows'] if r['contract_id'] in keep]
    windows = [w for w in dataset['declaration']['expected_intervals'] if w['contract_id'] in keep]
    return _dataset(rows, windows)

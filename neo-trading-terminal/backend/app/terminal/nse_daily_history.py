"""Rolling five-year NSE archive: stock closes, stock-call closes and sessions.

Each run loads every missing trading day up to --through (default: today, IST) and then
deletes rows older than five years before the latest loaded day, in every archive table
(stocks, calls, call_variants, sessions and the stock-put table filled by nse_archive_puts).

    python -m app.terminal.nse_daily_history            # needs PGPASSWORD for neodesk_admin
"""

import argparse
import os
import csv
import hashlib
import io
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile

import psycopg
from psycopg.types.json import Jsonb


IST = timezone(timedelta(hours=5, minutes=30))
SCHEMA = "nse_daily_history"
SWITCH = date(2024, 7, 8)
MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
KNOWN_OPEN_WEEKENDS = set(map(date.fromisoformat, (
    "2023-11-12", "2024-01-20", "2024-03-02",
    "2024-05-18", "2025-02-01", "2026-02-01", "2026-11-08",
)))


def archive_path(segment, day):
    if day >= SWITCH:
        return f"{segment.lower()}/BhavCopy_NSE_{segment}_0_0_0_{day:%Y%m%d}_F_0000.csv.zip"
    market = {"CM": "EQUITIES", "FO": "DERIVATIVES"}[segment]
    month = MONTHS[day.month - 1]
    return f"historical/{market}/{day.year}/{month}/{segment.lower()}{day:%d}{month}{day.year}bhav.csv.zip"


def download(segment, day):
    path = archive_path(segment, day)
    for attempt in range(3):
        try:
            with urlopen(f"https://archives.nseindia.com/content/{path}", timeout=15) as response:
                data = response.read()
            break
        except HTTPError as error:
            if error.code == 404:
                return None, None
            if error.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
            time.sleep(15 if error.code == 429 else 2 ** attempt)
        except (URLError, TimeoutError):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
    with ZipFile(io.BytesIO(data)) as archive:
        name, = archive.namelist()
        with archive.open(name) as source:
            rows = list(csv.DictReader(io.TextIOWrapper(source, encoding="utf-8-sig")))
    if day >= SWITCH:
        valid = all(row["TradDt"] == day.isoformat() and row["Sgmt"] == segment for row in rows)
    else:
        timestamp = f"{day:%d}-{MONTHS[day.month - 1]}-{day.year}"
        valid = all(row["TIMESTAMP"].upper() == timestamp for row in rows)
    if not rows or not valid:
        raise ValueError(f"Report content does not match {segment} {day}")
    return rows, hashlib.sha256(data).hexdigest()


def fields(row, names):
    return tuple(row[name].strip() or None for name in names.split())


@lru_cache(maxsize=1024)
def legacy_expiry(value):
    return datetime.strptime(value, "%d-%b-%Y").date()


def normalize_counts(row, indices):
    values = list(row)
    for index in indices:
        value = values[index]
        if value is None:
            continue
        try:
            values[index] = int(value)
            continue
        except ValueError:
            number = Decimal(value)
        if not number.is_finite() or number != number.to_integral_value():
            raise ValueError(f"Non-integral exchange count: {value}")
        values[index] = int(number)
    return tuple(values)


def fetch_day(day):
    fo, fo_hash = download("FO", day)
    cm, cm_hash = download("CM", day)
    if fo is None or cm is None:
        return ("both_unavailable" if fo is None and cm is None else "partial",
                [], [], [], cm_hash, fo_hash)
    if day >= SWITCH:
        option_rows = [r for r in fo if r["FinInstrmTp"] == "STO" and r["OptnTp"] == "CE"]
        calls = [
            (day, r["TckrSymb"], r["FininstrmActlXpryDt"] or r["XpryDt"],
             *fields(r, "StrkPric OpnPric HghPric LwPric ClsPric TtlTradgVol OpnIntrst NewBrdLotQty SttlmPric"),
             "units")
            for r in option_rows
        ]
        symbols = {r[1] for r in calls}
        stocks = [
            (day, *fields(r, "TckrSymb ISIN OpnPric HghPric LwPric ClsPric TtlTradgVol PrvsClsgPric"))
            for r in cm if r["SctySrs"] == "EQ" and r["TckrSymb"] in symbols
        ]
    else:
        option_rows = [r for r in fo if r["INSTRUMENT"] == "OPTSTK" and r["OPTION_TYP"] == "CE"]
        calls = [
            (day, r["SYMBOL"], legacy_expiry(r["EXPIRY_DT"]),
             *fields(r, "STRIKE_PR OPEN HIGH LOW CLOSE CONTRACTS OPEN_INT"),
             None, r["SETTLE_PR"] or None, "contracts")
            for r in option_rows
        ]
        symbols = {r[1] for r in calls}
        stocks = [
            (day, *fields(r, "SYMBOL ISIN OPEN HIGH LOW CLOSE TOTTRDQTY PREVCLOSE"))
            for r in cm if r["SERIES"] == "EQ" and r["SYMBOL"] in symbols
        ]
    if not stocks or not calls:
        raise ValueError(f"No matching equity or call rows for {day}")
    keys = [(r[0], r[1], r[2], Decimal(r[3])) for r in calls]
    counts = Counter(keys)
    variants = {}
    unambiguous = []
    for key, bar, raw in zip(keys, calls, option_rows, strict=True):
        if counts[key] == 1:
            unambiguous.append(normalize_counts(bar, (8, 9, 10)))
        else:
            variants.setdefault(key, []).append({k: v for k, v in raw.items() if k})
    return ("loaded", [normalize_counts(row, (7,)) for row in stocks],
            unambiguous, variants, cm_hash, fo_hash)


DDL = """
CREATE TABLE IF NOT EXISTS sessions (
    day date PRIMARY KEY, status text NOT NULL, checked_at timestamptz NOT NULL DEFAULT now(),
    stock_rows integer NOT NULL, call_rows integer NOT NULL, cm_sha text, fo_sha text
);
CREATE TABLE IF NOT EXISTS stocks (
    day date NOT NULL, symbol text NOT NULL, isin text, open numeric, high numeric,
    low numeric, close numeric, volume bigint, previous_close numeric,
    PRIMARY KEY (day, symbol)
);
CREATE TABLE IF NOT EXISTS calls (
    day date NOT NULL, symbol text NOT NULL, expiry date NOT NULL, strike numeric NOT NULL,
    open numeric, high numeric, low numeric, close numeric, volume bigint, open_interest bigint,
    lot integer, settlement numeric, volume_unit text NOT NULL,
    PRIMARY KEY (day, symbol, expiry, strike)
);
CREATE TABLE IF NOT EXISTS call_variants (
    day date, symbol text, expiry date, strike numeric, source_rows jsonb NOT NULL,
    PRIMARY KEY (day, symbol, expiry, strike)
);
"""


def window_start(day):
    try:
        anniversary = day.replace(year=day.year - 5)
    except ValueError:
        anniversary = day.replace(year=day.year - 5, day=28)
    return anniversary + timedelta(days=1)


def candidates(start, end):
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        # Weekend sessions are rare and unlisted ahead of time, so recent weekends are tried too.
        if day.weekday() < 5 or day in KNOWN_OPEN_WEEKENDS or day >= end - timedelta(days=7):
            yield day


def sync(conn, start, end, recheck):
    known = {day: (status, checked) for day, status, checked in conn.execute(
        "SELECT day, status, checked_at FROM sessions WHERE day BETWEEN %s AND %s",
        (start, end),
    )}
    retry_before = datetime.now(timezone.utc) - timedelta(days=14)
    pending = [day for day in candidates(start, end)
               if day not in known or (
                   known[day][0] != "loaded" and (
                       recheck or known[day][0] != "both_unavailable"
                       or day >= end - timedelta(days=7) or known[day][1] < retry_before
                   )
               )]
    conn.commit()
    errors = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        # Small batches bound memory while keeping downloads concurrent.
        for offset in range(0, len(pending), 8):
            batch = pending[offset:offset + 8]
            tasks = [pool.submit(fetch_day, day) for day in batch]
            for day, task in zip(batch, tasks):
                try:
                    status, stocks, calls, variants, cm_hash, fo_hash = task.result()
                    with conn.transaction():
                        if status == "loaded":
                            for table, rows in (("stocks", stocks), ("calls", calls)):
                                with conn.cursor().copy(f"COPY {table} FROM STDIN") as copy:
                                    for row in rows:
                                        copy.write_row(row)
                            if variants:
                                with conn.cursor().copy("COPY call_variants FROM STDIN") as copy:
                                    for key, rows in variants.items():
                                        copy.write_row((*key, Jsonb(rows)))
                        variant_count = sum(map(len, variants.values())) if variants else 0
                        conn.execute("""
                            INSERT INTO sessions VALUES (%s, %s, now(), %s, %s, %s, %s)
                            ON CONFLICT (day) DO UPDATE SET status = excluded.status,
                              checked_at = now(), stock_rows = excluded.stock_rows,
                              call_rows = excluded.call_rows, cm_sha = excluded.cm_sha,
                              fo_sha = excluded.fo_sha
                        """, (day, status, len(stocks), len(calls) + variant_count, cm_hash, fo_hash))
                    print(day, status, len(stocks), len(calls) + variant_count,
                          f"ambiguous={variant_count}", flush=True)
                except (OSError, BadZipFile, ValueError, InvalidOperation, KeyError, psycopg.Error) as error:
                    errors += 1
                    print(day, "error", type(error).__name__, str(error).splitlines()[0], flush=True)
            if errors >= 20:
                break
    return errors


def compare(conn):
    """Compare paired per-share returns, grouped by the market during the trade."""
    for row in conn.execute("""
        WITH month_starts AS (
            SELECT date_trunc('month', day) AS month, min(day) AS signal
            FROM sessions WHERE status = 'loaded' GROUP BY 1
        ), calendar AS (
            SELECT day, lead(day) OVER (ORDER BY day) AS next_day
            FROM sessions WHERE status = 'loaded'
        ), picks AS (
            SELECT DISTINCT ON (m.signal, c.symbol)
                m.signal, cal.next_day AS entry, c.symbol, c.expiry, c.strike
            FROM month_starts m JOIN calendar cal ON cal.day = m.signal
            JOIN stocks s ON s.day = m.signal
            JOIN calls c ON c.day = s.day AND c.symbol = s.symbol
            WHERE extract(day FROM m.signal) <= 7 AND c.expiry >= m.signal + 14
              AND c.expiry < (m.month + interval '1 month')::date
              AND s.close > 0 AND c.volume > 0 AND c.strike >= s.close * 1.05
            ORDER BY m.signal, c.symbol, c.expiry, c.strike
        ), paired AS (
            SELECT p.entry, p.expiry, p.symbol, s.open AS basis, e.close AS ending,
                c.open AS premium, p.strike,
                (least(e.close, p.strike) - s.open + c.open) / s.open AS covered,
                (e.close - s.open) / s.open AS holding
            FROM picks p
            JOIN stocks s ON s.day = p.entry AND s.symbol = p.symbol
            JOIN stocks e ON e.day = p.expiry AND e.symbol = p.symbol
            JOIN calls c ON c.day = p.entry AND c.symbol = p.symbol
              AND c.expiry = p.expiry AND c.strike = p.strike
            JOIN calls f ON f.day = p.expiry AND f.symbol = p.symbol
              AND f.expiry = p.expiry AND f.strike = p.strike
            WHERE p.entry - p.signal <= 7
              AND s.isin = e.isin AND s.open > 0 AND e.close > 0
              AND c.open > 0 AND c.volume > 0
              AND (c.lot IS NULL OR c.lot = f.lot)
              AND NOT EXISTS (
                SELECT 1 FROM stocks current_bar
                JOIN calendar cal ON cal.next_day = current_bar.day
                JOIN stocks prior ON prior.day = cal.day AND prior.symbol = current_bar.symbol
                WHERE current_bar.symbol = p.symbol AND current_bar.day > p.entry
                  AND current_bar.day <= p.expiry AND prior.close > 0
                  AND abs(current_bar.previous_close / prior.close - 1) > 0.005
              )
        ), periods AS (
            SELECT DISTINCT entry, expiry FROM paired
        ), market AS (
            SELECT p.entry, p.expiry, percentile_cont(0.5) WITHIN GROUP
                (ORDER BY (e.close - s.open) / s.open) AS market_return
            FROM periods p JOIN stocks s ON s.day = p.entry
            JOIN stocks e ON e.day = p.expiry AND e.symbol = s.symbol AND e.isin = s.isin
            WHERE s.open > 0 AND e.close > 0
            GROUP BY 1, 2 HAVING count(*) >= 30
        ), classified AS (
            SELECT p.*, CASE WHEN m.market_return > 0.02 THEN 'bullish'
                WHEN m.market_return < -0.02 THEN 'bearish' ELSE 'sideways' END AS regime
            FROM paired p JOIN market m USING (entry, expiry)
        )
        SELECT regime, count(*), count(DISTINCT entry), min(entry), max(expiry),
            round(100 * avg(covered), 3), round(100 * avg(holding), 3),
            round(100 * avg(covered - holding), 3)
        FROM classified GROUP BY regime ORDER BY regime
    """):
        print("comparison", row, flush=True)


def audit_gaps(conn):
    """Cross-check archive gaps against an independent NSE index report."""
    days = [row[0] for row in conn.execute(
        "SELECT day FROM sessions WHERE status <> 'loaded' ORDER BY day"
    )]
    confirmed_holes = []
    absent_index = 0
    for day in days:
        url = f"https://archives.nseindia.com/content/indices/ind_close_all_{day:%d%m%Y}.csv"
        try:
            with urlopen(url, timeout=10) as response:
                rows = csv.DictReader(io.TextIOWrapper(response, encoding="utf-8-sig"))
                if any(row.get("Index Name") == "Nifty 50" for row in rows):
                    confirmed_holes.append(day)
                else:
                    print("index report missing Nifty 50", day, flush=True)
        except HTTPError as error:
            if error.code != 404:
                raise
            absent_index += 1
    print("calendar audit", "missing on index session", confirmed_holes,
          "index report also unavailable", absent_index, flush=True)


RETAINED_TABLES = ("call_variants", "calls", "stocks", "sessions", "puts")


def prune(conn, cutoff):
    """Delete every archive row dated before cutoff. Returns {table: rows deleted}."""
    deleted = {}
    for table in RETAINED_TABLES:
        exists = conn.execute("SELECT to_regclass(%s)", (f"{SCHEMA}.{table}",)).fetchone()[0]
        if exists:
            deleted[table] = conn.execute(f"DELETE FROM {SCHEMA}.{table} WHERE day < %s", (cutoff,)).rowcount
    conn.commit()
    print("pruned before", cutoff, deleted, flush=True)
    return deleted


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--through", type=date.fromisoformat, default=datetime.now(IST).date())
    parser.add_argument("--recheck", action="store_true")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--audit-gaps", action="store_true")
    args = parser.parse_args()
    exit_reason = None
    dsn = os.environ.get("NSE_ARCHIVE_WRITE_DSN", "host=127.0.0.1 port=5433 dbname=neodesk user=neodesk_admin")
    with psycopg.connect(dsn) as conn:
        if not args.report_only:
            conn.execute("SELECT pg_advisory_lock(773840261)")
        conn.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
        conn.execute(f"SET search_path TO {SCHEMA}")
        conn.execute(DDL)
        conn.commit()
        if not args.report_only:
            start = window_start(args.through)
            errors = sync(conn, start, args.through, args.recheck)
            latest = conn.execute("SELECT max(day) FROM sessions WHERE status = 'loaded'").fetchone()[0]
            partial = conn.execute("SELECT count(*) FROM sessions WHERE status = 'partial' "
                                   "AND day BETWEEN %s AND %s", (start, args.through)).fetchone()[0]
            if latest and not errors and not partial:
                prune(conn, window_start(latest))
            if errors or partial:
                exit_reason = f"Import needs another run: {errors} errors, {partial} partial sessions."
        for row in conn.execute("""
            SELECT status, count(*), min(day), max(day), sum(stock_rows), sum(call_rows)
            FROM sessions GROUP BY status ORDER BY status
        """):
            print(row)
        for table in ("stocks", "calls", "call_variants"):
            print(table, conn.execute("SELECT pg_total_relation_size(%s)", (table,)).fetchone()[0])
        if args.report_only or args.compare:
            for table in ("stocks", "calls"):
                print("quality", table, conn.execute(f"""
                    SELECT count(*) FILTER (WHERE open IS NULL OR high IS NULL OR low IS NULL
                        OR close IS NULL OR volume IS NULL),
                        count(*) FILTER (WHERE volume = 0),
                        count(*) FILTER (WHERE volume > 0 AND (open <= 0 OR high < low OR close <= 0))
                    FROM {table}
                """).fetchone())
        if args.compare:
            compare(conn)
        if args.audit_gaps:
            audit_gaps(conn)
    if exit_reason:
        raise SystemExit(exit_reason)


if __name__ == "__main__":
    main()

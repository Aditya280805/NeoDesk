"""Import stock-put closes from local NSE bhavcopy ZIP files into the daily archive."""
import argparse
from datetime import date, datetime
from decimal import Decimal
import os
from pathlib import Path
import re

import psycopg

from app.terminal.nse_eod_options import MAX_ZIP_BYTES, archive_rows


def import_puts(db, payload, session):
    """Returns (rows written, contracts dropped as ambiguous).

    A corporate event can end several contracts early on the same day (IDFC, Oct 2024): they then share
    symbol, actual expiry and strike, so neither price can be tied to one contract. Those are dropped.
    """
    values, clashes = {}, set()
    for row in archive_rows(payload, session):
        if row["FinInstrmTp"] != "STO" or row["OptnTp"] != "PE":
            continue
        if (row.get("TradDt") or row["BizDt"]) != session.isoformat():
            raise ValueError("F&O archive date mismatch")
        symbol = row["TckrSymb"].strip().upper()
        expiry = date.fromisoformat(row.get("FininstrmActlXpryDt") or row["XpryDt"])
        strike = Decimal(row["StrkPric"] or "0")
        close = Decimal(row["ClsPric"] or "0")
        lot = Decimal(row["NewBrdLotQty"] or "0")
        if not all(value.is_finite() for value in (strike, close, lot)):
            raise ValueError("Non-finite put contract data")
        if not symbol or expiry < session or strike <= 0 or close <= 0 or lot <= 0:
            continue
        if lot != lot.to_integral_value():
            raise ValueError("Fractional put lot size")
        key = (symbol, session, expiry, strike)
        if key in values:
            clashes.add(key)
            continue
        values[key] = (*key, close, int(lot))
    for key in clashes:
        del values[key]

    with db.transaction(), db.cursor() as cursor:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS nse_daily_history.puts (
                symbol text NOT NULL, day date NOT NULL, expiry date NOT NULL,
                strike numeric NOT NULL CHECK (strike > 0), close numeric NOT NULL CHECK (close > 0),
                lot integer NOT NULL CHECK (lot > 0), PRIMARY KEY (symbol, day, expiry, strike)
            )
        """)
        if cursor.execute("SELECT 1 FROM pg_roles WHERE rolname='neodesk_reader'").fetchone():
            cursor.execute("GRANT SELECT ON nse_daily_history.puts TO neodesk_reader")
        cursor.executemany("""
            INSERT INTO nse_daily_history.puts (symbol, day, expiry, strike, close, lot)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (symbol, day, expiry, strike)
            DO UPDATE SET close=excluded.close, lot=excluded.lot
        """, values.values())
    return len(values), len(clashes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", nargs="+", type=Path)
    args = parser.parse_args()
    dsn = os.environ.get("NSE_ARCHIVE_WRITE_DSN")
    if not dsn:
        parser.error("Set NSE_ARCHIVE_WRITE_DSN to the existing archive's writer connection.")
    for path in args.archives:
        match = re.fullmatch(r"BhavCopy_NSE_FO_0_0_0_(\d{8})_F_0000\.csv\.zip", path.name)
        if not match:
            parser.error(f"Unexpected archive filename: {path.name}")
        session = datetime.strptime(match[1], "%Y%m%d").date()
        with path.open("rb") as source:
            payload = source.read(MAX_ZIP_BYTES + 1)
        with psycopg.connect(dsn, connect_timeout=5) as db:
            count, dropped = import_puts(db, payload, session)
        print(f"{session} imported {count} stock-put closes" + (f", dropped {dropped} ambiguous" if dropped else ""))


if __name__ == "__main__":
    main()

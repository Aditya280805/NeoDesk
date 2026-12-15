"""NSE F&O ban evidence keyed by the trade date printed in the report."""
import csv
import hashlib
import io
import re
from datetime import UTC, datetime

import httpx

ARCHIVE = "https://archives.nseindia.com/archives/fo/sec_ban"
MAX_BYTES = 64 * 1024
MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN",
          "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def parse_ban_csv(content, effective_session):
    if not content or len(content) > MAX_BYTES:
        raise ValueError("Invalid NSE ban file size")
    day = effective_session
    date_label = f"{day.day:02d}-{MONTHS[day.month - 1]}-{day.year}"
    reader = csv.reader(io.StringIO(content.decode("utf-8-sig")), strict=True)
    header = next(reader, [])
    expected = f"Securities in Ban For Trade Date {date_label}:"
    if not header or header[0].strip().upper() != expected.upper() or any(field.strip() for field in header[1:]):
        raise ValueError("NSE ban file does not identify the requested trade date")
    symbols = set()
    for row in reader:
        if not any(field.strip() for field in row):
            continue
        if len(row) != 2:
            raise ValueError("Unexpected NSE ban row shape")
        serial, symbol = (field.strip() for field in row)
        if serial != str(len(symbols) + 1) or not re.fullmatch(r"[A-Z0-9&_.-]{1,40}", symbol) or symbol in symbols:
            raise ValueError("Invalid or duplicate NSE ban symbol")
        symbols.add(symbol)
    return sorted(symbols)


def fetch_ban_report(effective_session, *, timeout=10):
    url = f"{ARCHIVE}/fo_secban_{effective_session:%d%m%Y}.csv"
    with httpx.stream("GET", url, timeout=timeout, follow_redirects=False) as response:
        response.raise_for_status()
        content = bytearray()
        for chunk in response.iter_bytes():
            content.extend(chunk)
            if len(content) > MAX_BYTES:
                raise ValueError("NSE ban file exceeds the expected size")
    return {
        "effective_session": effective_session, "source_url": url,
        "retrieved_at": datetime.now(UTC), "content_sha256": hashlib.sha256(content).hexdigest(),
        "banned_symbols": parse_ban_csv(content, effective_session),
    }


def load_ban_report(db, effective_session):
    return db.execute("SELECT * FROM fno.ban_reports WHERE effective_session=%s",
                      (effective_session,)).fetchone()


def save_ban_report(db, report):
    db.execute("""
        INSERT INTO fno.ban_reports (effective_session, source_url, retrieved_at, content_sha256, banned_symbols)
        VALUES (%(effective_session)s, %(source_url)s, %(retrieved_at)s, %(content_sha256)s, %(banned_symbols)s)
        ON CONFLICT (effective_session) DO UPDATE SET source_url=excluded.source_url,
            retrieved_at=excluded.retrieved_at, content_sha256=excluded.content_sha256,
            banned_symbols=excluded.banned_symbols
        WHERE fno.ban_reports.retrieved_at <= excluded.retrieved_at
        """, report)

"""Download NSE daily F&O bhavcopy ZIPs (UDiFF format, January 2024 onward) to a local folder.

Slow and polite: one file at a time with a pause, existing files are skipped, holidays
(404) are remembered, and throttling (429/503) backs off. Files are checked to be ZIP
archives under the importer's size limit before they are kept.

    python -m app.terminal.nse_fo_download C:\\path\\to\\folder --start 2024-01-01
"""
import argparse
import json
import time
import zipfile
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path

import httpx

from app.terminal.nse_eod_options import MAX_ZIP_BYTES

URL = 'https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{day:%Y%m%d}_F_0000.csv.zip'
NAME = 'BhavCopy_NSE_FO_0_0_0_{day:%Y%m%d}_F_0000.csv.zip'
HEADERS = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)', 'Accept': '*/*'}


def weekdays(start, end):
    day = start
    while day <= end:
        if day.weekday() < 5:
            yield day
        day += timedelta(days=1)


def remember_missing(day, today):
    """A 404 means a holiday only once NSE has had a week to publish the file."""
    return day < today - timedelta(days=7)


def fetch(client, day, pause):
    for attempt in range(4):
        response = client.get(URL.format(day=day))
        if response.status_code == 200:
            payload = response.content
            if len(payload) > MAX_ZIP_BYTES or not zipfile.is_zipfile(BytesIO(payload)):
                raise ValueError(f'{day}: response is not a valid bhavcopy ZIP')
            return payload
        if response.status_code == 404:
            return None
        if response.status_code in (403, 429, 500, 502, 503, 504):
            time.sleep(pause * (4 ** (attempt + 1)))
            continue
        raise ValueError(f'{day}: unexpected HTTP {response.status_code}')
    raise RuntimeError(f'{day}: still throttled after retries; stopping so NSE is not hammered')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--start', type=date.fromisoformat, default=date(2024, 1, 1))
    parser.add_argument('--end', type=date.fromisoformat, default=date.today())
    parser.add_argument('--pause', type=float, default=1.5, help='seconds between requests')
    args = parser.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)
    missing_file = args.folder / 'not_published.json'
    missing = set(json.loads(missing_file.read_text())) if missing_file.exists() else set()
    got = skipped = holidays = 0
    with httpx.Client(headers=HEADERS, timeout=60, follow_redirects=False) as client:
        for day in weekdays(args.start, args.end):
            target = args.folder / NAME.format(day=day)
            if target.exists() or day.isoformat() in missing:
                skipped += 1
                continue
            payload = fetch(client, day, args.pause)
            if payload is None:
                # Today's file appears in the evening: only remember a 404 once the day is settled.
                if remember_missing(day, args.end):
                    missing.add(day.isoformat())
                    missing_file.write_text(json.dumps(sorted(missing)))
                holidays += 1
            else:
                partial = target.with_suffix('.part')
                partial.write_bytes(payload)
                partial.replace(target)
                got += 1
                print(f'{day} {len(payload):,} bytes', flush=True)
            time.sleep(args.pause)
    print(f'done: {got} downloaded, {holidays} not published, {skipped} already present', flush=True)


if __name__ == '__main__':
    main()

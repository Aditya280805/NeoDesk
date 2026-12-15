"""Read a dated NSE F&O closing chain through NeoDesk's snapshot contract.

Inspired by Indian-Option-MCP's NSE archive fallback (MIT).
"""
import csv
import hashlib
from datetime import UTC, date, datetime, timedelta
from io import BytesIO, TextIOWrapper
from threading import Lock
from time import monotonic
from uuid import uuid4
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo

import httpx

from .options_snapshot import expiry_identity, number, summarize_chain

IST = ZoneInfo('Asia/Kolkata')
ARCHIVE = 'https://nsearchives.nseindia.com/content/fo/'
MAX_ZIP_BYTES = 8 * 1024 * 1024
MAX_CSV_BYTES = 64 * 1024 * 1024
MAX_ROWS = 160


def archive_name(session):
    return f'BhavCopy_NSE_FO_0_0_0_{session:%Y%m%d}_F_0000.csv'


def archive_rows(payload, session, *, deadline=None):
    if len(payload) > MAX_ZIP_BYTES:
        raise ValueError('F&O archive is too large')
    expected = archive_name(session)
    with ZipFile(BytesIO(payload)) as archive:
        matches = [entry for entry in archive.infolist() if entry.filename == expected]
        if len(matches) != 1 or matches[0].file_size > MAX_CSV_BYTES:
            raise ValueError('Unexpected F&O archive contents')
        with archive.open(matches[0]) as file, TextIOWrapper(file, encoding='utf-8-sig', newline='') as csv_file:
            reader = csv.DictReader(csv_file)
            required = {'BizDt', 'TckrSymb', 'FinInstrmTp', 'XpryDt', 'OptnTp', 'StrkPric',
                        'ClsPric', 'OpnIntrst', 'TtlTradgVol', 'NewBrdLotQty'}
            if not required.issubset(reader.fieldnames or ()):
                raise ValueError('F&O archive is missing required columns')
            for index, row in enumerate(reader):
                if index % 1024 == 0 and deadline is not None and monotonic() >= deadline:
                    raise TimeoutError('Archive read timed out')
                yield row


def closing_snapshot(payload, session, context, *, deadline=None, imported=False):
    expiry = context.expiry and date.fromisoformat(expiry_identity(context.expiry))
    rows_by_expiry = {}
    for row in archive_rows(payload, session, deadline=deadline):
        if row['TckrSymb'] != context.underlying or row['FinInstrmTp'] not in ('IDO', 'STO'):
            continue
        if (row.get('TradDt') or row['BizDt']) != session.isoformat():
            raise ValueError('F&O archive date mismatch')
        if row['OptnTp'] not in ('CE', 'PE'):
            raise ValueError('Invalid option side in archive')
        contract_expiry = date.fromisoformat(row.get('FininstrmActlXpryDt') or row['XpryDt'])
        if contract_expiry <= session or (expiry and contract_expiry != expiry):
            continue
        strike = number(row['StrkPric'], required=True)
        lot = number(row['NewBrdLotQty'])
        oi = number(row['OpnIntrst'])
        volume = number(row['TtlTradgVol'])
        side = 'CALL' if row['OptnTp'] == 'CE' else 'PUT'
        rows = rows_by_expiry.setdefault(contract_expiry, {})
        key = (strike, side)
        if key in rows:
            raise ValueError('Duplicate option contract in archive')
        close = number(row['ClsPric'])
        rows[key] = ({
            'side': side, 'strike': strike, 'close_price': close,
            'symbol': f'{context.underlying} {contract_expiry} {strike:g} {row["OptnTp"]}',
            'ltp': None, 'volume': volume,
            'open_interest': oi / lot if oi is not None and lot else None,
        }, lot)

    if not rows_by_expiry:
        return None
    target = min(rows_by_expiry)
    contracts = list(rows_by_expiry[target].values())
    lot_sizes = {lot for _, lot in contracts}
    # Prioritize contracts with activity when the transcript cannot carry the entire chain.
    ranked = sorted((row for row, _ in contracts),
                    key=lambda row: (-(row['open_interest'] or 0), -(row['volume'] or 0), row['strike'], row['side']))
    rows = sorted(ranked[:MAX_ROWS], key=lambda row: (row['strike'], row['side']))
    return {
        'snapshot_id': str(uuid4()), 'source': 'nse_eod',
        'source_url': None if imported else ARCHIVE + archive_name(session) + '.zip',
        'source_provenance': 'operator_supplied_archive' if imported else 'official_https_fetch',
        'source_checksum': hashlib.sha256(payload).hexdigest(),
        'session_date': session.isoformat(), 'retrieved_at': datetime.now(UTC).isoformat(),
        'exchange_timestamp': None, 'underlying': context.underlying, 'exchange': 'nse_fo',
        'expiry': target.isoformat(), 'identity_verification': {'underlying': True, 'exchange': True, 'expiry': True},
        'lot_size': next(iter(lot_sizes)) if len(lot_sizes) == 1 else None,
        'rows': rows, 'summary': summarize_chain(rows), 'archive_contract_count': len(contracts),
        'limitations': [
            'Historical NSE F&O bhavcopy. Prices are session closes. Live quotes, bid/ask, IV and Greeks are unavailable.',
            f'OI and PCR cover the {len(rows)} returned contracts out of {len(contracts)} for this expiry.',
            'Archive OI is converted from units to contracts using each row\'s lot size. Volume is in contracts.',
        ],
    }


class NseEodOptions:
    def __init__(self, directory=None):
        self.directory = directory
        self.lock = Lock()
        self.cached = None

    def _download(self, session, deadline):
        url = ARCHIVE + archive_name(session) + '.zip'
        if self.directory is not None:
            path = self.directory / (archive_name(session) + '.zip')
            try:
                with path.open('rb') as file:
                    payload = file.read(MAX_ZIP_BYTES + 1)
                if len(payload) <= MAX_ZIP_BYTES:
                    return payload
            except FileNotFoundError:
                pass
            return None
        timeout = max(0.1, min(5, deadline - monotonic()))
        with httpx.stream('GET', url, timeout=timeout, follow_redirects=False,
                          headers={'User-Agent': 'Mozilla/5.0', 'Accept': '*/*'}) as response:
            if response.status_code in (404, 410):
                return None
            response.raise_for_status()
            payload = bytearray()
            for chunk in response.iter_bytes():
                if monotonic() >= deadline or len(payload) + len(chunk) > MAX_ZIP_BYTES:
                    raise ValueError('Archive download exceeded its limits')
                payload.extend(chunk)
        return bytes(payload)

    def snapshot(self, context, *, deadline=None):
        if context.expiry:
            try:
                date.fromisoformat(expiry_identity(context.expiry))
            except ValueError:
                return None
        today = datetime.now(IST).date()
        deadline = min(deadline, monotonic() + 6) if deadline is not None else monotonic() + 6
        if deadline <= monotonic():
            return None
        # Do not queue several users behind the same optional upstream request.
        if not self.lock.acquire(blocking=False):
            return None
        try:
            if self.cached and self.cached[0] == today and monotonic() < self.cached[1]:
                _, _, session, payload = self.cached
                return closing_snapshot(payload, session, context, deadline=deadline, imported=self.directory is not None) if payload else None
            for offset in range(8):
                if monotonic() >= deadline:
                    break
                session = today - timedelta(days=offset)
                payload = self._download(session, deadline)
                if payload:
                    result = closing_snapshot(payload, session, context, deadline=deadline, imported=self.directory is not None)
                    self.cached = (today, monotonic() + 300, session, payload)
                    return result
            self.cached = (today, monotonic() + 60, None, None)
        except (httpx.HTTPError, BadZipFile, OSError, ValueError, csv.Error):
            self.cached = (today, monotonic() + 60, None, None)
        finally:
            self.lock.release()
        return None

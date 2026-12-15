"""Dated comparisons from traded stock options. A close is never a bid or ask."""
import csv
from collections import Counter, deque
from datetime import date, timedelta
from decimal import Decimal
from threading import Lock
from time import monotonic
from uuid import uuid4
from zipfile import BadZipFile

import httpx

from .catalogue import IST
from .fno_ban import fetch_ban_report
from .fno_collar import _returns as collar_returns
from .fno_covered_call import _number, covered_call_returns
from .nse_eod_options import archive_rows, archive_name, ARCHIVE


def closing_runs(payload, session, ban, now, *, deadline):
    calls, puts = {}, {}
    for row in archive_rows(payload, session, deadline=deadline):
        if row['FinInstrmTp'] != 'STO':
            continue
        if (row.get('TradDt') or row['BizDt']) != session.isoformat():
            raise ValueError('Unexpected trade date')
        if not _number(row['TtlTradgVol']):
            continue
        expiry = date.fromisoformat(row.get('FininstrmActlXpryDt') or row['XpryDt'])
        symbol = row['TckrSymb']
        spot, strike, close, lot = (_number(row.get(k)) for k in
                                    ('UndrlygPric', 'StrkPric', 'ClsPric', 'NewBrdLotQty'))
        if (not symbol or not all((spot, strike, close, lot)) or lot != int(lot)
                or expiry <= now.astimezone(IST).date()):
            continue
        key = symbol, expiry, int(lot), spot
        if row['OptnTp'] == 'CE' and strike >= spot:
            if (key, strike) in calls:
                raise ValueError('Duplicate closing call')
            calls[key, strike] = close
        elif row['OptnTp'] == 'PE' and strike <= spot:
            # Compare one protective strike per call, nearest to the stock close.
            if key not in puts or strike > puts[key][0]:
                puts[key] = strike, close

    banned = set(ban['banned_symbols']) if ban else None
    groups = {'covered_call': [], 'collar': []}
    for (key, strike), premium in calls.items():
        symbol, expiry, lot, spot = key
        days = (expiry - session).days
        flags = ['mwpl_unknown'] if banned is None else ['mwpl_banned'] if symbol in banned else []
        metrics = dict(covered_call_returns(spot, premium, strike, lot, days),
                       stock_price=str(spot), strike=str(strike), call_close=str(premium),
                       days_remaining=days, lot_size=lot, call_contract_id=f'{symbol}:{expiry}:C{strike}',
                       downside_cushion_pct=str(100 * premium / spot), breakeven=str(spot - premium),
                       upside_to_strike_pct=str(100 * (strike - spot) / spot))
        item = dict(id=str(uuid4()), underlying=symbol, expiry=expiry.isoformat(),
                    metrics=metrics, flags=flags, blocked=bool(flags), legs=[])
        groups['covered_call'].append(item)
        if key in puts:
            floor, cost = puts[key]
            pair = dict(metrics, put_strike=str(floor), put_close=str(cost),
                        **collar_returns(spot, strike, floor, premium, cost, days))
            groups['collar'].append(dict(item, id=str(uuid4()), metrics=pair))

    runs = {}
    for strategy, items in groups.items():
        excluded = Counter(flag for item in items for flag in item['flags'])
        blocked = sum(excluded.values())
        runs[strategy] = dict(
            id=uuid4(), strategy_key=strategy, calculator_version='nse_close.1',
            source='nse_eod', session_date=session.isoformat(), input_cutoff=now,
            source_url=ARCHIVE + archive_name(session) + '.zip',
            coverage=dict(candidates=len(items), ranked=len(items)-blocked, blocked=blocked,
                          flagged=blocked, soft_flagged=0, mwpl_evidence=ban and {
                              k: v for k, v in ban.items() if k != 'banned_symbols'}),
            exclusion_counts=dict(excluded), opportunities=items)
    return runs


class ClosingRankings:
    """Cache only public inputs/results. Owner and filter selection happens after lookup."""
    def __init__(self, archive):
        self.archive = archive
        self.lock = Lock()
        self.recent = deque(maxlen=3)
        self.retry_at = 0

    def get(self, strategy, now, run_id=None, *, since=None):
        today = now.astimezone(IST).date()
        with self.lock:
            if run_id:
                return next((runs[strategy] for _, runs in self.recent
                             if runs[strategy]['id'] == run_id), None)
            if self.recent and self.recent[-1][0] == today:
                latest = self.recent[-1][1][strategy]
                verified = latest['coverage']['mwpl_evidence'] is not None
                if (verified and latest['session_date'] == today.isoformat()) or monotonic() < self.retry_at:
                    return latest if since is None or latest['session_date'] >= since else None
            if monotonic() < self.retry_at:
                return None
            self.retry_at = monotonic() + 120
            deadline = monotonic() + 9
            try:
                for offset in range(8):
                    day = today - timedelta(days=offset)
                    if (since and day.isoformat() < since) or monotonic() >= deadline:
                        break
                    if not (payload := self.archive._download(day, deadline)):
                        continue
                    try:
                        ban = fetch_ban_report(day, timeout=max(0.1, min(3, deadline - monotonic()))) if self.archive.directory is None else None
                    except (ValueError, httpx.HTTPError, csv.Error):
                        ban = None
                    runs = closing_runs(payload, day, ban, now, deadline=deadline)
                    if not runs['covered_call']['opportunities']:
                        continue
                    if self.archive.directory is not None:
                        for run in runs.values():
                            run['source_url'] = None
                    self.recent.append((today, runs))
                    self.retry_at = monotonic() + (300 if ban else 120)
                    return runs[strategy]
            except (ValueError, OSError, TimeoutError, httpx.HTTPError, csv.Error, BadZipFile):
                pass
            return None

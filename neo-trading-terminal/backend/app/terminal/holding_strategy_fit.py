"""Holding strategy-fit: how a covered call on shares you already hold would have done, from the NSE archive.

Deterministic and read-only. For each verified NSE cash holding in the archive, the same resolver the strategy
drafts use picks one call per monthly expiry (nearest strike above spot x (1 + OTM%), entered at least N days
before expiry). Each cycle is then valued as an overlay on held shares, which is what a holder actually does:

    premium kept per share   = call close on entry day (the archive has no bid/ask)
    upside given up          = max(0, settlement - strike)
    overlay result per share = premium - upside given up

Shares are never re-bought, so results do not carry the full backtest engine's re-buy-every-cycle distortion.
This is history, not a forecast or a recommendation.
"""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .strategy_drafts import StrategyDraft, resolve_any

MAX_HOLDINGS = 25
WORKERS = 4


class FitRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: Literal['covered_call'] = 'covered_call'
    call_otm_percent: Decimal = Field(default=Decimal('2'), ge=0, le=50)
    min_days_to_expiry: int = Field(default=7, ge=1, le=60)


def _d(value):
    return Decimal(str(value))


def _r(value, places='0.01'):
    return str(_d(value).quantize(Decimal(places), rounding=ROUND_HALF_UP))


def eligible_holdings(snapshot):
    """Verified NSE cash holdings with a positive quantity, keyed NSE:<symbol>. Returns (rows, excluded)."""
    section = snapshot.sections.get('holdings')
    if section is None or section.state != 'available':
        return [], [{'symbol': None, 'reason': 'holdings_unavailable'}]
    rows, excluded = {}, []
    for row in section.rows:
        key = row.underlying_key or ''
        if row.identity_verified is not True or not key.startswith('NSE:') or row.issues:
            excluded.append({'symbol': row.symbol, 'reason': 'unverified_identity'})
            continue
        if row.quantity is None or row.quantity <= 0:
            excluded.append({'symbol': row.symbol, 'reason': 'no_quantity'})
            continue
        symbol = key[4:]
        rows[symbol] = rows.get(symbol, Decimal(0)) + _d(row.quantity)
    return sorted(rows.items()), excluded


def overlay(dataset, resolution, quantity):
    """Value each resolved cycle as a short call on shares already held."""
    settle = {}
    for r in dataset['rows']:
        if r['row_type'] == 'settlement':
            settle[r['contract_id']] = _d(r['price'])
    cycles = []
    for e in resolution['entries']:
        price = settle.get(e['call_contract_id'])
        if price is None:
            continue
        spot, strike, premium = _d(e['spot_mid']), _d(e['call_strike']), _d(e['call_bid'])
        given_up = max(Decimal(0), price - strike)
        cycles.append(dict(expiry=e['expiry'], entered=e['decision_at'][:10], spot=_r(spot), strike=_r(strike), premium=_r(premium),
                           settlement=_r(price), called_away=price > strike, upside_given_up=_r(given_up),
                           result_per_share=_r(premium - given_up), lot_size=e['lot_size'],
                           premium_yield_percent=_r(premium / spot * 100, '0.001') if spot else None,
                           stock_move_percent=_r((price / spot - 1) * 100) if spot else None))
    if not cycles:
        return None
    n = len(cycles)
    result = sum((_d(c['result_per_share']) for c in cycles), Decimal(0))
    premium = sum((_d(c['premium']) for c in cycles), Decimal(0))
    given_up = sum((_d(c['upside_given_up']) for c in cycles), Decimal(0))
    avg_spot = sum((_d(c['spot']) for c in cycles), Decimal(0)) / n
    lot = cycles[-1]['lot_size']
    lots = int(quantity // lot) if lot and lot > 1 else 0
    return dict(
        cycles=n, first_expiry=cycles[0]['expiry'], last_expiry=cycles[-1]['expiry'],
        called_away=sum(c['called_away'] for c in cycles), positive_cycles=sum(_d(c['result_per_share']) > 0 for c in cycles),
        premium_per_share=_r(premium), upside_given_up_per_share=_r(given_up), result_per_share=_r(result),
        avg_premium_yield_percent=_r(sum((_d(c['premium_yield_percent'] or 0) for c in cycles), Decimal(0)) / n, '0.001'),
        result_percent_of_avg_price=_r(result / avg_spot * 100) if avg_spot else None,
        current_lot_size=lot, lots_coverable=lots,
        result_for_coverable_lots_inr=_r(result * lots * lot) if lots else None,
        detail=cycles,
    )


def fit_one(symbol, quantity, request, archive):
    draft = StrategyDraft(kind='covered_call', underlying_id=symbol, source='nse_archive',
                          call_otm_percent=request.call_otm_percent, min_days_to_expiry=request.min_days_to_expiry)
    try:
        resolution, dataset = resolve_any(draft, owner=None, history=None, archive=archive)
    except Exception as error:  # one stock's data problem must not sink the others
        return dict(symbol=symbol, quantity=str(quantity), status='error', reason=type(error).__name__)
    base = dict(symbol=symbol, quantity=str(quantity), notes=[a for a in resolution['assumptions'] if a.startswith(('Starts', 'Warning', 'The archive has no lot'))],
                skipped=len(resolution['skipped']))
    stats = overlay(dataset, resolution, quantity) if dataset is not None and resolution['entries'] else None
    if stats is None:
        codes = [i['code'] for i in resolution['issues']] or ['no_cycles']
        return {**base, 'status': 'no_history', 'reason': codes[0]}
    return {**base, 'status': 'ok', **stats}


def holding_fit(snapshot, archive, request):
    request = FitRequest.model_validate(request)
    holdings, excluded = eligible_holdings(snapshot)
    known = set(archive.symbols())
    targets = []
    for symbol, quantity in holdings:
        if symbol not in known:
            excluded.append({'symbol': symbol, 'reason': 'not_in_archive'})
        elif len(targets) >= MAX_HOLDINGS:
            excluded.append({'symbol': symbol, 'reason': 'holding_limit_reached'})
        else:
            targets.append((symbol, quantity))
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = list(pool.map(lambda t: fit_one(t[0], t[1], request, archive), targets))
    ok = sorted((r for r in results if r['status'] == 'ok'), key=lambda r: r['symbol'])
    rest = [r for r in results if r['status'] != 'ok']
    return dict(
        read_only=True, kind='covered_call', evidence_id=str(snapshot.evidence_id), source='nse_daily_archive',
        confidence='low', call_otm_percent=str(request.call_otm_percent), min_days_to_expiry=request.min_days_to_expiry,
        archive=archive.summary(), holdings=ok, unavailable=rest, excluded=excluded,
        limitations=[
            'Daily closes from the NSE archive: premiums are the call\'s closing price, not a price you could have traded at.',
            'Values a short call on shares already held, to expiry, with no fees, taxes or early assignment.',
            'Prices are not adjusted for splits or bonuses; each stock starts after its last one.',
            'History only. It does not predict future results and is not a recommendation.',
        ],
    )

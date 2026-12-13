"""Rule-based strategy drafts resolved into explicit, reviewable backtest schedules.

The model may only propose rules (StrategyDraft). This module resolves those
rules against the owner's imported dataset into an explicit BacktestRequest:
every entry names its contracts and decision time, chosen deterministically,
and the real HistoricalEngine dry-runs it before anything is shown. Nothing is
executed here; the user starts the job from the reviewed schedule.

Selection rule per expiry cycle (no overlaps, like the engine requires):
  decision = first equity quote after the previous expiry that leaves at least
  `min_days_to_expiry` calendar days to this cycle's expiry and has a quote for
  every chosen leg inside its declared window; call = strike nearest
  spot * (1 + call_otm%), ties to the higher strike; collar put = strike nearest
  spot * (1 - put_otm%), ties to the lower strike, never above the call.
Spot is the equity bid/ask mid at the decision time.
"""
import math
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_CEILING, Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .options_history_contracts import BacktestRequest

IST = timezone(timedelta(hours=5, minutes=30))
MAX_ENTRIES = 100
ZERO_COST_SOURCE = 'not provided; zero fees and slippage assumed'

Percent = Annotated[Decimal, Field(ge=0, le=50, max_digits=6, decimal_places=3)]
Inr = Annotated[Decimal, Field(ge=0, le=Decimal('1e12'), max_digits=20, decimal_places=4)]


class StrategyDraft(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    version: Literal['strategy-draft.1'] = 'strategy-draft.1'
    kind: Literal['covered_call', 'collar', 'bull_call_spread', 'short_put']
    underlying_id: str = Field(min_length=1, max_length=120)
    source: Literal['import', 'nse_archive'] = 'import'
    dataset_id: UUID | None = None
    call_otm_percent: Percent = Decimal('2')
    put_otm_percent: Percent | None = None
    # Bull call spread: the bought call's OTM % (lower strike); call_otm_percent is the sold call.
    long_call_otm_percent: Percent | None = None
    min_days_to_expiry: int = Field(default=7, ge=1, le=90)
    start_date: date | None = None
    end_date: date | None = None
    lots: int = Field(default=1, ge=1, le=1000)
    initial_capital_inr: Inr | None = None
    opening_fee_inr: Inr = Decimal('0')
    expiry_fee_inr: Inr = Decimal('0')
    slippage_per_unit: Inr = Decimal('0')
    cost_source: str = Field(default=ZERO_COST_SOURCE, min_length=1, max_length=200)
    quote_max_age_seconds: int | None = Field(default=None, ge=1, le=86400)
    fill_policy: Literal['depth_required', 'assume_unlimited_depth'] = 'depth_required'

    @model_validator(mode='after')
    def consistent(self):
        if self.kind in ('collar', 'short_put') and self.put_otm_percent is None:
            raise ValueError('This strategy needs a put OTM percent')
        if self.kind in ('covered_call', 'bull_call_spread') and self.put_otm_percent is not None:
            raise ValueError('This strategy has no put leg')
        if self.kind == 'bull_call_spread':
            if self.long_call_otm_percent is None:
                raise ValueError('A bull call spread needs the bought call\'s OTM percent')
            if self.long_call_otm_percent >= self.call_otm_percent:
                raise ValueError('The bought call must be below the sold call')
        elif self.long_call_otm_percent is not None:
            raise ValueError('Only a bull call spread has a bought call')
        if self.start_date and self.end_date and self.start_date >= self.end_date:
            raise ValueError('Start date must be before end date')
        return self


def _when(value):
    return datetime.fromisoformat(value)


def _ist_date(value):
    return _when(value).astimezone(IST).date()


def _num(value):
    return Decimal(str(value))


def dataset_summary(dataset):
    """Underlyings (equity contract IDs) and date range a draft may reference."""
    equities = sorted({r['contract_id'] for r in dataset['rows'] if r['row_type'] == 'contract' and r.get('kind') == 'equity'})
    options = {}
    for r in dataset['rows']:
        if r['row_type'] == 'contract' and r.get('kind') in ('call', 'put'):
            options.setdefault(r['underlying_id'], set()).add(r['expiry'])
    return {
        'underlyings': [{'underlying_id': e, 'expiries': len(options.get(e, ())),
                         'first_expiry': min(options[e]) if options.get(e) else None,
                         'last_expiry': max(options[e]) if options.get(e) else None} for e in equities],
        'range': dataset.get('range'),
        'coverage_status': dataset.get('coverage', {}).get('status'),
    }


def draft_catalogue(history, owner, *, limit=10):
    """Validated datasets with their underlyings, newest first. Owner-scoped."""
    out = []
    for manifest in history.list(owner, limit=limit, offset=0):
        if manifest.get('status') != 'validated':
            continue
        dataset = history.load(owner, manifest['id'])
        if dataset is None:
            continue
        if (manifest.get('dataset_status') or dataset['declaration'].get('dataset_status')) == 'nse_daily_archive':
            continue  # a saved run snapshot: only the contracts one run used, so new drafts read the archive itself
        out.append({'dataset_id': manifest['id'], 'dataset_status': manifest.get('dataset_status') or dataset['declaration'].get('dataset_status'),
                    'row_count': manifest.get('row_count'), **dataset_summary(dataset)})
    return out


class _Index:
    def __init__(self, dataset):
        self.dataset = dataset
        self.contracts, self.quotes, self.settlements = {}, {}, {}
        for r in dataset['rows']:
            target = {'contract': self.contracts, 'quote': self.quotes, 'settlement': self.settlements}.get(r['row_type'])
            if target is not None:
                target.setdefault(r['contract_id'], []).append(r)
        for rows in self.quotes.values():
            rows.sort(key=lambda q: q['timestamp'])
        self.windows = {}
        for w in dataset['declaration']['expected_intervals']:
            self.windows.setdefault(w['contract_id'], []).append(w)
        self.gaps = {}
        for g in dataset.get('coverage', {}).get('gaps', []):
            self.gaps.setdefault(g['contract_id'], []).append(g['timestamp'])

    def contract(self, id, at):
        values = [r for r in self.contracts.get(id, []) if r['effective_at'] <= at and r['known_at'] <= at]
        return max(values, key=lambda r: r['effective_at']) if values else None

    def quote(self, id, at, max_age):
        best = None
        for q in self.quotes.get(id, []):
            if q['timestamp'] > at:
                break
            if q['known_at'] <= at:
                best = q
        if best is None or (_when(at) - _when(best['timestamp'])).total_seconds() > max_age:
            return None
        return best

    def has_fill_after(self, ids, after, before):
        """The engine fills at the first later timestamp where every leg has a quote."""
        times = None
        for id in ids:
            stamps = {q['timestamp'] for q in self.quotes.get(id, []) if after < q['timestamp'] < before and q['known_at'] <= q['timestamp']}
            times = stamps if times is None else times & stamps
            if not times:
                return False
        return bool(times)

    def declared(self, id, at):
        return any(_when(w['start']) <= _when(at) <= _when(w['end']) for w in self.windows.get(id, []))

    def gap_between(self, id, start, end):
        return any(start <= t <= end for t in self.gaps.get(id, []))

    def settlement(self, terms):
        rows = [s for s in self.settlements.get(terms['contract_id'], [])
                if _ist_date(s['effective_at']).isoformat() == terms['expiry'] and s['verified'] == 'true'
                and s['settlement_rule'] == terms['settlement_rule'] and s['known_at'] <= s['timestamp'] == s['effective_at']]
        return rows[0] if len(rows) == 1 else None


def _mid(q):
    return (_num(q['bid']) + _num(q['ask'])) / 2


def _nearest(candidates, target, prefer_higher):
    return min(candidates, key=lambda c: (abs(_num(c['strike']) - target), -_num(c['strike']) if prefer_higher else _num(c['strike'])))


def resolve_draft(dataset, draft, *, dataset_id):
    """Return {'request': dict|None, 'entries': [...], 'skipped': [...], 'issues': [...], 'assumptions': [...]}."""
    draft = StrategyDraft.model_validate(draft)
    index = _Index(dataset)
    issues, skipped, assumptions = [], [], []
    equity_versions = [r for r in index.contracts.get(draft.underlying_id, []) if r.get('kind') == 'equity']
    if not equity_versions:
        return {'request': None, 'entries': [], 'skipped': [], 'assumptions': [],
                'issues': [{'code': 'underlying_not_in_dataset', 'detail': f'{draft.underlying_id} is not an equity contract in this dataset.'}]}
    data_start, data_end = dataset['range']['start'], dataset['range']['end']
    window_start = max(data_start, datetime.combine(draft.start_date, datetime.min.time(), IST).astimezone(timezone.utc).isoformat()) if draft.start_date else data_start
    window_end = min(data_end, datetime.combine(draft.end_date, datetime.max.time(), IST).astimezone(timezone.utc).isoformat()) if draft.end_date else data_end
    sides = ('call', 'put') if draft.kind == 'collar' else ('put',) if draft.kind == 'short_put' else ('call',)
    option_ids = {side: sorted({r['contract_id'] for rows in index.contracts.values() for r in rows
                                if r.get('kind') == side and r.get('underlying_id') == draft.underlying_id}) for side in sides}
    # Expiries past the last data row stay in the list so they are reported as skipped, not silently dropped.
    last_expiry = draft.end_date.isoformat() if draft.end_date else '9999-12-31'
    expiries = sorted({r['expiry'] for id in option_ids[sides[0]] for r in index.contracts[id]
                       if _ist_date(window_start).isoformat() <= r['expiry'] <= last_expiry})
    if not expiries:
        issues.append({'code': 'no_expiries_in_range', 'detail': f'No {sides[0]} expiries for this underlying fall inside the chosen dates.'})
    intervals = [w['interval_seconds'] for w in dataset['declaration']['expected_intervals']]
    max_age = draft.quote_max_age_seconds or min(86400, max(60, max(intervals, default=60)))
    if draft.quote_max_age_seconds is None:
        assumptions.append(f'Quote age limit {max_age}s, from the dataset\'s declared sampling interval.')
    equity_times = [q['timestamp'] for q in index.quotes.get(draft.underlying_id, []) if window_start <= q['timestamp'] <= window_end]
    entries, cursor, inclusive = [], window_start, True
    last_data_day = _ist_date(data_end).isoformat()
    for expiry in expiries:
        if expiry > last_data_day:
            skipped.append({'expiry': expiry, 'reason': 'expiry_after_data_end'})
            continue
        if len(entries) >= MAX_ENTRIES:
            skipped.append({'expiry': expiry, 'reason': 'entry_limit_reached'})
            continue
        expiry_day = date.fromisoformat(expiry)
        chosen, reason = None, 'no_decision_time_with_quotes'
        for t in equity_times:
            if t < cursor or (t == cursor and not inclusive):
                continue
            days = (expiry_day - _ist_date(t)).days
            if days < draft.min_days_to_expiry:
                reason = 'too_close_to_expiry' if reason == 'no_decision_time_with_quotes' else reason
                break
            stock = index.quote(draft.underlying_id, t, max_age)
            stock_terms = index.contract(draft.underlying_id, t)
            if stock is None or stock_terms is None or stock_terms.get('kind') != 'equity' or not index.declared(draft.underlying_id, t):
                continue
            spot = _mid(stock)
            legs = {}
            for side in sides:
                pool = []
                for id in option_ids[side]:
                    terms = index.contract(id, t)
                    q = index.quote(id, t, max_age) if terms else None
                    if terms and terms['kind'] == side and terms['expiry'] == expiry and q and index.declared(id, t):
                        pool.append({**terms, 'quote': q})
                if not pool:
                    break
                if side == 'call':
                    target = spot * (1 + draft.call_otm_percent / 100)
                    legs['call'] = _nearest(pool, target, prefer_higher=True)
                    if draft.kind == 'bull_call_spread':
                        lower = [p for p in pool if _num(p['strike']) < _num(legs['call']['strike'])]
                        if not lower:
                            break
                        legs['long_call'] = _nearest(lower, spot * (1 + draft.long_call_otm_percent / 100), prefer_higher=False)
                else:
                    target = spot * (1 - draft.put_otm_percent / 100)
                    if 'call' in legs:
                        pool = [p for p in pool if _num(p['strike']) <= _num(legs['call']['strike'])]
                    if pool:
                        legs['put'] = _nearest(pool, target, prefer_higher=False)
            if len(legs) != len(sides) + (1 if draft.kind == 'bull_call_spread' else 0):
                reason = 'no_quoted_strike_for_every_leg'
                continue
            settlements = [index.settlement(leg) for leg in legs.values()]
            if any(s is None for s in settlements) or len({(s['timestamp'], s['price']) for s in settlements}) != 1:
                reason = 'verified_settlement_missing'
                break
            leg_ids = [draft.underlying_id, *(leg['contract_id'] for leg in legs.values())]
            if not index.has_fill_after(leg_ids, t, settlements[0]['timestamp']):
                reason = 'no_simultaneous_fill_quote_after_decision'
                continue
            chosen = (t, stock, spot, legs, settlements[0])
            break
        if chosen is None:
            skipped.append({'expiry': expiry, 'reason': reason})
            continue
        t, stock, spot, legs, settle = chosen
        lot = int(legs[sides[0]]['lot_size'])
        quantity = draft.lots * lot
        decision = _when(t).astimezone(IST).isoformat()
        entry = {'decision_at': decision, 'expiry': expiry, 'days_to_expiry': (expiry_day - _ist_date(t)).days,
                 'stock_contract_id': draft.underlying_id, 'spot_mid': str(spot), 'stock_ask': stock['ask'],
                 'quantity': quantity, 'lot_size': lot, 'settlement_at': settle['timestamp']}
        if 'call' in legs:
            entry.update(call_contract_id=legs['call']['contract_id'], call_strike=legs['call']['strike'],
                         call_bid=legs['call']['quote']['bid'], call_mid=str(_mid(legs['call']['quote'])))
        if 'put' in legs:
            entry.update(put_contract_id=legs['put']['contract_id'], put_strike=legs['put']['strike'],
                         put_ask=legs['put']['quote']['ask'], put_bid=legs['put']['quote']['bid'], put_mid=str(_mid(legs['put']['quote'])))
        if 'long_call' in legs:
            debit = _num(legs['long_call']['quote']['ask']) - _num(legs['call']['quote']['bid'])
            entry.update(long_call_contract_id=legs['long_call']['contract_id'], long_call_strike=legs['long_call']['strike'],
                         long_call_ask=legs['long_call']['quote']['ask'], net_debit=str(debit))
        premium = entry.get('put_bid') if draft.kind == 'short_put' else entry.get('call_bid')
        entry['premium_yield_percent'] = str(round(_num(premium) / spot * 100, 3)) if spot and premium and 'long_call' not in legs else None
        entries.append(entry)
        cursor, inclusive = settle['timestamp'], False
    if not entries:
        issues.append({'code': 'no_entries_resolved', 'detail': 'No expiry cycle had quotes and verified settlements for every leg.'})
        return {'request': None, 'entries': [], 'skipped': skipped, 'issues': issues, 'assumptions': assumptions}
    capital = draft.initial_capital_inr
    if capital is None:
        if draft.kind == 'short_put':
            # Cash-secured: set aside strike x quantity for the largest cycle.
            need = max(_num(e['put_strike']) * e['quantity'] for e in entries)
            capital = (need / 1000).to_integral_value(rounding=ROUND_CEILING) * 1000
            assumptions.append(f'Initial capital ₹{capital} is the cash set aside to buy the shares at the strike if assigned (cash-secured). No stock is held otherwise.')
        elif draft.kind == 'bull_call_spread':
            # A spread can lose its whole debit every cycle, so cover every cycle's debit: the worst case.
            need = sum(max(_num(e['net_debit']), Decimal(0)) * e['quantity'] for e in entries)
            capital = max(Decimal(1000), (need / 1000).to_integral_value(rounding=ROUND_CEILING) * 1000)
            assumptions.append(f'Initial capital ₹{capital} covers every cycle\'s net debit, in case each spread expires worthless. No stock is held.')
        else:
            # Rolling covered call: the shares are bought once and reused; only shares called away are bought back.
            # Cover the most expensive single cycle (stock plus any put), plus 10% for buying back above the strike.
            need = max(_num(e['stock_ask']) * e['quantity'] + (_num(e['put_ask']) * e['quantity'] if 'put_ask' in e else 0) for e in entries)
            capital = (need * Decimal('1.10') / 1000).to_integral_value(rounding=ROUND_CEILING) * 1000
            assumptions.append(f'Initial capital ₹{capital} covers one position of shares{" and puts" if draft.kind == "collar" else ""} at the most expensive cycle, plus 10%. '
                               'The shares are bought once and reused each cycle; shares called away are bought back at the next entry.')
    if draft.cost_source == ZERO_COST_SOURCE:
        assumptions.append('No costs were given, so fees and slippage are zero. Results will look better than real trading.')
    end = max(window_end, max(e['settlement_at'] for e in entries))
    request = {
        'dataset_id': str(dataset_id), 'kind': draft.kind, 'mode': 'hypothetical',
        'stock_policy': 'buy_each_cycle' if draft.kind in ('bull_call_spread', 'short_put') else 'top_up',
        'entries': [{'decision_at': e['decision_at'], 'stock_contract_id': e['stock_contract_id'],
                     **({'call_contract_id': e['call_contract_id']} if 'call_contract_id' in e else {}),
                     **({'put_contract_id': e['put_contract_id']} if 'put_contract_id' in e else {}),
                     **({'long_call_contract_id': e['long_call_contract_id']} if 'long_call_contract_id' in e else {}), 'quantity': e['quantity']} for e in entries],
        'start': min(window_start, _when(entries[0]['decision_at']).astimezone(timezone.utc).isoformat()),
        'end': end, 'initial_capital': str(capital),
        'costs': {'version': 'historical-costs.1', 'source': draft.cost_source, 'opening_fee_inr': str(draft.opening_fee_inr),
                  'expiry_fee_inr': str(draft.expiry_fee_inr), 'slippage_per_unit': str(draft.slippage_per_unit)},
        'fill_policy': 'assume_unlimited_depth' if draft.source == 'nse_archive' else draft.fill_policy, 'quote_max_age_seconds': max_age,
    }
    try:
        validated = BacktestRequest.model_validate(request)
        from .options_backtest import make_engine
        make_engine(dataset, validated)
    except ValueError as error:
        code = str(error).splitlines()[0][:120] if not hasattr(error, 'errors') else 'backtest_request_invalid'
        issues.append({'code': code, 'detail': 'The backtest engine rejected this schedule in a dry run; it cannot be started as drafted.'})
        return {'request': None, 'entries': entries, 'skipped': skipped, 'issues': issues, 'assumptions': assumptions}
    return {'request': validated.model_dump(mode='json'), 'entries': entries, 'skipped': skipped, 'issues': issues, 'assumptions': assumptions}


def draft_summary(draft, resolved):
    """Deterministic chat text for a resolved draft (no model wording about numbers)."""
    d = StrategyDraft.model_validate(draft)
    shape = (f'{d.call_otm_percent}% OTM covered call' if d.kind == 'covered_call'
             else f'cash-secured short put {d.put_otm_percent}% OTM' if d.kind == 'short_put'
             else f'bull call spread: buy {d.long_call_otm_percent}% OTM call, sell {d.call_otm_percent}% OTM call' if d.kind == 'bull_call_spread'
             else f'collar: call {d.call_otm_percent}% OTM, put {d.put_otm_percent}% OTM')
    entries, skipped = resolved['entries'], resolved['skipped']
    lines = [f'**Draft:** {shape} on `{d.underlying_id}`, {d.lots} lot(s) per cycle, entering at least {d.min_days_to_expiry} days before each expiry.']
    if entries:
        lines.append(f'**Schedule:** {len(entries)} expiry cycles from {entries[0]["expiry"]} to {entries[-1]["expiry"]}'
                     + (f'; {len(skipped)} skipped (see reasons).' if skipped else '.'))
    # Issues and assumptions are listed on the draft card itself; only count them here.
    if resolved['issues']:
        lines.append(f'**Can\'t run yet:** {len(resolved["issues"])} problem(s), listed on the card.')
    if resolved['assumptions']:
        lines.append(f'{len(resolved["assumptions"])} assumption(s) were filled in for you; check them on the card.')
    lines.append('Review the schedule below, adjust the rules if needed, then press **Run backtest**. Nothing runs until you do.' if resolved['request']
                 else 'Adjust the rules below and update the preview.')
    return '\n'.join(lines)


def schedule_hash(request):
    """Fingerprint of a reviewed schedule, independent of where its dataset is stored."""
    import hashlib, json
    body = {k: v for k, v in request.items() if k != 'dataset_id'}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':'), default=str).encode()).hexdigest()


def _with_hash(resolution):
    resolution['schedule_hash'] = schedule_hash(resolution['request']) if resolution['request'] else None
    return resolution


def resolve_any(draft, *, owner, history, archive):
    """Resolve against an imported dataset or the NSE archive. Returns (resolution, dataset)."""
    draft = StrategyDraft.model_validate(draft)
    if draft.source == 'nse_archive':
        if archive is None:
            raise LookupError('The NSE archive is not configured on this server.')
        from uuid import NAMESPACE_URL, uuid5
        from .nse_archive_history import ARCHIVE_LIMITATIONS
        if draft.kind == 'collar' and not archive.has_puts():
            return _with_hash({'request': None, 'entries': [], 'skipped': [], 'assumptions': [],
                               'issues': [{'code': 'puts_not_loaded', 'detail': 'Put prices are not loaded into the NSE archive yet, so collars cannot be backtested on it.'}]}), None
        adjustments = archive.adjustment_days(draft.underlying_id)
        lot_day = archive.first_lot_day(draft.underlying_id)
        notes = []
        if draft.start_date is None:
            # Unadjusted prices and missing lot sizes: by default start after the last split/bonus and once lots are known.
            starts = [d for d in (adjustments[-1] if adjustments else None, lot_day) if d]
            if starts:
                start = max(starts)
                draft = StrategyDraft.model_validate({**draft.model_dump(), 'start_date': start})
                why = ' and '.join(filter(None, ['after the last split/bonus' if adjustments and start == adjustments[-1] else None,
                                                 'once lot sizes are recorded' if lot_day and start == lot_day else None]))
                notes.append(f'Starts {start}, {why}. Set a start date to go further back.')
        else:
            inside = [d for d in adjustments if draft.start_date < d <= (draft.end_date or date.max)]
            if inside:
                notes.append(f'Warning: a split/bonus on {", ".join(d.isoformat() for d in inside)} is inside these dates and not adjusted for; held shares will be mis-valued.')
        dataset = archive.dataset(draft.underlying_id, draft.start_date, draft.end_date)
        if dataset is None:
            return _with_hash({'request': None, 'entries': [], 'skipped': [], 'assumptions': [],
                               'issues': [{'code': 'underlying_not_in_dataset', 'detail': f'{draft.underlying_id} has no prices in the NSE archive.'}]}), None
        resolution = resolve_draft(dataset, draft, dataset_id=uuid5(NAMESPACE_URL, 'nse-archive:' + dataset['content_hash']))
        if any(e['lot_size'] == 1 for e in resolution['entries']):
            notes.append('The archive has no lot size for some cycles (before July 2024), so those trade 1 share and are not comparable.')
        resolution['assumptions'] = [*ARCHIVE_LIMITATIONS, *notes, *resolution['assumptions']]
        resolution['effective_draft'] = draft.model_dump(mode='json')
        return _with_hash(resolution), dataset
    if draft.dataset_id is None:
        raise LookupError('Choose a dataset for this draft.')
    dataset = history.load(owner, draft.dataset_id)
    if dataset is None:
        raise KeyError('Dataset not found')
    return _with_hash(resolve_draft(dataset, draft, dataset_id=draft.dataset_id)), dataset


def run_draft(draft, expected_hash, *, owner, history, archive, backtests):
    """Re-resolve server-side, check it is the schedule the user reviewed, then queue the job."""
    draft = StrategyDraft.model_validate(draft)
    resolution, dataset = resolve_any(draft, owner=owner, history=history, archive=archive)
    if not resolution['request']:
        raise ValueError('draft_not_runnable')
    if resolution['schedule_hash'] != expected_hash:
        raise RuntimeError('schedule_changed')
    request = dict(resolution['request'])
    if draft.source == 'nse_archive':
        from .nse_archive_history import trim_dataset
        ids = {e['stock_contract_id'] for e in request['entries']} | {e['call_contract_id'] for e in request['entries']} \
            | {e['long_call_contract_id'] for e in request['entries'] if e.get('long_call_contract_id')}
        saved = history.save(owner, trim_dataset(dataset, ids))
        request['dataset_id'] = saved['id']
    job = backtests.create(owner, request)
    return backtests.attach_draft(owner, job['id'], resolution.get('effective_draft') or draft.model_dump(mode='json'))

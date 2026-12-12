"""Side-by-side comparison of two finished backtests. Deterministic; it never picks a winner."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

# Draft fields worth showing when they differ, with plain labels.
DRAFT_LABELS = {
    'underlying_id': 'Underlying', 'kind': 'Strategy', 'source': 'Data source', 'call_otm_percent': 'Call OTM %',
    'put_otm_percent': 'Put OTM %', 'min_days_to_expiry': 'Min days to expiry', 'start_date': 'From', 'end_date': 'To',
    'lots': 'Lots per cycle', 'initial_capital_inr': 'Capital ₹', 'opening_fee_inr': 'Fee per leg at entry ₹',
    'expiry_fee_inr': 'Fee per option leg at expiry ₹', 'slippage_per_unit': 'Slippage ₹/unit',
}
LIMITATIONS = [
    'Both results are historical and theoretical; neither predicts future results.',
    'This comparison explains differences; it does not say which strategy to use.',
]


def _num(value) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.quantize(Decimal('0.01')).normalize(), 'f')


def _inr(value: Decimal | str | None) -> str:
    """Indian digit grouping, e.g. 1025000 -> 10,25,000; sign kept."""
    v = _num(value)
    if v is None:
        return '—'
    sign = '-' if v < 0 else ''
    whole, _, frac = format(abs(v).quantize(Decimal('0.01')).normalize(), 'f').partition('.')
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:]); head = head[:-2]
        whole = ','.join(([head] if head else []) + groups + [tail])
    return f"{sign}₹{whole}{'.' + frac if frac else ''}"


def run_metrics(job: dict) -> dict:
    """Headline figures from one finished job, computed only from its report and request."""
    report = job.get('report') or {}
    request = job.get('request') or {}
    calls = {e.get('call_contract_id') for e in request.get('entries', [])} - {None}
    ledger = report.get('cash_ledger') or []
    premium = sum((_num(r['amount']) or Decimal(0) for r in ledger
                   if r.get('kind') == 'fill' and r.get('contract_id') in calls and (_num(r['amount']) or 0) > 0), Decimal(0))
    called = len({r.get('contract_id') for r in ledger if r.get('kind') == 'physical_delivery' and r.get('contract_id') in calls})
    attribution = report.get('attribution') or []
    profits = [_num(a.get('expiry_total_profit')) for a in attribution]
    profits = [p for p in profits if p is not None]
    positive = sum(1 for p in profits if p > 0)
    capital = _num(request.get('initial_capital'))
    net = _num(report.get('net_profit'))
    return {
        'cycles': len(attribution),
        'called_away': called,
        'positive_cycles': positive,
        'win_rate_percent': _text(Decimal(positive) * 100 / len(profits)) if profits else None,
        'premium_collected': _text(premium),
        'net_profit': _text(net),
        'return_on_capital_percent': _text(net * 100 / capital) if net is not None and capital else None,
        'max_drawdown_percent': _text(_num(report.get('max_drawdown'))),
        'total_fees': report.get('total_fees'),
        'slippage_cost': report.get('slippage_cost'),
        'max_exposure': report.get('max_exposure'),
        'initial_capital': _text(capital),
        'performance_status': report.get('performance_status'),
        'confidence': report.get('confidence'),
    }


def _input_differences(a: dict, b: dict) -> list[dict]:
    da, db = a.get('draft'), b.get('draft')
    if da and db:
        return [dict(field=k, label=label, a=da.get(k), b=db.get(k)) for k, label in DRAFT_LABELS.items() if da.get(k) != db.get(k)]
    ra, rb = a.get('request') or {}, b.get('request') or {}
    rows = []
    for key, label in (('kind', 'Strategy'), ('start', 'From'), ('end', 'To'), ('initial_capital', 'Capital ₹')):
        if ra.get(key) != rb.get(key):
            rows.append(dict(field=key, label=label, a=ra.get(key), b=rb.get(key)))
    if ra.get('costs') != rb.get('costs'):
        rows.append(dict(field='costs', label='Costs', a=ra.get('costs'), b=rb.get('costs')))
    return rows


def _drivers(ma: dict, mb: dict) -> list[str]:
    """Plain statements of where B differs from A. Facts only; no verdict."""
    out = []

    def delta(key):
        x, y = _num(ma.get(key)), _num(mb.get(key))
        return None if x is None or y is None else y - x

    d = delta('premium_collected')
    if d:
        out.append(f"B collected {_inr(abs(d))} {'more' if d > 0 else 'less'} option premium than A.")
    c = mb['called_away'] - ma['called_away']
    if c:
        out.append(f"B was called away {abs(c)} time(s) {'more' if c > 0 else 'fewer'} than A ({mb['called_away']} vs {ma['called_away']}).")
    if mb['cycles'] != ma['cycles']:
        out.append(f"B ran {mb['cycles']} cycle(s) and A ran {ma['cycles']}, so the totals cover different numbers of expiries.")
    f = delta('total_fees')
    if f:
        out.append(f"B paid {_inr(abs(f))} {'more' if f > 0 else 'less'} in fees.")
    n = delta('net_profit')
    if n is not None:
        out.append(f"Net result: A {_inr(ma['net_profit'])}, B {_inr(mb['net_profit'])} (difference {_inr(n)}).")
    elif ma['net_profit'] is None or mb['net_profit'] is None:
        out.append('Net result is unavailable for at least one run, because its performance figures are incomplete.')
    if not any(k for k in out if not k.startswith('Net result is unavailable')):
        out.insert(0, 'Premium, call-aways, cycles and fees came out the same for both runs.')
    return out


def compare_backtests(a: dict, b: dict) -> dict:
    """Compare two finished jobs owned by the same user. Raises ValueError if either is not finished."""
    for job in (a, b):
        if job.get('status') != 'completed' or not job.get('report'):
            raise ValueError('backtest_not_finished')
    ma, mb = run_metrics(a), run_metrics(b)
    warnings = []
    if (a['report'].get('dataset_hash') != b['report'].get('dataset_hash')) and not (a.get('draft') and b.get('draft')
                                                                                and a['draft'].get('source') == b['draft'].get('source') == 'nse_archive'):
        warnings.append('The two runs used different datasets.')
    if ma['initial_capital'] != mb['initial_capital']:
        warnings.append('Starting capital differs, so compare returns on capital rather than rupee totals.')
    if ma['cycles'] != mb['cycles']:
        warnings.append('The runs cover different numbers of cycles.')
    if 'complete' not in (ma['performance_status'], mb['performance_status']) or ma['performance_status'] != mb['performance_status']:
        warnings.append('At least one run has incomplete performance figures.')
    if 'low' in (ma['confidence'], mb['confidence']):
        warnings.append('At least one run fills at daily closes (low confidence).')
    return {
        'read_only': True,
        'evidence_id': f"backtest-compare:{a['id']}:{b['id']}",
        'a': {'id': a['id'], 'draft': a.get('draft'), 'metrics': ma},
        'b': {'id': b['id'], 'draft': b.get('draft'), 'metrics': mb},
        'input_differences': _input_differences(a, b),
        'drivers': _drivers(ma, mb),
        'warnings': warnings,
        'limitations': LIMITATIONS,
    }

"""Explicit Black-76 surface inputs derived from captured live Kotak sources.

The LTP-only chain cannot price Greeks by itself. This module turns captured
sources into the declared inputs `quant_surface.volatility_surface` already
requires, and labels every assumption it makes:

* forward: the same-expiry futures quote (two-sided mid, else last trade);
  when no same-expiry future exists (weekly index expiries), ATM put-call
  parity from two-sided option quotes only. Option LTP never becomes a forward.
* rate: the operator-configured annual percent, treated as continuously
  compounded. Absent configuration means Greeks stay unavailable.
* expiry time: 15:30 IST on the expiry date, the codebase's exchange-close rule.
* premium: two-sided option mid where captured, else the chain's last trade.

Pure functions only: callers capture sources and pass them in.
"""
import math
from datetime import date, datetime, time, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
EXPIRY_CLOSE = time(15, 30)
MAX_ROWS = 400


def _price(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def expiry_close(expiry: date) -> datetime:
    return datetime.combine(expiry, EXPIRY_CLOSE, tzinfo=IST)


def two_sided_mid(bid, ask):
    bid, ask = _price(bid), _price(ask)
    if bid is None or ask is None or ask < bid:
        return None
    return (bid + ask) / 2


def parse_future_quote(rows, token):
    """Best bid/ask/last for one requested nse_fo futures token from a Kotak all-quotes batch."""
    if not isinstance(rows, list) or len(rows) > 50:
        raise ValueError('Unexpected futures quote batch')
    matches = [row for row in rows if isinstance(row, dict) and row.get('exchange') == 'nse_fo' and str(row.get('exchange_token')) == str(token)]
    if len(matches) != 1:
        return None
    row = matches[0]
    depth = row.get('depth') if isinstance(row.get('depth'), dict) else {}
    def best(side, choose):
        levels = depth.get(side, [])
        if not isinstance(levels, list) or len(levels) > 5:
            raise ValueError('Malformed futures depth')
        prices = [p for p in (_price(level.get('price')) for level in levels if isinstance(level, dict)) if p is not None]
        return choose(prices) if prices else None
    return {'bid': best('buy', max), 'ask': best('sell', min), 'last': _price(row.get('ltp'))}


def future_forward(quote):
    if not quote:
        return None, 'same_expiry_future_quote_unavailable'
    mid = two_sided_mid(quote.get('bid'), quote.get('ask'))
    if mid is not None:
        return mid, 'same_expiry_future_bid_ask_mid'
    last = _price(quote.get('last'))
    if last is not None:
        return last, 'same_expiry_future_last_trade'
    return None, 'same_expiry_future_quote_has_no_price'


def parity_forward(option_quotes, rate, tau):
    """F = K + (C - P) * e^(rT) at the strike where two-sided call and put mids are closest."""
    if tau <= 0:
        return None, 'expired_or_expiring_contract'
    pairs = []
    for strike in {strike for strike, _ in option_quotes}:
        call, put = option_quotes.get((strike, 'CALL')), option_quotes.get((strike, 'PUT'))
        c = two_sided_mid(call.get('bid'), call.get('ask')) if call else None
        p = two_sided_mid(put.get('bid'), put.get('ask')) if put else None
        if c is not None and p is not None:
            pairs.append((abs(c - p), strike, c, p))
    if not pairs:
        return None, 'parity_requires_two_sided_call_and_put_at_a_common_strike'
    _, strike, c, p = min(pairs)
    forward = strike + (c - p) * math.exp(rate * tau)
    if not math.isfinite(forward) or forward <= 0:
        return None, 'parity_forward_not_positive'
    return forward, 'atm_put_call_parity_bid_ask_mid'


def build_surface_inputs(chain_rows, *, expiry, as_of, rate_percent, rate_source, future_quote, option_quotes, contract_ids=None):
    """Return {'inputs': dict|None, 'basis': dict, 'reasons': dict, 'limitations': list}.

    option_quotes: {(strike, 'CALL'|'PUT'): {'bid','ask','last'}} from captured quote depth.
    contract_ids: optional {(strike, side): catalogue id} for verified-token rows.
    """
    reasons, limitations = {}, []
    basis = {'expiry_time': 'exchange_close_1530_ist_assumed'}
    if as_of.tzinfo is None:
        raise ValueError('Timezone-aware capture time required')
    if not isinstance(chain_rows, list) or len(chain_rows) > MAX_ROWS:
        raise ValueError('Unexpected chain size')
    if rate_percent is None:
        reasons['rate'] = 'risk_free_rate_not_configured'
        return {'inputs': None, 'basis': basis, 'reasons': reasons, 'limitations': limitations}
    rate = float(rate_percent) / 100
    if not math.isfinite(rate) or rate < 0 or rate > .25:
        raise ValueError('Configured rate out of range')
    basis['rate'] = {'value': rate, 'source': rate_source, 'convention': 'operator_declared_treated_as_continuous'}
    expiry_at = expiry_close(expiry)
    tau = (expiry_at - as_of).total_seconds() / (365 * 86400)
    if tau <= 0:
        reasons['tau'] = 'expired_or_expiring_contract'
        return {'inputs': None, 'basis': basis, 'reasons': reasons, 'limitations': limitations}
    option_quotes = {(float(strike), side): quote for (strike, side), quote in (option_quotes or {}).items()}
    forward, forward_basis = future_forward(future_quote)
    if forward is None:
        reasons['future_forward'] = forward_basis
        forward, forward_basis = parity_forward(option_quotes, rate, tau)
        if forward is not None:
            limitations.append('Forward derived from ATM put-call parity on displayed bid/ask mids; it is not a traded futures price.')
    if forward is None:
        reasons['forward'] = forward_basis
        return {'inputs': None, 'basis': basis, 'reasons': reasons, 'limitations': limitations}
    basis['forward'] = {'value': forward, 'method': forward_basis}
    if forward_basis == 'same_expiry_future_last_trade':
        limitations.append('Forward uses the futures last trade; its time is unverified against the option prices.')
    rows, premium_basis = [], {'bid_ask_mid': 0, 'last_trade': 0, 'unpriced': 0}
    for index, row in enumerate(chain_rows):
        side, strike = row.get('side'), _price(row.get('strike'))
        if side not in ('CALL', 'PUT') or strike is None:
            continue
        quote = option_quotes.get((strike, side))
        premium = two_sided_mid(quote.get('bid'), quote.get('ask')) if quote else None
        kind = 'bid_ask_mid'
        if premium is None:
            premium, kind = _price(row.get('ltp')), 'last_trade'
        if premium is None:
            kind = 'unpriced'
        premium_basis[kind] += 1
        identifier = (contract_ids or {}).get((strike, side)) or f"chain-row:{index}:{row.get('symbol', '')}:{side}"[:160]
        rows.append({'contract_id': identifier, 'strike': strike, 'side': side, 'expiry_at': expiry_at,
                     'premium': premium, 'premium_basis': kind})
    if not rows:
        reasons['surface_rows'] = 'no_priced_chain_rows'
        return {'inputs': None, 'basis': basis, 'reasons': reasons, 'limitations': limitations}
    basis['premium'] = premium_basis
    if premium_basis['last_trade']:
        limitations.append('Some implied volatilities use last-trade premiums, which may be stale relative to the forward.')
    limitations.append('Black-76 on the declared forward and rate; IV is model output, not an exchange-published value.')
    return {'inputs': {'surface_rows': rows, 'forward': forward, 'rate': rate, 'as_of': as_of},
            'basis': basis, 'reasons': reasons, 'limitations': limitations}

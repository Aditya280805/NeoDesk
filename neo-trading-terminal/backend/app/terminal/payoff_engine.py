"""Deterministic expiry payoff for any single-expiry mix of calls, puts and stock.

The payoff is piecewise linear in the expiry price S, with kinks only at strikes, so exact max profit, max loss and
breakevens come from evaluating the kinks and the slope past the highest strike. Probability of profit and the
expected move are optional and use a lognormal terminal price with one volatility (no skew); they are labelled as
model estimates, never as forecasts. Template shapes are generic textbook structures; the list of shapes follows the
public Indian-Option-MCP project (MIT), but every number here is computed, not looked up.
"""
from decimal import Decimal
from math import log, sqrt
from statistics import NormalDist
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ZERO = Decimal(0)
Money = Decimal


class Leg(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: Literal['call', 'put', 'stock']
    side: Literal['buy', 'sell']
    strike: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=4)
    premium: Decimal = Field(ge=0, max_digits=14, decimal_places=4, description='Option premium, or stock entry price, per unit')
    quantity: int = Field(ge=1, le=10_000_000, description='Units (shares), not lots')

    @model_validator(mode='after')
    def shape(self):
        if self.kind == 'stock' and self.strike is not None:
            raise ValueError('A stock leg has no strike')
        if self.kind != 'stock' and self.strike is None:
            raise ValueError('An option leg needs a strike')
        if self.kind == 'stock' and self.premium <= 0:
            raise ValueError('A stock leg needs its entry price')
        return self

    def value(self, s):
        sign = 1 if self.side == 'buy' else -1
        if self.kind == 'stock':
            return sign * self.quantity * (s - self.premium)
        intrinsic = max(s - self.strike, ZERO) if self.kind == 'call' else max(self.strike - s, ZERO)
        return sign * self.quantity * (intrinsic - self.premium)


class PayoffRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    legs: list[Leg] = Field(min_length=1, max_length=8)
    spot: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=4)
    iv_percent: Decimal | None = Field(default=None, gt=0, le=300)
    days_to_expiry: int | None = Field(default=None, ge=1, le=1000)
    fees_inr: Decimal = Field(default=ZERO, ge=0, max_digits=14, decimal_places=2, description='Total round-trip costs')


def _text(d):
    """Plain decimal text, at most 2 places, no exponent and no trailing zeros."""
    text = format(Decimal(d).quantize(Decimal('0.01')), 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def analyze(request):
    """Expiry payoff summary. Money values are strings in rupees for the whole position."""
    r = PayoffRequest.model_validate(request)
    legs, fees = r.legs, r.fees_inr
    def profit(s): return sum((leg.value(s) for leg in legs), ZERO) - fees
    strikes = sorted({leg.strike for leg in legs if leg.strike is not None})
    entries = sorted({leg.premium for leg in legs if leg.kind == 'stock'})
    knots = sorted({ZERO, *strikes})
    # Slope past the highest strike: long calls and long stock add, short ones subtract; puts are flat there.
    slope = sum((leg.quantity * (1 if leg.side == 'buy' else -1) for leg in legs if leg.kind in ('call', 'stock')), 0)
    values = [profit(k) for k in knots]
    breakevens = {k for k, v in zip(knots, values) if v == 0 and k > 0}
    for (a, va), (b, vb) in zip(zip(knots, values), zip(knots[1:], values[1:])):
        if va * vb < 0:
            breakevens.add(a - va * (b - a) / (vb - va))
    if slope and values[-1] * slope < 0:
        breakevens.add(knots[-1] - values[-1] / slope)
    max_profit = None if slope > 0 else max(values)
    max_loss = None if slope < 0 else -min(values)
    net = sum(((leg.premium if leg.side == 'buy' else -leg.premium) * leg.quantity for leg in legs), ZERO)
    reference = r.spot or (strikes[len(strikes) // 2] if strikes else entries[0])
    # Frame the strikes with room either side: the wider of the strike span and 5% of the reference price.
    low_k, high_k = min([*strikes, *entries, reference]), max([*strikes, *entries, reference])
    margin = max(high_k - low_k, reference * Decimal('0.05'))
    lo, hi = max(ZERO, low_k - margin), high_k + margin
    grid = sorted({lo + (hi - lo) * i / 120 for i in range(121)} | {k for k in knots if lo <= k <= hi} | {b for b in breakevens if lo <= b <= hi})
    out = {
        'net_premium_inr': _text(abs(net)), 'net_premium_type': 'debit' if net > 0 else 'credit' if net < 0 else 'zero',
        'max_profit_inr': None if max_profit is None else _text(max_profit), 'max_profit_unlimited': max_profit is None,
        'max_loss_inr': None if max_loss is None else _text(max(max_loss, ZERO)), 'max_loss_unlimited': max_loss is None,
        'breakevens': [_text(b) for b in sorted(breakevens)],
        'reward_to_risk': (_text(max_profit / max_loss) if max_profit is not None and max_loss and max_loss > 0 else None),
        'fees_inr': _text(fees),
        'curve': [{'price': float(round(s, 2)), 'profit': float(round(profit(s), 2))} for s in grid],
        'probability_of_profit_percent': None, 'expected_move': None, 'assumptions': [
            'Expiry payoff only: excludes early exit, assignment timing, margin, dividends and taxes.',
            'Premiums are the prices on each leg (last traded price when filled from a chain), not guaranteed fills.'],
    }
    if fees:
        out['assumptions'].append(f'Includes ₹{_text(fees)} of round-trip costs you entered.')
    else:
        out['assumptions'].append('No costs entered, so brokerage, STT and slippage are excluded.')
    if r.spot and r.iv_percent and r.days_to_expiry:
        sigma, t = float(r.iv_percent) / 100, r.days_to_expiry / 365
        vol = sigma * sqrt(t)
        dist = NormalDist()
        def below(x):  # P(S_T < x) under a driftless lognormal centred on spot
            return 0.0 if x <= 0 else dist.cdf((log(float(x) / float(r.spot)) + vol * vol / 2) / vol)
        edges = sorted({ZERO, *knots, *breakevens})
        pop = 0.0
        for a, b in zip(edges, [*edges[1:], None]):
            mid = (a + b) / 2 if b is not None else a + 1 + a / 10
            if profit(mid) > 0:
                pop += (1.0 if b is None else below(b)) - below(a)
        move = float(r.spot) * vol
        out['probability_of_profit_percent'] = round(100 * pop, 1)
        out['expected_move'] = {'one_sigma_inr': round(move, 2), 'low': round(float(r.spot) - move, 2), 'high': round(float(r.spot) + move, 2),
                                'iv_percent': float(r.iv_percent), 'days_to_expiry': r.days_to_expiry}
        out['assumptions'].append(f'Probability of profit and expected move assume a lognormal price with {r.iv_percent}% volatility over '
                                  f'{r.days_to_expiry} days and no drift or skew. They are model estimates, not forecasts.')
    return out


# Template legs: (kind, side, strike offset in strike steps from ATM, ratio). Stock legs use offset None.
TEMPLATES = {
    'long_call': ('Long call', 'bullish', [('call', 'buy', 0, 1)]),
    'long_put': ('Long put', 'bearish', [('put', 'buy', 0, 1)]),
    'short_call': ('Short call', 'bearish', [('call', 'sell', 1, 1)]),
    'short_put': ('Short put', 'bullish', [('put', 'sell', -1, 1)]),
    'covered_call': ('Covered call', 'neutral-bullish', [('stock', 'buy', None, 1), ('call', 'sell', 2, 1)]),
    'protective_put': ('Protective put', 'bullish, hedged', [('stock', 'buy', None, 1), ('put', 'buy', -2, 1)]),
    'collar': ('Collar', 'neutral, hedged', [('stock', 'buy', None, 1), ('put', 'buy', -2, 1), ('call', 'sell', 2, 1)]),
    'bull_call_spread': ('Bull call spread', 'bullish', [('call', 'buy', 0, 1), ('call', 'sell', 2, 1)]),
    'bear_put_spread': ('Bear put spread', 'bearish', [('put', 'buy', 0, 1), ('put', 'sell', -2, 1)]),
    'bull_put_spread': ('Bull put spread', 'bullish', [('put', 'sell', 0, 1), ('put', 'buy', -2, 1)]),
    'bear_call_spread': ('Bear call spread', 'bearish', [('call', 'sell', 0, 1), ('call', 'buy', 2, 1)]),
    'long_straddle': ('Long straddle', 'big move', [('call', 'buy', 0, 1), ('put', 'buy', 0, 1)]),
    'short_straddle': ('Short straddle', 'range-bound', [('call', 'sell', 0, 1), ('put', 'sell', 0, 1)]),
    'long_strangle': ('Long strangle', 'big move', [('call', 'buy', 2, 1), ('put', 'buy', -2, 1)]),
    'short_strangle': ('Short strangle', 'range-bound', [('call', 'sell', 2, 1), ('put', 'sell', -2, 1)]),
    'iron_condor': ('Iron condor', 'range-bound', [('put', 'buy', -4, 1), ('put', 'sell', -2, 1), ('call', 'sell', 2, 1), ('call', 'buy', 4, 1)]),
    'iron_butterfly': ('Iron butterfly', 'range-bound', [('put', 'buy', -3, 1), ('put', 'sell', 0, 1), ('call', 'sell', 0, 1), ('call', 'buy', 3, 1)]),
    'long_call_butterfly': ('Long call butterfly', 'pin near ATM', [('call', 'buy', -2, 1), ('call', 'sell', 0, 2), ('call', 'buy', 2, 1)]),
    'long_put_butterfly': ('Long put butterfly', 'pin near ATM', [('put', 'buy', 2, 1), ('put', 'sell', 0, 2), ('put', 'buy', -2, 1)]),
    'call_ratio_spread': ('Call ratio spread (1x2)', 'mildly bullish', [('call', 'buy', 0, 1), ('call', 'sell', 2, 2)]),
    'put_ratio_spread': ('Put ratio spread (1x2)', 'mildly bearish', [('put', 'buy', 0, 1), ('put', 'sell', -2, 2)]),
    'jade_lizard': ('Jade lizard', 'neutral-bullish', [('put', 'sell', -2, 1), ('call', 'sell', 2, 1), ('call', 'buy', 4, 1)]),
    'synthetic_long': ('Synthetic long', 'bullish', [('call', 'buy', 0, 1), ('put', 'sell', 0, 1)]),
}


class ChainRow(BaseModel):
    model_config = ConfigDict(extra='ignore')
    strike: Decimal = Field(gt=0)
    side: Literal['CALL', 'PUT']
    ltp: Decimal | None = None


class TemplateRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    template: str
    rows: list[ChainRow] = Field(min_length=2, max_length=2000)
    lot_size: int = Field(ge=1, le=100000)
    lots: int = Field(default=1, ge=1, le=1000)
    spot: Decimal | None = Field(default=None, gt=0)
    width: int = Field(default=1, ge=1, le=10, description='Multiplies every strike offset, to widen the structure')


class TemplatePayoffRequest(TemplateRequest):
    iv_percent: Decimal | None = Field(default=None, gt=0, le=300)
    days_to_expiry: int | None = Field(default=None, ge=1, le=1000)
    fees_inr: Decimal = Field(default=ZERO, ge=0, max_digits=14, decimal_places=2)


def build_template(request):
    """Turn a template into priced legs from a chain snapshot. Never fills a missing price with zero."""
    r = TemplateRequest.model_validate(request)
    if r.template not in TEMPLATES:
        raise ValueError(f'Unknown template {r.template}')
    name, view, shape = TEMPLATES[r.template]
    prices = {}
    for row in r.rows:
        if row.ltp is not None and row.ltp > 0:
            prices[(row.side, row.strike)] = row.ltp
    strikes = sorted({s for _, s in prices})
    if not strikes:
        raise ValueError('The chain has no traded prices')
    both = [s for s in strikes if ('CALL', s) in prices and ('PUT', s) in prices]
    if r.spot is not None:
        atm, atm_source = min(strikes, key=lambda s: (abs(s - r.spot), s)), 'nearest strike to the spot you gave'
    elif both:
        atm, atm_source = min(both, key=lambda s: (abs(prices[('CALL', s)] - prices[('PUT', s)]), s)), 'strike where call and put prices are closest (put-call parity)'
    else:
        raise ValueError('Give a spot price: the chain has no strike with both a call and a put price')
    implied = None
    if r.spot is None and ('CALL', atm) in prices and ('PUT', atm) in prices:
        implied = atm + prices[('CALL', atm)] - prices[('PUT', atm)]  # put-call parity forward, rate ignored
    spot = r.spot or implied or atm
    index = strikes.index(atm)
    legs, problems = [], []
    for kind, side, offset, ratio in shape:
        qty = r.lot_size * r.lots * ratio
        if kind == 'stock':
            legs.append({'kind': 'stock', 'side': side, 'strike': None, 'premium': str(spot), 'quantity': qty})
            continue
        i = index + offset * r.width
        if not 0 <= i < len(strikes):
            problems.append(f'{kind} {offset * r.width:+d} strikes from ATM is outside the chain')
            continue
        strike = strikes[i]
        price = prices.get(('CALL' if kind == 'call' else 'PUT', strike))
        if price is None:
            problems.append(f'No traded {kind} price at strike {_text(strike)}')
            continue
        legs.append({'kind': kind, 'side': side, 'strike': str(strike), 'premium': str(price), 'quantity': qty})
    if problems:
        raise ValueError('; '.join(problems))
    notes = [f'At-the-money strike {_text(atm)}: {atm_source}.']
    if r.spot is None:
        notes.append(f'No spot given, so {_text(spot)} is used as the underlying price: '
                     + ('the put-call parity forward (ATM strike + call − put, interest ignored).' if implied else 'the ATM strike.'))
    return {'template': r.template, 'name': name, 'view': view, 'atm_strike': str(atm), 'reference_price': _text(spot),
            'reference_source': 'spot you gave' if r.spot else 'put-call parity forward' if implied else 'ATM strike', 'legs': legs, 'notes': notes}


def template_catalogue():
    return [{'id': key, 'name': name, 'view': view, 'legs': len(shape)} for key, (name, view, shape) in TEMPLATES.items()]

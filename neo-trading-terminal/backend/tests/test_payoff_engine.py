from math import log, sqrt
from statistics import NormalDist

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.terminal.payoff_engine import TEMPLATES, analyze, build_template
from app.terminal.routers.options_history import history_router


def leg(kind, side, strike, premium, quantity=1):
    return {'kind': kind, 'side': side, 'strike': strike, 'premium': premium, 'quantity': quantity}


def test_bull_call_spread_has_capped_profit_loss_and_one_breakeven():
    a = analyze({'legs': [leg('call', 'buy', 100, 5, 10), leg('call', 'sell', 110, 2, 10)]})
    assert (a['net_premium_type'], a['net_premium_inr']) == ('debit', '30')
    assert (a['max_profit_inr'], a['max_loss_inr'], a['breakevens']) == ('70', '30', ['103'])
    assert a['reward_to_risk'] == '2.33' and not a['max_profit_unlimited']


def test_short_straddle_and_long_call_flag_unlimited_sides():
    a = analyze({'legs': [leg('call', 'sell', 100, 4), leg('put', 'sell', 100, 4)]})
    assert a['max_profit_inr'] == '8' and a['max_loss_unlimited'] and a['breakevens'] == ['92', '108']
    b = analyze({'legs': [leg('call', 'buy', 100, 5)]})
    assert b['max_profit_unlimited'] and b['max_loss_inr'] == '5' and b['breakevens'] == ['105']


def test_iron_condor_and_covered_call_values():
    a = analyze({'legs': [leg('put', 'buy', 90, 1), leg('put', 'sell', 95, 2), leg('call', 'sell', 105, 2), leg('call', 'buy', 110, 1)]})
    assert (a['net_premium_type'], a['max_profit_inr'], a['max_loss_inr'], a['breakevens']) == ('credit', '2', '3', ['93', '107'])
    b = analyze({'legs': [leg('stock', 'buy', None, 100), leg('call', 'sell', 105, 2)], 'fees_inr': '1'})
    assert (b['max_profit_inr'], b['max_loss_inr'], b['breakevens']) == ('6', '99', ['99'])


def test_probability_of_profit_and_expected_move_match_the_lognormal_formula():
    a = analyze({'legs': [leg('call', 'buy', 100, 3)], 'spot': 100, 'iv_percent': 20, 'days_to_expiry': 30})
    vol = 0.2 * sqrt(30 / 365)
    expected = 100 * (1 - NormalDist().cdf((log(103 / 100) + vol * vol / 2) / vol))
    assert a['probability_of_profit_percent'] == round(expected, 1)
    assert a['expected_move']['one_sigma_inr'] == round(100 * vol, 2)
    assert analyze({'legs': [leg('call', 'buy', 100, 3)]})['probability_of_profit_percent'] is None


def test_legs_are_validated():
    with pytest.raises(ValidationError):
        analyze({'legs': [leg('call', 'buy', None, 3)]})
    with pytest.raises(ValidationError):
        analyze({'legs': [leg('stock', 'buy', 100, 3)]})


CHAIN = [{'strike': k, 'side': side, 'ltp': p} for k, c, pu in
         ((90, 11, 1), (95, 7, 2), (100, 4, 4), (105, 2, 7), (110, 1, 11)) for side, p in (('CALL', c), ('PUT', pu))]


def test_templates_pick_atm_from_parity_and_never_price_missing_legs_at_zero():
    # Offsets -4/-2/+2/+4 run past a five-strike chain.
    with pytest.raises(ValueError, match='outside the chain'):
        build_template({'template': 'iron_condor', 'rows': CHAIN, 'lot_size': 50})
    wide = [{'strike': k, 'side': side, 'ltp': max(1, 100 - k) + 3 if side == 'CALL' else max(1, k - 100) + 3}
            for k in range(80, 125, 5) for side in ('CALL', 'PUT')]
    condor = build_template({'template': 'iron_condor', 'rows': wide, 'lot_size': 50})
    assert condor['atm_strike'] == '100' and [l['strike'] for l in condor['legs']] == ['80', '90', '110', '120']
    strangle = build_template({'template': 'short_strangle', 'rows': CHAIN, 'lot_size': 50})
    assert [(l['kind'], l['strike'], l['premium'], l['quantity']) for l in strangle['legs']] == [('call', '110', '1', 50), ('put', '90', '1', 50)]
    gappy = [r for r in CHAIN if not (r['strike'] == 110 and r['side'] == 'CALL')]
    with pytest.raises(ValueError, match='No traded call price at strike 110'):
        build_template({'template': 'short_strangle', 'rows': gappy, 'lot_size': 50})
    assert all(len(shape) >= 1 for _, _, shape in TEMPLATES.values()) and len(TEMPLATES) >= 20


def client():
    app = FastAPI()
    app.include_router(history_router, prefix='/api/options-platform')
    @app.middleware('http')
    async def user(request, call_next):
        request.state.user = {'id': 7}
        return await call_next(request)
    return TestClient(app)


def test_payoff_routes():
    c = client()
    assert len(c.get('/api/options-platform/payoff/templates').json()['templates']) == len(TEMPLATES)
    r = c.post('/api/options-platform/payoff/template', json={'template': 'bull_call_spread', 'rows': CHAIN, 'lot_size': 50, 'spot': 100,
                                                              'iv_percent': 20, 'days_to_expiry': 30})
    assert r.status_code == 200, r.text
    j = r.json()
    assert [l['strike'] for l in j['legs']] == ['100', '110'] and j['analysis']['breakevens'] == ['103']
    assert j['analysis']['max_profit_inr'] == '350' and j['analysis']['probability_of_profit_percent'] is not None
    bad = c.post('/api/options-platform/payoff', json={'legs': [leg('call', 'buy', None, 3)]})
    assert bad.status_code == 422 and 'strike' in bad.json()['detail']


def test_without_a_spot_the_parity_forward_is_used_and_labelled():
    built = build_template({'template': 'long_straddle', 'rows': CHAIN, 'lot_size': 1})
    assert built['reference_price'] == '100' and built['reference_source'] == 'put-call parity forward'
    r = client().post('/api/options-platform/payoff/template', json={'template': 'long_straddle', 'rows': CHAIN, 'lot_size': 1, 'iv_percent': 20, 'days_to_expiry': 30})
    assert r.json()['analysis']['probability_of_profit_percent'] is not None
    curve = r.json()['analysis']['curve']
    assert curve[0]['price'] >= 70 and curve[-1]['price'] <= 130  # framed around the strikes, not 0.7x-1.3x

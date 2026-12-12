import asyncio
import math
import threading
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.terminal.live_surface_inputs import (
    IST, build_surface_inputs, expiry_close, future_forward, parity_forward, parse_future_quote, two_sided_mid,
)
from app.terminal.quant_pricing import black76
from app.terminal.quant_surface import volatility_surface


def test_black76_matches_textbook_reference():
    # F=K=100, T=1, r=0, sigma=20%: C = P = 100*(2N(0.1)-1) = 7.965567...
    call = black76(100, 100, 1, .2, 0, 'CALL')
    put = black76(100, 100, 1, .2, 0, 'PUT')
    assert call['price'] == pytest.approx(7.965567455405804, abs=1e-9)
    assert put['price'] == pytest.approx(call['price'], abs=1e-12)
    assert call['delta_forward'] == pytest.approx(0.539827837277029, abs=1e-12)
    # Discounting scales Black-76 prices by e^(-rT).
    assert black76(100, 100, 1, .2, .05, 'CALL')['price'] == pytest.approx(call['price'] * math.exp(-.05), abs=1e-12)


def test_expiry_close_is_1530_ist():
    stamp = expiry_close(date(2026, 12, 31))
    assert stamp.tzinfo == IST and (stamp.hour, stamp.minute) == (15, 30)


def test_future_forward_prefers_two_sided_mid_then_last_trade():
    assert future_forward({'bid': 99, 'ask': 101, 'last': 50}) == (100, 'same_expiry_future_bid_ask_mid')
    assert future_forward({'bid': 101, 'ask': 99, 'last': 100.5}) == (100.5, 'same_expiry_future_last_trade')
    assert future_forward({'bid': None, 'ask': None, 'last': 0}) == (None, 'same_expiry_future_quote_has_no_price')
    assert future_forward(None) == (None, 'same_expiry_future_quote_unavailable')
    assert two_sided_mid(True, 2) is None


def test_parse_future_quote_uses_best_depth_and_only_the_requested_token():
    rows = [{'exchange': 'nse_fo', 'exchange_token': '111', 'ltp': '24510.5',
             'depth': {'buy': [{'price': '24500'}, {'price': '24505'}], 'sell': [{'price': '24515'}, {'price': '24512'}]}},
            {'exchange': 'nse_fo', 'exchange_token': '222', 'ltp': '1'}]
    assert parse_future_quote(rows, 111) == {'bid': 24505.0, 'ask': 24512.0, 'last': 24510.5}
    assert parse_future_quote(rows, 333) is None


def test_parity_recovers_the_forward_from_model_prices():
    forward, rate, tau, sigma = 24180.0, .065, 20 / 365, .14
    quotes = {}
    for strike in (24000, 24100, 24200, 24300):
        for side in ('CALL', 'PUT'):
            price = black76(forward, strike, tau, sigma, rate, side)['price']
            quotes[(strike, side)] = {'bid': price - .5, 'ask': price + .5}
    value, basis = parity_forward(quotes, rate, tau)
    assert basis == 'atm_put_call_parity_bid_ask_mid'
    assert value == pytest.approx(forward, abs=1e-6)
    assert parity_forward({(24000, 'CALL'): {'bid': 1, 'ask': 2}}, rate, tau)[1] == 'parity_requires_two_sided_call_and_put_at_a_common_strike'


def chain(forward, rate, tau, sigma, strikes=(23900, 24000, 24100, 24200, 24300)):
    return [{'side': side, 'strike': strike, 'symbol': f'NIFTY-{strike}',
             'ltp': round(black76(forward, strike, tau, sigma, rate, side)['price'], 6)}
            for strike in strikes for side in ('CALL', 'PUT')]


def test_live_inputs_round_trip_to_the_true_implied_volatility():
    as_of = datetime(2026, 12, 10, 4, 0, tzinfo=UTC)
    expiry = date(2026, 12, 31)
    tau = (expiry_close(expiry) - as_of).total_seconds() / (365 * 86400)
    forward, rate, sigma = 24150.0, .065, .13
    built = build_surface_inputs(chain(forward, rate, tau, sigma), expiry=expiry, as_of=as_of, rate_percent=6.5, rate_source='test',
                                 future_quote={'bid': forward - 1, 'ask': forward + 1, 'last': None}, option_quotes={})
    assert built['basis']['forward'] == {'value': forward, 'method': 'same_expiry_future_bid_ask_mid'}
    assert built['basis']['premium'] == {'bid_ask_mid': 0, 'last_trade': 10, 'unpriced': 0}
    assert any('last-trade premiums' in text for text in built['limitations'])
    surface = volatility_surface(built['inputs']['surface_rows'], forward=forward, rate=.065, as_of=as_of)
    assert surface['atm_iv'] == pytest.approx(sigma, abs=1e-5)
    assert all(row['iv'] == pytest.approx(sigma, abs=1e-5) for row in surface['rows'])


def test_without_a_future_the_forward_comes_from_parity_and_says_so():
    as_of = datetime(2026, 12, 10, 4, 0, tzinfo=UTC)
    expiry = date(2026, 12, 17)
    tau = (expiry_close(expiry) - as_of).total_seconds() / (365 * 86400)
    forward = 24120.0
    quotes = {(row['strike'], row['side']): {'bid': row['ltp'] - .25, 'ask': row['ltp'] + .25} for row in chain(forward, .065, tau, .12)}
    built = build_surface_inputs(chain(forward, .065, tau, .12), expiry=expiry, as_of=as_of, rate_percent=6.5, rate_source='test',
                                 future_quote=None, option_quotes=quotes)
    assert built['basis']['forward']['method'] == 'atm_put_call_parity_bid_ask_mid'
    assert built['basis']['forward']['value'] == pytest.approx(forward, abs=1e-3)
    assert built['reasons'] == {'future_forward': 'same_expiry_future_quote_unavailable'}
    assert built['basis']['premium']['bid_ask_mid'] == 10
    assert any('put-call parity' in text for text in built['limitations'])


@pytest.mark.parametrize('kwargs, reason', [
    ({'rate_percent': None}, {'rate': 'risk_free_rate_not_configured'}),
    ({'future_quote': None}, {'future_forward': 'same_expiry_future_quote_unavailable',
                              'forward': 'parity_requires_two_sided_call_and_put_at_a_common_strike'}),
])
def test_missing_inputs_stay_unavailable_rather_than_guessed(kwargs, reason):
    base = dict(expiry=date(2026, 12, 31), as_of=datetime(2026, 12, 10, tzinfo=UTC), rate_percent=6.5, rate_source='test',
                future_quote={'bid': 100, 'ask': 101}, option_quotes={})
    built = build_surface_inputs([{'side': 'CALL', 'strike': 100, 'ltp': 5}], **{**base, **kwargs})
    assert built['inputs'] is None and built['reasons'] == reason


def test_expired_contract_is_not_priced():
    built = build_surface_inputs([], expiry=date(2026, 12, 1), as_of=datetime(2026, 12, 10, tzinfo=UTC), rate_percent=6.5,
                                 rate_source='test', future_quote={'bid': 1, 'ask': 2}, option_quotes={})
    assert built['reasons'] == {'tau': 'expired_or_expiring_contract'}


def capture_sources(tmp_path, expiry):
    from app.terminal.analytics_store import AnalyticsStore
    as_of = datetime.now(UTC)
    tau = (expiry_close(expiry) - as_of).total_seconds() / (365 * 86400)
    market = SimpleNamespace(session_generation=Mock(return_value='session-7'), lock=threading.RLock())
    market.call = Mock(return_value=[{'exchange': 'nse_fo', 'exchange_token': '555', 'ltp': '24151',
                                      'depth': {'buy': [{'price': '24149'}], 'sell': [{'price': '24151'}]}}])
    portfolio = Mock()
    portfolio.assert_generation = Mock(return_value=None)
    snapshots = Mock()
    snapshots.fetch.return_value = dict(snapshot_id='7b2f1c9e-3d4a-4f6b-9a8e-1c2d3e4f5a6b', source='kotak', underlying='NIFTY', exchange='nse_fo',
        expiry=expiry.isoformat(), exchange_timestamp=None, retrieved_at=as_of.isoformat(),
        rows=[{**row, 'open_interest': 10, 'volume': 5} for row in chain(24150.0, .065, tau, .13)])
    future = {'id': 'nse_fo|555', 'token': '555', 'kind': 'FUTURE', 'exchange': 'nse_fo', 'underlying': 'NIFTY',
              'symbol': 'NIFTYFUT', 'expiry': expiry.isoformat()}
    catalogue = Mock()
    catalogue.search = Mock(side_effect=lambda **kw: {'items': [future] if kw.get('kind') == 'FUTURE' else []})
    return market, portfolio, snapshots, AnalyticsStore(tmp_path / 'capture.sqlite3'), catalogue


def test_capture_prices_live_greeks_from_the_same_expiry_future(tmp_path):
    from app.terminal.analytics_capture import AnalyticsCaptureService
    from app.terminal.analytics_runtime import TurnBudget
    from app.terminal.options_snapshot import OptionsContext
    expiry = (datetime.now(IST) + timedelta(days=14)).date()
    market, portfolio, snapshots, store, catalogue = capture_sources(tmp_path, expiry)
    service = AnalyticsCaptureService(market, store, snapshots, portfolio, catalogue=catalogue,
                                      risk_free_rate_percent=6.5, risk_free_rate_source='RBI 91-day T-bill (test)')
    async def scenario():
        return await service.capture(7, OptionsContext(), ['get_vol_surface_and_greeks', 'get_nse_oi_microstructure'], budget=TurnBudget())
    captured = asyncio.run(scenario())
    evidence = captured.for_role('options_trading_analysis')
    surface, oi = evidence['get_vol_surface_and_greeks'], evidence['get_nse_oi_microstructure']
    basis = surface.coverage['surface_input_basis']
    assert basis['forward'] == {'value': 24150.0, 'method': 'same_expiry_future_bid_ask_mid'}
    assert basis['rate'] == {'value': .065, 'source': 'RBI 91-day T-bill (test)', 'convention': 'operator_declared_treated_as_continuous'}
    assert surface.status == 'PARTIAL'
    assert surface.metrics['atm_iv'] == pytest.approx(.13, abs=1e-3)
    assert any(ref.startswith('kotak-future-quote:nse_fo|555:') for ref in surface.source_refs)
    assert not any(ref.startswith('kotak-future-quote:') for ref in oi.source_refs), 'futures quote cited only where used'
    assert 'surface_input_basis' not in oi.coverage
    futures_call = [call for call in market.call.call_args_list if call.kwargs.get('instrument_tokens') == [{'exchange_segment': 'nse_fo', 'instrument_token': '555'}]]
    assert len(futures_call) == 1 and futures_call[0].kwargs['user_id'] == 7


def test_capture_without_configured_rate_keeps_greeks_unavailable_and_skips_the_futures_call(tmp_path):
    from app.terminal.analytics_capture import AnalyticsCaptureService
    from app.terminal.analytics_runtime import TurnBudget
    from app.terminal.options_snapshot import OptionsContext
    expiry = (datetime.now(IST) + timedelta(days=14)).date()
    market, portfolio, snapshots, store, catalogue = capture_sources(tmp_path, expiry)
    service = AnalyticsCaptureService(market, store, snapshots, portfolio, catalogue=catalogue)
    async def scenario():
        return await service.capture(7, OptionsContext(), ['get_vol_surface_and_greeks'], budget=TurnBudget())
    surface = asyncio.run(scenario()).for_role('options_trading_analysis')['get_vol_surface_and_greeks']
    assert surface.status == 'UNAVAILABLE'
    assert surface.unavailable_reasons['rate'] == 'risk_free_rate_not_configured'
    assert not any(call.kwargs.get('instrument_tokens') == [{'exchange_segment': 'nse_fo', 'instrument_token': '555'}]
                   for call in market.call.call_args_list)

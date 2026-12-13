"""Strategy drafts: rules -> explicit schedule -> engine dry run. No broker or model calls."""
import asyncio
import csv
import io
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from app.terminal.options_backtest import run_backtest
from app.terminal.options_history import parse_history
from app.terminal.options_history_contracts import BacktestRequest
from app.terminal.strategy_drafts import StrategyDraft, draft_catalogue, draft_summary, resolve_draft

DATASET = '00000000-0000-4000-8000-0000000000aa'
FIELDS = ['adjustment_id', 'ask', 'ask_quantity', 'bid', 'bid_quantity', 'contract_id', 'currency', 'deliverable_quantity', 'effective_at',
          'exchange', 'expiry', 'kind', 'known_at', 'lot_size', 'price', 'record_id', 'row_type', 'settlement_rule', 'source', 'strike',
          'timestamp', 'underlying_id', 'verified']
# Three monthly cycles. Each cycle has two quote minutes on its first day and a settlement on expiry.
CYCLES = [('2026-01-01', '2026-01-29', '100', '121'), ('2026-02-02', '2026-02-26', '104', '101'), ('2026-03-02', '2026-03-26', '110', '108')]
CALL_STRIKES = ('100', '102', '105', '110')
PUT_STRIKES = ('90', '95', '98')


def _rows(skip_settlement=None, late_cycle=None):
    rows, windows = [], []
    def contract(id, kind, expiry='', strike=''):
        rows.append(dict(row_type='contract', record_id='c-' + id, contract_id=id, timestamp='2026-01-01T09:00:00+05:30',
                         effective_at='2026-01-01T09:00:00+05:30', known_at='2026-01-01T09:00:00+05:30', source='test', kind=kind,
                         underlying_id='STK', exchange='NSE', currency='INR', lot_size='10', deliverable_quantity='1',
                         adjustment_id='original', settlement_rule='physical-european.1', expiry=expiry, strike=strike))
    def quote(id, at, bid, ask):
        rows.append(dict(row_type='quote', record_id=f'q-{id}-{at}', contract_id=id, timestamp=at, effective_at=at, known_at=at,
                         source='test', bid=bid, ask=ask, bid_quantity='1000', ask_quantity='1000'))
    contract('STK', 'equity')
    for n, (day, expiry, spot, settle) in enumerate(CYCLES):
        if late_cycle == n:
            day = expiry  # only quotes on expiry day: too close to expiry
        times = [f'{day}T09:15:00+05:30', f'{day}T09:16:00+05:30']
        spot = Decimal(spot)
        for t in times:
            quote('STK', t, str(spot - Decimal('0.5')), str(spot + Decimal('0.5')))
        windows.append(('STK', times[0], times[1]))
        legs = [(f'C{n}-{k}', 'call', k) for k in CALL_STRIKES] + [(f'P{n}-{k}', 'put', k) for k in PUT_STRIKES]
        for id, kind, strike in legs:
            contract(id, kind, expiry, strike)
            intrinsic = max(spot - Decimal(strike), 0) if kind == 'call' else max(Decimal(strike) - spot, 0)
            for t in times:
                quote(id, t, str(intrinsic + 2), str(intrinsic + 3))
            windows.append((id, times[0], times[1]))
            if skip_settlement != n:
                at = f'{expiry}T15:30:00+05:30'
                rows.append(dict(row_type='settlement', record_id=f's-{id}', contract_id=id, timestamp=at, effective_at=at, known_at=at,
                                 source='test', price=settle, settlement_rule='physical-european.1', verified='true'))
    return rows, windows


def make_dataset(**kw):
    rows, windows = _rows(**kw)
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=FIELDS)
    writer.writeheader()
    for row in rows:
        writer.writerow({k: row.get(k, '') for k in FIELDS})
    declaration = dict(provenance='synthetic test', licence='test', dataset_status='synthetic',
                       expected_intervals=[dict(contract_id=id, start=a, end=b, interval_seconds=60) for id, a, b in windows])
    return parse_history(out.getvalue().encode(), 'csv', declaration)


def test_draft_rules_validate_their_shape():
    with pytest.raises(ValidationError):
        StrategyDraft(kind='collar', underlying_id='STK')
    with pytest.raises(ValidationError):
        StrategyDraft(kind='covered_call', underlying_id='STK', put_otm_percent=Decimal('5'))
    with pytest.raises(ValidationError):
        StrategyDraft(kind='covered_call', underlying_id='STK', start_date=date(2026, 3, 1), end_date=date(2026, 1, 1))
    with pytest.raises(ValidationError):
        StrategyDraft(kind='covered_call', underlying_id='STK', strike='100')


def test_covered_call_resolves_one_entry_per_cycle_with_nearest_otm_strike():
    dataset = make_dataset()
    resolved = resolve_draft(dataset, dict(kind='covered_call', underlying_id='STK', call_otm_percent='2'), dataset_id=DATASET)
    assert resolved['issues'] == [] and resolved['skipped'] == []
    strikes = [e['call_strike'] for e in resolved['entries']]
    # Spots 100, 104, 110 -> targets 102, 106.08, 112.2 -> nearest listed strikes 102, 105, 110.
    assert strikes == ['102', '105', '110']
    assert [e['decision_at'][:10] for e in resolved['entries']] == ['2026-01-01', '2026-02-02', '2026-03-02']
    assert all(e['quantity'] == 10 for e in resolved['entries'])
    request = BacktestRequest.model_validate(resolved['request'])
    assert request.mode == 'hypothetical' and len(request.entries) == 3
    report = run_backtest(dataset, request)
    assert [t['status'] for t in report['trades']] == ['filled', 'filled', 'filled']
    # Cycle 2 expires out of the money, so its shares are still held at the end. The sparse fixture has
    # no fresh quote to mark them, and the engine declines to claim a performance number.
    assert report['performance_status'] == 'unavailable_segments' and report['net_profit'] is None


def test_collar_put_is_nearest_below_target_and_never_above_the_call():
    resolved = resolve_draft(make_dataset(), dict(kind='collar', underlying_id='STK', call_otm_percent='5', put_otm_percent='5'), dataset_id=DATASET)
    assert resolved['request'] is not None
    for entry in resolved['entries']:
        assert Decimal(entry['put_strike']) <= Decimal(entry['call_strike'])
    # Spot 100 -> put target 95; spot 104 -> 98.8 -> 98; spot 110 -> 104.5 -> 98 is the highest listed.
    assert [e['put_strike'] for e in resolved['entries']] == ['95', '98', '98']


@pytest.mark.parametrize('kwargs, reason', [({'late_cycle': 1}, 'too_close_to_expiry'), ({'skip_settlement': 2}, 'expiry_after_data_end')])
def test_cycles_that_cannot_be_traded_are_skipped_with_a_reason(kwargs, reason):
    resolved = resolve_draft(make_dataset(**kwargs), dict(kind='covered_call', underlying_id='STK'), dataset_id=DATASET)
    assert reason in {s['reason'] for s in resolved['skipped']}
    assert len(resolved['entries']) == 2 and resolved['request'] is not None


def test_unknown_underlying_and_date_window_are_explicit():
    dataset = make_dataset()
    missing = resolve_draft(dataset, dict(kind='covered_call', underlying_id='NOPE'), dataset_id=DATASET)
    assert missing['request'] is None and missing['issues'][0]['code'] == 'underlying_not_in_dataset'
    windowed = resolve_draft(dataset, dict(kind='covered_call', underlying_id='STK', start_date='2026-02-01'), dataset_id=DATASET)
    assert [e['expiry'] for e in windowed['entries']] == ['2026-02-26', '2026-03-26']


def test_assumptions_are_stated_and_user_values_are_kept():
    dataset = make_dataset()
    defaulted = resolve_draft(dataset, dict(kind='covered_call', underlying_id='STK'), dataset_id=DATASET)
    text = ' '.join(defaulted['assumptions'])
    assert 'zero' in text and 'Initial capital' in text
    assert Decimal(defaulted['request']['initial_capital']) >= Decimal('1110')  # 110.5 * 10 * 1.05, rounded up to 1000s
    stated = resolve_draft(dataset, dict(kind='covered_call', underlying_id='STK', initial_capital_inr='50000', opening_fee_inr='20',
                                         cost_source='broker schedule'), dataset_id=DATASET)
    assert stated['request']['initial_capital'] == '50000' and stated['request']['costs']['opening_fee_inr'] == '20'
    assert not any('zero' in note for note in stated['assumptions'])
    summary = draft_summary(dict(kind='covered_call', underlying_id='STK'), defaulted)
    assert 'Run backtest' in summary and 'assumption(s)' in summary and 'zero' not in summary


def history_with(dataset):
    history = Mock()
    history.list.return_value = [{'id': DATASET, 'status': 'validated', 'dataset_status': 'synthetic', 'row_count': len(dataset['rows'])}]
    history.load.side_effect = lambda owner, id: dataset if str(id) == DATASET and owner == 7 else None
    return history


def test_chat_draft_resolves_rules_from_the_model_and_never_starts_a_job(monkeypatch):
    from app.terminal import strategy_draft_agent as agent
    intent = agent.DraftIntent(kind='covered_call', underlying_id='STK', call_otm_percent=2, slippage_per_unit=0.1)
    extract = AsyncMock(return_value=intent)
    monkeypatch.setattr(agent, 'extract_intent', extract)
    history = history_with(make_dataset())
    result = asyncio.run(agent.draft_from_message(None, history, 7, 'Backtest 2% OTM covered calls on STK with 0.1 slippage'))
    assert result['scope'] == 'strategy_draft' and result['read_only'] is True
    assert result['resolution']['request']['dataset_id'] == DATASET
    assert result['draft']['cost_source'] == 'stated by the user in chat'
    assert extract.await_args.args[2] == ['STK'], 'the model sees only the owner\'s underlying names'
    assert not hasattr(history, 'create') or not history.create.called


@pytest.mark.parametrize('intent, expected', [
    (dict(kind='covered_call', underlying_id='OTHER'), 'Which underlying'),
    (dict(kind='iron_condor', underlying_id='STK'), 'covered calls, collars, bull call spreads and short puts'),
    (dict(kind='covered_call', underlying_id='', clarification='Which stock should I use?'), 'Which stock should I use?'),
])
def test_chat_draft_asks_instead_of_guessing(monkeypatch, intent, expected):
    from app.terminal import strategy_draft_agent as agent
    monkeypatch.setattr(agent, 'extract_intent', AsyncMock(return_value=agent.DraftIntent(**intent)))
    result = asyncio.run(agent.draft_from_message(None, history_with(make_dataset()), 7, 'draft something'))
    assert result['draft'] is None and expected in result['answer']


def test_chat_draft_without_datasets_explains_how_to_start(monkeypatch):
    from app.terminal import strategy_draft_agent as agent
    extract = AsyncMock()
    monkeypatch.setattr(agent, 'extract_intent', extract)
    history = Mock()
    history.list.return_value = []
    result = asyncio.run(agent.draft_from_message(None, history, 7, 'Backtest covered calls'))
    assert 'no historical data to backtest' in result['answer']
    extract.assert_not_awaited()


def test_unified_chat_routes_and_pins_strategy_drafts(monkeypatch):
    from app.terminal.unified_chat import UnifiedChatRequest, dispatch_unified
    service = SimpleNamespace(config=SimpleNamespace(), strategy_draft=AsyncMock(return_value={'answer': 'drafted', 'read_only': True}))
    router = AsyncMock(return_value='strategy_draft')
    monkeypatch.setattr('app.terminal.unified_chat.route_question', router)
    routed = asyncio.run(dispatch_unified(service, 7, UnifiedChatRequest(message='Backtest covered calls on STK', workspace_chat=True)))
    pinned = asyncio.run(dispatch_unified(service, 7, UnifiedChatRequest(message='Backtest covered calls on STK', workspace_chat=True, pinned_scope='strategy_draft')))
    assert routed['scope'] == pinned['scope'] == 'strategy_draft'
    assert router.await_count == 1
    assert [call.args for call in service.strategy_draft.await_args_list] == [(7, 'Backtest covered calls on STK')] * 2


def test_resolve_endpoint_is_owner_scoped(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.terminal.options_platform_store import OptionsPlatformStore
    from app.terminal.routers.options_platform import options_platform_router
    from app.terminal.options_backtest_jobs import BacktestService
    from test_options_platform_api import DB
    app = FastAPI()
    app.include_router(options_platform_router)
    service = BacktestService(OptionsPlatformStore(DB(tmp_path / 'drafts.db')))
    app.state.options_backtest_service = service
    @app.middleware('http')
    async def owner(req, call_next):
        if req.headers.get('Owner'):
            req.state.user = {'id': int(req.headers['Owner'])}
        return await call_next(req)
    saved = service.history.save(7, make_dataset())
    client = TestClient(app)
    draft = dict(kind='covered_call', underlying_id='STK', dataset_id=saved['id'])
    assert client.post('/api/options-platform/strategy-drafts/resolve', json=draft).status_code == 401
    assert client.post('/api/options-platform/strategy-drafts/resolve', json=draft, headers={'Owner': '8'}).status_code == 404
    response = client.post('/api/options-platform/strategy-drafts/resolve', json=draft, headers={'Owner': '7'})
    assert response.status_code == 200
    body = response.json()
    assert body['read_only'] is True and len(body['resolution']['entries']) == 3
    started = client.post('/api/options-platform/backtests', json=body['resolution']['request'], headers={'Owner': '7'})
    assert started.status_code == 200 and started.json()['status'] == 'queued'
    assert client.post('/api/options-platform/strategy-drafts/resolve', json={**draft, 'strike': 1}, headers={'Owner': '7'}).status_code == 422


# Outputs below are what the live neodesk-qwen:16k model actually returned for these questions.
def test_numbers_the_user_never_wrote_are_dropped_not_labelled_as_stated():
    from app.terminal.strategy_draft_agent import DraftIntent, intent_to_draft
    message = 'Backtest 2% OTM covered calls on RELIANCE over the last 3 years'
    intent = DraftIntent(kind='covered_call', underlying_id='RELIANCE', call_otm_percent=2.0, start_date='2023-12-12', lots=1,
                         initial_capital_inr=1000000.0, opening_fee_inr=500.0, expiry_fee_inr=0.0, slippage_per_unit=0.02)
    draft, dropped = intent_to_draft(intent, DATASET, message)
    assert draft.call_otm_percent == Decimal('2.0') and draft.start_date == date(2023, 12, 12)
    assert draft.initial_capital_inr is None and draft.opening_fee_inr == 0 and draft.slippage_per_unit == 0
    assert draft.cost_source != 'stated by the user in chat'
    assert set(dropped) == {'initial_capital_inr', 'opening_fee_inr', 'slippage_per_unit'}


def test_stated_numbers_are_kept_including_indian_units():
    from app.terminal.strategy_draft_agent import DraftIntent, intent_to_draft
    message = 'collar on TCS, sell 5% OTM call, buy 3% OTM put, 2 lots, 20 rupees brokerage, capital 5 lakh'
    intent = DraftIntent(kind='collar', underlying_id='TCS', call_otm_percent=5, put_otm_percent=3, lots=2, opening_fee_inr=20,
                         initial_capital_inr=500000)
    draft, dropped = intent_to_draft(intent, DATASET, message)
    assert dropped == [] and draft.lots == 2 and draft.put_otm_percent == Decimal('3')
    assert draft.opening_fee_inr == Decimal('20') and draft.initial_capital_inr == Decimal('500000')
    assert draft.cost_source == 'stated by the user in chat'


def test_dropped_values_are_reported_on_the_card(monkeypatch):
    from app.terminal import strategy_draft_agent as agent
    intent = agent.DraftIntent(kind='covered_call', underlying_id='STK', call_otm_percent=2, opening_fee_inr=500.0, lots=1)
    monkeypatch.setattr(agent, 'extract_intent', AsyncMock(return_value=intent))
    result = asyncio.run(agent.draft_from_message(None, history_with(make_dataset()), 7, 'Backtest 2% OTM covered calls on STK'))
    assert result['resolution']['assumptions'][0].startswith('Ignored values you did not write (entry fee)')
    assert result['draft']['opening_fee_inr'] == '0'


def test_invented_dates_are_dropped_and_lots_capital_come_from_the_users_words():
    from app.terminal.strategy_draft_agent import DraftIntent, intent_to_draft
    # Live model output: it invented a start date and missed "3 lots" and "2 lakh capital".
    message = 'collar on HDFCBANK, call 4% otm, put 6% otm, 3 lots, 2 lakh capital, slippage 0.05'
    intent = DraftIntent(kind='collar', underlying_id='HDFCBANK', call_otm_percent=4, put_otm_percent=6, start_date='2025-12-12',
                         lots=1, slippage_per_unit=0.05)
    draft, dropped = intent_to_draft(intent, DATASET, message)
    assert draft.start_date is None and dropped == ['start_date']
    assert draft.lots == 3 and draft.initial_capital_inr == Decimal('200000')
    relative, _ = intent_to_draft(DraftIntent(kind='covered_call', underlying_id='X', start_date='2023-12-12'), DATASET, 'covered calls on X over the last 3 years')
    assert relative.start_date == date(2023, 12, 12)
    explicit, _ = intent_to_draft(DraftIntent(kind='covered_call', underlying_id='X', start_date='2023-01-01'), DATASET, 'covered calls on X from 2023')
    assert explicit.start_date == date(2023, 1, 1)


def archive_rows():
    """Daily closes for one stock and its calls over two monthly expiries, as the NSE archive stores them."""
    d = date.fromisoformat
    days = [d('2026-01-01'), d('2026-01-02'), d('2026-01-05'), d('2026-01-29'), d('2026-02-02'), d('2026-02-03'), d('2026-02-26')]
    spot = {days[0]: 100, days[1]: 101, days[2]: 102, days[3]: 104, days[4]: 104, days[5]: 105, days[6]: 103}
    stocks = [(day, Decimal(spot[day])) for day in days]
    calls = []
    for expiry, trade_days in ((d('2026-01-29'), days[:4]), (d('2026-02-26'), days[4:])):
        for strike in (95, 100, 102, 105, 110):
            for day in trade_days:
                calls.append((day, expiry, Decimal(strike), Decimal(max(spot[day] - strike, 0) + 2), 10))
    return stocks, calls, {d('2026-01-29'): Decimal(104), d('2026-02-26'): Decimal(103)}


def archive_puts():
    """Put closes alongside archive_rows(): intrinsic value plus 1."""
    stocks, calls, _ = archive_rows()
    spot = dict(stocks)
    return [(day, expiry, strike, Decimal(max(strike - spot[day], 0) + 1), lot) for day, expiry, strike, _close, lot in calls]


class FakeArchive:
    def __init__(self, adjustments=(), lot_day=None, puts=False):
        self.adjustments, self.lot_day, self.puts = list(adjustments), lot_day, puts
    def has_puts(self):
        return self.puts
    def symbols(self):
        return ['STK']
    def adjustment_days(self, symbol):
        return self.adjustments
    def first_lot_day(self, symbol):
        return self.lot_day
    def dataset(self, symbol, start=None, end=None):
        from app.terminal.nse_archive_history import build_dataset
        if symbol != 'STK':
            return None
        stocks, calls, settle = archive_rows()
        keep = lambda day: (start is None or day >= start) and (end is None or day <= end)
        puts = [p for p in archive_puts() if keep(p[0])] if self.puts else []
        return build_dataset(symbol, [s for s in stocks if keep(s[0])], [c for c in calls if keep(c[0])], settle, puts=puts)


def test_archive_dataset_runs_a_low_confidence_covered_call():
    from app.terminal.strategy_drafts import resolve_any
    resolution, dataset = resolve_any(dict(kind='covered_call', underlying_id='STK', source='nse_archive', call_otm_percent='2'),
                                      owner=7, history=None, archive=FakeArchive())
    assert resolution['issues'] == [] and [e['call_strike'] for e in resolution['entries']] == ['102', '105']
    assert resolution['request']['fill_policy'] == 'assume_unlimited_depth' and resolution['schedule_hash']
    assert resolution['assumptions'][0].startswith('NSE daily archive')
    report = run_backtest(dataset, BacktestRequest.model_validate(resolution['request']))
    assert report['confidence'] == 'low' and [t['status'] for t in report['trades']] == ['filled', 'filled']


def test_archive_defaults_start_after_a_split():
    from app.terminal.strategy_drafts import resolve_any
    resolution, _ = resolve_any(dict(kind='covered_call', underlying_id='STK', source='nse_archive'), owner=7, history=None,
                                archive=FakeArchive(adjustments=[date(2026, 2, 2)], lot_day=date(2026, 1, 1)))
    assert resolution['effective_draft']['start_date'] == '2026-02-02'
    assert [e['expiry'] for e in resolution['entries']] == ['2026-02-26']
    assert any('after the last split/bonus' in note for note in resolution['assumptions'])
    explicit, _ = resolve_any(dict(kind='covered_call', underlying_id='STK', source='nse_archive', start_date='2026-01-01'), owner=7,
                              history=None, archive=FakeArchive(adjustments=[date(2026, 2, 2)]))
    assert any(note.startswith('Warning: a split/bonus on 2026-02-02') for note in explicit['assumptions'])


def test_archive_collars_need_loaded_puts_and_then_run():
    from app.terminal.strategy_drafts import resolve_any
    draft = dict(kind='collar', underlying_id='STK', source='nse_archive', call_otm_percent='2', put_otm_percent='5')
    missing, dataset = resolve_any(draft, owner=7, history=None, archive=FakeArchive())
    assert dataset is None and [i['code'] for i in missing['issues']] == ['puts_not_loaded']
    resolution, dataset = resolve_any(draft, owner=7, history=None, archive=FakeArchive(puts=True))
    assert resolution['issues'] == []
    assert [(e['call_strike'], e['put_strike']) for e in resolution['entries']] == [('102', '95'), ('105', '100')]
    report = run_backtest(dataset, BacktestRequest.model_validate(resolution['request']))
    assert [t['status'] for t in report['trades']] == ['filled', 'filled']


def test_chat_falls_back_to_the_archive_when_nothing_is_imported(monkeypatch):
    from app.terminal import strategy_draft_agent as agent
    extract = AsyncMock(return_value=agent.DraftIntent(kind='covered_call', underlying_id='stk', call_otm_percent=2))
    monkeypatch.setattr(agent, 'extract_intent', extract)
    history = Mock(); history.list.return_value = []
    result = asyncio.run(agent.draft_from_message(None, history, 7, 'Backtest 2% OTM covered calls on STK', archive=FakeArchive()))
    assert extract.await_args.args[2] == ['STK']
    assert result['draft']['source'] == 'nse_archive' and result['draft']['underlying_id'] == 'STK'
    assert len(result['resolution']['entries']) == 2


def test_run_endpoint_rechecks_the_schedule_and_saves_a_trimmed_snapshot(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.terminal.options_platform_store import OptionsPlatformStore
    from app.terminal.routers.options_platform import options_platform_router
    from app.terminal.options_backtest_jobs import BacktestService
    from test_options_platform_api import DB
    app = FastAPI(); app.include_router(options_platform_router)
    service = BacktestService(OptionsPlatformStore(DB(tmp_path / 'run.db')))
    app.state.options_backtest_service = service
    app.state.nse_archive = FakeArchive()
    @app.middleware('http')
    async def owner(req, call_next):
        if req.headers.get('Owner'):
            req.state.user = {'id': int(req.headers['Owner'])}
        return await call_next(req)
    client = TestClient(app)
    draft = dict(kind='covered_call', underlying_id='STK', source='nse_archive', call_otm_percent='2')
    preview = client.post('/api/options-platform/strategy-drafts/resolve', json=draft, headers={'Owner': '7'}).json()
    stale = client.post('/api/options-platform/strategy-drafts/run', json={'draft': draft, 'schedule_hash': '0' * 64}, headers={'Owner': '7'})
    assert stale.status_code == 409
    started = client.post('/api/options-platform/strategy-drafts/run', json={'draft': preview['draft'], 'schedule_hash': preview['resolution']['schedule_hash']}, headers={'Owner': '7'})
    assert started.status_code == 200 and started.json()['status'] == 'queued'
    saved = service.history.list(7)
    assert len(saved) == 1 and saved[0]['declaration']['dataset_status'] == 'nse_daily_archive'
    snapshot = service.history.load(7, saved[0]['id'])
    assert {r['contract_id'] for r in snapshot['rows']} == {'STK', 'STK:2026-01-29:C102', 'STK:2026-02-26:C105'}
    while service.get(7, started.json()['id'])['status'] not in ('completed', 'failed'):
        service.tick_sync()
    assert service.get(7, started.json()['id'])['status'] == 'completed'
    del app.state.nse_archive
    assert client.post('/api/options-platform/strategy-drafts/resolve', json=draft, headers={'Owner': '7'}).status_code == 503


def test_top_up_reuses_held_shares_and_only_buys_back_what_was_called_away():
    from app.terminal.options_backtest import run_backtest
    dataset = make_dataset()
    resolution = resolve_draft(dataset, StrategyDraft(kind='covered_call', underlying_id='STK'), dataset_id='00000000-0000-0000-0000-000000000001')
    request = resolution['request']
    assert request['stock_policy'] == 'top_up'
    qty = request['entries'][0]['quantity']

    def stock_buys(report):
        return [int(t['legs'][0]['quantity']) for t in report['trades'] if t['legs'] and t['legs'][0]['contract_id'] == 'STK']

    rolling = run_backtest(dataset, request)
    each = run_backtest(dataset, {**request, 'stock_policy': 'buy_each_cycle', 'initial_capital': str(int(float(request['initial_capital'])) * 3)})
    called = {r['contract_id'] for r in rolling['cash_ledger'] if r['kind'] == 'physical_delivery'}
    # Rolling: first cycle buys a full position; later cycles buy only after a call-away.
    assert stock_buys(rolling)[0] == qty and len(stock_buys(rolling)) == 1 + len([c for c in called if c != request['entries'][-1]['call_contract_id']])
    assert max(int(float(p['inventory'].get('STK', '0'))) for p in rolling['equity_curve']) <= qty
    # Buying every cycle keeps unassigned shares, so holdings pile up beyond one position.
    assert len(stock_buys(each)) == len(request['entries'])
    assert max(int(float(p['inventory'].get('STK', '0'))) for p in each['equity_curve']) > qty or not set(called) ^ {e['call_contract_id'] for e in request['entries']}
    assert 'bought once and reused' in ' '.join(resolution['assumptions'])


def test_top_up_is_only_for_hypothetical_purchases():
    from app.terminal.options_history_contracts import BacktestRequest
    dataset = make_dataset()
    request = resolve_draft(dataset, StrategyDraft(kind='covered_call', underlying_id='STK'), dataset_id='00000000-0000-0000-0000-000000000001')['request']
    with pytest.raises(ValidationError):
        BacktestRequest.model_validate({**request, 'mode': 'owned', 'initial_inventory': [{'contract_id': 'STK', 'quantity': 100, 'acquisition_cost_per_unit': '900'}]})


def test_bull_call_spread_buys_the_lower_call_sells_the_higher_and_settles_the_spread():
    from app.terminal.options_backtest import run_backtest
    dataset = make_dataset()
    draft = StrategyDraft(kind='bull_call_spread', underlying_id='STK', long_call_otm_percent=0, call_otm_percent=5)
    resolution = resolve_draft(dataset, draft, dataset_id='00000000-0000-0000-0000-000000000001')
    assert resolution['issues'] == [] and resolution['request']['stock_policy'] == 'buy_each_cycle'
    assert [(e['long_call_strike'], e['call_strike'], e['net_debit']) for e in resolution['entries']] == [('100', '105', '1'), ('105', '110', '1'), ('105', '110', '6')]
    report = run_backtest(dataset, resolution['request'])
    assert [a['expiry_total_profit'] for a in report['attribution']] == ['40', '-10', '-30']
    assert report['net_profit'] == '0' and not any(r['kind'] == 'physical_delivery' for r in report['cash_ledger'])
    assert all(v == '0' for p in report['equity_curve'][-1:] for v in p['inventory'].values())
    assert 'bull call spread' in draft_summary(draft, resolution)


def test_spread_rules_are_validated():
    with pytest.raises(ValidationError):
        StrategyDraft(kind='bull_call_spread', underlying_id='STK', call_otm_percent=5)
    with pytest.raises(ValidationError):
        StrategyDraft(kind='bull_call_spread', underlying_id='STK', long_call_otm_percent=5, call_otm_percent=5)
    with pytest.raises(ValidationError):
        StrategyDraft(kind='covered_call', underlying_id='STK', long_call_otm_percent=1)
    assert StrategyDraft(kind='bull_call_spread', underlying_id='STK', source='nse_archive', long_call_otm_percent=0, call_otm_percent=5)


def test_saved_archive_run_snapshots_are_not_offered_as_draft_datasets():
    from types import SimpleNamespace
    snapshot = make_dataset()
    snapshot['declaration'] = {**snapshot['declaration'], 'dataset_status': 'nse_daily_archive'}
    history = SimpleNamespace(list=lambda owner, limit, offset: [{'id': 'snap', 'status': 'validated', 'dataset_status': 'nse_daily_archive'},
                                                                 {'id': 'real', 'status': 'validated'}],
                              load=lambda owner, id: snapshot if id == 'snap' else make_dataset())
    assert [c['dataset_id'] for c in draft_catalogue(history, 7)] == ['real']


def test_archive_short_put_is_cash_secured_and_settles_by_hand():
    from app.terminal.strategy_drafts import resolve_any
    draft = dict(kind='short_put', underlying_id='STK', source='nse_archive', put_otm_percent='2')
    resolution, dataset = resolve_any(draft, owner=7, history=None, archive=FakeArchive(puts=True))
    assert resolution['issues'] == []
    assert all('call_contract_id' not in e for e in resolution['entries'])
    strikes = [e['put_strike'] for e in resolution['entries']]
    assert strikes == ['100', '102']
    # Cash-secured: the largest strike x quantity (102 x 10), rounded up to the next ₹1,000.
    assert resolution['request']['initial_capital'] == '2000'
    report = run_backtest(dataset, BacktestRequest.model_validate(resolution['request']))
    assert [t['status'] for t in report['trades']] == ['filled', 'filled']
    # Puts sell at intrinsic + 1 = 1 (out of the money at the fill); both expire worthless (settle 104 > 100, 103 > 102).
    assert [a['status'] for a in report['attribution']] == ['expired_worthless', 'expired_worthless']
    assert [Decimal(a['realised_profit']) for a in report['attribution']] == [Decimal(10), Decimal(10)]

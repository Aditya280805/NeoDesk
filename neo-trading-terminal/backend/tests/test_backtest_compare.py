"""Compare two finished backtests: owner-scoped, deterministic, never picks a winner."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.terminal.backtest_compare import compare_backtests, run_metrics
from app.terminal.options_backtest_jobs import BacktestService
from app.terminal.options_platform_store import OptionsPlatformStore
from app.terminal.routers.options_platform import options_platform_router
from test_options_platform_api import DB
from test_strategy_drafts import make_dataset


def app_with(tmp_path):
    app = FastAPI()
    app.include_router(options_platform_router)
    service = BacktestService(OptionsPlatformStore(DB(tmp_path / 'compare.db')))
    app.state.options_backtest_service = service

    @app.middleware('http')
    async def owner(req, call_next):
        if req.headers.get('Owner'):
            req.state.user = {'id': int(req.headers['Owner'])}
        return await call_next(req)
    return app, service


def finish(service, owner, job_id):
    for _ in range(2000):
        job = service.get(owner, job_id)
        if job['status'] in ('completed', 'failed', 'cancelled'):
            return job
        service.tick_sync()
    raise AssertionError('backtest did not finish')


def run_draft(client, service, dataset_id, otm):
    draft = dict(kind='covered_call', underlying_id='STK', dataset_id=str(dataset_id), call_otm_percent=otm)
    preview = client.post('/api/options-platform/strategy-drafts/resolve', json=draft, headers={'Owner': '7'}).json()
    started = client.post('/api/options-platform/strategy-drafts/run', json={'draft': preview['draft'], 'schedule_hash': preview['resolution']['schedule_hash']},
                          headers={'Owner': '7'})
    assert started.status_code == 200, started.text
    assert started.json()['draft']['call_otm_percent'] == str(otm), 'the reviewed draft is kept with the job'
    return finish(service, 7, started.json()['id'])


def test_two_draft_runs_compare_side_by_side_with_their_rule_difference(tmp_path):
    app, service = app_with(tmp_path)
    client = TestClient(app)
    saved = service.history.save(7, make_dataset())
    a = run_draft(client, service, saved['id'], 2)
    b = run_draft(client, service, saved['id'], 5)
    assert a['status'] == b['status'] == 'completed'

    url = f"/api/options-platform/backtests/compare?a={a['id']}&b={b['id']}"
    assert client.get(url).status_code == 401
    assert client.get(url, headers={'Owner': '8'}).status_code == 404
    body = client.get(url, headers={'Owner': '7'}).json()
    assert body['read_only'] is True
    assert [d['field'] for d in body['input_differences']] == ['call_otm_percent']
    assert body['a']['metrics']['cycles'] == body['b']['metrics']['cycles'] == 3
    assert body['drivers'][0].startswith('Premium, call-aways, cycles and fees came out the same')
    text = ' '.join(body['drivers'] + body['warnings'] + body['limitations']).lower()
    for verdict in ('better', 'best', 'recommend', 'should use', 'winner'):
        assert verdict not in text.replace('does not say which strategy to use', '')
    same = client.get(f"/api/options-platform/backtests/compare?a={a['id']}&b={a['id']}", headers={'Owner': '7'})
    assert same.status_code == 422


def test_unfinished_runs_are_refused_and_metrics_come_from_the_ledger():
    report = dict(cash_ledger=[
        dict(kind='fill', contract_id='C1', amount='-1000'), dict(kind='fill', contract_id='CALL1', amount='120'),
        dict(kind='physical_delivery', contract_id='CALL1', amount='1100'), dict(kind='fill', contract_id='CALL2', amount='80'),
    ], attribution=[dict(expiry_total_profit='220'), dict(expiry_total_profit='-15')], net_profit='205', total_fees='0',
        performance_status='complete', confidence='low', dataset_hash='h')
    job = dict(id='x', status='completed', report=report,
               request=dict(initial_capital='10000', entries=[dict(call_contract_id='CALL1'), dict(call_contract_id='CALL2')]))
    m = run_metrics(job)
    assert (m['premium_collected'], m['called_away'], m['cycles'], m['positive_cycles'], m['win_rate_percent']) == ('200', 1, 2, 1, '50')
    assert m['return_on_capital_percent'] == '2.05'
    try:
        compare_backtests(job, dict(job, id='y', status='running', report=None))
    except ValueError:
        pass
    else:
        raise AssertionError('an unfinished run must be refused')

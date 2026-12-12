import csv
from datetime import date, datetime, timedelta
from io import BytesIO, StringIO
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from app.brokers.base_broker import BrokerError
from app.terminal.nse_eod_options import IST, NseEodOptions, archive_name, closing_snapshot
from app.terminal.options_snapshot import OptionsContext, SnapshotService


def archive_bytes(session, expiry, *, trade_day=None):
    csv_file = StringIO()
    fields = ['BizDt', 'TradDt', 'TckrSymb', 'FinInstrmTp', 'XpryDt', 'FininstrmActlXpryDt',
              'OptnTp', 'StrkPric', 'ClsPric', 'OpnIntrst', 'TtlTradgVol', 'NewBrdLotQty']
    writer = csv.DictWriter(csv_file, fields)
    writer.writeheader()
    for side, close, oi in [('CE', '123.25', '5000'), ('PE', '150', '7500')]:
        writer.writerow(dict(BizDt=session.isoformat(), TradDt=(trade_day or session).isoformat(),
                             TckrSymb='NIFTY', FinInstrmTp='IDO', XpryDt=expiry.isoformat(),
                             OptnTp=side, StrkPric='25000', ClsPric=close,
                             OpnIntrst=oi, TtlTradgVol='30', NewBrdLotQty='50'))
    payload = BytesIO()
    with ZipFile(payload, 'w') as zipped:
        zipped.writestr(archive_name(session), csv_file.getvalue())
    return payload.getvalue()


def test_archive_keeps_closing_prices_separate_from_quotes():
    session = date(2026, 12, 3)
    expiry = date(2026, 12, 8)
    payload = archive_bytes(session, expiry)
    snapshot = closing_snapshot(payload, session, OptionsContext(expiry='08Dec2026'))
    assert snapshot['source'] == 'nse_eod'
    assert snapshot['session_date'] == '2026-12-03'
    assert snapshot['expiry'] == '2026-12-08'
    assert snapshot['exchange_timestamp'] is None
    assert snapshot['rows'][0]['ltp'] is None
    assert snapshot['rows'][0]['close_price'] == 123.25
    assert snapshot['summary']['call_open_interest'] == 100
    assert snapshot['summary']['put_open_interest'] == 150
    assert snapshot['summary']['put_call_ratio'] == 1.5
    assert closing_snapshot(payload, session, OptionsContext(expiry='15Dec2026')) is None
    with pytest.raises(ValueError, match='date mismatch'):
        closing_snapshot(archive_bytes(session, expiry, trade_day=expiry), session, OptionsContext())


def test_broker_failure_uses_dated_archive_only_for_nse(tmp_path, monkeypatch):
    session = datetime.now(IST).date() - timedelta(days=1)
    expiry = session + timedelta(days=5)
    (tmp_path / (archive_name(session) + '.zip')).write_bytes(archive_bytes(session, expiry))
    external = Mock(side_effect=AssertionError('Configured archive folder must stay offline'))
    monkeypatch.setattr('app.terminal.nse_eod_options.httpx.stream', external)
    market = Mock()
    market.call.side_effect = BrokerError('Kotak unavailable')
    service = SnapshotService(market, eod_archive=NseEodOptions(tmp_path))

    snapshot = service.fetch(8, OptionsContext())
    assert snapshot['session_date'] == session.isoformat()
    assert snapshot['source_provenance'] == 'operator_supplied_archive'
    assert snapshot['source_url'] is None
    assert market.call.call_args.kwargs['user_id'] == 8
    with pytest.raises(BrokerError, match='Kotak unavailable'):
        service.fetch(8, OptionsContext(exchange='bse_fo'))
    with pytest.raises(BrokerError, match='Kotak unavailable'):
        service.fetch(8, OptionsContext(underlying='RELIANCE'))
    external.assert_not_called()


def test_invalid_broker_metadata_cannot_trigger_fallback():
    archive = Mock()
    market = Mock()
    market.call.return_value = {'common_data': {'unlSymbol': 'WRONG'}}
    with pytest.raises(BrokerError):
        SnapshotService(market, eod_archive=archive).fetch(1, OptionsContext())
    archive.snapshot.assert_not_called()


def test_existing_mcp_chain_tool_serves_archive_evidence(tmp_path):
    import asyncio
    from app.terminal.options_mcp import OptionsMCP

    session = datetime.now(IST).date()
    (tmp_path / (archive_name(session) + '.zip')).write_bytes(archive_bytes(session, session + timedelta(days=5)))
    market = Mock()
    market.call.side_effect = BrokerError('Kotak unavailable')
    runtime = OptionsMCP(SnapshotService(market, eod_archive=NseEodOptions(tmp_path)), port=0)

    async def read_chain():
        async with runtime.lifespan():
            async with runtime.connection(42, OptionsContext(), 'archive-test') as connection:
                assert list(connection.tools.functions) == ['get_option_snapshot']
                evidence = await connection.snapshot()
                assert evidence['source'] == 'nse_eod'
                assert evidence['session_date'] == session.isoformat()
                assert evidence['rows'][0]['close_price'] == 123.25

    asyncio.run(read_chain())
    assert market.call.call_args.kwargs['user_id'] == 42

"""Pre-trade what-if risk: add proposed legs to a copy of the live snapshot and re-run the same risk checks.

Pure and read-only. The proposed rows are marked as proposals; nothing is sent to the broker.
What is modelled, and what is not:
- concentration: a proposed stock buy/sell changes that underlying's holding value (only when the
  existing holdings carry verified underlying keys; otherwise the check stays cannot_assess).
- expiry: proposed option/future legs are added as open positions with their expiry.
- margin: not modelled. The broker's margin for the proposed legs is unknown, so the after value is
  the current one and the comparison says so.
- loss: unchanged; a proposed trade has no realised P&L today.
A separate informational exposure summary (capital needed, premium, share of holdings value) is
computed from the snapshot's own market values and is not a policy check.
"""
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .portfolio_risk import evaluate_portfolio_risk

PROPOSED_BASIS = 'proposed_trade'
ORDER = {'pass': 0, 'cannot_assess': 1, 'breach': 2}


class ProposedLeg(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: Literal['stock', 'call', 'put', 'future']
    side: Literal['BUY', 'SELL']
    symbol: str = Field(min_length=1, max_length=40, pattern=r'^[A-Za-z0-9&_.-]+$')
    quantity: int = Field(ge=1, le=10_000_000)
    price: Decimal | None = Field(default=None, ge=0, le=Decimal('1e9'), max_digits=20, decimal_places=4)
    expiry: date | None = None
    strike: Decimal | None = Field(default=None, gt=0, le=Decimal('1e9'), max_digits=20, decimal_places=4)

    @model_validator(mode='after')
    def shape(self):
        if self.kind == 'stock' and (self.expiry or self.strike):
            raise ValueError('A stock leg has no expiry or strike')
        if self.kind in ('call', 'put') and (self.expiry is None or self.strike is None):
            raise ValueError('Option legs need an expiry and a strike')
        if self.kind == 'future' and self.expiry is None:
            raise ValueError('A future needs an expiry')
        return self


class WhatIfRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    legs: list[ProposedLeg] = Field(min_length=1, max_length=8)
    label: str | None = Field(default=None, max_length=80)


def _matches(row, symbol):
    return (row.symbol or '').upper() == symbol or (row.underlying_key or '').upper().endswith(':' + symbol)


def apply_legs(snapshot, legs):
    """Return (what_if_snapshot, notes). Raises ValueError for a sell larger than the holding."""
    data = snapshot.model_copy(deep=True)
    notes = []
    holdings = data.sections.get('holdings')
    positions = data.sections.get('positions')
    for n, leg in enumerate(legs):
        symbol = leg.symbol.upper()
        if leg.kind == 'stock':
            if holdings is None:
                notes.append('Holdings are unavailable, so the stock leg could not be added.')
                continue
            rows = [r for r in holdings.rows if _matches(r, symbol)]
            price = leg.price if leg.price is not None else next((r.last_price for r in rows if r.last_price is not None), None)
            if price is None:
                raise ValueError(f'Give a price for the {symbol} stock leg; there is no current price for it in your holdings.')
            change = Decimal(leg.quantity) * (1 if leg.side == 'BUY' else -1)
            held = sum((Decimal(r.quantity or 0) for r in rows), Decimal(0))
            if held + change < 0:
                raise ValueError(f'You hold {held} {symbol}; the proposal sells {leg.quantity}.')
            if rows:
                row = rows[0]
                row.quantity = Decimal(row.quantity or 0) + change
                if row.market_value is not None:
                    row.market_value = Decimal(row.market_value) + change * Decimal(price)
            elif leg.side == 'BUY':
                template = dict(row_id=f'proposed:{n}:{symbol}', symbol=symbol, exchange='NSE', contract_type='EQUITY', currency='INR',
                                quantity=change, market_value=change * Decimal(price), last_price=price)
                keyed = [r for r in holdings.rows if r.underlying_key]
                if keyed:  # mirror the existing key style so the concentration check can group it
                    prefix = keyed[0].underlying_key.rsplit(':', 1)[0]
                    template.update(identity_verified=True, identity_status='verified', identity_basis=PROPOSED_BASIS,
                                    underlying_key=f'{prefix}:{symbol}', underlying_identity_basis=PROPOSED_BASIS,
                                    inventory_coverage='disjoint', inventory_coverage_basis=PROPOSED_BASIS)
                holdings.rows.append(_row(template))
        else:
            if positions is None:
                notes.append('Positions are unavailable, so option/future legs could not be added.')
                continue
            kind = {'call': 'CE', 'put': 'PE', 'future': 'FUT'}[leg.kind]
            positions.rows.append(_row(dict(
                row_id=f'proposed:{n}:{symbol}:{leg.expiry}:{kind}{leg.strike or ""}', symbol=symbol, exchange='NFO', contract_type=kind,
                expiry=leg.expiry, strike=leg.strike, currency='INR', quantity=Decimal(leg.quantity) * (1 if leg.side == 'BUY' else -1),
                identity_verified=True, identity_status='verified', identity_basis=PROPOSED_BASIS, side=leg.side)))
    return data, notes


def _row(values):
    from .portfolio_contracts import PortfolioRow
    return PortfolioRow(**values)


def _finding_map(report):
    return {f.code: f for f in report.findings}


def compare(before, after):
    """Per-check comparison. 'change' is one of new_breach, resolved, worse, better, unchanged, not_modelled."""
    a, b = _finding_map(before), _finding_map(after)
    out = []
    for code in ('concentration', 'expiry', 'margin', 'loss'):
        x, y = a[code], b[code]
        if code == 'margin':
            change = 'not_modelled'
        elif x.outcome != 'breach' and y.outcome == 'breach':
            change = 'new_breach'
        elif x.outcome == 'breach' and y.outcome != 'breach':
            change = 'resolved'
        elif ORDER[y.outcome] != ORDER[x.outcome]:
            change = 'worse' if ORDER[y.outcome] > ORDER[x.outcome] else 'better'
        elif x.measured is not None and y.measured is not None and Decimal(y.measured) != Decimal(x.measured):
            change = 'worse' if Decimal(y.measured) > Decimal(x.measured) else 'better'
        elif set(y.affected_row_ids) - set(x.affected_row_ids):
            change = 'worse'
        else:
            change = 'unchanged'
        out.append(dict(code=code, change=change, enabled=y.enabled, limit=y.limit, unit=y.unit,
                        before=dict(outcome=x.outcome, measured=x.measured, reason_codes=x.reason_codes),
                        after=dict(outcome=y.outcome, measured=y.measured, reason_codes=y.reason_codes),
                        proposed_rows=[r for r in y.affected_row_ids if r.startswith('proposed:')]))
    return out


def exposure(snapshot, legs):
    """Informational only: cash needed and the symbol's share of holdings value, from snapshot market values."""
    holdings = snapshot.sections.get('holdings')
    values = [r for r in (holdings.rows if holdings else []) if r.market_value is not None]
    total = sum((Decimal(r.market_value) for r in values), Decimal(0))
    stock_cash = premium = Decimal(0)
    symbols, missing = {}, []
    for leg in legs:
        sign = 1 if leg.side == 'BUY' else -1
        if leg.price is None:
            if leg.kind != 'stock':
                missing.append(f'{leg.symbol.upper()} {leg.kind}')
            continue
        amount = Decimal(leg.quantity) * leg.price
        if leg.kind == 'stock':
            stock_cash += sign * amount
            symbols[leg.symbol.upper()] = symbols.get(leg.symbol.upper(), Decimal(0)) + sign * amount
        elif leg.kind in ('call', 'put'):
            premium -= sign * amount  # selling receives premium
    shares = []
    for symbol, delta in symbols.items():
        held = sum((Decimal(r.market_value) for r in values if _matches(r, symbol)), Decimal(0))
        new_total = total + delta
        shares.append(dict(symbol=symbol, before_percent=str(round(held / total * 100, 2)) if total > 0 else None,
                           after_percent=str(round((held + delta) / new_total * 100, 2)) if new_total > 0 else None,
                           before_value=str(held), after_value=str(held + delta)))
    money = lambda v: format(v.quantize(Decimal('0.01')), 'f').removesuffix('.00')
    return dict(stock_cash=money(stock_cash), option_premium=money(premium), net_cash=money(stock_cash - premium),
                holdings_value=money(total), symbol_shares=shares,
                missing_prices=missing, basis='snapshot market values; informational, not a policy check')


LABELS = {'concentration': 'Concentration', 'expiry': 'Expiry window', 'margin': 'Margin use', 'loss': 'Daily loss'}


def summary(changes, info, notes):
    lines = []
    new = [c for c in changes if c['change'] == 'new_breach']
    worse = [c for c in changes if c['change'] == 'worse']
    lines.append(f'**{len(new)} new breach(es)**' + (': ' + ', '.join(LABELS[c['code']] for c in new) if new else '') + '.' +
                 (f' Worse but not breached: {", ".join(LABELS[c["code"]] for c in worse)}.' if worse else ''))
    for c in changes:
        if c['code'] == 'margin':
            lines.append('- Margin use: **not modelled**; the broker margin for these legs is unknown. Check the order screen before trading.')
        elif c['after']['outcome'] == 'cannot_assess' and c['before']['outcome'] == 'cannot_assess':
            reason = (c['after']['reason_codes'] or ['unavailable'])[0].replace('_', ' ')
            lines.append(f'- {LABELS[c["code"]]}: cannot assess before or after ({reason}).')
        else:
            lines.append(f'- {LABELS[c["code"]]}: {c["before"]["outcome"]} → {c["after"]["outcome"]}' +
                         (f' ({c["before"]["measured"]} → {c["after"]["measured"]} {c["unit"]})' if c['before']['measured'] and c['after']['measured'] else ''))
    lines.append(f'- Cash for stock: ₹{info["stock_cash"]}; option premium received: ₹{info["option_premium"]}.')
    for s in info['symbol_shares']:
        if s['before_percent'] is not None and s['after_percent'] is not None:
            lines.append(f'- {s["symbol"]} share of holdings value: {s["before_percent"]}% → {s["after_percent"]}% (informational).')
    lines += [f'- {n}' for n in notes]
    lines.append('This is a hypothetical check on a copy of your portfolio. No order was placed.')
    return '\n'.join(lines)


def what_if(snapshot, policy, legs, as_of):
    legs = [ProposedLeg.model_validate(l) for l in legs]
    proposed, notes = apply_legs(snapshot, legs)
    before = evaluate_portfolio_risk(snapshot, policy, as_of)
    after = evaluate_portfolio_risk(proposed, policy, as_of)
    changes = compare(before, after)
    info = exposure(snapshot, legs)
    return dict(read_only=True, evidence_id=str(snapshot.evidence_id), before_report_id=str(before.report_id), after_report_id=str(after.report_id),
                policy_revision=before.policy_revision, legs=[l.model_dump(mode='json') for l in legs], changes=changes, exposure=info,
                notes=notes, answer=summary(changes, info, notes))

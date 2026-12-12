"""Read-only covered-share accounting for one account at a time."""
import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.terminal.fno_read_service import FnoReadService


def position_market(db):
    now = datetime.now(UTC)
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        metadata = FnoReadService.metadata(db, now)
        rows = db.execute("""
            SELECT i.*, q.payload, q.order_at
            FROM fno.instruments i LEFT JOIN fno.quotes_latest q ON q.instrument_id=i.id
            WHERE i.active AND (i.kind='EQUITY' OR i.instrument_type='OPTSTK' AND i.option_type='CE')
            """).fetchall()
    return {(row["segment"], row["token"]): row for row in rows}, metadata


def paper_inventory(store, owner, catalogue):
    """Read paper positions as recorded. Futures are segregated by the paper engine."""
    with store.connect() as db:
        rows = db.execute("""
            SELECT p.instrument_id, p.quantity, p.cost, i.payload FROM positions p
            LEFT JOIN instruments i ON i.id=p.instrument_id
            WHERE p.user_id=? AND p.quantity<>0
            """, (owner,)).fetchall()
    holdings, calls, issues = [], [], []
    for instrument_id, quantity, cost, payload in rows:
        if not payload:
            issues.append("unresolved_paper_instrument")
            continue
        instrument = json.loads(payload)
        contract = catalogue.get((instrument.get("exchange"), str(instrument.get("token"))))
        if not contract or contract["symbol"] != instrument.get("symbol"):
            if instrument.get("kind") == "OPTION" and quantity < 0:
                issues.append("unresolved_short_call")
            continue
        if contract["kind"] == "EQUITY" and quantity > 0:
            holdings.append((contract["underlying"], quantity, quantity))
        if contract.get("option_type") == "CE" and quantity < 0:
            if str(contract["expiry"]) != str(instrument.get("expiry")):
                issues.append("unresolved_short_call")
                continue
            entry = Decimal(abs(cost)) / abs(quantity) / 100 if cost is not None else None
            calls.append((contract, abs(quantity), entry, instrument_id))
    return holdings, calls, issues, datetime.now(UTC), True, True


def broker_inventory(snapshot, catalogue):
    holdings, calls, issues = [], [], []
    sections = snapshot.sections
    holdings_section, positions_section = sections.get("holdings"), sections.get("positions")
    holdings_complete = holdings_section is not None and holdings_section.state == "available"
    positions_complete = positions_section is not None and positions_section.state == "available"
    if holdings_section:
        matches = []
        for row in holdings_section.rows:
            if row.exchange != "nse_cm":
                continue
            contract = catalogue.get((row.exchange, row.token))
            if not contract:
                continue
            valid = (row.symbol in (contract["symbol"], contract["underlying"])
                     and row.identity_status not in {"invalid", "ambiguous"}
                     and row.currency == "INR" and row.quantity is not None and row.available_quantity is not None
                     and row.available_quantity == row.available_quantity.to_integral_value()
                     and 0 <= row.available_quantity <= row.quantity and row.inventory_coverage != "ambiguous")
            matches.append((contract["underlying"], row, valid))
        counts = Counter(symbol for symbol, _, _ in matches)
        for symbol, row, valid in matches:
            if not valid or (counts[symbol] > 1 and
                             (row.inventory_coverage != "disjoint" or not row.inventory_coverage_basis)):
                holdings_complete = False
                issues.append("ambiguous_or_unavailable_holdings")
                break
            holdings.append((symbol, row.quantity, row.available_quantity))
    if positions_section:
        seen = set()
        for row in positions_section.rows:
            if row.exchange != "nse_fo" or row.quantity is not None and row.quantity >= 0:
                continue
            contract = catalogue.get((row.exchange, row.token))
            if not contract or contract.get("option_type") != "CE":
                # An unresolved derivative may consume the shares. Only exclude an identifiable put/future.
                kind = (row.contract_type or "").upper()
                if contract is None and kind not in {"PE", "FUTURE", "FUTSTK", "FUTIDX"} and not (
                    (row.symbol or "").endswith(("PE", "FUT"))
                ):
                    issues.append("unresolved_short_call")
                continue
            key = (row.token, row.product)
            if (key in seen or row.quantity is None or row.symbol != contract["symbol"]
                    or row.identity_status in {"ambiguous", "invalid"} or row.currency != "INR"
                    or row.expiry is not None and row.expiry != contract["expiry"]):
                issues.append("unresolved_short_call")
                continue
            seen.add(key)
            calls.append((contract, abs(row.quantity), row.average_price, row.row_id))
    timestamps = [section.provider_timestamp or section.retrieval_finished_at or snapshot.source_observed_at
                  for section in (holdings_section, positions_section) if section]
    return holdings, calls, issues, min(timestamps, default=snapshot.source_observed_at), holdings_complete, positions_complete


def reconcile_positions(account, inventory, market, now):
    holdings, calls, issues, observed_at, holdings_complete, positions_complete = inventory
    total, held = Counter(), Counter()
    for symbol, quantity, available in holdings:
        total[symbol] += Decimal(available)
        held[symbol] += Decimal(quantity)
    committed, uncovered = Counter(), Counter()
    result = []
    age = timedelta(seconds=market["freshness_seconds"])
    portfolio_fresh = observed_at is not None and timedelta() <= now - observed_at <= age
    coverage_known = holdings_complete and positions_complete and portfolio_fresh and not issues
    invalid_lots = {contract["underlying"] for contract, quantity, _, _ in calls
                    if not contract["lot_size"] or quantity % contract["lot_size"]}
    for contract, quantity, entry, reference in sorted(calls, key=lambda item: (
        item[0]["expiry"], item[0]["id"], item[3]
    )):
        quantity = Decimal(quantity)
        symbol, lot = contract["underlying"], contract["lot_size"]
        lot_valid = lot is not None and lot > 0 and quantity % lot == 0
        covered = None
        if coverage_known and lot_valid and symbol not in invalid_lots:
            covered = min(quantity, max(Decimal(0), total[symbol] - committed[symbol]))
            committed[symbol] += covered
            uncovered[symbol] += quantity - covered
        stamp, payload = contract["order_at"], contract["payload"] or {}
        ask = payload.get("ask")
        buyback = None
        if (ask is not None and stamp is not None and timedelta() <= now - stamp <= age
                and market["state"] in {"live", "partial"}):
            ask = Decimal(ask)
            bid = Decimal(payload.get("bid") or 0)
            if ask.is_finite() and bid.is_finite() and ask >= bid and ask > 0:
                buyback = ask * quantity
        result.append(dict(reference=reference, underlying=symbol, contract=contract["symbol"],
                           expiry=contract["expiry"], lot_size=lot, short_units=str(quantity),
                           short_lots=str(quantity/lot) if lot_valid else None,
                           covered_units=str(covered) if covered is not None else None,
                           uncovered_units=str(quantity-covered) if covered is not None else None,
                           entry_premium_per_unit=str(entry) if entry is not None else None,
                           estimated_buyback=str(buyback) if buyback is not None else None,
                           quote_at=stamp, coverage="known" if covered is not None else "unknown"))
    eligible_lots = market.get("nearest_lots", {})
    holdings_rows = []
    for symbol in sorted(set(total) | {row["underlying"] for row in result}):
        known = coverage_known and all(row["coverage"] == "known"
                                      for row in result if row["underlying"] == symbol)
        free = max(Decimal(0), total[symbol] - committed[symbol]) if known else None
        lot = eligible_lots.get(symbol)
        holdings_rows.append(dict(underlying=symbol, held_shares=str(held[symbol]) if holdings_complete else None,
                                  deliverable_shares=str(total[symbol]) if holdings_complete else None,
                                  committed_shares=str(committed[symbol]) if known else None,
                                  free_shares=str(free) if free is not None else None,
                                  uncovered_shares=str(uncovered[symbol]) if known else None,
                                  next_expiry_lot_size=lot,
                                  additional_lots=int(free // lot) if free is not None and lot else None))
    return dict(account=account, portfolio_observed_at=observed_at,
                portfolio_state="unavailable" if observed_at is None else "fresh" if portfolio_fresh else "stale",
                market=market, holdings=holdings_rows, positions=result,
                issues=sorted(set(issues) | ({"unverified_short_call_lot"} if invalid_lots else set())),
                coverage_known=coverage_known and not invalid_lots)


def nearest_lots(catalogue, now):
    from app.terminal.catalogue import IST
    current_date = now.astimezone(IST).date()
    expiries = {}
    for contract in catalogue.values():
        symbol, expiry, lot = contract["underlying"], contract.get("expiry"), contract.get("lot_size")
        if contract.get("option_type") != "CE" or not lot or expiry is None or expiry <= current_date:
            continue
        if symbol not in expiries or expiry < expiries[symbol][0]:
            expiries[symbol] = (expiry, {lot})
        elif expiry == expiries[symbol][0]:
            expiries[symbol][1].add(lot)
    return {symbol: lots.pop() for symbol, (_, lots) in expiries.items() if len(lots) == 1}


def ranking_holdings(report):
    """Limit private inputs to the fields used for ranking."""
    if not report["coverage_known"]:
        return None
    return {row["underlying"]: {key: row[key] for key in ("held_shares", "free_shares", "additional_lots")}
            for row in report["holdings"]}

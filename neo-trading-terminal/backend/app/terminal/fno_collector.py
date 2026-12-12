"""Independent, read-only NSE F&O market-data worker."""
import argparse
import asyncio
import getpass
import json
import logging
import os
from collections import Counter
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from time import monotonic
from urllib.parse import urlparse

import httpx
import psycopg
import pyotp
import structlog
from neo_api_client import NeoAPI
from neo_api_client.exceptions import ApiException
from neo_api_client.websocket.feed import SFeedScrip, WsToken
from neo_api_client.websocket.feed.exceptions import AuthenticationError

from app.terminal.catalogue import IST
from app.terminal.fno_ban import fetch_ban_report, load_ban_report, save_ban_report
from app.terminal.fno_store import COLLECTOR_LOCK, connect, health, prune_history, sample_history, save_catalogue, save_quotes
from app.terminal.fno_universe import catalogue, stream_plan
from app.terminal.market import parse_master

log = logging.getLogger(__name__)
FRESHNESS = timedelta(seconds=120)
MASTER_LIMIT = 100_000_000
DEFAULT_HISTORY_RETENTION_DAYS = 7


class SessionCalendar:
    def __init__(self, overrides):
        self.overrides = {
            day: [(time.fromisoformat(start), time.fromisoformat(end)) for start, end in windows]
            for day, windows in overrides.items()
        }

    def windows(self, local):
        regular = [(time(9, 15), time(15, 30))] if local.weekday() < 5 else []
        return self.overrides.get(local.date().isoformat(), regular)

    def is_open(self, now):
        local = now.astimezone(IST)
        return any(start <= local.time() < end for start, end in self.windows(local))

    def should_prepare(self, now):
        local = now.astimezone(IST)
        return any(datetime.combine(local.date(), start, IST) - timedelta(minutes=30)
                   <= local < datetime.combine(local.date(), end, IST)
                   for start, end in self.windows(local))


def number(value, *, positive=False):
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        return None
    if not result.is_finite() or result < 0 or (positive and result == 0):
        return None
    return result


def quote_payload(ltp, volume, oi, depth):
    result = {}
    for key, value in (("ltp", ltp), ("volume", volume), ("open_interest", oi)):
        parsed = number(value, positive=key == "ltp")
        if parsed is not None:
            result[key] = str(parsed)
    for side, key, best in (("buy", "bid", max), ("sell", "ask", min)):
        levels = depth.get(side)
        if not isinstance(levels, list):
            continue
        parsed = [(number(level.get("price"), positive=True), number(level.get("quantity")))
                  for level in levels if isinstance(level, dict)]
        valid = [(p, q) for p, q in parsed if p is not None]
        if valid:
            price, quantity = best(valid, key=lambda level: level[0])
            result[key] = str(price)
            if quantity is not None:
                result[f"{key}_quantity"] = str(quantity)
    return result


def rest_payload(row):
    depth = row.get("depth")
    return quote_payload(row.get("ltp"), row.get("last_volume"), row.get("open_int"),
                         depth if isinstance(depth, dict) else {})


def rest_batch(rows, due, now):
    return sorted((r for r in rows if due.get(r["id"], 0) <= now),
                  key=lambda r: (due.get(r["id"], 0), r["id"]))[:50]


def stream_timestamp(value, now):
    try:
        stamp = datetime.fromtimestamp(value, UTC)
    except (ValueError, TypeError, OSError, OverflowError):
        return None
    return stamp if stamp.year >= 2000 and stamp <= now + timedelta(seconds=5) else None


def read_master(client, segment):
    url = client.scrip_master(exchange_segment=segment)
    if not isinstance(url, str):
        raise ValueError("master unavailable")
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "lapi.kotaksecurities.com" or parsed.port not in (None, 443):
        raise ValueError("unexpected master host")
    with httpx.stream("GET", url, timeout=30, follow_redirects=False) as response:
        response.raise_for_status()
        content = bytearray()
        for chunk in response.iter_bytes():
            content.extend(chunk)
            if len(content) > MASTER_LIMIT:
                raise ValueError("master size limit")
    return parse_master(content.decode("utf-8-sig"), segment)


def rest_quotes(client, batch, quantity_unit=None):
    # Request start bounds the observation when the API supplies no verified book timestamp.
    started = datetime.now(UTC)
    rows = client.quotes(
        instrument_tokens=[dict(exchange_segment=r["segment"], instrument_token=r["token"]) for r in batch],
        quote_type="all",
    )
    if not isinstance(rows, list):
        status = rows.get("StatusCode", rows.get("status_code", rows.get("code"))) if isinstance(rows, dict) else None
        raise ApiException(status=status, reason="quote request failed")
    received = datetime.now(UTC)
    ids = {(r["segment"], r["token"]): r["id"] for r in batch}
    quotes = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        identifier = ids.get((row.get("exchange"), str(row.get("exchange_token"))))
        payload = rest_payload(row)
        if quantity_unit and payload.keys() & {"bid_quantity", "ask_quantity"}:
            payload["depth_quantity_unit"] = quantity_unit
        if identifier and payload.keys() & {"ltp", "bid", "ask"}:
            quotes[identifier] = dict(instrument_id=identifier, source="rest", observed_at=None,
                                      received_at=received, order_at=started, payload=payload)
    return list(quotes.values())


def current_quotes(db):
    return {r["instrument_id"]: r for r in db.execute("""
        SELECT q.* FROM fno.quotes_latest q JOIN fno.instruments i ON i.id=q.instrument_id WHERE i.active
        """)}


def fresh(quote, now, max_age=FRESHNESS):
    return bool(quote and now - (quote["observed_at"] or quote["order_at"]) <= max_age)


def report(rows, selected, quotes, now, max_age=FRESHNESS):
    cash = {r["underlying"]: quotes.get(r["id"]) for r in rows if r["kind"] == "EQUITY"}
    coverage = {"universe": Counter(), "priority": Counter()}
    ages = []
    for row in rows:
        quote = quotes.get(row["id"])
        if quote:
            ages.append(round((now - (quote["observed_at"] or quote["order_at"])).total_seconds(), 1))
        side = row["option_type"]
        if side not in {"CE", "PE"} or row["underlying"] not in cash:
            continue
        stock = cash[row["underlying"]]
        spot = number(stock["payload"].get("ltp"), positive=True) if stock else None
        for scope, counts in coverage.items():
            if scope == "priority" and row["id"] not in selected:
                continue
            if spot is None or not fresh(stock, now, max_age):
                counts["calls_with_unknown_spot" if side == "CE" else "puts_with_unknown_spot"] += 1
            elif (side == "CE" and row["strike"] >= spot) or (side == "PE" and row["strike"] <= spot):
                counts["eligible_calls" if side == "CE" else "eligible_puts"] += 1
                if fresh(quote, now, max_age):
                    bid = number(quote["payload"].get("bid"), positive=True)
                    ask = number(quote["payload"].get("ask"), positive=True)
                    if bid is not None and ask is not None and ask >= bid:
                        counts["fresh_two_sided" if side == "CE" else "fresh_two_sided_puts"] += 1
    ages.sort()
    last = max((q["received_at"] for q in quotes.values()), default=None)
    return dict(contracts=len(rows), equities=len(cash), stream_allocated=len(selected),
                coverage=coverage, observed_contracts=len(ages),
                quote_age_p50_seconds=ages[len(ages)//2] if ages else None,
                quote_age_p95_seconds=ages[(len(ages)-1)*95//100] if ages else None,
                last_quote_received_at=last.isoformat() if last else None)


class ServiceLogin:
    def __init__(self, mobile, ucc, secret, mpin):
        if not mobile.strip() or not ucc.strip() or not secret.strip() or len(mpin) != 6 or not mpin.isascii() or not mpin.isdigit():
            raise ValueError("Incomplete collector login settings")
        self.mobile, self.ucc, self.mpin = mobile, ucc, mpin
        self.totp = pyotp.TOTP(secret)
        self.totp.now()
        self.session_date = None
        self.retry_at = 0

    def invalidate(self):
        self.session_date = None

    def ensure(self, sdk, today):
        if self.session_date == today:
            return
        if monotonic() < self.retry_at:
            raise AuthenticationError("Collector login is waiting to retry")
        self.retry_at = monotonic() + 60
        try:
            validate_login(sdk.totp_login(mobile_number=self.mobile, ucc=self.ucc,
                                           totp=self.totp.now()), "View")
            validate_login(sdk.totp_validate(mpin=self.mpin), "Trade")
        except Exception:
            self.retry_at = monotonic() + 300
            raise AuthenticationError("Collector session could not be renewed") from None
        self.session_date = today


class Collector:
    def __init__(self, db, sdk, calendar, entitlement, rest_interval, max_age=FRESHNESS, *,
                 ranking_dsn=None, rest_quantity_unit=None, stream_quantity_unit=None, service_login=None,
                 history_retention_days=DEFAULT_HISTORY_RETENTION_DAYS):
        self.db, self.sdk, self.calendar = db, sdk, calendar
        self.entitlement, self.rest_interval = entitlement, rest_interval
        self.max_age = max_age
        self.ranking_dsn = ranking_dsn
        self.rest_quantity_unit = rest_quantity_unit
        self.stream_quantity_unit = stream_quantity_unit
        self.service_login = service_login
        self.feed = None
        self.consumer = None
        self.selected, self.pending, self.due = {}, {}, {}
        self.stream_disconnected = False
        self.counters = Counter()
        self.rest_error = None
        self.stream_error = None
        self.sweep_seen = set()
        self.sweep_start = monotonic()
        self.last_sweep_seconds = None
        self.history_retention_days = history_retention_days
        self.next_history_cleanup = 0

    def maintain_history(self, now):
        tick = monotonic()
        if not self.history_retention_days or tick < self.next_history_cleanup:
            return
        self.next_history_cleanup = tick + 60
        try:
            deleted = prune_history(self.db, now - timedelta(days=self.history_retention_days))
            self.counters["history_samples_pruned"] += deleted
        except psycopg.Error as exc:
            self.counters["history_cleanup_failures"] += 1
            log.warning("Quote history cleanup failed (%s).", type(exc).__name__)

    def on_message(self, message):
        if not isinstance(message, SFeedScrip):
            return
        identifier = self.selected.get((message.exchange_segment, message.instrument_token))
        if identifier is None:
            return
        received = datetime.now(UTC)
        observed = stream_timestamp(message.last_update_time, received)
        if observed is None:
            return
        payload = quote_payload(message.last_traded_price, message.volume_traded_today,
                                message.open_interest, {"buy": [x.model_dump() for x in message.buy],
                                                       "sell": [x.model_dump() for x in message.sell]})
        if self.stream_quantity_unit and payload.keys() & {"bid_quantity", "ask_quantity"}:
            payload["depth_quantity_unit"] = self.stream_quantity_unit
        if payload.keys() & {"ltp", "bid", "ask"}:
            order_at = observed
            old = self.pending.get(identifier)
            if old is None or order_at >= old["order_at"]:
                self.pending[identifier] = dict(instrument_id=identifier, source="stream", observed_at=observed,
                                                received_at=received, order_at=order_at, payload=payload)

    def on_disconnect(self):
        if not self.stream_disconnected:
            self.counters["disconnects"] += 1
        self.stream_disconnected = True

    async def consume(self, feed):
        try:
            async for message in feed:
                self.on_message(message)
        except Exception:
            self.on_disconnect()
        else:
            self.on_disconnect()

    async def close_feed(self):
        if self.consumer is not None:
            self.consumer.cancel()
            await asyncio.gather(self.consumer, return_exceptions=True)
            self.consumer = None
        feed, self.feed = self.feed, None
        if feed is not None:
            feed.on_disconnect = None
            await feed.close()
        self.selected.clear()

    async def rebalance(self, target):
        if not self.entitlement or not target:
            return
        if self.stream_disconnected:
            await self.close_feed()
        if self.feed is None:
            if self.service_login:
                await asyncio.to_thread(self.service_login.ensure, self.sdk, datetime.now(IST).date())
            self.feed = self.sdk.create_websocket(max_reconnect_attempts=0, max_connect_retries=0)
            self.feed.on_disconnect = self.on_disconnect
            await self.feed.connect()
            self.consumer = asyncio.create_task(self.consume(self.feed))
            self.stream_disconnected = False
            self.counters["stream_connections"] += 1
        keys = {(r["segment"], r["token"]): r["id"] for r in target}
        for method, pairs in ((self.feed.unsubscribe_depth, self.selected.keys() - keys.keys()),
                              (self.feed.subscribe_depth, keys.keys() - self.selected.keys())):
            pairs = sorted(pairs)
            for start in range(0, len(pairs), 200):
                batch = pairs[start:start+200]
                await method([WsToken(*pair) for pair in batch])
                if method == self.feed.subscribe_depth:
                    if any(f"{segment}|{token}" not in self.feed.trading_symbols for segment, token in batch):
                        raise ValueError("stream subscription not acknowledged")
                    self.selected.update({pair: keys[pair] for pair in batch})
                    await self.feed.snapshot([WsToken(*pair) for pair in batch], intent="depth")
        self.selected = keys

    async def refresh_ban(self, local):
        try:
            if load_ban_report(self.db, local.date()) is None:
                report = await asyncio.to_thread(fetch_ban_report, local.date())
                save_ban_report(self.db, report)
        except Exception as exc:
            log.warning("NSE ban report unavailable (%s).", type(exc).__name__)

    async def collect_session(self, rows):
        ranking_task = None
        self.due.clear()
        self.pending.clear()
        self.sweep_seen.clear()
        self.sweep_start = monotonic()
        next_rebalance = next_rest = next_report = 0
        rest_failures = 0
        universe = {r["id"] for r in rows}
        target = []
        try:
            while self.calendar.is_open(datetime.now(UTC)):
                tick = monotonic()
                now = datetime.now(UTC)
                save_quotes(self.db, list(self.pending.values()))
                self.pending.clear()
                if tick >= next_rebalance:
                    saved = current_quotes(self.db)
                    spots = {r["underlying"]: number(saved[r["id"]]["payload"].get("ltp"), positive=True)
                             for r in rows if r["kind"] == "EQUITY" and fresh(saved.get(r["id"]), now, self.max_age)}
                    target, _ = stream_plan(rows, spots, self.entitlement)
                    try:
                        await self.rebalance(target)
                        self.stream_error = None
                    except AuthenticationError:
                        if self.service_login:
                            self.service_login.invalidate()
                        self.stream_error = "stream_authentication"
                        await self.close_feed()
                    except Exception:
                        self.stream_error = "stream_unavailable"
                        await self.close_feed()
                    next_rebalance = monotonic() + 60
                if tick >= next_rest:
                    active = set(self.selected.values()) if not self.stream_disconnected else set()
                    # Missing/stale stream entries are REST-eligible until a new observation arrives.
                    recent = self.db.execute("""
                        SELECT instrument_id FROM fno.quotes_latest
                        WHERE instrument_id = ANY(%s) AND order_at >= %s
                          AND source = 'stream' AND payload ? 'ltp'
                          AND (payload ? 'bid' AND payload ? 'ask' OR instrument_id IN (
                              SELECT id FROM fno.instruments WHERE kind = 'EQUITY' AND active
                          ))
                        """, (list(active), now - self.max_age)) if active else ()
                    fresh_stream_ids = {r["instrument_id"] for r in recent}
                    eligible = [r for r in rows if r["id"] not in fresh_stream_ids]
                    self.sweep_seen.intersection_update(r["id"] for r in eligible)
                    batch = rest_batch(eligible, self.due, tick)
                    if batch:
                        try:
                            quotes = await asyncio.to_thread(rest_quotes, self.sdk, batch, self.rest_quantity_unit)
                            save_quotes(self.db, quotes)
                            rest_failures = 0
                            self.rest_error = None if quotes else "rest_empty_batch"
                            self.counters.update(rest_batches=1, rest_quotes=len(quotes))
                            self.sweep_seen.update(r["id"] for r in batch)
                            if len(self.sweep_seen) == len(eligible):
                                self.last_sweep_seconds = round(monotonic() - self.sweep_start, 1)
                                self.sweep_seen.clear()
                                self.sweep_start = monotonic()
                        except ApiException as exc:
                            rest_failures += 1
                            status = str(exc.status)
                            self.rest_error = "rest_authentication" if status in {"401", "403"} else "rest_unavailable"
                            self.counters["throttles" if status == "429" else "rest_failures"] += 1
                        except (OSError, ValueError, httpx.HTTPError):
                            rest_failures += 1
                            self.rest_error = "rest_unavailable"
                            self.counters["rest_failures"] += 1
                        for row in batch:
                            self.due[row["id"]] = monotonic() + self.rest_interval
                    next_rest = monotonic() + min(120, self.rest_interval * 2**min(rest_failures, 7))
                if tick >= next_report:
                    sample_history(self.db, now)
                    self.maintain_history(now)
                    saved = current_quotes(self.db)
                    details = report(rows, {r["id"] for r in target}, saved, now, self.max_age)
                    local_now = now.astimezone(IST)
                    windows = self.calendar.windows(local_now)
                    details.update(session_close=datetime.combine(local_now.date(), max(end for _, end in windows), IST).isoformat() if windows else None,
                                   counters=self.counters, rest_sweep_seconds=self.last_sweep_seconds,
                                   stream_budget=self.entitlement, stream_subscriptions=len(self.selected), rest_error=self.rest_error,
                                   stream_error=self.stream_error,
                                   freshness_seconds=int(self.max_age.total_seconds()),
                                   fresh_contracts=sum(fresh(saved.get(identifier), now, self.max_age)
                                                       for identifier in universe),
                                   database_bytes=self.db.execute(
                                       "SELECT pg_database_size(current_database()) AS size").fetchone()["size"])
                    state = "collecting" if details["fresh_contracts"] else "stale"
                    if self.rest_error or self.stream_error or self.stream_disconnected:
                        state = "degraded"
                    health(self.db, state, details)
                    log.info("%s", json.dumps(dict(at=now.isoformat(), state=state, **details)))
                    local = datetime.now(IST)
                    if (self.ranking_dsn and self.calendar.is_open(local)
                            and (ranking_task is None or ranking_task.done())):
                        ranking_task = asyncio.create_task(self.refresh_ban(local))
                    next_report = monotonic() + 60
                await asyncio.sleep(0.5)
        finally:
            save_quotes(self.db, list(self.pending.values()))
            sample_history(self.db, datetime.now(UTC))
            await self.close_feed()
            if ranking_task is not None:
                await ranking_task

    async def run(self, *, once=False):
        session_date, rows = None, []
        while True:
            now = datetime.now(UTC)
            self.maintain_history(now)
            local_date = now.astimezone(IST).date()
            if session_date != local_date and self.calendar.should_prepare(now):
                try:
                    cash = await asyncio.to_thread(read_master, self.sdk, "nse_cm")
                    derivatives = await asyncio.to_thread(read_master, self.sdk, "nse_fo")
                    rows = catalogue(cash, derivatives, local_date)
                    save_catalogue(self.db, rows)
                    session_date = local_date
                except (ValueError, OSError, ApiException, httpx.HTTPError):
                    health(self.db, "degraded", {"reason": "catalogue_unavailable"})
                    await asyncio.sleep(60)
                    continue
            if self.calendar.is_open(datetime.now(UTC)) and rows:
                await self.collect_session(rows)
                if once:
                    health(self.db, "market_closed", {"session_date": str(local_date)})
                    return
            else:
                health(self.db, "market_closed", {"session_date": str(local_date)})
                await asyncio.sleep(15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calendar", type=Path, required=True)
    login = parser.add_mutually_exclusive_group()
    login.add_argument("--login", action="store_true", help="Prompt securely for Kotak TOTP and MPIN")
    login.add_argument("--service-login", action="store_true", help="Use the worker's authorized Kotak credentials")
    parser.add_argument("--once", action="store_true", help="Exit at the end of the next collected session")
    parser.add_argument("--idle", action="store_true", help="Report that market collection is disabled")
    parser.add_argument("--stream-budget", type=int, default=0)
    parser.add_argument("--rest-interval", type=float, default=2)
    parser.add_argument("--freshness-seconds", type=int, default=120)
    parser.add_argument("--history-retention-days", type=int,
                        default=os.environ.get("FNO_HISTORY_RETENTION_DAYS", str(DEFAULT_HISTORY_RETENTION_DAYS)),
                        help="Keep this many days of sampled quotes (0 disables pruning)")
    parser.add_argument("--rest-depth-quantity-unit", choices=("units", "lots"),
                        default=os.environ.get("FNO_REST_DEPTH_QUANTITY_UNIT"))
    parser.add_argument("--stream-depth-quantity-unit", choices=("units", "lots"),
                        default=os.environ.get("FNO_STREAM_DEPTH_QUANTITY_UNIT"))
    args = parser.parse_args()
    if not 0 <= args.stream_budget <= 3000 or not 1 <= args.rest_interval <= 120:
        parser.error("Use a stream budget of 0–3000 and a REST interval of 1–120 seconds")
    if any(unit not in {None, "units", "lots"} for unit in
           (args.rest_depth_quantity_unit, args.stream_depth_quantity_unit)):
        parser.error("Depth quantity units must be units or lots")
    if args.freshness_seconds <= 0:
        parser.error("Freshness must be positive")
    if not 0 <= args.history_retention_days <= 3650:
        parser.error("Use a history retention window of 0–3650 days")
    if args.stream_budget and not (args.login or args.service_login):
        parser.error("Streaming requires --login or --service-login")
    calendar = SessionCalendar(json.loads(args.calendar.read_text(encoding="utf-8")))

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    # SDK diagnostics can include provider responses. Emit only collector states and counts.
    structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(logging.CRITICAL))
    dsn = os.environ["DATABASE_URL"]
    with connect(dsn) as db:
        if not db.execute("SELECT pg_try_advisory_lock(%s) AS acquired",
                          (COLLECTOR_LOCK,)).fetchone()["acquired"]:
            raise SystemExit("Another F&O collector holds the database lock")
        if args.idle:
            from time import sleep
            try:
                while True:
                    health(db, "unavailable", {"reason": "collection_disabled"})
                    sleep(30)
            except KeyboardInterrupt:
                return
        key = os.environ.get("FNO_KOTAK_CONSUMER_KEY")
        if not key:
            health(db, "unavailable", {"reason": "missing_consumer_key"})
            raise SystemExit("Set FNO_KOTAK_CONSUMER_KEY")
        service = None
        if args.service_login and args.stream_budget:
            try:
                service = ServiceLogin(os.environ["FNO_KOTAK_MOBILE"], os.environ["FNO_KOTAK_UCC"],
                                       os.environ["FNO_KOTAK_TOTP_SECRET"], os.environ["FNO_KOTAK_MPIN"])
            except Exception:
                health(db, "unavailable", {"reason": "collector_credentials_invalid"})
                raise SystemExit("Set the worker's collector authentication credentials.") from None
        sdk = NeoAPI(consumer_key=key, environment="prod", timeout=10.0)
        try:
            if args.login:
                try:
                    response = sdk.totp_login(mobile_number=os.environ["FNO_KOTAK_MOBILE"],
                                              ucc=os.environ["FNO_KOTAK_UCC"],
                                              totp=getpass.getpass("Kotak TOTP: "))
                    validate_login(response, "View")
                    validate_login(sdk.totp_validate(mpin=getpass.getpass("Kotak MPIN: ")), "Trade")
                except Exception:
                    health(db, "unavailable", {"reason": "collector_login_failed"})
                    raise SystemExit("Kotak collector login failed") from None
            collector = Collector(db, sdk, calendar, args.stream_budget, args.rest_interval,
                                  timedelta(seconds=args.freshness_seconds), ranking_dsn=dsn,
                                  rest_quantity_unit=args.rest_depth_quantity_unit,
                                  stream_quantity_unit=args.stream_depth_quantity_unit, service_login=service,
                                  history_retention_days=args.history_retention_days)
            try:
                asyncio.run(collector.run(once=args.once))
            except KeyboardInterrupt:
                health(db, "stopped", {"reason": "operator_stop"})
        finally:
            sdk.api_client.rest_client.close()


def validate_login(response, kind):
    data = response.get("data") if isinstance(response, dict) else None
    if not isinstance(data, dict) or data.get("status") != "success" or data.get("kType") != kind:
        raise ValueError("collector login rejected")


if __name__ == "__main__":
    main()

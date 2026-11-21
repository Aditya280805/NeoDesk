"""Relay committed F&O changes as a data-free WebSocket invalidation."""
import asyncio
import logging
from threading import Event

import psycopg
from psycopg import sql

from app.terminal.fno_store import REFRESH_CHANNEL, connect

log = logging.getLogger(__name__)


def listen(dsn, stop, signal):
    # The blocking driver also works with Windows' default Proactor event loop.
    while not stop.is_set():
        try:
            with connect(dsn) as listener:
                listener.execute(sql.SQL("LISTEN {}").format(sql.Identifier(REFRESH_CHANNEL)))
                # Reconcile commits missed while the listener was down.
                signal()
                while not stop.is_set():
                    for _ in listener.notifies(timeout=1, stop_after=1):
                        signal()
        except psycopg.Error:
            log.warning("Stored market refresh listener disconnected; retrying.")
        stop.wait(3)


async def relay_fno_refresh(dsn, manager):
    loop = asyncio.get_running_loop()
    changed = asyncio.Event()
    stop = Event()
    worker = asyncio.create_task(asyncio.to_thread(
        listen, dsn, stop, lambda: loop.call_soon_threadsafe(changed.set)
    ))
    try:
        while True:
            await changed.wait()
            changed.clear()
            await manager.broadcast_fno_refresh()
    finally:
        stop.set()
        await worker

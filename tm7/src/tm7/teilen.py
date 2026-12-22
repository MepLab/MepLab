"""Nimmt Links an, die auf dem Handy über „Teilen > Home Assistant“ kommen."""

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable

import aiohttp

from .quelle import finde_link

_LOG = logging.getLogger("tm7")
PAUSE = 30


async def horche(
    session: aiohttp.ClientSession, annehmen: Callable[[str], Awaitable[object]]
) -> None:
    """Läuft, solange die App läuft, und verbindet sich nach Abbrüchen neu."""
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return
    url = os.environ.get("HA_WS_URL", "http://supervisor/core/websocket")
    gemeldet = False
    while True:
        try:
            async with session.ws_connect(
                url, heartbeat=30, timeout=aiohttp.ClientWSTimeout(ws_close=10)
            ) as ws:
                await ws.receive_json(timeout=20)
                await ws.send_json({"type": "auth", "access_token": token})
                if (await ws.receive_json(timeout=20)).get("type") != "auth_ok":
                    _LOG.warning("Home Assistant lehnt die Anmeldung ab, Teilen geht nicht.")
                    return
                await ws.send_json(
                    {"id": 1, "type": "subscribe_events", "event_type": "mobile_app.share"}
                )
                _LOG.info("Geteilte Links werden angenommen.")
                gemeldet = False
                async for nachricht in ws:
                    if nachricht.type is not aiohttp.WSMsgType.TEXT:
                        continue
                    inhalt = nachricht.json()
                    if inhalt.get("type") != "event":
                        continue
                    daten = inhalt["event"]["data"]
                    link = finde_link(f"{daten.get('url') or ''} {daten.get('text') or ''}")
                    if link:
                        await annehmen(link)
        except (aiohttp.ClientError, TimeoutError, ValueError, TypeError) as e:
            if not gemeldet:
                _LOG.warning("Verbindung zu Home Assistant unterbrochen: %s", e)
                gemeldet = True
        await asyncio.sleep(PAUSE)

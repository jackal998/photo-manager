"""Starts the web server, and ends it in order.

uvicorn waits without a limit for every connection when it ends: for good when a page was left in the
middle of loading, and on Windows when a browser reset one. Its own limit cancels whatever is still
running, also an Execute that is deleting files. So a request that changes something is let to finish
first, and the limit is for what only reads.
"""
from __future__ import annotations

import asyncio
import sys
from typing import Any

from loguru import logger
import uvicorn

from app.web.security import SAFE_METHODS

HOST = "127.0.0.1"
# Shorter than launcher.py waits for the end, so that a running scan is still told to stop.
_WAIT_FOR_READERS_S = 2


class Server(uvicorn.Server):
    def __init__(self, config: uvicorn.Config) -> None:
        super().__init__(config)
        self._changing: set[object] = set()

    def run(self, sockets: Any = None) -> None:
        # Not the loop that Windows has by default: when a browser is gone before it is let in, that one stops listening for good.
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            runner.run(self.serve(sockets=sockets))

    async def startup(self, sockets: Any = None) -> None:
        self.config.loaded_app = self._watched(self.config.loaded_app)
        await super().startup(sockets=sockets)

    async def shutdown(self, sockets: Any = None) -> None:
        # At once, so that an app that is opened meanwhile gets the port, and does not take this one for its own.
        for listening in self.servers:
            listening.close()
        if self._changing:
            logger.info("The app closes as soon as the files that it is working on are done")
        while self._changing:
            await asyncio.sleep(0.05)
        await super().shutdown(sockets=sockets)

    def _watched(self, app: Any) -> Any:
        """Keeps the requests that change something, until their answer begins: a page may never read it to the end."""
        async def watched(scope: Any, receive: Any, send: Any) -> None:
            if scope["type"] != "http" or scope["method"] in SAFE_METHODS:
                return await app(scope, receive, send)
            at_work, is_answered = object(), False
            self._changing.add(at_work)

            async def received() -> Any:
                # Nothing is at work while the page still sends, and a page that is gone never ends that.
                self._changing.discard(at_work)
                message = await receive()
                if not is_answered:
                    self._changing.add(at_work)
                return message

            async def sent(message: Any) -> None:
                nonlocal is_answered
                is_answered = True
                self._changing.discard(at_work)
                await send(message)
            try:
                await app(scope, received, sent)
            finally:
                self._changing.discard(at_work)
        return watched


def server(port: int) -> Server:
    """One worker only: ``app.web.main`` keeps a lock for deletions in its process."""
    return Server(uvicorn.Config(
        "app.web.main:create_app", factory=True, host=HOST, port=port, reload=False, workers=1, log_level="info",
        timeout_graceful_shutdown=_WAIT_FOR_READERS_S,
    ))


def run(port: int) -> None:
    """Until Ctrl-C."""
    it = server(port)
    try:
        it.run()
    except KeyboardInterrupt:
        pass
    if not it.started:
        sys.exit(3)

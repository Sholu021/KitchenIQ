import asyncio
import logging

import pytest
from uvicorn.protocols.utils import ClientDisconnected

from app.core.client_disconnect import ClientDisconnectMiddleware


def test_client_disconnect_during_response_is_logged_and_suppressed(caplog):
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"health"})
        await send({"type": "http.response.body", "body": b"", "more_body": False})

    async def send(message):
        if message["type"] == "http.response.body":
            raise ClientDisconnected()

    middleware = ClientDisconnectMiddleware(app)
    scope = {"type": "http", "method": "GET", "path": "/health"}

    with caplog.at_level(logging.INFO, logger="app.core.client_disconnect"):
        asyncio.run(middleware(scope, lambda: None, send))

    assert "Client disconnected while sending response" in caplog.text
    assert "method=GET path=/health" in caplog.text


def test_unrelated_send_errors_are_not_suppressed():
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})

    async def send(message):
        raise OSError("unexpected socket failure")

    middleware = ClientDisconnectMiddleware(app)
    scope = {"type": "http", "method": "GET", "path": "/health"}

    with pytest.raises(OSError, match="unexpected socket failure"):
        asyncio.run(middleware(scope, lambda: None, send))

import logging

from uvicorn.protocols.utils import ClientDisconnected


logger = logging.getLogger(__name__)


class ClientDisconnectMiddleware:
    """Treat a client closing its connection during response delivery as expected."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        disconnected = False

        async def send_or_ignore_disconnect(message):
            nonlocal disconnected

            if disconnected:
                return

            try:
                await send(message)
            except ClientDisconnected:
                disconnected = True
                logger.info(
                    "Client disconnected while sending response: method=%s path=%s",
                    scope.get("method", "unknown"),
                    scope.get("path", "unknown"),
                )

        await self.app(scope, receive, send_or_ignore_disconnect)

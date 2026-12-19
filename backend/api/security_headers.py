"""Browser security headers for HTTP responses and HTML pages."""

import secrets

from fastapi.responses import HTMLResponse
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class NoSniffMiddleware:
    """Set the header without wrapping or buffering file response bodies."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_with_header(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Content-Type-Options"] = "nosniff"
            await send(message)

        await self.app(scope, receive, send_with_header)


# The footer checks for releases. Previews use local object URLs, including
# a PDF iframe. frame-ancestors controls who can embed Transmute itself.
SPA_RESOURCES = (
    "connect-src 'self' https://api.github.com; "
    "img-src 'self' data: blob:; media-src 'self' blob:; "
    "frame-src blob:; manifest-src 'self'; font-src 'self'"
)


def html_page(
    template: str, *, resources: str = SPA_RESOURCES, style_hashes: tuple[str, ...] = ()
) -> HTMLResponse:
    """Give explicitly marked scripts and styles a fresh nonce on every response."""
    nonce = secrets.token_urlsafe(24)
    styles = " ".join(["'self'", f"'nonce-{nonce}'", *style_hashes])
    policy = (
        "default-src 'none'; base-uri 'self'; form-action 'self'; "
        "frame-ancestors 'none'; object-src 'none'; "
        f"script-src 'self' 'nonce-{nonce}'; "
        f"style-src {styles}; {resources}"
    )
    return HTMLResponse(
        template.replace('nonce="__CSP_NONCE__"', f'nonce="{nonce}"'),
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": policy,
            "X-Frame-Options": "DENY",
        },
    )

"""Per-response style nonce shared by the security headers and the app shell.

A declared external resource picker renders its dialog in the host page and
installs its stylesheet by copying the nonce of an existing ``<style nonce>``
element. ``style-src 'self'`` blocks that stylesheet unless the response's
policy carries the same nonce, so the security headers middleware offers a
fresh nonce for the request, the app shell embeds it in an empty nonce-bearing
``<style>`` element, and only then does the middleware add ``'nonce-<value>'``
to ``style-src``. Responses that did not embed the nonce keep the policy as is.
"""

from __future__ import annotations

import re
import secrets

from starlette.requests import Request

_OFFERED_ATTR = "csp_style_nonce_offered"
_SERVED_ATTR = "csp_style_nonce_served"
_HEAD_OPEN = re.compile(rb"<head(?:\s[^>]*)?>", re.IGNORECASE)
_DOCTYPE = re.compile(rb"^\s*<!doctype[^>]*>", re.IGNORECASE)


def new_style_nonce() -> str:
    """Return a fresh nonce with 128 bits of randomness (base64url, no padding)."""
    return secrets.token_urlsafe(16)


def offer_style_nonce(request: Request, nonce: str) -> None:
    """Make ``nonce`` available to the handler of this request."""
    setattr(request.state, _OFFERED_ATTR, nonce)


def take_style_nonce(request: Request) -> str | None:
    """Return the offered nonce, recording that the response embeds it."""
    nonce = getattr(request.state, _OFFERED_ATTR, None)
    if not nonce:
        return None
    setattr(request.state, _SERVED_ATTR, nonce)
    return str(nonce)


def served_style_nonce(request: Request) -> str | None:
    """Return the nonce the response embedded, or ``None``."""
    nonce = getattr(request.state, _SERVED_ATTR, None)
    return str(nonce) if nonce else None


def embed_style_nonce(html: bytes, nonce: str) -> bytes:
    """Insert an empty ``<style nonce>`` element at the start of ``<head>``."""
    element = f'<style nonce="{nonce}"></style>'.encode("ascii")
    for pattern in (_HEAD_OPEN, _DOCTYPE):
        match = pattern.search(html)
        if match:
            return html[: match.end()] + element + html[match.end() :]
    return element + html

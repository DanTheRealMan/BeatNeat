"""Deliver one Review result to the browser without keeping a copy on disk."""

from __future__ import annotations

import secrets
from html import escape
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, HTTPServer
from socket import socket
from threading import Event, Thread
from time import monotonic
from typing import Any, Final
from urllib.parse import urlsplit

from beatneat.domain.ai_evidence import citation_exclusion
from beatneat.domain.gemini_grounding import GroundedResult

_LOOPBACK: Final = "127.0.0.1"
_CSP: Final = (
    "default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; img-src data:; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
_TAGS: Final = frozenset(
    {"style", "div", "span", "a", "svg", "g", "path", "img", "title", "defs", "clippath", "rect"}
)
_SUGGESTION_HOSTS: Final = frozenset(
    {"www.google.com", "google.com", "vertexaisearch.cloud.google.com"}
)


def _https_host(url: str) -> str:
    if any(character.isspace() or ord(character) < 32 for character in url):
        return ""
    try:
        target = urlsplit(url)
    except ValueError:
        return ""
    if target.scheme == "https" and target.username is None and "\\" not in target.netloc:
        return target.hostname or ""
    return ""


class _SuggestionCheck(HTMLParser):
    """Accept Google's inert fragment as supplied, or refuse the complete result."""

    def __init__(self) -> None:
        super().__init__()
        self.links = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _TAGS:
            raise ValueError("Google Search Suggestions contained unsupported content.")
        for name, value in attrs:
            if name.startswith("on") or name in {"srcdoc", "action", "formaction", "xlink:href"}:
                raise ValueError("Google Search Suggestions contained active content.")
            if name == "href":
                if tag != "a" or _https_host(value or "") not in _SUGGESTION_HOSTS:
                    raise ValueError("Google Search Suggestions contained an unexpected link.")
                self.links += 1
            if name == "src" and (tag != "img" or not (value or "").startswith("data:image/")):
                raise ValueError("Google Search Suggestions contained an external asset.")

    def handle_decl(self, decl: str) -> None:
        raise ValueError("Google Search Suggestions must be a page fragment.")

    def handle_endtag(self, tag: str) -> None:
        if tag not in _TAGS:
            raise ValueError("Google Search Suggestions contained unsupported content.")


def _source_link(title: str, url: str) -> str:
    reason = citation_exclusion(url)
    label = f" · not used ({escape(reason)})" if reason is not None else ""
    return f'<li><a rel="noreferrer" href="{escape(url)}">{escape(title or url)}</a>{label}</li>'


def _render(result: GroundedResult) -> bytes:
    suggestions = _SuggestionCheck()
    suggestions.feed(result.suggestions_html)
    suggestions.close()
    if not suggestions.links:
        raise ValueError("Gemini did not return Google Search Suggestions.")
    sources = "".join(_source_link(title, url) for title, url in result.sources if _https_host(url))
    return (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Gemini research</title>"
        "<style>html {color-scheme: light dark} main {max-width: 48rem; margin: 2rem auto; "
        "padding: 0 1rem; font: 1rem/1.5 system-ui} .answer {white-space: pre-wrap} "
        ".suggestions {position: sticky; top: 0; background: Canvas; padding: .5rem 0} "
        "a {overflow-wrap: anywhere}</style>"
        "<main><h1>Gemini research with Google Search</h1>"
        f'<div class="suggestions">{result.suggestions_html}</div>'
        f'<div class="answer">{escape(result.answer)}</div>'
        f"<h2>Sources</h2><ul>{sources}</ul>"
        "</main></html>"
    ).encode()


class _ResultServer(HTTPServer):
    def __init__(self, body: bytes) -> None:
        self.body: bytes | None = body
        self.token_path = "/" + secrets.token_urlsafe(32)
        self.accepted = False
        super().__init__((_LOOPBACK, 0), _ResultHandler)
        self.timeout = 0.1

    def get_request(self) -> tuple[socket, Any]:
        connection, address = super().get_request()
        self.accepted = True
        connection.settimeout(2)
        return connection, address

    def handle_error(self, request: Any, client_address: Any) -> None:
        # Browser aborts never go to a log, even with a still-valid token.
        return


class _ResultHandler(BaseHTTPRequestHandler):
    server: _ResultServer

    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:
        body = self.server.body
        self.server.body = None
        authorized = (
            body is not None
            and self.headers.get("Host") == f"{_LOOPBACK}:{self.server.server_port}"
            and self.path.isascii()
            and secrets.compare_digest(self.path, self.server.token_path)
        )
        payload = body if authorized and body is not None else b"Page unavailable."
        self.send_response(200 if authorized else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8" if authorized else "text/plain")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Pragma", "no-cache")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", _CSP)
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(payload)


class OneTimeGeminiPage:
    """A loopback listener for one browser request, with a short lifetime."""

    def __init__(self, result: GroundedResult, *, lifetime_seconds: float = 30.0) -> None:
        self._server = _ResultServer(_render(result))
        self._stop = Event()
        self._closed = Event()
        self._expires = monotonic() + lifetime_seconds
        self.url = f"http://{_LOOPBACK}:{self._server.server_port}{self._server.token_path}"
        try:
            Thread(target=self._serve, name="Gemini result page", daemon=True).start()
        except RuntimeError:
            self._server.body = None
            self._server.server_close()
            raise

    def close(self) -> None:
        self._server.body = None
        self._stop.set()

    def wait_closed(self, timeout: float) -> bool:
        return self._closed.wait(timeout)

    def _serve(self) -> None:
        try:
            while (
                not self._stop.is_set()
                and not self._server.accepted
                and monotonic() < self._expires
            ):
                self._server.handle_request()
        finally:
            self._server.body = None
            self._server.server_close()
            self._closed.set()

"""Check the socket before a local API client sends headers or a body.

Also exported verbatim in the standalone playback bridge. Standard library only.
"""

import http.client
import socket
import urllib.request
from functools import cache
from typing import Any


class UnverifiedPeer(http.client.HTTPException):
    """TCP connected to itself or did not supply a distinct peer address."""


def require_peer(sock: socket.socket) -> None:
    # A simultaneous open can succeed when the OS assigns the destination port as the
    # client's own ephemeral port. In that case the first line read would be our request.
    try:
        if sock.getsockname() == sock.getpeername():
            raise UnverifiedPeer("The background server is not listening.")
    except OSError:
        # A failed check on an open connection cannot establish that a server exited.
        raise UnverifiedPeer("Could not verify the server connection.") from None


class ServerHTTPConnection(http.client.HTTPConnection):
    def connect(self) -> None:
        super().connect()
        try:
            require_peer(self.sock)
        except UnverifiedPeer:
            self.close()
            raise


class _ServerHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(ServerHTTPConnection, req)


@cache
def _server_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_ServerHTTPHandler)


def open_server(request: str | urllib.request.Request, *, timeout: float) -> Any:
    return _server_opener().open(request, timeout=timeout)

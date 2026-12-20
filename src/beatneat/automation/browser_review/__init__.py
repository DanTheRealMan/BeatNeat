"""Review in a browser (0.8.62, T0913): Review served to a browser on this computer.

The automation API server can serve Review to a browser on the same computer, on its own
loopback port (8767 by default). It shares the server's ``AutomationService``, run registry,
writer readiness and writer lease, and it adds nothing to the server's own API but the native
launch broker.

* ``listener``: the loopback sockets (IPv4, and IPv6 where available), bound exclusively, and
  the second Uvicorn server that runs beside the API server in the same event loop.
* ``guard``: the checks every request passes before any route sees it (the exact Host of the
  socket that took it, the exact Origin, Fetch Metadata, methods, no CORS) and the headers
  every response carries (CSP, anti-framing, nosniff, no-referrer, no-store).
* ``sessions``: one-time launch codes, bootstrap nonces and browser sessions, all in memory.
* ``projection``: the Review read model the pages use (keyset pages, the shared facets).
* ``app``: the pages, their assets and the JSON routes.
* ``launcher``: how the desktop and the terminal ask the server for a launch and open it.

Apply stays in the desktop in this release. The session model already carries an ``apply``
permission that nothing grants: a later release adds it behind its own setting.
"""

from __future__ import annotations

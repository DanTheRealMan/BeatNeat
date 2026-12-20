"""Connection facts for desktop tests that simulate a compatible server."""

from __future__ import annotations


class DesktopServerStub:
    """The test server understands Review. It never makes a network request."""

    write_refusal = ""

    def review_request_blocker(self) -> str | None:
        return None

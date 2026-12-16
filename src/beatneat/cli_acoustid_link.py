"""Keep one terminal process open while AcoustID waits for browser approval."""

from __future__ import annotations

import sys
import time
import webbrowser
from typing import TYPE_CHECKING

from beatneat.providers.acoustid_link import valid_approval_address

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService


def run_acoustid_link(service: AutomationService, *, open_browser: bool) -> int:
    link_id: str | None = None
    try:
        result = service.start_acoustid_link()
        if result["status"] == "pending":
            link_id = result["link_id"]
            link = result["url"]
            if not valid_approval_address(result.get("code"), link):
                service.cancel_acoustid_link(link_id or "")
                print("AcoustID returned an invalid approval link.", file=sys.stderr)
                return 2
            print(f"Open {link}", flush=True)
            print(f"Approval code: {result['code']}", flush=True)
            if open_browser:
                try:
                    webbrowser.open(link)
                except (OSError, webbrowser.Error):
                    print("Open the link in your browser to continue.", file=sys.stderr)
            while result["status"] == "pending":
                remaining = result["seconds_left"]
                print(f"{result['message']} {remaining} seconds left.", flush=True)
                delay = min(max(0.1, result["poll_after"]), max(0.1, remaining))
                time.sleep(delay)
                result = service.poll_acoustid_link(link_id or "")
    except KeyboardInterrupt:
        if link_id is not None:
            service.cancel_acoustid_link(link_id)
        print("AcoustID linking cancelled.", file=sys.stderr)
        return 130
    except (OSError, RuntimeError, ValueError):
        print("Could not connect to AcoustID. Try again.", file=sys.stderr)
        return 2
    if result["status"] == "approved":
        print(result["message"])
        return 0
    print(result["message"], file=sys.stderr)
    return 2

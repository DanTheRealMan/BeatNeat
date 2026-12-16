"""Bounded parallel, in-order reads for planning a confirmed batch write (0.7.57).

A batch repair or unification reads each of up to 256 files several times before it writes:
the preview and the execute re-plan read each file's tags and rehearse its write
(``write_refusal``), and the write captures each file's exact identity (size and SHA-256) to bind
its manifest. On a gigabit NAS share every open costs about 9.5 ms and a cold read 10 ms a MB
(read-only measurement), so these strictly serial reads cost about 0.2 s a file in
the preview and again at execute. The audits already read in up to eight parallel lanes
(``release_id_audit`` and ``credits_audit``); the plans and the identity capture now do too.

Only reads run in parallel, each a pure function of one file; the results are consumed in the
files' order, so every decision, refusal, confirmation id and manifest is exactly what the
serial loop produced, and an error is raised for the first file (in order) that raised it.
Writes stay strictly serial.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Generator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Final

from beatneat.application import gui_yield

# The same bound the read-only audits use for their parallel reads.
PLAN_READ_WORKERS: Final = 8


class _NotRead:
    """A lane's answer for an item it did not read: ``stop()`` was true when its turn came."""


_NOT_READ: Final = _NotRead()


def ordered_reads[T, R](
    function: Callable[[T], R],
    items: Sequence[T],
    *,
    workers: int = PLAN_READ_WORKERS,
    thread_name_prefix: str = "batch-read",
    stop: Callable[[], bool] | None = None,
) -> Generator[R]:
    """Yield ``function(item)`` for each item, in order, reading up to ``workers`` at once.

    At most ``2 * workers`` items are read ahead of the consumer, so a consumer that stops early
    (a plan that has its 256 files) leaves the rest unread; reads already started finish before
    the generator closes. An item's exception is raised when its turn comes.

    0.8.61: once ``stop()`` is true no further item is started; the items already read ahead are
    still yielded, in order, and the generator ends (a paused comparison keeps them all).
    0.8.64 (T1017): the read-ahead looks at ``stop()`` before each item it starts too, as the
    serial path does: a comparison paused before its groups began (the window closed during
    its library read) started ``2 * workers`` of them.
    0.8.64 (T1017b): a lane also looks at ``stop()`` just before it reads an item it was given.
    Items submitted earlier waited for a free lane and were read after a Pause (four more groups
    on four lanes). An item a lane did not read ends the sequence: the items before it, all
    read, are yielded in order, and none after it. A later item can have been read already (a
    lane took it while the lane before it waited for the GUI); it is not yielded, so a caller
    that goes on from its first missing item reads it again.
    0.8.64 (T1017c): the one-lane loop looks at ``stop()`` after its wait for the GUI too, as
    each lane does: a Pause set during that wait still read the item.
    """

    if workers <= 1 or len(items) <= 1:
        for item in items:
            gui_yield.pause_for_gui()
            if stop is not None and stop():
                return
            yield function(item)
        return

    def paused(item: T) -> R | _NotRead:
        # 0.8.35 (part QB): each lane pauses for a busy GUI thread before each item.
        gui_yield.pause_for_gui()
        if stop is not None and stop():
            return _NOT_READ
        return function(item)

    window = 2 * workers
    with ThreadPoolExecutor(
        max_workers=min(workers, len(items)), thread_name_prefix=thread_name_prefix
    ) as pool:
        pending: deque[Future[R | _NotRead]] = deque()
        submitted = 0
        try:
            while submitted < len(items) and len(pending) < window and (stop is None or not stop()):
                pending.append(pool.submit(paused, items[submitted]))
                submitted += 1
            while pending:
                result = pending.popleft().result()
                if isinstance(result, _NotRead):
                    return  # stopped before this item: it and those after it are not read
                if submitted < len(items) and (stop is None or not stop()):
                    pending.append(pool.submit(paused, items[submitted]))
                    submitted += 1
                yield result
        finally:
            for future in pending:
                future.cancel()


__all__ = ["PLAN_READ_WORKERS", "ordered_reads"]

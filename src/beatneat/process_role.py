"""Whether this process is a multiprocessing worker, without loading the worker pool (0.8.64).

The desktop's first moments ask it before the start-up window is drawn, so it lives apart from
``application/parallel_work`` (which re-exports it).
"""

import multiprocessing


def in_multiprocessing_child() -> bool:
    """Detect a worker even while spawn is importing its main module before bootstrap."""

    return multiprocessing.parent_process() is not None or bool(
        getattr(multiprocessing.current_process(), "_inheriting", False)
    )

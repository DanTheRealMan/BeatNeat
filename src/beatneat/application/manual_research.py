"""Mark only research started explicitly for a song or selection."""

from collections.abc import Callable
from contextvars import ContextVar

_MANUAL: ContextVar[bool] = ContextVar("beatneat_manual_research", default=False)


def is_manual_research() -> bool:
    """Automatic processing and Full Auto never request optional page refreshes."""

    return _MANUAL.get()


def manual_research[**P, T](identify: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> T:
    """Run inside the worker lane, without leaking the request to the next song."""

    token = _MANUAL.set(True)
    try:
        return identify(*args, **kwargs)
    finally:
        _MANUAL.reset(token)

"""New picks on every refresh, up to a limit per viewer; then their last picks again."""
import threading
import time
from collections import OrderedDict
from collections.abc import Callable

from app.config import settings

MAX_VIEWERS = 10_000

# viewer -> {"times": [when new picks were made], "last": {params: response}}
# shortcut: kept in this process, move to Redis if the service runs more than one replica.
_viewers: OrderedDict[str, dict] = OrderedDict()
_lock = threading.Lock()


def fresh_or_last(viewer: str, params: tuple, make: Callable[[], dict]) -> dict:
    """`make()` builds a response. `cached` tells the client which kind it got."""
    now = time.monotonic()
    with _lock:
        state = _viewers.setdefault(viewer, {"times": [], "last": OrderedDict()})
        _viewers.move_to_end(viewer)
        if len(_viewers) > MAX_VIEWERS:
            _viewers.popitem(last=False)
        state["times"] = [t for t in state["times"] if now - t < settings.fresh_window_seconds]
        allowed = len(state["times"]) < settings.fresh_limit
        if allowed:
            state["times"].append(now)
        last = state["last"].get(params)
    if not allowed and last:
        return {**last, "cached": True}

    # Over the limit but nothing stored for these filters: still answer.
    response = make()
    with _lock:
        state["last"][params] = response
        state["last"].move_to_end(params)
        if len(state["last"]) > 10:
            state["last"].popitem(last=False)
    return {**response, "cached": False}

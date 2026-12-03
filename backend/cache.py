"""线程安全的内存 TTL 缓存装饰器。

用于减少对东财等限流数据源的重复请求：同样的函数+参数在 TTL 内直接返回缓存。
"""
from __future__ import annotations

import collections
import functools
import threading
import time
from typing import Any, Callable

_LOCK = threading.Lock()
_STORE: collections.OrderedDict[str, tuple[float, Any]] = collections.OrderedDict()
_MAX_ENTRIES = 2000


def _make_key(name: str, args: tuple, kwargs: dict) -> str:
    return f"{name}|{args!r}|{sorted(kwargs.items())!r}"


def _evict_if_needed(now: float, max_entries: int = _MAX_ENTRIES) -> None:
    if len(_STORE) < max_entries:
        return
    expired = [k for k, (ts, _) in _STORE.items() if now - ts >= 86400]
    for k in expired:
        _STORE.pop(k, None)
    while len(_STORE) >= max_entries:
        _STORE.popitem(last=False)


def ttl_cache(ttl: float) -> Callable:
    """带 TTL 与容量上限的缓存装饰器。ttl 单位秒。"""

    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            key = _make_key(func.__qualname__, args, kwargs)
            now = time.time()
            with _LOCK:
                hit = _STORE.get(key)
                if hit and (now - hit[0]) < ttl:
                    _STORE.move_to_end(key)
                    return hit[1]
            # 计算放在锁外，避免慢请求阻塞其它 key
            result = func(*args, **kwargs)
            with _LOCK:
                _evict_if_needed(now)
                _STORE[key] = (now, result)
                _STORE.move_to_end(key)
            return result

        return wrapper

    return decorator


def clear_cache() -> None:
    with _LOCK:
        _STORE.clear()

"""轻量级内存滑动窗口频控器（线程安全）。"""
from __future__ import annotations

import threading
import time

_LOCK = threading.Lock()
_BUCKETS: dict[str, list[float]] = {}


def rate_limited(key: str, limit: int, window_ms: int) -> bool:
    """超过窗口期内允许的最大次数则返回 True，否则记录一次并返回 False。"""
    now = time.monotonic() * 1000.0
    cutoff = now - max(1, window_ms)
    with _LOCK:
        hits = [ts for ts in _BUCKETS.get(key, []) if ts > cutoff]
        if len(hits) >= limit:
            _BUCKETS[key] = hits
            return True
        hits.append(now)
        _BUCKETS[key] = hits
        if len(_BUCKETS) > 5000:
            # 定期清理已过期桶，避免长期运行内存增长
            expired = [k for k, v in _BUCKETS.items() if not v or v[-1] <= cutoff]
            for k in expired:
                _BUCKETS.pop(k, None)
        return False


def clear_rate_limits() -> None:
    """清空所有频控计数（测试用）。"""
    with _LOCK:
        _BUCKETS.clear()

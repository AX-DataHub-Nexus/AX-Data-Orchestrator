"""Per-workspace rate limits shared by every API process, in Valkey (ADR-0006: rate limits only, loss tolerated;
ADR-0007: keys under t:{tenant_id}:).

Fixed windows: INCR plus EXPIRE NX on t:{tid}:rl:{name}:{window number}. If Valkey is unreachable the limit falls back
to a per-process window (the pre-Valkey behaviour) instead of failing every call; money limits do not rely on this
(the monthly AI quota is enforced in Postgres).
"""
import ipaddress
import logging
import os
import threading
import time
from collections import defaultdict, deque
from functools import cache

import redis

log = logging.getLogger("udcp.ratelimit")
_local: dict[str, deque] = defaultdict(deque)
_lock = threading.Lock()


@cache
def _client() -> redis.Redis:
    return redis.Redis(host=os.environ.get("VALKEY_HOST", "127.0.0.1"), port=int(os.environ.get("VALKEY_PORT", "6379")),
                       password=os.environ.get("VALKEY_PASSWORD") or None, socket_timeout=0.5,
                       socket_connect_timeout=0.5)


def _take_local(key: str, limit: int, window: float) -> bool:
    now = time.monotonic()
    with _lock:
        q = _local[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True


def take(tenant_id, name: str, limit: int, window: int) -> bool:
    """True if one more call fits in this window for this workspace."""
    key = f"t:{tenant_id}:rl:{name}:{int(time.time() // window)}"
    try:
        n, _ = _client().pipeline().incr(key).expire(key, window, nx=True).execute()
        return n <= limit
    except redis.RedisError as e:
        log.warning("rate limit store unavailable (%s); using the per-process window", type(e).__name__)
        return _take_local(f"{tenant_id}:{name}", limit, window)


def net(host: str) -> str:
    """The rate-limit identity of a client address: an IPv4 address, or its IPv6 /64 (one host owns a whole /64)."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host
    return str(ipaddress.ip_network(f"{ip}/64", strict=False)) if ip.version == 6 else host

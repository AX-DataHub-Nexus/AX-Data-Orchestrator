"""Rate limits live in the real local Valkey (make up); a Valkey outage falls back to a per-process window."""
import uuid

import redis

from udcp import ratelimit


def test_limit_is_shared_through_valkey():
    tid = uuid.uuid4()
    assert [ratelimit.take(tid, "t", 2, 60) for _ in range(3)] == [True, True, False]
    keys = ratelimit._client().keys(f"t:{tid}:rl:t:*")
    assert len(keys) == 1 and 0 < ratelimit._client().ttl(keys[0]) <= 60  # under the workspace prefix, expiring


def test_valkey_outage_falls_back_to_the_process_window(monkeypatch):
    class Down:
        def pipeline(self):
            raise redis.ConnectionError("down")
    monkeypatch.setattr(ratelimit, "_client", lambda: Down())
    tid = uuid.uuid4()
    assert [ratelimit.take(tid, "t", 1, 60) for _ in range(2)] == [True, False]


def test_ip_keys_group_ipv6_by_64(monkeypatch):
    from udcp import freetier
    keys = []
    monkeypatch.setattr(ratelimit, "take", lambda key, name, limit, window: keys.append(key) or True)
    for host in ("2001:db8:1:2::1", "2001:db8:1:2:ffff::9", "203.0.113.5"):
        freetier._ip_ok({"client": (host, 0), "path": "/api/v1/health"})
    assert keys == ["ip:2001:db8:1:2::/64", "ip:2001:db8:1:2::/64", "ip:203.0.113.5"]

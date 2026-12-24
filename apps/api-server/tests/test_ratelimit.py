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

"""Bounded local quotas for the supported single-process serving topology."""
from dataclasses import dataclass
import math
import os
from threading import Lock
from time import monotonic


@dataclass(frozen=True)
class Limits:
    edge_per_minute: int = 900
    auth_per_minute: int = 120
    tenant_per_minute: int = 300
    concurrent_writes: int = 4
    dataset_bytes: int = 2 * 1024**3
    dataset_versions: int = 250

    @classmethod
    def from_environment(cls):
        defaults = cls()
        values = {}
        maximums = (100_000, 10_000, 20_000, 32, 100 * 1024**3, 10_000)
        for name, maximum in zip(defaults.__dataclass_fields__, maximums, strict=True):
            value = int(os.getenv("STOCKWISE_LIMIT_" + name.upper(), str(getattr(defaults, name))))
            if not 1 <= value <= maximum:
                raise ValueError(f"STOCKWISE_LIMIT_{name.upper()} must be between 1 and {maximum}.")
            values[name] = value
        return cls(**values)


class TrafficGate:
    """Constant-space buckets: only configured workspace IDs get independent state."""

    def __init__(self, limits):
        self.limits = limits
        self.lock = Lock()
        self.buckets = {}
        self.active = {}

    def consume(self, key, per_minute):
        now = monotonic()
        with self.lock:
            tokens, last = self.buckets.get(key, (per_minute, now))
            available = min(per_minute, tokens + max(0, now - last) * per_minute / 60)
            if available < 1:
                self.buckets[key] = (available, now)
                return max(1, math.ceil((1 - available) * 60 / per_minute))
            self.buckets[key] = (available - 1, now)
            return None

    def start_write(self, tenant):
        with self.lock:
            current = self.active.get(tenant, 0)
            if current >= self.limits.concurrent_writes:
                return False
            self.active[tenant] = current + 1
            return True

    def finish_write(self, tenant):
        with self.lock:
            current = self.active[tenant] - 1
            if current:
                self.active[tenant] = current
            else:
                del self.active[tenant]

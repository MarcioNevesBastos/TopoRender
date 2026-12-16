"""Shared budget for the NumPy buffers retained between renders."""
import os
import threading
from collections import OrderedDict

MIB = 1024 ** 2
PROFILES = {"basic": (2048, 256), "standard": (4096, 512), "advanced": (16384, 2048)}


def budgets():
    ram, cache = PROFILES[os.getenv("TOPORENDER_PROFILE", "standard")]
    ram = int(os.getenv("TOPORENDER_RAM_MB") or ram)
    cache = int(os.getenv("TOPORENDER_CACHE_MB") or cache)
    if not 0 <= cache < ram:
        raise ValueError("O cache deve ser menor que o orçamento de RAM")
    return ram * MIB, cache * MIB


def size_of(value):
    if isinstance(value, dict):
        return sum(map(size_of, value.values()))
    if isinstance(value, tuple):
        return sum(map(size_of, value))
    if hasattr(value, "elev"):
        return value.elev.nbytes + value.valid.nbytes
    while hasattr(getattr(value, "base", None), "nbytes"):
        value = value.base
    return getattr(value, "nbytes", 0)


class Cache:
    def __init__(self, limit):
        self.limit = limit
        self.used = 0
        self.items = OrderedDict()
        self.lock = threading.Lock()

    def get(self, key):
        with self.lock:
            if key in self.items:
                self.items.move_to_end(key)
                return self.items[key][0]

    def put(self, key, value):
        size = size_of(value)
        with self.lock:
            self.used -= self.items.pop(key, (None, 0))[1]
            if size > self.limit:
                return
            self.items[key] = value, size
            self.used += size
            while self.used > self.limit:
                self.used -= self.items.popitem(last=False)[1][1]

    def clear(self):
        with self.lock:
            self.items.clear()
            self.used = 0


def check_budget(side):
    # Conservative square working set including margins and encoding.
    ram, cache = budgets()
    available = ram - cache - 384 * MIB
    estimate = side ** 2 * 192
    if estimate > available:
        limit = int((max(0, available) / 192) ** 0.5)
        raise ValueError(f"RAM estimada {estimate // MIB + 384 + cache // MIB} MiB. "
                         f"Reduza para até {limit} px ou aumente o orçamento de RAM.")

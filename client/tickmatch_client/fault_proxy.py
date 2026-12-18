"""User-space UDP fault injector for tests: loss, duplication, delay and reordering.

Sits between one client and the gateway on loopback. Every datagram, in both
directions, is independently dropped with probability `loss`, duplicated with
probability `dup`, and delayed by a random 0..`max_delay` seconds (random
delays reorder datagrams). Deterministic for a given seed.

It exists so the same fault scenarios run anywhere, with no root and no
kernel support. scripts/netns_fault_test.sh does the equivalent with real
network namespaces and the kernel's packet filter.
"""

from __future__ import annotations

import heapq
import random
import selectors
import socket
import threading
import time
from dataclasses import dataclass


@dataclass
class ProxyStats:
    forwarded: int = 0
    dropped: int = 0
    duplicated: int = 0


class FaultProxy:
    def __init__(
        self, upstream: tuple[str, int], loss: float = 0.0, dup: float = 0.0, max_delay: float = 0.0, seed: int = 1
    ):
        self.upstream = upstream
        self.loss, self.dup, self.max_delay = loss, dup, max_delay
        self.rng = random.Random(seed)
        self.stats = ProxyStats()
        self.front = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)  # clients talk to this
        self.front.bind(("127.0.0.1", 0))
        self.back = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)  # gateway talks to this
        self.port = self.front.getsockname()[1]
        self._client: tuple[str, int] | None = None
        self._queue: list[tuple[float, int, socket.socket, bytes, tuple[str, int]]] = []
        self._tick = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self) -> FaultProxy:
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        self.front.close()
        self.back.close()

    def _schedule(self, sock: socket.socket, data: bytes, dest: tuple[str, int]) -> None:
        if self.rng.random() < self.loss:
            self.stats.dropped += 1
            return
        copies = 2 if self.rng.random() < self.dup else 1
        self.stats.duplicated += copies - 1
        for _ in range(copies):
            due = time.monotonic() + self.rng.uniform(0, self.max_delay)
            self._tick += 1
            heapq.heappush(self._queue, (due, self._tick, sock, data, dest))

    def _run(self) -> None:
        sel = selectors.DefaultSelector()
        sel.register(self.front, selectors.EVENT_READ, "front")
        sel.register(self.back, selectors.EVENT_READ, "back")
        while not self._stop.is_set():
            now = time.monotonic()
            while self._queue and self._queue[0][0] <= now:
                _, _, sock, data, dest = heapq.heappop(self._queue)
                try:
                    sock.sendto(data, dest)
                    self.stats.forwarded += 1
                except OSError:
                    pass
            wait = 0.005 if not self._queue else max(0.0, min(0.005, self._queue[0][0] - time.monotonic()))
            for key, _ in sel.select(timeout=wait):
                try:
                    data, addr = key.fileobj.recvfrom(2048)
                except OSError:
                    continue
                if key.data == "front":
                    self._client = addr
                    self._schedule(self.back, data, self.upstream)
                elif self._client is not None:
                    self._schedule(self.front, data, self._client)
        sel.close()

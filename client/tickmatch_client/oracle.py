"""Independent reference model for the replay binary.

This is a second implementation of the LOBSTER replay semantics, written in a
different language with different data structures (dicts of deques instead of
a pooled, index-linked book). The regression suite replays a stream through
both and compares the full summary, so a bug has to be present in two unrelated
implementations to go unnoticed.

Semantics mirrored from the C++ engine (see docs/PLAN.md, "Order semantics"):
  type 1 submit   -> limit order (crosses first, remainder rests)
  type 2 partial  -> reduce by `size`, keeps time priority
  type 3 delete   -> cancel
  type 4 execute  -> market order on the opposite side of `direction`
  types 5,6,7     -> counted as skipped
"""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Iterable
from dataclasses import asdict, dataclass

BUY, SELL = 1, -1
INT64_MIN, INT64_MAX = -(2**63), 2**63 - 1
UINT32_MAX = 2**32 - 1

_INT = re.compile(r"[+-]?[0-9]+")
_FLOAT = re.compile(r"-?[0-9]+(\.[0-9]*)?([eE][+-]?[0-9]+)?")

# Counters compared against the binary's summary JSON.
SUMMARY_KEYS = (
    "lines",
    "malformed",
    "skipped",
    "messages",
    "limits",
    "markets",
    "cancels",
    "reduces",
    "fills",
    "volume",
    "reject_unknown_id",
    "reject_duplicate_id",
    "reject_invalid",
    "executions",
    "executions_matched",
    "resting_orders",
    "best_bid",
    "best_ask",
)


@dataclass
class Summary:
    lines: int = 0
    malformed: int = 0
    skipped: int = 0
    messages: int = 0
    limits: int = 0
    markets: int = 0
    cancels: int = 0
    reduces: int = 0
    fills: int = 0
    volume: int = 0
    reject_unknown_id: int = 0
    reject_duplicate_id: int = 0
    reject_invalid: int = 0
    executions: int = 0
    executions_matched: int = 0
    resting_orders: int = 0
    best_bid: int | None = None
    best_ask: int | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def _parse(line: str) -> tuple[float, int, int, int, int, int] | None:
    fields = line.rstrip("\r\n").split(",")
    if len(fields) != 6:
        return None
    t, kind, oid, size, price, direction = fields
    if not _FLOAT.fullmatch(t):
        return None
    if not all(_INT.fullmatch(f) for f in (kind, oid, size, price, direction)):
        return None
    k, o, s, p, d = int(kind), int(oid), int(size), int(price), int(direction)
    if not 1 <= k <= 7 or d not in (1, -1):
        return None
    if not 0 <= s <= UINT32_MAX:
        return None
    if not (0 <= o <= 2**64 - 1 and INT64_MIN <= p <= INT64_MAX):
        return None
    return float(t), k, o, s, p, d


class Book:
    """Price-time book. Prices are keyed per side; best bid is max, best ask is min."""

    def __init__(self) -> None:
        self.levels: dict[int, dict[int, deque[list[int]]]] = {BUY: {}, SELL: {}}
        self.where: dict[int, tuple[int, int]] = {}  # id -> (side, price)

    def best(self, side: int) -> int | None:
        lv = self.levels[side]
        if not lv:
            return None
        return max(lv) if side == BUY else min(lv)

    def _remove(self, oid: int) -> None:
        side, price = self.where.pop(oid)
        level = self.levels[side][price]
        for entry in level:
            if entry[0] == oid:
                level.remove(entry)
                break
        if not level:
            del self.levels[side][price]

    def match(self, side: int, qty: int, limit: int | None) -> list[tuple[int, int, int, bool]]:
        """Consume the opposite side. Returns (maker_id, price, qty, maker_done) per fill."""
        fills: list[tuple[int, int, int, bool]] = []
        opp = -side
        while qty > 0:
            best = self.best(opp)
            if best is None:
                break
            if limit is not None and ((side == BUY and best > limit) or (side == SELL and best < limit)):
                break
            level = self.levels[opp][best]
            while qty > 0 and level:
                entry = level[0]
                take = min(qty, entry[1])
                entry[1] -= take
                qty -= take
                done = entry[1] == 0
                fills.append((entry[0], best, take, done))
                if done:
                    level.popleft()
                    del self.where[entry[0]]
            if not level:
                del self.levels[opp][best]
        return fills

    def rest(self, oid: int, side: int, price: int, qty: int) -> None:
        self.levels[side].setdefault(price, deque()).append([oid, qty])
        self.where[oid] = (side, price)

    def find(self, oid: int) -> list[int]:
        side, price = self.where[oid]
        return next(e for e in self.levels[side][price] if e[0] == oid)

    def reduce(self, oid: int, qty: int) -> bool:
        entry = self.find(oid)
        if qty == 0 or qty > entry[1]:
            return False
        if qty == entry[1]:
            self._remove(oid)
        else:
            entry[1] -= qty
        return True


def replay(lines: Iterable[str], capacity: int = 1 << 20) -> Summary:
    """Replay LOBSTER lines through the reference book and return the expected summary."""
    s = Summary()
    book = Book()
    for raw in lines:
        line = raw.rstrip("\n")
        if line == "" or line == "\r":
            continue
        s.lines += 1
        msg = _parse(line)
        if msg is None:
            s.malformed += 1
            continue
        _, kind, oid, size, price, direction = msg
        if kind in (5, 6, 7):
            s.skipped += 1
            continue
        s.messages += 1
        if kind == 1:
            s.limits += 1
            if size == 0:
                s.reject_invalid += 1
            elif oid in book.where:
                s.reject_duplicate_id += 1
            elif len(book.where) >= capacity:
                s.reject_invalid += 1
            else:
                fills = book.match(direction, size, price)
                s.fills += len(fills)
                got = sum(f[2] for f in fills)
                s.volume += got
                if got < size:
                    book.rest(oid, direction, price, size - got)
        elif kind == 2:
            s.reduces += 1
            if oid not in book.where:
                s.reject_unknown_id += 1
            elif not book.reduce(oid, size):
                s.reject_invalid += 1
        elif kind == 3:
            s.cancels += 1
            if oid not in book.where:
                s.reject_unknown_id += 1
            else:
                book._remove(oid)
        else:  # kind == 4: visible execution replayed as an opposite-side market order
            s.markets += 1
            s.executions += 1
            if size == 0:
                s.reject_invalid += 1
                continue
            fills = book.match(-direction, size, None)
            got = sum(f[2] for f in fills)
            s.fills += len(fills)
            s.volume += got
            if fills and all(f[0] == oid for f in fills) and got == size:
                s.executions_matched += 1
    s.resting_orders = len(book.where)
    s.best_bid = book.best(BUY)
    s.best_ask = book.best(SELL)
    return s


def diff(expected: Summary, actual: dict) -> dict[str, tuple[object, object]]:
    """Return {key: (oracle, binary)} for every counter that disagrees."""
    want = expected.as_dict()
    return {k: (want[k], actual.get(k)) for k in SUMMARY_KEYS if want[k] != actual.get(k)}

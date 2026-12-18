"""Adversarial LOBSTER stream generator for differential testing.

Unlike gen_lobster (which only emits flow a well behaved exchange would send),
this produces everything a verification run should survive: limits that cross
and sweep several levels, executions that do not match the head order, reduces
that are too large, cancels of unknown or already filled ids, duplicate ids,
zero sizes, skipped event types and malformed lines. There is no consistency
guarantee; the oracle in oracle.py defines the expected result.

Usage:
    python -m tickmatch_client.gen_chaos --messages 50000 --seed 9 --out chaos.csv
"""

from __future__ import annotations

import argparse
import random
import sys
from collections.abc import Iterator
from pathlib import Path


def generate(messages: int, seed: int = 1, mid: int = 10_000, spread: int = 12) -> Iterator[str]:
    rng = random.Random(seed)
    next_id = 1
    seen: list[int] = []
    t = 34_200.0
    for _ in range(messages):
        t += 0.001
        roll = rng.random()
        side = rng.choice((1, -1))
        if rng.random() < 0.02:
            mid += rng.choice((-3, 3))
        price = mid + rng.randint(-spread, spread)
        known = rng.choice(seen) if seen else 1
        if roll < 0.46:  # limit, often crossing because prices straddle the mid
            oid = known if rng.random() < 0.03 else next_id
            if oid == next_id:
                next_id += 1
                seen.append(oid)
            size = rng.choice((0, 1, 1, 5, 20, 100, 400)) if rng.random() < 0.97 else 4_294_967_295
            yield f"{t:.6f},1,{oid},{size},{price},{side}"
        elif roll < 0.58:  # execution, usually naming an arbitrary id so some do not match
            yield f"{t:.6f},4,{known},{rng.choice((1, 3, 10, 50, 300))},{price},{side}"
        elif roll < 0.76:  # delete, may be unknown or already gone
            yield f"{t:.6f},3,{known if rng.random() < 0.9 else next_id + 99},0,{price},{side}"
        elif roll < 0.92:  # partial cancel, may exceed the remaining size
            yield f"{t:.6f},2,{known},{rng.choice((0, 1, 2, 7, 25, 500))},{price},{side}"
        elif roll < 0.96:  # hidden execution, cross trade, halt: skipped by design
            yield f"{t:.6f},{rng.choice((5, 6, 7))},{known},1,{price},{side}"
        elif roll < 0.98:
            yield rng.choice(("", "garbage", "1,2,3", f"{t},1,1,1,1,2", f"{t},9,1,1,1,1", f"{t},1,1,-4,5,1", ",,,,,"))
        else:  # CRLF line
            yield f"{t:.6f},1,{next_id},{rng.randint(1, 30)},{price},{side}\r"
            seen.append(next_id)
            next_id += 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--messages", type=int, default=10_000)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args(argv)
    with a.out.open("w", newline="") as fh:
        n = 0
        for line in generate(a.messages, a.seed):
            fh.write(line + "\n")
            n += 1
    print(f"wrote {n} lines to {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

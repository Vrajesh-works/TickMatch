"""Replay a generated stream through a running gateway and verify the final book.

Exit status 0 means the gateway's book, fills and volume equal the oracle's.
Used by scripts/netns_fault_test.sh, where the network drops packets for real.

Usage:
    python -m tickmatch_client.udp_drive --host 10.77.0.1 --port 9000 --messages 400 --seed 3
"""

from __future__ import annotations

import argparse
import sys
import time

from . import gen_chaos, oracle
from .udp import Client, drive_lobster


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--messages", type=int, default=400)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--timeout", type=float, default=0.05, help="retransmit timeout in seconds")
    a = p.parse_args(argv)

    lines = list(gen_chaos.generate(a.messages, a.seed))
    want = oracle.replay(lines)
    start = time.monotonic()
    with Client(a.host, a.port, session=a.seed, timeout=a.timeout, max_tries=1000) as c:
        totals = drive_lobster(c, lines)
        final = c.query()
        elapsed = time.monotonic() - start
        retransmits, sent = c.retransmits, c.sent

    problems = []
    for name, got, exp in (
        ("resting", final.resting, want.resting_orders),
        ("best_bid", final.best_bid, want.best_bid),
        ("best_ask", final.best_ask, want.best_ask),
        ("fills", totals["fills"], want.fills),
        ("volume", totals["volume"], want.volume),
        ("requests", totals["requests"], want.messages),
    ):
        if got != exp:
            problems.append(f"{name}: gateway {got} vs oracle {exp}")
    print(
        f"{totals['requests']} requests, {sent} datagrams sent, {retransmits} retransmitted, "
        f"{elapsed:.1f}s; resting={final.resting} bid={final.best_bid} ask={final.best_ask}"
    )
    for line in problems:
        print("MISMATCH " + line)
    print("PASS: gateway state equals the oracle" if not problems else "FAIL")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

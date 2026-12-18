"""Shrink a failing LOBSTER stream to a minimal reproduction (delta debugging).

Given a message file on which the replay binary disagrees with the reference
oracle (or crashes, or breaks a book invariant), repeatedly drop chunks of
lines while the failure persists. The result is a small file a person can read
line by line, plus the exact command to reproduce the failure.

Usage:
    python -m tickmatch_client.minimize --input bad.csv --out repro.csv
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

Predicate = Callable[[list[str]], bool]


def ddmin(lines: list[str], still_fails: Predicate) -> list[str]:
    """Classic ddmin over lines. `still_fails(candidate)` must be True for `lines` itself."""
    if not still_fails(lines):
        raise ValueError("the input does not fail, nothing to minimize")
    n = 2
    while len(lines) >= 2:
        chunk = max(1, len(lines) // n)
        subsets = [lines[i : i + chunk] for i in range(0, len(lines), chunk)]
        reduced = False
        for i in range(len(subsets)):
            complement = [line for j, sub in enumerate(subsets) if j != i for line in sub]
            if complement and still_fails(complement):
                lines = complement
                n = max(n - 1, 2)
                reduced = True
                break
        if not reduced:
            if n >= len(lines):
                break
            n = min(len(lines), n * 2)
    return lines


def main(argv: list[str] | None = None) -> int:
    from .harness import mismatches

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--mode", choices=("inline", "pipeline"), default="inline")
    args = parser.parse_args(argv)

    lines = [ln for ln in args.input.read_text().splitlines() if ln.strip()]
    first = mismatches(lines, args.binary, args.mode)
    if not first:
        print("binary and oracle agree on this input; nothing to minimize")
        return 1
    print(f"failing counters: {sorted(first)}")

    def still_fails(candidate: list[str]) -> bool:
        # Keep the same kind of failure so the shrink does not drift to an unrelated bug.
        return bool(set(mismatches(candidate, args.binary, args.mode)) & set(first))

    small = ddmin(lines, still_fails)
    args.out.write_text("\n".join(small) + "\n")
    print(f"minimized {len(lines)} -> {len(small)} lines, written to {args.out}")
    print(f"reproduce: tickmatch_replay --input {args.out} --mode {args.mode}")
    for line in small:
        print("  " + line)
    return 0


if __name__ == "__main__":
    sys.exit(main())

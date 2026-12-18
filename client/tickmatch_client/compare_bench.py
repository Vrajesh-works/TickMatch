"""Compare two Google Benchmark JSON runs and flag slowdowns.

Both files should come from the same machine in the same job (the CI job builds
the PR base and head and runs them back to back), so no stored baseline from
other hardware is involved. With repetitions the median aggregate is used.

A benchmark fails the gate when head is slower than base by more than
`--threshold` (relative) AND by more than `--min-delta-ns` (absolute), so
nanosecond-scale benchmarks do not fail on timer noise.

Usage:
    python -m tickmatch_client.compare_bench base.json head.json --threshold 0.5
Exit status: 0 no regression, 1 regression, 2 unusable input.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

UNIT_NS = {"ns": 1.0, "us": 1e3, "ms": 1e6, "s": 1e9}


@dataclass
class Row:
    name: str
    base_ns: float | None
    head_ns: float | None

    @property
    def ratio(self) -> float | None:
        if self.base_ns and self.head_ns:
            return self.head_ns / self.base_ns
        return None


def load(path: Path) -> dict[str, float]:
    """Map benchmark name to time in ns, preferring the median aggregate."""
    data = json.loads(path.read_text())
    medians: dict[str, float] = {}
    plain: dict[str, float] = {}
    for b in data.get("benchmarks", []):
        scale = UNIT_NS[b.get("time_unit", "ns")]
        t = b["real_time"] * scale
        if b.get("run_type") == "aggregate":
            if b.get("aggregate_name") == "median":
                medians[b.get("run_name", b["name"])] = t
        else:
            plain.setdefault(b.get("run_name", b["name"]), t)
    return medians or plain


def compare(base: dict[str, float], head: dict[str, float]) -> list[Row]:
    return [Row(n, base.get(n), head.get(n)) for n in sorted(set(base) | set(head))]


def regressions(rows: list[Row], threshold: float, min_delta_ns: float) -> list[Row]:
    out = []
    for r in rows:
        if r.base_ns and r.head_ns and r.head_ns > r.base_ns * (1 + threshold) and r.head_ns - r.base_ns > min_delta_ns:
            out.append(r)
    return out


def fmt(ns: float | None) -> str:
    if ns is None:
        return "n/a"
    return f"{ns:.1f} ns" if ns < 1000 else f"{ns / 1000:.2f} us"


def markdown(rows: list[Row], bad: list[Row], threshold: float) -> str:
    lines = ["| Benchmark | Base | Head | Change |", "| --- | --- | --- | --- |"]
    for r in rows:
        if r.ratio is None:
            change = "new" if r.base_ns is None else "removed"
        else:
            change = f"{(r.ratio - 1) * 100:+.1f}%" + (" REGRESSION" if r in bad else "")
        lines.append(f"| {r.name} | {fmt(r.base_ns)} | {fmt(r.head_ns)} | {change} |")
    lines.append("")
    lines.append(f"Gate: fail when head is more than {threshold * 100:.0f}% slower than base.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("base", type=Path)
    p.add_argument("head", type=Path)
    p.add_argument("--threshold", type=float, default=0.5)
    p.add_argument("--min-delta-ns", type=float, default=5.0)
    a = p.parse_args(argv)
    try:
        base, head = load(a.base), load(a.head)
    except (OSError, KeyError, ValueError) as exc:
        print(f"cannot read benchmark files: {exc}", file=sys.stderr)
        return 2
    if not base or not head:
        print("a benchmark file has no results", file=sys.stderr)
        return 2
    rows = compare(base, head)
    bad = regressions(rows, a.threshold, a.min_delta_ns)
    print(markdown(rows, bad, a.threshold))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

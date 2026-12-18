"""Run the replay binary on a list of LOBSTER lines and compare it with the oracle."""

from __future__ import annotations

import json
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import oracle
from .replay import find_binary


@dataclass
class RunResult:
    returncode: int
    summary: dict | None
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and self.summary is not None and self.summary.get("invariants_ok", False)


def run_binary(
    lines: list[str], binary: Path | None = None, mode: str = "inline", extra: list[str] | None = None
) -> RunResult:
    """Write `lines` to a temp file, replay it, return exit code, parsed summary and stderr."""
    exe = find_binary(binary)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.csv"
        out = Path(tmp) / "summary.json"
        src.write_text("".join(line.rstrip("\n") + "\n" for line in lines))
        proc = subprocess.run(
            [str(exe), "--input", str(src), "--mode", mode, "--summary-json", str(out), "--quiet", *(extra or [])],
            capture_output=True,
            text=True,
            timeout=120,
        )
        summary = json.loads(out.read_text()) if out.exists() else None
    return RunResult(proc.returncode, summary, proc.stderr)


def mismatches(lines: list[str], binary: Path | None = None, mode: str = "inline") -> dict:
    """Return the oracle vs binary counter differences for these lines (empty means they agree).

    A non-zero exit or a failed invariant check is reported under the key "binary".
    """
    result = run_binary(lines, binary, mode)
    if not result.ok:
        return {"binary": (0, result.returncode), "stderr": (None, result.stderr.strip())}
    return oracle.diff(oracle.replay(lines), result.summary)

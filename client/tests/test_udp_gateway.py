"""UDP gateway tests: real tickmatch_gateway process, real sockets on loopback.

Fault scenarios go through FaultProxy (loss, duplication, delay, reordering).
The end state of every run is compared with the Python oracle, so a request that
was applied twice or never would change the book and fail the test.
"""

import json
import os
import signal
import socket
import subprocess
from pathlib import Path

import pytest

from tickmatch_client import gen_chaos, gen_lobster, oracle
from tickmatch_client.fault_proxy import FaultProxy
from tickmatch_client.udp import BUY, SELL, Client, drive_lobster

pytestmark = pytest.mark.gateway


def find_gateway() -> Path:
    explicit = os.environ.get("TICKMATCH_GATEWAY")
    candidates = [Path(explicit)] if explicit else []
    repo = Path(__file__).resolve().parents[2]
    candidates += [repo / "build/release/apps/tickmatch_gateway", repo / "build/apps/tickmatch_gateway"]
    for c in candidates:
        if c.exists():
            return c
    pytest.skip("tickmatch_gateway not built; run `make build`")


class Running:
    def __init__(self, exe: Path, tmp_path: Path, extra: list[str] | None = None):
        self.stats_file = tmp_path / "gateway_stats.json"
        self.proc = subprocess.Popen(
            [str(exe), "--port", "0", "--stats-json", str(self.stats_file), *(extra or [])],
            stdout=subprocess.PIPE,
            text=True,
        )
        line = self.proc.stdout.readline().split()
        assert line[:2] == ["listening", "127.0.0.1"], line
        self.port = int(line[2])

    def stop(self) -> dict:
        self.proc.send_signal(signal.SIGTERM)
        self.proc.wait(timeout=5)
        assert self.proc.returncode == 0
        return json.loads(self.stats_file.read_text())


@pytest.fixture
def gateway(tmp_path):
    exe = find_gateway()
    running = Running(exe, tmp_path)
    yield running
    if running.proc.poll() is None:
        running.proc.kill()


def expected(lines):
    return oracle.replay(lines)


def check_against_oracle(client, totals, lines):
    want = expected(lines)
    final = client.query()
    assert final.resting == want.resting_orders
    assert final.best_bid == want.best_bid
    assert final.best_ask == want.best_ask
    assert totals["fills"] == want.fills
    assert totals["volume"] == want.volume
    assert totals["requests"] == want.messages


def test_basic_order_flow(gateway):
    with Client("127.0.0.1", gateway.port, session=11) as c:
        r = c.limit(1, BUY, 1000, 50)
        assert (r.status_name, r.best_bid, r.best_ask, r.resting) == ("accepted", 1000, None, 1)
        r = c.limit(2, SELL, 1000, 30)
        assert (r.status_name, r.fills, r.filled) == ("filled", 1, 30)
        r = c.market(3, SELL, 100)
        assert (r.status_name, r.filled) == ("partial_cancelled", 20)
        assert c.cancel(1).status_name == "reject_unknown_id"
        assert c.retransmits == 0
    stats = gateway.stop()
    assert stats["applied"] == 4 and stats["invariants_ok"]


def test_clean_network_matches_oracle(gateway):
    lines = list(gen_chaos.generate(2000, seed=3))
    with Client("127.0.0.1", gateway.port) as c:
        totals = drive_lobster(c, lines)
        check_against_oracle(c, totals, lines)
        assert c.retransmits == 0
    assert gateway.stop()["duplicates_suppressed"] == 0


@pytest.mark.parametrize(
    "name,loss,dup,delay",
    [
        ("loss", 0.25, 0.0, 0.0),
        ("duplication", 0.0, 0.4, 0.0),
        ("reorder_and_delay", 0.0, 0.0, 0.025),
        ("everything", 0.2, 0.2, 0.015),
    ],
)
def test_exactly_once_under_faults(gateway, name, loss, dup, delay):
    lines = (
        list(gen_chaos.generate(400, seed=5))
        if name != "reorder_and_delay"
        else list(gen_lobster.generate(250, seed=2))
    )
    with FaultProxy(("127.0.0.1", gateway.port), loss=loss, dup=dup, max_delay=delay, seed=7) as proxy:
        with Client("127.0.0.1", proxy.port, timeout=0.03) as c:
            totals = drive_lobster(c, lines)
            check_against_oracle(c, totals, lines)
            retransmits = c.retransmits
    stats = gateway.stop()
    if loss:
        assert proxy.stats.dropped > 0 and retransmits > 0
    if dup:
        assert proxy.stats.duplicated > 0
    # Exactly once: every request applied once, duplicates answered from the cache.
    assert stats["applied"] + stats["queries"] == totals["requests"] + 1
    if not delay:
        assert stats["bad_sequence"] == 0
    # With reordering a delayed copy of an older request can arrive after the next one was
    # applied. The gateway refuses it (bad_sequence) and the client ignores that reply; the
    # oracle comparison above proves it was never applied.
    assert stats["invariants_ok"]


def test_garbage_datagrams_do_not_disturb_the_gateway(gateway):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for payload in (b"", b"x", b"\xff" * 31, b"\x00" * 33, b"\xaa" * 1500):
        s.sendto(payload, ("127.0.0.1", gateway.port))
    s.close()
    with Client("127.0.0.1", gateway.port, session=3) as c:
        assert c.limit(1, BUY, 500, 5).status_name == "accepted"
    stats = gateway.stop()
    assert stats["malformed"] == 5 and stats["applied"] == 1


def test_sessions_are_isolated(gateway):
    with Client("127.0.0.1", gateway.port, session=1) as a, Client("127.0.0.1", gateway.port, session=2) as b:
        assert a.limit(1, BUY, 100, 10).status_name == "accepted"
        assert b.limit(2, SELL, 200, 10).status_name == "accepted"
        assert a.query().resting == 2  # one shared book
        assert a.seq == 2 and b.seq == 1  # independent sequence numbers
    gateway.stop()


def test_session_limit(tmp_path):
    running = Running(find_gateway(), tmp_path, ["--sessions", "1"])
    try:
        with Client("127.0.0.1", running.port, session=1) as a, Client("127.0.0.1", running.port, session=2) as b:
            assert a.query().status_name == "accepted"
            assert b.query().status_name == "session_limit"
            assert a.query().status_name == "accepted"
    finally:
        stats = running.stop()
    assert stats["session_limit"] == 1


def test_cli_errors():
    exe = find_gateway()
    assert subprocess.run([str(exe), "--bogus"], capture_output=True).returncode == 2
    assert subprocess.run([str(exe), "--port", "70000"], capture_output=True).returncode == 2
    assert subprocess.run([str(exe), "--bind", "not-an-ip"], capture_output=True).returncode == 2

"""Stop-and-wait UDP client for tickmatch_gateway, plus a LOBSTER-over-UDP driver.

The client sends one request at a time and retransmits the identical datagram
until it receives a response with the same sequence number. Replies to older
sequence numbers (delayed or duplicated by the network) are ignored. The
gateway applies each sequence number once, so retransmission is safe.
"""

from __future__ import annotations

import socket
import struct
import time
from collections.abc import Iterable
from dataclasses import dataclass

from . import oracle

REQUEST = struct.Struct("<BBHIQqII")  # type side reserved seq id price qty session  (32 bytes)
RESPONSE = struct.Struct("<IBBHQIIqq")  # seq status type fills filled resting reserved bid ask (40 bytes)
assert REQUEST.size == 32 and RESPONSE.size == 40

LIMIT, MARKET, CANCEL, REDUCE, QUERY = range(5)
BUY, SELL = 0, 1
NO_PRICE = -(2**63)

STATUS_NAMES = {
    0: "accepted",
    1: "filled",
    2: "partial_cancelled",
    3: "cancelled",
    4: "reduced",
    5: "reject_duplicate_id",
    6: "reject_unknown_id",
    7: "reject_invalid",
    0xFD: "session_limit",
    0xFE: "bad_sequence",
    0xFF: "bad_request",
}
SYNTHETIC_ID_BASE = 1 << 63


@dataclass
class Reply:
    seq: int
    status: int
    type: int
    fills: int
    filled: int
    resting: int
    best_bid: int | None
    best_ask: int | None

    @property
    def status_name(self) -> str:
        return STATUS_NAMES.get(self.status, f"unknown_{self.status}")


def decode(data: bytes) -> Reply | None:
    if len(data) != RESPONSE.size:
        return None
    seq, status, typ, fills, filled, resting, _, bid, ask = RESPONSE.unpack(data)
    return Reply(
        seq, status, typ, fills, filled, resting, None if bid == NO_PRICE else bid, None if ask == NO_PRICE else ask
    )


class GatewayTimeout(TimeoutError):
    pass


class Client:
    def __init__(self, host: str, port: int, session: int = 1, timeout: float = 0.05, max_tries: int = 400):
        self.addr = (host, port)
        self.session = session
        self.timeout = timeout
        self.max_tries = max_tries
        self.seq = 0
        self.sent = 0  # datagrams put on the wire, retransmissions included
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def close(self) -> None:
        self.sock.close()

    def __enter__(self) -> Client:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @property
    def retransmits(self) -> int:
        return self.sent - self.seq

    def request(self, typ: int, side: int = 0, oid: int = 0, price: int = 0, qty: int = 0) -> Reply:
        self.seq += 1
        packet = REQUEST.pack(typ, side, 0, self.seq, oid, price, qty, self.session)
        for _ in range(self.max_tries):
            self.sock.sendto(packet, self.addr)
            self.sent += 1
            deadline = time.monotonic() + self.timeout
            while (left := deadline - time.monotonic()) > 0:
                self.sock.settimeout(left)
                try:
                    data, _ = self.sock.recvfrom(2048)
                except TimeoutError:
                    break
                reply = decode(data)
                if reply is not None and reply.seq == self.seq:
                    return reply
        raise GatewayTimeout(f"no reply for seq {self.seq} after {self.max_tries} tries")

    def limit(self, oid: int, side: int, price: int, qty: int) -> Reply:
        return self.request(LIMIT, side, oid, price, qty)

    def market(self, oid: int, side: int, qty: int) -> Reply:
        return self.request(MARKET, side, oid, 0, qty)

    def cancel(self, oid: int) -> Reply:
        return self.request(CANCEL, 0, oid)

    def reduce(self, oid: int, qty: int) -> Reply:
        return self.request(REDUCE, 0, oid, 0, qty)

    def query(self) -> Reply:
        return self.request(QUERY)


def drive_lobster(client: Client, lines: Iterable[str]) -> dict:
    """Send a LOBSTER stream through the gateway; return totals comparable with oracle.Summary."""
    totals = {"requests": 0, "fills": 0, "volume": 0}
    synthetic = SYNTHETIC_ID_BASE
    for raw in lines:
        line = raw.rstrip("\n")
        if line in ("", "\r"):
            continue
        msg = oracle._parse(line)
        if msg is None:
            continue
        _, kind, oid, size, price, direction = msg
        if kind == 1:
            reply = client.limit(oid, BUY if direction == 1 else SELL, price, size)
        elif kind == 2:
            reply = client.reduce(oid, size)
        elif kind == 3:
            reply = client.cancel(oid)
        elif kind == 4:
            reply = client.market(synthetic, SELL if direction == 1 else BUY, size)
            synthetic += 1
        else:
            continue
        totals["requests"] += 1
        totals["fills"] += reply.fills
        totals["volume"] += reply.filled
    return totals

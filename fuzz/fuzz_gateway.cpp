// libFuzzer target: arbitrary datagram sequences sent to the gateway core.
//
// The input is cut into datagrams: each starts with a length byte (mod 64), so
// valid 32 byte requests appear often. Two flag bits in a request's reserved byte
// make the harness structure aware, so the fuzzer reaches deep protocol states
// instead of dying on "seq must be 1":
//   bit 0 set: rewrite seq to the next expected value for that session
//   bit 1 set: rewrite seq to the last used value (a retransmission)
//
// Properties checked:
//   1. No crash or undefined behaviour on any byte sequence.
//   2. A retransmission of the last request always gets the byte-identical cached
//      reply and never changes the book.
//   3. The book's structural invariants hold after the whole sequence.
//   4. Every reply the gateway produces is a decodable response.

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <unordered_map>
#include <vector>

#include "tickmatch/gateway.hpp"

using namespace tickmatch::gateway;

extern "C" int LLVMFuzzerTestOneInput(const std::uint8_t* data, std::size_t size) {
    if (size > (1u << 14)) return 0;
    Gateway gw(256, 8);
    struct Last {
        std::uint32_t seq{0};
        ResponseBytes reply{};
    };
    std::unordered_map<std::uint32_t, Last> last;

    std::size_t pos = 0;
    while (pos < size) {
        const std::size_t len = std::min<std::size_t>(data[pos] % 64, size - pos - 1);
        std::vector<std::uint8_t> dgram(data + pos + 1, data + pos + 1 + len);
        pos += 1 + len;

        bool retransmit = false;
        if (dgram.size() == kRequestSize) {
            auto req = decode_request(dgram);
            const std::uint8_t flags = dgram[2];
            Last& l = last[req->session];
            if (flags & 1) {
                req->seq = l.seq + 1;
            } else if ((flags & 2) && l.seq != 0) {
                req->seq = l.seq;
                retransmit = true;
            }
            const auto bytes = encode(*req);
            dgram.assign(bytes.begin(), bytes.end());
        }

        const std::uint64_t applied_before = gw.stats().applied;
        const std::size_t orders_before = gw.book().order_count();
        const auto reply = gw.handle(dgram);
        if (reply) {
            const auto decoded = decode_response(*reply);
            if (!decoded) std::abort();
            if (dgram.size() == kRequestSize) {
                const auto req = decode_request(dgram);
                Last& l = last[req->session];
                if (retransmit) {
                    if (*reply != l.reply) std::abort();
                    if (gw.stats().applied != applied_before) std::abort();
                    if (gw.book().order_count() != orders_before) std::abort();
                } else if (decoded->status != static_cast<std::uint8_t>(WireStatus::BadSequence) &&
                           decoded->status != static_cast<std::uint8_t>(WireStatus::SessionLimit)) {
                    l.seq = req->seq;
                    l.reply = *reply;
                }
            }
        }
    }
    if (!gw.book().check_invariants().empty()) std::abort();
    return 0;
}

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <span>
#include <string>
#include <unordered_map>
#include <vector>

#include "tickmatch/order_book.hpp"
#include "tickmatch/types.hpp"

namespace tickmatch::gateway {

// UDP wire protocol: stop-and-wait request/response, little endian, fixed size.
//
// Request (32 bytes)
//   0  u8   type     0 limit, 1 market, 2 cancel, 3 reduce, 4 query (no book effect)
//   1  u8   side     0 buy, 1 sell
//   2  u16  reserved (0)
//   4  u32  seq      per session, starts at 1, +1 per new request
//   8  u64  order id
//   16 i64  price (ticks)
//   24 u32  qty
//   28 u32  session  chosen by the client
//
// Response (40 bytes)
//   0  u32  seq      echoed
//   4  u8   status   a tickmatch::Status value, or one of the WireStatus codes below
//   5  u8   type     echoed
//   6  u16  fills    number of fills this request produced (saturates)
//   8  u64  filled   total quantity filled
//   16 u32  resting  orders resting in the book after the request
//   20 u32  reserved
//   24 i64  best bid (kNoPrice when empty)
//   32 i64  best ask (kNoPrice when empty)
//
// Delivery: the client sends one request at a time and retransmits the same
// bytes until it sees a response with the matching seq. The gateway applies a
// request once. A retransmission of the last request gets the cached response
// without touching the book, so loss of either datagram never double applies
// or drops an order. Datagram duplication is handled the same way.

inline constexpr std::size_t kRequestSize = 32;
inline constexpr std::size_t kResponseSize = 40;
inline constexpr std::int64_t kNoPrice = INT64_MIN;
inline constexpr std::uint8_t kQuery = 4;

enum class WireStatus : std::uint8_t {
    SessionLimit = 0xFD,  // too many sessions, new session refused
    BadSequence = 0xFE,   // seq is neither the last one nor the next one
    BadRequest = 0xFF,    // unknown type or side
};

struct Request {
    std::uint8_t type{0};
    std::uint8_t side{0};
    std::uint32_t seq{0};
    OrderId id{0};
    Price price{0};
    Qty qty{0};
    std::uint32_t session{0};
};

struct Response {
    std::uint32_t seq{0};
    std::uint8_t status{0};
    std::uint8_t type{0};
    std::uint16_t fills{0};
    std::uint64_t filled{0};
    std::uint32_t resting{0};
    std::int64_t best_bid{kNoPrice};
    std::int64_t best_ask{kNoPrice};

    bool operator==(const Response&) const = default;
};

using RequestBytes = std::array<std::uint8_t, kRequestSize>;
using ResponseBytes = std::array<std::uint8_t, kResponseSize>;

RequestBytes encode(const Request& r) noexcept;
ResponseBytes encode(const Response& r) noexcept;
// Returns nullopt unless the datagram is exactly the right size.
std::optional<Request> decode_request(std::span<const std::uint8_t> bytes) noexcept;
std::optional<Response> decode_response(std::span<const std::uint8_t> bytes) noexcept;

struct GatewayStats {
    std::uint64_t datagrams{0};
    std::uint64_t malformed{0};  // wrong size, dropped without a reply
    std::uint64_t applied{0};    // requests applied to the book (queries excluded)
    std::uint64_t queries{0};
    std::uint64_t duplicates_suppressed{0};  // retransmissions answered from the cache
    std::uint64_t bad_sequence{0};
    std::uint64_t bad_request{0};
    std::uint64_t session_limit{0};
    std::uint64_t fills{0};
    std::uint64_t volume{0};
};

// Transport independent gateway core: feed it datagrams, get back the reply.
// Single threaded; the socket loop owns it.
class Gateway {
  public:
    explicit Gateway(std::size_t book_capacity = std::size_t{1} << 20,
                     std::size_t max_sessions = 1024);

    // Returns the response to send, or nullopt when the datagram is dropped.
    std::optional<ResponseBytes> handle(std::span<const std::uint8_t> datagram);

    [[nodiscard]] const GatewayStats& stats() const noexcept { return stats_; }
    [[nodiscard]] const OrderBook& book() const noexcept { return book_; }
    [[nodiscard]] std::string stats_json() const;

  private:
    struct Session {
        std::uint32_t last_seq{0};
        ResponseBytes cached{};
    };

    Response snapshot(std::uint32_t seq, std::uint8_t status, std::uint8_t type) const;
    ResponseBytes apply(const Request& req);

    OrderBook book_;
    std::size_t max_sessions_;
    std::unordered_map<std::uint32_t, Session> sessions_;
    std::vector<Fill> fills_;
    GatewayStats stats_;
};

}  // namespace tickmatch::gateway

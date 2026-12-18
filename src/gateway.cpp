#include "tickmatch/gateway.hpp"

#include <algorithm>
#include <limits>
#include <sstream>

namespace tickmatch::gateway {

namespace {

template <typename T>
void put(std::uint8_t* p, T v) noexcept {
    auto u = static_cast<std::make_unsigned_t<T>>(v);
    for (std::size_t i = 0; i < sizeof(T); ++i) p[i] = static_cast<std::uint8_t>(u >> (8 * i));
}

template <typename T>
T get(const std::uint8_t* p) noexcept {
    // Accumulate in 64 bits: shifting a narrow type promotes to int and trips -Wconversion.
    std::uint64_t u = 0;
    for (std::size_t i = 0; i < sizeof(T); ++i) u |= static_cast<std::uint64_t>(p[i]) << (8 * i);
    return static_cast<T>(u);
}

}  // namespace

RequestBytes encode(const Request& r) noexcept {
    RequestBytes b{};
    b[0] = r.type;
    b[1] = r.side;
    put<std::uint32_t>(&b[4], r.seq);
    put<std::uint64_t>(&b[8], r.id);
    put<std::int64_t>(&b[16], r.price);
    put<std::uint32_t>(&b[24], r.qty);
    put<std::uint32_t>(&b[28], r.session);
    return b;
}

ResponseBytes encode(const Response& r) noexcept {
    ResponseBytes b{};
    put<std::uint32_t>(&b[0], r.seq);
    b[4] = r.status;
    b[5] = r.type;
    put<std::uint16_t>(&b[6], r.fills);
    put<std::uint64_t>(&b[8], r.filled);
    put<std::uint32_t>(&b[16], r.resting);
    put<std::int64_t>(&b[24], r.best_bid);
    put<std::int64_t>(&b[32], r.best_ask);
    return b;
}

std::optional<Request> decode_request(std::span<const std::uint8_t> b) noexcept {
    if (b.size() != kRequestSize) return std::nullopt;
    Request r;
    r.type = b[0];
    r.side = b[1];
    r.seq = get<std::uint32_t>(&b[4]);
    r.id = get<std::uint64_t>(&b[8]);
    r.price = get<std::int64_t>(&b[16]);
    r.qty = get<std::uint32_t>(&b[24]);
    r.session = get<std::uint32_t>(&b[28]);
    return r;
}

std::optional<Response> decode_response(std::span<const std::uint8_t> b) noexcept {
    if (b.size() != kResponseSize) return std::nullopt;
    Response r;
    r.seq = get<std::uint32_t>(&b[0]);
    r.status = b[4];
    r.type = b[5];
    r.fills = get<std::uint16_t>(&b[6]);
    r.filled = get<std::uint64_t>(&b[8]);
    r.resting = get<std::uint32_t>(&b[16]);
    r.best_bid = get<std::int64_t>(&b[24]);
    r.best_ask = get<std::int64_t>(&b[32]);
    return r;
}

Gateway::Gateway(std::size_t book_capacity, std::size_t max_sessions)
    : book_(book_capacity), max_sessions_(max_sessions) {
    fills_.reserve(256);
}

Response Gateway::snapshot(std::uint32_t seq, std::uint8_t status, std::uint8_t type) const {
    Response r;
    r.seq = seq;
    r.status = status;
    r.type = type;
    r.resting = static_cast<std::uint32_t>(book_.order_count());
    if (const auto bid = book_.best_bid()) r.best_bid = *bid;
    if (const auto ask = book_.best_ask()) r.best_ask = *ask;
    return r;
}

ResponseBytes Gateway::apply(const Request& req) {
    const bool valid_side = req.side <= 1;
    if (req.type > kQuery || (req.type < 2 && !valid_side)) {
        ++stats_.bad_request;
        return encode(
            snapshot(req.seq, static_cast<std::uint8_t>(WireStatus::BadRequest), req.type));
    }
    if (req.type == kQuery) {
        ++stats_.queries;
        return encode(snapshot(req.seq, static_cast<std::uint8_t>(Status::Accepted), req.type));
    }

    OrderRequest o;
    o.type = static_cast<OrderType>(req.type);
    o.side = req.side == 0 ? Side::Buy : Side::Sell;
    o.id = req.id;
    o.price = req.price;
    o.qty = req.qty;

    fills_.clear();
    const Status st = book_.submit(o, fills_);
    ++stats_.applied;
    std::uint64_t filled = 0;
    for (const Fill& f : fills_) filled += f.qty;
    stats_.fills += fills_.size();
    stats_.volume += filled;

    Response r = snapshot(req.seq, static_cast<std::uint8_t>(st), req.type);
    r.fills = static_cast<std::uint16_t>(
        std::min<std::size_t>(fills_.size(), std::numeric_limits<std::uint16_t>::max()));
    r.filled = filled;
    return encode(r);
}

std::optional<ResponseBytes> Gateway::handle(std::span<const std::uint8_t> datagram) {
    ++stats_.datagrams;
    const auto req = decode_request(datagram);
    if (!req) {
        ++stats_.malformed;
        return std::nullopt;
    }

    auto it = sessions_.find(req->session);
    if (it == sessions_.end()) {
        if (req->seq != 1) {
            ++stats_.bad_sequence;
            return encode(
                snapshot(req->seq, static_cast<std::uint8_t>(WireStatus::BadSequence), req->type));
        }
        if (sessions_.size() >= max_sessions_) {
            ++stats_.session_limit;
            return encode(
                snapshot(req->seq, static_cast<std::uint8_t>(WireStatus::SessionLimit), req->type));
        }
        it = sessions_.emplace(req->session, Session{}).first;
    }

    Session& s = it->second;
    if (req->seq == s.last_seq && s.last_seq != 0) {
        ++stats_.duplicates_suppressed;
        return s.cached;
    }
    if (req->seq != s.last_seq + 1) {
        ++stats_.bad_sequence;
        return encode(
            snapshot(req->seq, static_cast<std::uint8_t>(WireStatus::BadSequence), req->type));
    }
    s.cached = apply(*req);
    s.last_seq = req->seq;
    return s.cached;
}

std::string Gateway::stats_json() const {
    std::ostringstream os;
    os << "{\"datagrams\":" << stats_.datagrams << ",\"malformed\":" << stats_.malformed
       << ",\"applied\":" << stats_.applied << ",\"queries\":" << stats_.queries
       << ",\"duplicates_suppressed\":" << stats_.duplicates_suppressed
       << ",\"bad_sequence\":" << stats_.bad_sequence << ",\"bad_request\":" << stats_.bad_request
       << ",\"session_limit\":" << stats_.session_limit << ",\"fills\":" << stats_.fills
       << ",\"volume\":" << stats_.volume << ",\"sessions\":" << sessions_.size()
       << ",\"resting_orders\":" << book_.order_count()
       << ",\"invariants_ok\":" << (book_.check_invariants().empty() ? "true" : "false") << "}";
    return os.str();
}

}  // namespace tickmatch::gateway

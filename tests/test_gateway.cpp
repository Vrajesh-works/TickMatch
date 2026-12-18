#include <gtest/gtest.h>

#include <random>
#include <vector>

#include "tickmatch/gateway.hpp"
#include "tickmatch/order_book.hpp"

using namespace tickmatch;
using namespace tickmatch::gateway;

namespace {

Request req(std::uint32_t session, std::uint32_t seq, std::uint8_t type, std::uint8_t side,
            OrderId id, Price price, Qty qty) {
    return Request{type, side, seq, id, price, qty, session};
}

std::optional<Response> send(Gateway& gw, const Request& r) {
    const auto bytes = encode(r);
    const auto out = gw.handle(bytes);
    if (!out) return std::nullopt;
    return decode_response(*out);
}

constexpr std::uint8_t kLimit = 0, kMarket = 1, kCancel = 2, kReduce = 3;

TEST(GatewayWire, RequestRoundTrip) {
    const Request r =
        req(0xDEADBEEF, 77, kLimit, 1, 0x0102030405060708ULL, -123456, 4'000'000'000u);
    const auto back = decode_request(encode(r));
    ASSERT_TRUE(back.has_value());
    EXPECT_EQ(back->type, r.type);
    EXPECT_EQ(back->side, r.side);
    EXPECT_EQ(back->seq, r.seq);
    EXPECT_EQ(back->id, r.id);
    EXPECT_EQ(back->price, r.price);
    EXPECT_EQ(back->qty, r.qty);
    EXPECT_EQ(back->session, r.session);
}

TEST(GatewayWire, ResponseRoundTripAndByteOrder) {
    Response r;
    r.seq = 0x01020304;
    r.status = 3;
    r.type = 1;
    r.fills = 513;
    r.filled = 1ULL << 40;
    r.resting = 9;
    r.best_bid = -5;
    r.best_ask = 77;
    const auto bytes = encode(r);
    EXPECT_EQ(bytes[0], 0x04);  // little endian
    EXPECT_EQ(bytes[3], 0x01);
    const auto back = decode_response(bytes);
    ASSERT_TRUE(back.has_value());
    EXPECT_EQ(*back, r);
}

TEST(GatewayWire, WrongSizeIsRejected) {
    std::vector<std::uint8_t> b(kRequestSize + 1, 0);
    EXPECT_FALSE(decode_request(b).has_value());
    b.resize(kRequestSize - 1);
    EXPECT_FALSE(decode_request(b).has_value());
    EXPECT_FALSE(decode_response(b).has_value());
}

TEST(Gateway, OrderFlowAndBookSnapshot) {
    Gateway gw(1024);
    auto r = send(gw, req(1, 1, kLimit, 0, 10, 1000, 50));  // side 0 = buy
    ASSERT_TRUE(r);
    EXPECT_EQ(r->status, static_cast<std::uint8_t>(Status::Accepted));
    EXPECT_EQ(r->best_bid, 1000);
    EXPECT_EQ(r->best_ask, kNoPrice);
    EXPECT_EQ(r->resting, 1u);

    r = send(gw, req(1, 2, kLimit, 1, 11, 1000, 20));  // side 1 = sell, crosses the resting buy
    ASSERT_TRUE(r);
    EXPECT_EQ(r->status, static_cast<std::uint8_t>(Status::Filled));
    EXPECT_EQ(r->fills, 1u);
    EXPECT_EQ(r->filled, 20u);
    EXPECT_EQ(r->resting, 1u);

    r = send(gw, req(1, 3, kReduce, 0, 10, 0, 30));
    EXPECT_EQ(r->status, static_cast<std::uint8_t>(Status::Reduced));
    EXPECT_EQ(r->resting, 0u);
    r = send(gw, req(1, 4, kCancel, 0, 10, 0, 0));
    EXPECT_EQ(r->status, static_cast<std::uint8_t>(Status::RejectUnknownId));
    EXPECT_EQ(gw.stats().applied, 4u);
}

TEST(Gateway, QueryDoesNotChangeTheBook) {
    Gateway gw(64);
    send(gw, req(1, 1, kLimit, 0, 1, 500, 5));
    const auto r = send(gw, req(1, 2, kQuery, 0, 0, 0, 0));
    ASSERT_TRUE(r);
    EXPECT_EQ(r->best_bid, 500);
    EXPECT_EQ(r->resting, 1u);
    EXPECT_EQ(gw.stats().queries, 1u);
    EXPECT_EQ(gw.stats().applied, 1u);
}

TEST(Gateway, RetransmissionGetsCachedReplyAndIsNotReapplied) {
    Gateway gw(64);
    const Request first = req(7, 1, kLimit, 1, 1, 500, 5);
    const auto a = gw.handle(encode(first));
    const auto b = gw.handle(encode(first));
    const auto c = gw.handle(encode(first));
    ASSERT_TRUE(a && b && c);
    EXPECT_EQ(*a, *b);
    EXPECT_EQ(*a, *c);
    EXPECT_EQ(gw.book().order_count(), 1u);  // a re-application would reject as duplicate id
    EXPECT_EQ(gw.stats().applied, 1u);
    EXPECT_EQ(gw.stats().duplicates_suppressed, 2u);
}

TEST(Gateway, StaleOldRequestIsRejectedNotReplayed) {
    Gateway gw(64);
    send(gw, req(7, 1, kLimit, 1, 1, 500, 5));
    send(gw, req(7, 2, kLimit, 1, 2, 501, 5));
    const auto r = send(gw, req(7, 1, kLimit, 1, 1, 500, 5));  // older than the last request
    ASSERT_TRUE(r);
    EXPECT_EQ(r->status, static_cast<std::uint8_t>(WireStatus::BadSequence));
    EXPECT_EQ(gw.stats().bad_sequence, 1u);
    EXPECT_EQ(gw.book().order_count(), 2u);
}

TEST(Gateway, SequenceGapIsRejectedAndNothingApplied) {
    Gateway gw(64);
    send(gw, req(7, 1, kLimit, 1, 1, 500, 5));
    const auto r = send(gw, req(7, 3, kLimit, 1, 2, 501, 5));
    EXPECT_EQ(r->status, static_cast<std::uint8_t>(WireStatus::BadSequence));
    EXPECT_EQ(gw.book().order_count(), 1u);
    // The correct next request still works afterwards.
    EXPECT_EQ(send(gw, req(7, 2, kLimit, 1, 2, 501, 5))->status,
              static_cast<std::uint8_t>(Status::Accepted));
}

TEST(Gateway, NewSessionMustStartAtOne) {
    Gateway gw(64);
    const auto r = send(gw, req(9, 5, kLimit, 1, 1, 500, 5));
    EXPECT_EQ(r->status, static_cast<std::uint8_t>(WireStatus::BadSequence));
    EXPECT_EQ(gw.book().order_count(), 0u);
}

TEST(Gateway, SessionsAreIndependent) {
    Gateway gw(64);
    EXPECT_EQ(send(gw, req(1, 1, kLimit, 0, 1, 500, 5))->status, 0);
    EXPECT_EQ(send(gw, req(2, 1, kLimit, 1, 2, 600, 5))->status, 0);
    EXPECT_EQ(gw.book().order_count(), 2u);
}

TEST(Gateway, SessionLimitRefusesNewSessionsButServesExisting) {
    Gateway gw(64, 2);
    send(gw, req(1, 1, kQuery, 0, 0, 0, 0));
    send(gw, req(2, 1, kQuery, 0, 0, 0, 0));
    EXPECT_EQ(send(gw, req(3, 1, kQuery, 0, 0, 0, 0))->status,
              static_cast<std::uint8_t>(WireStatus::SessionLimit));
    EXPECT_EQ(send(gw, req(1, 2, kQuery, 0, 0, 0, 0))->status, 0);
    EXPECT_EQ(gw.stats().session_limit, 1u);
}

TEST(Gateway, MalformedDatagramIsDroppedWithoutReply) {
    Gateway gw(64);
    const std::vector<std::uint8_t> junk(10, 0xAA);
    EXPECT_FALSE(gw.handle(junk).has_value());
    EXPECT_EQ(gw.stats().malformed, 1u);
}

TEST(Gateway, UnknownTypeAndSideAreBadRequestsThatConsumeTheSequence) {
    Gateway gw(64);
    EXPECT_EQ(send(gw, req(1, 1, 9, 0, 1, 1, 1))->status,
              static_cast<std::uint8_t>(WireStatus::BadRequest));
    EXPECT_EQ(send(gw, req(1, 2, kLimit, 5, 1, 1, 1))->status,
              static_cast<std::uint8_t>(WireStatus::BadRequest));
    EXPECT_EQ(send(gw, req(1, 3, kLimit, 1, 1, 1, 1))->status, 0);
    EXPECT_EQ(gw.stats().bad_request, 2u);
}

TEST(Gateway, MarketOrderThroughTheWire) {
    Gateway gw(64);
    send(gw, req(1, 1, kLimit, 0, 1, 100, 10));
    const auto r = send(gw, req(1, 2, kMarket, 1, 2, 0, 25));
    EXPECT_EQ(r->status, static_cast<std::uint8_t>(Status::PartialCancelled));
    EXPECT_EQ(r->filled, 10u);
}

// Exactly-once under an unreliable network: the client retransmits until it hears a
// response, the "network" randomly drops requests and responses and duplicates
// requests. The resulting book must equal applying each order once, directly.
TEST(Gateway, ExactlyOnceUnderLossAndDuplication) {
    std::mt19937_64 rng(2026);
    Gateway gw(1 << 12);
    OrderBook direct(1 << 12);
    std::vector<Fill> scratch;
    std::vector<OrderId> live;
    OrderId next_id = 1;
    std::uint64_t retransmits = 0;

    for (std::uint32_t seq = 1; seq <= 4000; ++seq) {
        Request r;
        const auto roll = rng() % 100;
        if (roll < 60 || live.empty()) {
            r = req(1, seq, kLimit, rng() & 1, next_id, 1000 + static_cast<Price>(rng() % 9) - 4,
                    static_cast<Qty>(rng() % 30) + 1);
            live.push_back(next_id++);
        } else if (roll < 75) {
            r = req(1, seq, kMarket, rng() & 1, next_id++, 0, static_cast<Qty>(rng() % 60) + 1);
        } else if (roll < 90) {
            r = req(1, seq, kCancel, 0, live[rng() % live.size()], 0, 0);
        } else {
            r = req(1, seq, kReduce, 0, live[rng() % live.size()], 0,
                    static_cast<Qty>(rng() % 5) + 1);
        }

        // What applying it once directly produces.
        OrderRequest o;
        o.type = static_cast<OrderType>(r.type);
        o.side = r.side == 0 ? Side::Buy : Side::Sell;
        o.id = r.id;
        o.price = r.price;
        o.qty = r.qty;
        scratch.clear();
        const Status want = direct.submit(o, scratch);

        std::optional<Response> got;
        while (!got) {
            if (rng() % 100 < 30) {  // request lost on the way in
                ++retransmits;
                continue;
            }
            const auto bytes = encode(r);
            auto out = gw.handle(bytes);
            if (rng() % 100 < 20) out = gw.handle(bytes);  // network duplicated the request
            if (out && rng() % 100 >= 30)
                got = decode_response(*out);  // reply lost 30%
            else
                ++retransmits;
        }
        ASSERT_EQ(got->seq, seq);
        ASSERT_EQ(got->status, static_cast<std::uint8_t>(want)) << "seq " << seq;
    }

    EXPECT_GT(retransmits, 500u);  // the loss model really happened
    EXPECT_EQ(gw.stats().applied, 4000u);
    EXPECT_GT(gw.stats().duplicates_suppressed, 0u);
    EXPECT_EQ(gw.book().order_count(), direct.order_count());
    EXPECT_EQ(gw.book().best_bid(), direct.best_bid());
    EXPECT_EQ(gw.book().best_ask(), direct.best_ask());
    EXPECT_EQ(gw.book().check_invariants(), "");
}

TEST(Gateway, StatsJsonHasCounters) {
    Gateway gw(64);
    send(gw, req(1, 1, kLimit, 1, 1, 500, 5));
    const std::string j = gw.stats_json();
    EXPECT_NE(j.find("\"applied\":1"), std::string::npos) << j;
    EXPECT_NE(j.find("\"invariants_ok\":true"), std::string::npos) << j;
}

}  // namespace

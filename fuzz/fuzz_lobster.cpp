// libFuzzer target: arbitrary bytes as a LOBSTER message file.
//
// Properties checked on every input:
//   1. parse_line and to_request never crash or hit undefined behaviour.
//   2. A full replay (inline mode, tiny order pool so capacity paths are hit, full
//      invariant check after every request) never reports a broken book.
//   3. Counters are consistent: every non-blank line is exactly one of
//      malformed, skipped or an engine request.

#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <memory>
#include <string_view>

#include "tickmatch/lobster.hpp"
#include "tickmatch/replay.hpp"

extern "C" int LLVMFuzzerTestOneInput(const std::uint8_t* data, std::size_t size) {
    if (size > (1u << 16)) return 0;  // keep each run fast
    const std::string_view text(reinterpret_cast<const char*>(data), size);

    tickmatch::OrderId synthetic = tickmatch::lobster::kSyntheticIdBase;
    std::size_t pos = 0;
    while (pos < text.size()) {
        std::size_t eol = text.find('\n', pos);
        if (eol == std::string_view::npos) eol = text.size();
        if (const auto msg = tickmatch::lobster::parse_line(text.substr(pos, eol - pos))) {
            (void)tickmatch::lobster::to_request(*msg, synthetic);
        }
        pos = eol + 1;
    }

    tickmatch::ReplayOptions opt;
    opt.mode = tickmatch::ReplayMode::Inline;
    opt.book_capacity = 64;
    opt.check_every = 1;
    const auto stats =
        std::make_unique<tickmatch::ReplayStats>(tickmatch::replay_lobster(text, opt));
    if (!stats->invariants_ok) std::abort();
    if (stats->malformed + stats->skipped + stats->requests != stats->lines) std::abort();
    return 0;
}

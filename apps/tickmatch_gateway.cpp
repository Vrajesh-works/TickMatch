// UDP front end for the matching engine (Linux/POSIX). One thread, one socket:
// receive a datagram, hand it to tickmatch::gateway::Gateway, send the reply.
// The wire protocol and its delivery guarantees are documented in
// include/tickmatch/gateway.hpp.

#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

#include <atomic>
#include <cerrno>
#include <csignal>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <string>
#include <string_view>

#include "tickmatch/gateway.hpp"

namespace {

std::atomic<bool> g_stop{false};

void on_signal(int) {
    g_stop.store(true);
}

void usage(std::ostream& os) {
    os << "usage: tickmatch_gateway [options]\n"
          "  --bind ADDR           IPv4 address to listen on (default 127.0.0.1)\n"
          "  --port N              UDP port, 0 picks a free one (default 9000)\n"
          "  --capacity N          max resting orders (default 1048576)\n"
          "  --sessions N          max client sessions (default 1024)\n"
          "  --stats-json FILE     write counters here on shutdown (SIGINT or SIGTERM)\n"
          "The chosen port is printed as 'listening <addr> <port>' once the socket is bound.\n";
}

}  // namespace

int main(int argc, char** argv) {
    std::string bind_addr = "127.0.0.1";
    std::string stats_path;
    unsigned long port = 9000;
    std::size_t capacity = std::size_t{1} << 20;
    std::size_t sessions = 1024;

    for (int i = 1; i < argc; ++i) {
        const std::string_view arg = argv[i];
        auto value = [&]() -> const char* {
            if (i + 1 >= argc) {
                std::cerr << "missing value for " << arg << "\n";
                std::exit(2);
            }
            return argv[++i];
        };
        auto number = [&]() -> unsigned long {
            char* end = nullptr;
            const unsigned long n = std::strtoul(value(), &end, 10);
            if (end == nullptr || *end != '\0') {
                std::cerr << "bad number for " << arg << "\n";
                std::exit(2);
            }
            return n;
        };
        if (arg == "--bind") {
            bind_addr = value();
        } else if (arg == "--port") {
            port = number();
        } else if (arg == "--capacity") {
            capacity = number();
        } else if (arg == "--sessions") {
            sessions = number();
        } else if (arg == "--stats-json") {
            stats_path = value();
        } else if (arg == "--help" || arg == "-h") {
            usage(std::cout);
            return 0;
        } else {
            std::cerr << "unknown option " << arg << "\n";
            usage(std::cerr);
            return 2;
        }
    }
    if (port > 65535) {
        std::cerr << "port out of range\n";
        return 2;
    }

    const int fd = ::socket(AF_INET, SOCK_DGRAM, 0);
    if (fd < 0) {
        std::perror("socket");
        return 1;
    }
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(static_cast<std::uint16_t>(port));
    if (::inet_pton(AF_INET, bind_addr.c_str(), &addr.sin_addr) != 1) {
        std::cerr << "bad address " << bind_addr << "\n";
        return 2;
    }
    if (::bind(fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) != 0) {
        std::perror("bind");
        return 1;
    }
    socklen_t len = sizeof(addr);
    ::getsockname(fd, reinterpret_cast<sockaddr*>(&addr), &len);

    // Wake up regularly so a signal can stop the loop.
    timeval tv{};
    tv.tv_usec = 100'000;
    ::setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));

    struct sigaction sa {};
    sa.sa_handler = on_signal;
    ::sigaction(SIGINT, &sa, nullptr);
    ::sigaction(SIGTERM, &sa, nullptr);

    tickmatch::gateway::Gateway gw(capacity, sessions);
    std::cout << "listening " << bind_addr << " " << ntohs(addr.sin_port) << std::endl;

    std::uint8_t buf[2048];
    while (!g_stop.load()) {
        sockaddr_in peer{};
        socklen_t peer_len = sizeof(peer);
        const ssize_t n =
            ::recvfrom(fd, buf, sizeof(buf), 0, reinterpret_cast<sockaddr*>(&peer), &peer_len);
        if (n < 0) {
            if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR) continue;
            std::perror("recvfrom");
            break;
        }
        const auto reply = gw.handle({buf, static_cast<std::size_t>(n)});
        if (reply) {
            ::sendto(fd, reply->data(), reply->size(), 0, reinterpret_cast<sockaddr*>(&peer),
                     peer_len);
        }
    }

    ::close(fd);
    const std::string json = gw.stats_json();
    if (!stats_path.empty()) std::ofstream(stats_path) << json << "\n";
    std::cout << json << std::endl;
    return gw.book().check_invariants().empty() ? 0 : 3;
}

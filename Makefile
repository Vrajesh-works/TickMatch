# One-command entry points. Local targets need a C++20 compiler, CMake >= 3.24
# and Ninja; `make docker` and `make docker-test` only need Docker.

BUILD ?= build/release
GENERATOR ?= Ninja
CMAKE_EXTRA ?=
FUZZ_CXX ?= clang++
FUZZ_CC ?= clang
JOBS ?= $(shell nproc 2>/dev/null || echo 4)

.PHONY: all build test coverage regress aarch64 gateway-test netns-test fuzz bench-compare unit integration bench demo asan tsan format format-check lint py-test docker docker-test clean

all: test

build:
	cmake -S . -B $(BUILD) -G $(GENERATOR) -DCMAKE_BUILD_TYPE=Release
	cmake --build $(BUILD) -j $(JOBS)

test: build
	ctest --test-dir $(BUILD) --output-on-failure -j $(JOBS)

unit: build
	ctest --test-dir $(BUILD) --output-on-failure -LE integration -j $(JOBS)

integration: build
	ctest --test-dir $(BUILD) --output-on-failure -L integration

bench: build
	$(BUILD)/bench/tickmatch_bench

demo: build
	REPLAY=$(BUILD)/apps/tickmatch_replay scripts/demo.sh

asan:
	cmake -S . -B build/asan -G $(GENERATOR) -DCMAKE_BUILD_TYPE=Debug -DTICKMATCH_SANITIZE=address,undefined -DTICKMATCH_BUILD_BENCHMARKS=OFF
	cmake --build build/asan -j $(JOBS)
	ctest --test-dir build/asan --output-on-failure -j $(JOBS)

# Newer kernels use high mmap ASLR entropy that older ThreadSanitizer runtimes
# reject; setarch -R disables ASLR for the build (test discovery runs the
# binary) and the test run.
tsan:
	cmake -S . -B build/tsan -G $(GENERATOR) -DCMAKE_BUILD_TYPE=RelWithDebInfo -DTICKMATCH_SANITIZE=thread -DTICKMATCH_BUILD_BENCHMARKS=OFF
	setarch $$(uname -m) -R cmake --build build/tsan -j $(JOBS)
	setarch $$(uname -m) -R ctest --test-dir build/tsan --output-on-failure -j $(JOBS)

# Line and branch coverage of include/ and src/ (tests and apps excluded), gated.
COV_MIN_LINES ?= 94
coverage:
	cmake -S . -B build/cov -G $(GENERATOR) -DCMAKE_BUILD_TYPE=Debug -DTICKMATCH_COVERAGE=ON -DTICKMATCH_BUILD_BENCHMARKS=OFF $(CMAKE_EXTRA)
	cmake --build build/cov -j $(JOBS)
	ctest --test-dir build/cov --output-on-failure -j $(JOBS)
	mkdir -p out
	gcovr --root . --filter 'include/' --filter 'src/' --exclude-throw-branches \
	    --txt --html-details out/coverage.html --json-summary out/coverage.json \
	    --fail-under-line $(COV_MIN_LINES) build/cov

# Cross-compile for aarch64 and run the whole suite under qemu-user.
aarch64:
	cmake -S . -B build/aarch64 -G $(GENERATOR) -DCMAKE_BUILD_TYPE=Release -DCMAKE_TOOLCHAIN_FILE=cmake/aarch64-linux-gnu.cmake -DTICKMATCH_BUILD_BENCHMARKS=OFF $(CMAKE_EXTRA)
	cmake --build build/aarch64 -j $(JOBS)
	ctest --test-dir build/aarch64 --output-on-failure -j $(JOBS)
	file build/aarch64/apps/tickmatch_replay

# UDP gateway: real server process, loopback sockets, loss/duplication/reordering proxy.
gateway-test: build
	cd client && TICKMATCH_GATEWAY=$(abspath $(BUILD))/apps/tickmatch_gateway python3 -m pytest tests/test_udp_gateway.py -q \
	    --junitxml=../out/junit-gateway.xml

# Same fault scenarios with real packet loss between Linux network namespaces (needs sudo).
netns-test: build
	sudo env GATEWAY=$(abspath $(BUILD))/apps/tickmatch_gateway scripts/netns_fault_test.sh

# libFuzzer (needs clang and its fuzzer runtime). Replays the committed seed corpus, then
# fuzzes each target for FUZZ_SECONDS. New inputs go to out/fuzz, never into fuzz/corpus
# (libFuzzer writes to the FIRST corpus directory, so the output directory is listed first).
FUZZ_SECONDS ?= 30
fuzz:
	cmake -S . -B build/fuzz -G $(GENERATOR) -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=$(FUZZ_CXX) -DCMAKE_C_COMPILER=$(FUZZ_CC) -DTICKMATCH_BUILD_FUZZERS=ON -DTICKMATCH_BUILD_BENCHMARKS=OFF $(CMAKE_EXTRA)
	cmake --build build/fuzz -j $(JOBS)
	ctest --test-dir build/fuzz -L fuzz --output-on-failure
	for t in lobster gateway; do \
	    mkdir -p out/fuzz/$$t; \
	    build/fuzz/fuzz/tickmatch_fuzz_$$t out/fuzz/$$t fuzz/corpus/$$t -max_total_time=$(FUZZ_SECONDS) -artifact_prefix=out/fuzz/$$t/ || exit 1; \
	done

# Benchmark regression check between two Google Benchmark JSON files (same machine, same job).
bench-compare:
	cd client && python3 -m tickmatch_client.compare_bench $(abspath $(BASE_JSON)) $(abspath $(HEAD_JSON))

# Differential regression: drive the real binary, compare with the Python oracle, write JUnit XML.
regress: build
	mkdir -p out
	cd client && TICKMATCH_REPLAY=$(abspath $(BUILD))/apps/tickmatch_replay python3 -m pytest tests/test_regression.py -q \
	    --junitxml=../out/junit-regression.xml

CXX_SOURCES = $(shell git ls-files '*.cpp' '*.hpp')

format:
	clang-format -i $(CXX_SOURCES)
	cd client && ruff format .

format-check:
	clang-format --dry-run --Werror $(CXX_SOURCES)

lint: format-check
	cd client && ruff check . && ruff format --check .

py-test:
	cd client && python3 -m pytest -q

docker:
	mkdir -p out
	HOST_UID=$$(id -u) HOST_GID=$$(id -g) docker compose up --build demo

docker-test:
	docker build --target build -t tickmatch:build .

clean:
	rm -rf build out

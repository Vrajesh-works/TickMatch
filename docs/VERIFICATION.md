# TickMatch Verification Plan

This document says what the engine must do, how each requirement is checked,
and how a failure is investigated. It is written the way a test plan for a
hardware or firmware component would be: numbered requirements, a trace from
each one to the tests that check it, explicit exit criteria, and a record of
what the checks can and cannot catch.

## Scope

Unit under test: the `tickmatch` library (`OrderBook`, `SpscQueue`,
`LatencyHistogram`, LOBSTER parser, replay engine) and the `tickmatch_replay`
binary. Out of scope: network protocols, persistence, multiple instruments.

## Verification layers

| Layer | Where | What it adds |
| --- | --- | --- |
| L1 Unit | `tests/test_*.cpp` | One rule per test, exact expected values |
| L2 Differential fuzz (C++) | `tests/test_fuzz.cpp` | 240k random operations compared fill by fill with a `std::map` reference, invariants checked after every step |
| L3 Differential regression (system) | `client/tests/test_regression.py` | The real binary, both modes, compared with an independent Python oracle (`client/tickmatch_client/oracle.py`) on generated, adversarial and hand-written streams |
| L4 Sanitizers | CI jobs `asan`, `tsan` | Memory errors, undefined behaviour and data races under L1 to L3 |
| L5 Coverage | `make coverage` | Shows which lines no layer reaches; gated in CI |
| L5b Second architecture | CI job `aarch64`, `make aarch64` | The same C++ suite and the Python regression run on a cross-compiled 64-bit Arm binary under `qemu-user` (BlueField cores are Arm) |
| L5c Network faults | `make gateway-test`, `make netns-test`, CI job `gateway` | UDP gateway driven under loss, duplication, delay and reordering; final book compared with the oracle |
| L5d Fuzzing | `fuzz/`, `make fuzz`, CI job `fuzz` | libFuzzer with ASan and UBSan on the LOBSTER parser plus full replay (book invariants checked after every request) and on arbitrary datagram sequences to the gateway; the seed corpus is replayed as a CTest test |
| L6 Performance | `bench/`, CI jobs `build-test` (smoke) and `bench-gate` | Smoke run everywhere; on pull requests the base and head are built and benchmarked on the same runner and a slowdown above 50% fails |

## Requirements and trace

| ID | Requirement | Checked by |
| --- | --- | --- |
| R1 | Orders match by price priority, then time priority within a level | `OrderBookTest.PricePriorityAcrossLevels`, `TimePriorityWithinLevel`, `SellSideSweepsBidsHighestFirst`; fuzz; regression `fifo_across_partial_fill`, `sweep_multiple_levels` |
| R2 | A trade executes at the resting (maker) order's price | `AggressiveLimitFullyFillsAtMakerPrice`; fuzz fill comparison; oracle comparison of `volume` |
| R3 | The book is never crossed (best bid < best ask) after any request | `check_invariants` after every fuzz step; `--check-every` in replay tests; invariants checked at the end of every regression run |
| R4 | Quantity is conserved: submitted = filled + cancelled + resting | Ledger in `tests/test_fuzz.cpp` |
| R5 | A market order never rests; its unfilled remainder is cancelled | `MarketOrderFillsAndNeverRests`, `MarketOrderRemainderCancelled`, `MarketOrderOnEmptySideIsCancelled`; regression `market_on_empty_book` |
| R6 | Reduce keeps time priority; reducing to zero removes the order | `ReduceKeepsTimePriority`, `ReduceToZeroRemoves`; regression `reduce_to_zero_and_oversize` |
| R7 | Duplicate live ids, unknown ids, zero sizes and oversize reduces are rejected and counted, never applied | `DuplicateLiveIdRejected`, `CancelUnknownAndDoubleCancelRejected`, `ZeroQuantityRejected`, `ReduceInvalidAmountsRejected`; regression `duplicate_and_unknown_ids` |
| R8 | A full order pool rejects new orders and recovers when space frees | `PoolExhaustionRejectsAndRecovers`; fuzz seeds 5 and 6; regression `test_small_pool_rejects_instead_of_growing` |
| R9 | The SPSC queue preserves order and loses nothing across two threads | `TwoThreadsPreserveOrderWithoutLoss` (also under TSan); `WrapsAroundManyTimes` |
| R10 | Malformed input is counted and skipped, never fatal; unsupported event types are skipped | `LobsterParse.RejectsMalformed`; regression `malformed_counted_not_fatal`, `skipped_event_types`, `crlf_line_endings`, `blank_lines_ignored` |
| R11 | Replay results do not depend on the mode (inline or pipeline) | Every L3 test runs both modes against the same oracle |
| R12 | Every LOBSTER execution hits the order the file names | Integration test on the committed sample; `test_every_generated_execution_hits_the_named_order` |
| R13 | Histogram percentiles are within the documented relative error | `RelativeErrorBounded`, `PercentilesTrackExactWithinError` |
| R14 | A bad invocation fails with a distinct exit code | `test_missing_input_is_an_error` (exit 1), `test_unknown_flag_is_a_usage_error` (exit 2) |
| R15 | A UDP request is applied to the book exactly once, however many times the datagram is lost, duplicated, delayed or reordered | `Gateway.ExactlyOnceUnderLossAndDuplication` (unit, simulated network); `test_exactly_once_under_faults` (real process, user-space fault proxy); `scripts/netns_fault_test.sh` (real kernel packet loss between network namespaces) |
| R16 | A retransmitted request gets the original reply without touching the book; an out-of-sequence request is refused and not applied | `RetransmissionGetsCachedReplyAndIsNotReapplied`, `StaleOldRequestIsRejectedNotReplayed`, `SequenceGapIsRejectedAndNothingApplied`, `NewSessionMustStartAtOne` |
| R17 | Malformed datagrams, unknown types and excess sessions never crash or corrupt the gateway | `MalformedDatagramIsDroppedWithoutReply`, `UnknownTypeAndSideAreBadRequestsThatConsumeTheSequence`, `SessionLimitRefusesNewSessionsButServesExisting`, `test_garbage_datagrams_do_not_disturb_the_gateway`, `test_cli_errors` |
| R18 | No byte sequence crashes the parser, breaks the book invariants in replay, or crashes the gateway; a retransmission always gets the byte-identical cached reply | `fuzz/fuzz_lobster.cpp`, `fuzz/fuzz_gateway.cpp`, `fuzz.corpus.*` CTest tests, CI job `fuzz` |
| R19 | A change that makes the matching path markedly slower is caught before merge | CI job `bench-gate`, `tickmatch_client/compare_bench.py` and its tests |

## Exit criteria

A change is releasable when all of these hold:

1. All C++ tests pass on gcc and clang (L1, L2).
2. ASan, UBSan and TSan jobs are clean, and the aarch64 job passes.
3. `make regress` passes for every seed in the default set (L3).
4. Line coverage of `include/` and `src/` is at least `COV_MIN_LINES` (94).
5. The benchmark smoke run completes.

## Triage workflow

When L3 reports a mismatch:

1. The test id carries the generator and seed. Regenerate the stream:
   `python -m tickmatch_client.gen_chaos --messages N --seed S --out bad.csv`
2. Shrink it: `python -m tickmatch_client.minimize --input bad.csv --out min.csv`.
   The tool keeps removing lines while the same counters still disagree and
   prints the remaining lines with a `tickmatch_replay` command.
3. Read the minimal stream against the oracle's rule for the disagreeing
   counter, decide which side is wrong, and add the minimal stream to
   `SCENARIOS` in `test_regression.py` so it stays fixed.
4. If the failing area has a unit-level rule, add an L1 test as well.

## What the checks have been shown to catch

Checks that never fail prove little, so each change to the suite is tried
against a deliberately broken engine.

| Injected defect (scratch copy, not committed) | Caught by | Result |
| --- | --- | --- |
| Limit orders no longer match at an equal price (`<=` changed to `<` in the crossing test) | L3 with `gen_chaos` | Detected on the first seed tried; the minimizer reduced a 3,000 line stream to 5 lines |
| Gateway answers a retransmitted request by applying it again instead of replaying the cached reply | `test_exactly_once_under_faults` (loss, duplication) and `scripts/netns_fault_test.sh` | Both fail with fills and volume that differ from the oracle |
| Same defect | L3 with `gen_lobster` only | **Not detected.** That generator never emits a crossing limit order. This gap is why `gen_chaos` exists. The C++ fuzz test (L2) does catch it. |

## Known limits

- `netem` (delay and reordering in the kernel) is not available in every
  kernel, including the one this was developed on. Delay and reordering are
  therefore always exercised by the user-space proxy, and by `netem` only
  where the kernel has it. Packet loss runs in real network namespaces via
  iptables everywhere.
- The gateway is stop-and-wait with one outstanding request per session and no
  persistence. It shows delivery semantics under faults, not throughput, and a
  gateway restart forgets sessions.

- The aarch64 job runs on an x86 host under QEMU user emulation. It proves the
  code builds and behaves correctly on the Arm instruction set and ABI. It
  does not reproduce Arm's weaker memory ordering, so it cannot expose a
  missing barrier in the SPSC queue, and it says nothing about Arm timing.
  Real Arm hardware would be needed for both.
- The oracle and the engine share one author and one reading of the rules in
  `docs/PLAN.md`. A misreading of how LOBSTER defines an event would be copied
  into both. Replay of real LOBSTER sample days is listed as future work for
  that reason.
- The `check_invariants` failure branches in `src/order_book.cpp` are the
  largest uncovered block. They run only when the book is already corrupt, so
  covering them needs a test that corrupts internal state on purpose.
- Latency numbers come from one laptop inside a container and say nothing
  about other hardware.

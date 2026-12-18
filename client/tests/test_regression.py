"""Regression suite: drive the real tickmatch_replay binary and compare with the Python oracle.

Run:   cd client && python -m pytest tests/test_regression.py --junitxml=../out/junit.xml
Tune:  --tm-seeds N --tm-messages M  (or TM_SEEDS / TM_MESSAGES)
A failing seed is printed in the test id; reproduce with
`python -m tickmatch_client.gen_lobster --messages M --seed S --out repro.csv`
then `python -m tickmatch_client.minimize --input repro.csv --out min.csv`.
"""

import pytest

from tickmatch_client import gen_chaos, gen_lobster, oracle
from tickmatch_client.harness import mismatches, run_binary

pytestmark = pytest.mark.regression


def pytest_generate_tests(metafunc):
    if "seed" in metafunc.fixturenames:
        metafunc.parametrize("seed", range(1, metafunc.config.getoption("--tm-seeds") + 1), ids=lambda s: f"seed{s}")


@pytest.mark.parametrize("mode", ["inline", "pipeline"])
def test_generated_stream_matches_oracle(binary, request, seed, mode):
    n = request.config.getoption("--tm-messages")
    lines = list(gen_lobster.generate(n, seed=seed))
    assert mismatches(lines, binary, mode) == {}, f"repro: gen_lobster --messages {n} --seed {seed}"


@pytest.mark.parametrize("mode", ["inline", "pipeline"])
def test_adversarial_stream_matches_oracle(binary, request, seed, mode):
    """Crossing limits, bad ids, oversize reduces, malformed lines: no consistency guarantees."""
    n = request.config.getoption("--tm-messages")
    lines = list(gen_chaos.generate(n, seed=seed))
    assert mismatches(lines, binary, mode) == {}, f"repro: gen_chaos --messages {n} --seed {seed}"


def test_every_generated_execution_hits_the_named_order(binary, seed):
    lines = list(gen_lobster.generate(10_000, seed=seed))
    res = run_binary(lines, binary)
    assert res.ok
    assert res.summary["executions"] > 0
    assert res.summary["executions"] == res.summary["executions_matched"]
    assert res.summary["reject_unknown_id"] + res.summary["reject_duplicate_id"] + res.summary["reject_invalid"] == 0


# Hand-written edge cases. Each pins one rule from docs/VERIFICATION.md.
SCENARIOS = {
    "empty_input": [],
    "crlf_line_endings": ["1.0,1,1,100,1000100,-1\r", "2.0,4,1,100,1000100,-1\r"],
    "blank_lines_ignored": ["", "1.0,1,1,10,500,1", "", "2.0,3,1,10,500,1"],
    "malformed_counted_not_fatal": ["garbage", "1,1,1,10,500", "1,9,1,10,500,1", "1,1,1,10,500,1"],
    "skipped_event_types": ["1,5,1,10,500,1", "1,6,1,10,500,1", "1,7,1,0,0,1"],
    "sweep_multiple_levels": ["1,1,1,5,500,-1", "2,1,2,5,501,-1", "3,1,3,12,502,1"],
    "fifo_across_partial_fill": ["1,1,1,10,500,-1", "2,1,2,10,500,-1", "3,4,1,10,500,-1", "4,4,2,10,500,-1"],
    "duplicate_and_unknown_ids": ["1,1,1,10,500,1", "2,1,1,10,500,1", "3,3,9,0,0,1", "4,2,9,1,0,1"],
    "reduce_to_zero_and_oversize": ["1,1,1,10,500,1", "2,2,1,11,0,1", "3,2,1,10,0,1", "4,3,1,0,0,1"],
    "market_on_empty_book": ["1,4,1,10,500,1"],
    "negative_and_extreme_prices": ["1,1,1,1,-5,1", "2,1,2,1,9223372036854775807,-1"],
    "max_quantity": ["1,1,1,4294967295,500,-1", "2,4,1,4294967295,500,-1"],
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
@pytest.mark.parametrize("mode", ["inline", "pipeline"])
def test_scenario(binary, name, mode):
    lines = SCENARIOS[name]
    assert mismatches(lines, binary, mode) == {}
    # The oracle itself must not be vacuous: report what the scenario exercised.
    assert oracle.replay(lines).lines == len([ln for ln in lines if ln.strip("\r")])


def test_small_pool_rejects_instead_of_growing(binary):
    lines = [f"{i},1,{i},5,{100 + i},1" for i in range(1, 21)]
    res = run_binary(lines, binary, extra=["--capacity", "8"])
    assert res.ok
    assert res.summary["resting_orders"] == 8
    assert res.summary["reject_invalid"] == 12
    assert oracle.diff(oracle.replay(lines, capacity=8), res.summary) == {}


def test_missing_input_is_an_error(binary):
    import subprocess

    proc = subprocess.run([str(binary), "--input", "/nonexistent/file.csv"], capture_output=True, text=True)
    assert proc.returncode == 1
    assert "cannot open" in proc.stderr


def test_unknown_flag_is_a_usage_error(binary):
    import subprocess

    assert subprocess.run([str(binary), "--bogus"], capture_output=True).returncode == 2

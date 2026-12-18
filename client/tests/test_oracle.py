import pytest

from tickmatch_client import gen_lobster, oracle


def run(*lines, **kw):
    return oracle.replay(list(lines), **kw)


def test_limit_rests_then_crosses_at_maker_price():
    s = run("1.0,1,1,100,1000100,-1", "2.0,1,2,40,1000200,1")
    assert (s.fills, s.volume, s.resting_orders) == (1, 40, 1)
    assert (s.best_bid, s.best_ask) == (None, 1000100)


def test_time_priority_within_level():
    s = run("1,1,1,10,500,-1", "2,1,2,10,500,-1", "3,4,1,10,500,-1")
    assert (s.executions, s.executions_matched) == (1, 1)


def test_execution_against_wrong_order_is_not_matched():
    s = run("1,1,1,10,500,-1", "2,1,2,10,500,-1", "3,4,2,10,500,-1")
    assert (s.executions, s.executions_matched) == (1, 0)


def test_rejects_are_classified():
    s = run(
        "1,1,1,10,500,1",
        "2,1,1,10,500,1",  # duplicate id
        "3,1,2,0,500,1",  # zero size
        "4,3,99,0,0,1",  # unknown cancel
        "5,2,1,11,0,1",  # reduce more than remaining
        "6,2,77,1,0,1",  # reduce unknown
    )
    assert (s.reject_duplicate_id, s.reject_invalid, s.reject_unknown_id) == (1, 2, 2)


def test_reduce_keeps_priority_and_full_reduce_removes():
    s = run("1,1,1,10,500,-1", "2,1,2,10,500,-1", "3,2,1,4,500,-1", "4,4,1,6,500,-1")
    assert s.executions_matched == 1
    s = run("1,1,1,10,500,-1", "2,2,1,10,500,-1")
    assert s.resting_orders == 0


def test_skipped_and_malformed_lines():
    s = run("1,5,1,10,500,1", "1,6,1,10,500,1", "1,7,1,0,0,1", "nonsense", "1,1,1,10,500,2", "", "\r")
    assert (s.lines, s.skipped, s.malformed, s.messages) == (5, 3, 2, 0)


def test_capacity_rejects_when_full():
    s = run("1,1,1,5,100,1", "2,1,2,5,101,1", "3,1,3,5,102,1", capacity=2)
    assert (s.resting_orders, s.reject_invalid) == (2, 1)


def test_generated_streams_are_fully_matched_by_the_oracle():
    lines = list(gen_lobster.generate(5_000, seed=5))
    s = oracle.replay(lines)
    assert s.executions > 0
    assert s.executions == s.executions_matched
    assert s.reject_unknown_id == s.reject_duplicate_id == s.reject_invalid == 0


@pytest.mark.parametrize("bad", ["1,1,1,10,500", "x,1,1,10,500,1", "1,8,1,10,500,1", "1,1,1,-1,500,1"])
def test_malformed_variants(bad):
    assert run(bad).malformed == 1


def test_chaos_stream_exercises_every_path():
    from tickmatch_client import gen_chaos

    s = oracle.replay(list(gen_chaos.generate(20_000, seed=2)))
    for key in ("fills", "malformed", "skipped", "reject_unknown_id", "reject_duplicate_id", "reject_invalid"):
        assert getattr(s, key) > 0, key
    assert 0 < s.executions_matched < s.executions

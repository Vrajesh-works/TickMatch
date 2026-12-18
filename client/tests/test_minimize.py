import pytest

from tickmatch_client.minimize import ddmin


def test_shrinks_to_the_single_culprit():
    lines = [f"l{i}" for i in range(200)]
    assert ddmin(lines, lambda c: "l137" in c) == ["l137"]


def test_keeps_interacting_pair():
    lines = [f"l{i}" for i in range(64)]
    assert sorted(ddmin(lines, lambda c: "l3" in c and "l50" in c)) == ["l3", "l50"]


def test_order_dependent_failure_is_preserved():
    lines = [f"l{i}" for i in range(40)]

    def fails(c):
        return "l5" in c and "l20" in c and c.index("l5") < c.index("l20")

    assert ddmin(lines, fails) == ["l5", "l20"]


def test_refuses_input_that_does_not_fail():
    with pytest.raises(ValueError):
        ddmin(["a", "b"], lambda c: False)

import json

import pytest

from tickmatch_client import compare_bench as cb


def bench_file(tmp_path, name, entries, aggregates=False):
    benchmarks = []
    for n, ns in entries.items():
        if aggregates:
            benchmarks.append(
                {
                    "name": f"{n}_mean",
                    "run_name": n,
                    "run_type": "aggregate",
                    "aggregate_name": "mean",
                    "real_time": ns * 9,
                    "time_unit": "ns",
                }
            )
            benchmarks.append(
                {
                    "name": f"{n}_median",
                    "run_name": n,
                    "run_type": "aggregate",
                    "aggregate_name": "median",
                    "real_time": ns,
                    "time_unit": "ns",
                }
            )
        else:
            benchmarks.append({"name": n, "run_name": n, "run_type": "iteration", "real_time": ns, "time_unit": "ns"})
    path = tmp_path / name
    path.write_text(json.dumps({"benchmarks": benchmarks}))
    return path


def test_median_is_preferred_over_mean(tmp_path):
    f = bench_file(tmp_path, "a.json", {"BM_x": 100.0}, aggregates=True)
    assert cb.load(f) == {"BM_x": 100.0}


def test_units_are_normalised(tmp_path):
    p = tmp_path / "u.json"
    p.write_text(
        json.dumps({"benchmarks": [{"name": "BM_a", "run_type": "iteration", "real_time": 1.5, "time_unit": "us"}]})
    )
    assert cb.load(p) == {"BM_a": 1500.0}


def test_no_regression_passes(tmp_path):
    base = bench_file(tmp_path, "b.json", {"BM_a": 100.0, "BM_b": 1000.0})
    head = bench_file(tmp_path, "h.json", {"BM_a": 110.0, "BM_b": 900.0})
    assert cb.main([str(base), str(head)]) == 0


def test_slowdown_beyond_threshold_fails(tmp_path, capsys):
    base = bench_file(tmp_path, "b.json", {"BM_a": 100.0})
    head = bench_file(tmp_path, "h.json", {"BM_a": 160.0})
    assert cb.main([str(base), str(head), "--threshold", "0.35"]) == 1
    assert "REGRESSION" in capsys.readouterr().out


def test_tiny_absolute_change_is_ignored(tmp_path):
    base = bench_file(tmp_path, "b.json", {"BM_hist": 2.0})
    head = bench_file(tmp_path, "h.json", {"BM_hist": 4.0})  # +100% but 2 ns
    assert cb.main([str(base), str(head)]) == 0


def test_new_and_removed_benchmarks_do_not_fail(tmp_path, capsys):
    base = bench_file(tmp_path, "b.json", {"BM_old": 100.0, "BM_keep": 100.0})
    head = bench_file(tmp_path, "h.json", {"BM_new": 100.0, "BM_keep": 100.0})
    assert cb.main([str(base), str(head)]) == 0
    out = capsys.readouterr().out
    assert "new" in out and "removed" in out


def test_unreadable_input_is_exit_2(tmp_path):
    good = bench_file(tmp_path, "g.json", {"BM_a": 1.0})
    assert cb.main([str(good), str(tmp_path / "missing.json")]) == 2
    empty = tmp_path / "e.json"
    empty.write_text(json.dumps({"benchmarks": []}))
    assert cb.main([str(good), str(empty)]) == 2


@pytest.mark.parametrize("ratio,expected", [(1.34, 0), (1.36, 1)])
def test_threshold_boundary(tmp_path, ratio, expected):
    base = bench_file(tmp_path, "b.json", {"BM_a": 1000.0})
    head = bench_file(tmp_path, "h.json", {"BM_a": 1000.0 * ratio})
    assert cb.main([str(base), str(head), "--threshold", "0.35"]) == expected

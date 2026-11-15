"""PC-08: the statistics of Monte-Carlo batches, against hand-calculated examples and published t-table values."""
import math

import pytest

from supplymind import mcstats as S


def test_percentiles_use_linear_interpolation_of_order_statistics():
    xs = [1.0, 2.0, 3.0, 4.0, 5.0]
    assert S.percentile(xs, 50) == 3.0
    assert S.percentile(xs, 25) == 2.0 and S.percentile(xs, 75) == 4.0            # h = 4 * 0.25 = 1 -> x[1]
    assert S.percentile(xs, 5) == pytest.approx(1.2)                              # h = 0.2 -> 1 + 0.2 * (2 - 1)
    assert S.percentile(xs, 95) == pytest.approx(4.8)
    assert S.percentile([1.0, 2.0, 3.0, 4.0], 50) == 2.5                          # even n: mean of the middle two
    assert S.percentile([7.0], 95) == 7.0


@pytest.mark.parametrize("df,q", [(1, 12.7062047), (2, 4.3026527), (4, 2.7764451), (9, 2.2621572), (29, 2.0452296), (120, 1.9799304)])
def test_t_quantile_matches_published_tables_at_97_5_percent(df, q):
    assert S.t_quantile(0.975, df) == pytest.approx(q, abs=2e-6)


def test_t_quantile_other_levels_and_symmetry():
    assert S.t_quantile(0.95, 9) == pytest.approx(1.8331129, abs=2e-6)             # 90 % two-sided
    assert S.t_quantile(0.995, 9) == pytest.approx(3.2498355, abs=2e-6)            # 99 % two-sided
    assert S.t_cdf(0.0, 5) == pytest.approx(0.5) and S.t_cdf(-1.3, 7) == pytest.approx(1 - S.t_cdf(1.3, 7))
    with pytest.raises(ValueError):
        S.t_quantile(0.4, 5)


def test_describe_by_hand_for_one_to_five():
    d = S.describe([1, 2, 3, 4, 5], 0.95)
    assert d["n"] == 5 and d["excluded"] == 0 and d["mean"] == 3.0 and d["median"] == 3.0 and d["min"] == 1.0 and d["max"] == 5.0
    assert d["sd"] == pytest.approx(math.sqrt(2.5))                                # sample sd: sum of squares 10 / (5 - 1)
    assert (d["p5"], d["p25"], d["p75"], d["p95"]) == pytest.approx((1.2, 2.0, 4.0, 4.8))
    half = 2.7764451 * math.sqrt(2.5) / math.sqrt(5)                               # t(0.975, 4) * s / sqrt(n)
    assert d["ci"]["low"] == pytest.approx(3.0 - half, abs=1e-5) and d["ci"]["high"] == pytest.approx(3.0 + half, abs=1e-5)
    assert d["ci"]["level"] == 0.95 and d["ci"]["status"] == "few_samples"           # fewer than 10 trials is flagged


def test_a_larger_sample_has_an_ordinary_interval_and_a_higher_level_is_wider():
    xs = list(range(1, 21))                                                         # mean 10.5, sample variance 35
    d95, d99 = S.describe(xs, 0.95), S.describe(xs, 0.99)
    half = 2.0930241 * math.sqrt(35) / math.sqrt(20)                                # t(0.975, 19)
    assert d95["ci"]["status"] == "ok" and d95["ci"]["low"] == pytest.approx(10.5 - half, abs=1e-5)
    assert d99["ci"]["high"] - d99["ci"]["low"] > d95["ci"]["high"] - d95["ci"]["low"]


def test_missing_and_non_finite_values_are_excluded_and_counted_never_zero():
    d = S.describe([1, None, 3, float("nan"), float("inf"), "x", True], 0.95)
    assert d["n"] == 2 and d["excluded"] == 5 and d["mean"] == 2.0                  # booleans are not numbers here
    e = S.describe([None, float("nan")])
    assert e["n"] == 0 and e["mean"] is None and e["median"] is None and e["sd"] is None and e["ci"]["status"] == "insufficient_samples"


def test_one_sample_and_identical_samples_are_reported_honestly():
    one = S.describe([4.0])
    assert one["n"] == 1 and one["mean"] == 4.0 and one["sd"] is None and one["ci"]["low"] is None and one["ci"]["status"] == "insufficient_samples"
    same = S.describe([2.0] * 12)
    assert same["sd"] == 0.0 and same["ci"] == {"level": 0.95, "method": "student_t", "low": 2.0, "high": 2.0, "status": "degenerate"}


def test_paired_differences_by_hand():
    # baseline 10, 12, 14 vs treatment 11, 15, 14 -> differences 1, 3, 0
    p = S.describe_paired([(10, 11), (12, 15), (14, 14)], higher_is_better=True)
    assert p["n"] == 3 and p["mean_baseline"] == 12.0 and p["mean_treatment"] == pytest.approx(40 / 3)
    d = p["diff"]
    assert d["mean"] == pytest.approx(4 / 3) and d["median"] == 1.0 and d["sd"] == pytest.approx(math.sqrt(14 / 6))
    assert (p["better"], p["worse"], p["ties"]) == (2, 0, 1) and p["fraction_better"] == pytest.approx(2 / 3)
    half = 4.3026527 * math.sqrt(14 / 6) / math.sqrt(3)                             # t(0.975, 2) s / sqrt(n)
    assert d["ci"]["low"] == pytest.approx(4 / 3 - half, abs=1e-5) and d["ci"]["high"] == pytest.approx(4 / 3 + half, abs=1e-5)


def test_the_direction_decides_which_difference_is_better_and_none_reports_no_winner():
    pairs = [(5, 3), (5, 6), (5, 5), (5, 4)]                                        # differences -2, +1, 0, -1
    lower = S.describe_paired(pairs, higher_is_better=False)
    assert (lower["better"], lower["worse"], lower["ties"], lower["fraction_better"]) == (2, 1, 1, 0.5)
    higher = S.describe_paired(pairs, higher_is_better=True)
    assert (higher["better"], higher["worse"], higher["ties"], higher["fraction_better"]) == (1, 2, 1, 0.25)
    none = S.describe_paired(pairs, higher_is_better=None)
    assert none["better"] is None and none["fraction_better"] is None and none["diff"]["mean"] == pytest.approx(-0.5)


def test_a_pair_with_a_missing_member_is_dropped_as_a_pair():
    p = S.describe_paired([(1, 2), (None, 5), (3, float("nan")), (4, 4)], higher_is_better=True)
    assert p["n"] == 2 and p["excluded_pairs"] == 2 and p["diff"]["mean"] == 0.5 and p["mean_baseline"] == 2.5
    empty = S.describe_paired([], True)
    assert empty["n"] == 0 and empty["diff"]["mean"] is None and empty["fraction_better"] is None


def test_sample_size_warnings():
    assert "no completed" in S.sample_warnings(0, False)[0]
    assert "single trial" in S.sample_warnings(1, False)[0]
    assert "very unreliable" in S.sample_warnings(5, True)[0]
    assert "roughly normal" in S.sample_warnings(20, True)[0]
    assert S.sample_warnings(30, True) == []

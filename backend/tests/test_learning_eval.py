"""PC-12 Stage A evaluation (supplymind/learning_eval.py): paired non-inferiority, the margins, the family decision and the decomposition.

Expected values are written by hand: the df = 29 one-sided critical value 2.045230 (standard t table) gives the exact boundary of the construction d_i = m + (-1)^i (n = 30, so s = sqrt(30/29),
SE = 1/sqrt(29) = 0.185695 and the critical mean is m = 2.045230 x 0.185695 = 0.379786); the df = 3 critical values 3.182 (0.025) and 4.541 (0.01); literal decomposition numbers.
No expected value is computed with the module under test. Each test names the defect it is meant to catch.
"""
import math

import pytest

from supplymind import learning_eval as L

CRIT29 = 2.045230                                          # t(0.975, 29): one-sided 0.025
M_CRIT = CRIT29 / math.sqrt(29)                            # 0.379786: the mean of m + (-1)^i at which t equals CRIT29 with delta = 0


def alt(m, n=30):
    """n differences m + 1, m - 1, m + 1, ... (mean m, sample standard deviation sqrt(n / (n - 1)))."""
    return [m + (1.0 if i % 2 == 0 else -1.0) for i in range(n)]


def test_the_boundary_of_the_non_inferiority_test_sits_at_the_critical_value():
    """Catches a wrong tail, a wrong degrees-of-freedom or a mis-scaled standard error: at the critical mean 0.379786 the one-sided p is 0.025; at 0.37 it is above and at 0.39 below."""
    at = L.ni_test(alt(M_CRIT), [0.0] * 30, 0.0)
    assert at["p"] == pytest.approx(0.025, abs=2e-5) and at["t"] == pytest.approx(CRIT29, abs=2e-4)
    assert (at["n"], at["df"], at["mean_difference"], at["sd"]) == (30, 29, pytest.approx(M_CRIT), pytest.approx(math.sqrt(30 / 29)))
    assert L.ni_test(alt(0.37), [0.0] * 30, 0.0)["p"] > 0.025 > L.ni_test(alt(0.39), [0.0] * 30, 0.0)["p"]
    assert L.decide_family([L.ni_test(alt(0.37), [0.0] * 30, 0.0)])[0]["accepted"] is False
    assert L.decide_family([L.ni_test(alt(0.39), [0.0] * 30, 0.0)])[0]["accepted"] is True


def test_the_margin_enters_on_the_correct_side():
    """Catches the margin subtracted instead of added (sign reversal) or ignored. Mean difference -0.1 with margin 0.5: t = (-0.1 + 0.5) / SE = 0.4 x sqrt(29) = 2.154 > 2.045 -> accepted;
    margin 0.4: 0.3 x sqrt(29) = 1.616 -> not accepted; a mean of -0.6 fails even with margin 0.5 (t = -0.1 x sqrt(29) < 0)."""
    assert L.ni_test(alt(-0.1), [0.0] * 30, 0.5)["t"] == pytest.approx(0.4 * math.sqrt(29), abs=1e-9)
    assert L.decide_family([L.ni_test(alt(-0.1), [0.0] * 30, 0.5)])[0]["accepted"] is True
    assert L.decide_family([L.ni_test(alt(-0.1), [0.0] * 30, 0.4)])[0]["accepted"] is False
    bad = L.ni_test(alt(-0.6), [0.0] * 30, 0.5)
    assert bad["t"] == pytest.approx(-0.1 * math.sqrt(29), abs=1e-9) and L.decide_family([bad])[0]["accepted"] is False


def test_the_direction_is_observed_minus_comparator():
    """Catches the pairs being subtracted the wrong way round: observed [10, 12, 14, 16] against comparator [9, 9, 9, 9] -> d = [1, 3, 5, 7], mean 4, sd 2.581989, SE 1.290994, margin 1 ->
    t = 5 / 1.290994 = 3.872983 (df 3): the one-sided p lies between the table values for t = 4.541 (0.01) and t = 3.182 (0.025)."""
    r = L.ni_test([10, 12, 14, 16], [9, 9, 9, 9], 1.0)
    assert (r["mean_difference"], r["n"], r["df"]) == (4.0, 4, 3) and r["sd"] == pytest.approx(2.581989, abs=1e-6) and r["t"] == pytest.approx(3.872983, abs=1e-6)
    assert 0.01 < r["p"] < 0.025
    rev = L.ni_test([9, 9, 9, 9], [10, 12, 14, 16], 1.0)
    assert rev["mean_difference"] == -4.0 and rev["t"] == pytest.approx(-3 / 1.290994, abs=1e-6) and rev["p"] > 0.9


def test_the_zero_variance_case_is_decided_exactly_and_never_by_a_t_statistic():
    """Catches the failure found in the existing paired test (all-zero differences give p = 1, which would fail a true tie) and a zero-variance case accepted whatever its sign:
    identical differences +0.005 or 0 or exactly -0.01 with margin 0.01 are accepted; -0.02 is not."""
    for d, ok in ((0.005, True), (0.0, True), (-0.01, True), (-0.02, False)):
        r = L.ni_test([d] * 30, [0.0] * 30, 0.01)
        assert r["degenerate"] is True and r["t"] is None and r["se"] == 0.0 and r["p"] == (0.0 if ok else 1.0)
        assert L.decide_family([r])[0]["accepted"] is ok


def test_the_profit_margin_is_one_percent_of_the_absolute_comparator_mean():
    """Catches a margin from the wrong arm or a signed mean: [100, 200, 300] -> 2.0; negative profits [-100, -300] -> |-200| x 0.01 = 2.0; an empty arm is refused."""
    assert L.profit_margin([100, 200, 300]) == pytest.approx(2.0, abs=1e-12)
    assert L.profit_margin([-100, -300]) == pytest.approx(2.0, abs=1e-12)
    assert L.DELTA_SERVICE == 0.01 and L.PROFIT_MARGIN_SHARE == 0.01 and L.ALPHA == 0.025
    with pytest.raises(ValueError):
        L.profit_margin([])


def test_holm_is_applied_within_the_family():
    """Catches Holm being skipped: p = (0.013, 0.014) are each below 0.025 but Holm adjusts them to (0.026, 0.026), so neither is accepted; (0.010, 0.020) -> (0.020, 0.020) both accepted;
    (0.012, 0.015) -> (0.024, 0.024) both accepted; one test in a family is not adjusted."""
    def fam(ps):
        return L.decide_family([{"p": p, "ci95_low": 1.0} for p in ps])
    assert [round(x["holm_p"], 6) for x in fam([0.013, 0.014])] == [0.026, 0.026] and [x["accepted"] for x in fam([0.013, 0.014])] == [False, False]
    assert [round(x["holm_p"], 6) for x in fam([0.010, 0.020])] == [0.02, 0.02] and all(x["accepted"] for x in fam([0.010, 0.020]))
    assert [round(x["holm_p"], 6) for x in fam([0.012, 0.015])] == [0.024, 0.024] and all(x["accepted"] for x in fam([0.012, 0.015]))
    assert fam([0.02])[0]["holm_p"] == 0.02 and fam([0.02])[0]["accepted"] is True


def test_the_labels_never_call_non_inferiority_superiority():
    """Catches non-inferiority reported as superiority: accepted with a 95 % interval above 0 -> 'non-inferior and superior'; accepted with the lower bound at or below 0 -> 'non-inferior, superiority
    not shown'; not accepted -> 'non-inferiority not shown'."""
    f = lambda p, lo: L.decide_family([{"p": p, "ci95_low": lo}])[0]["label"]
    assert f(0.001, 0.5) == "non-inferior and superior"
    assert f(0.001, -0.2) == "non-inferior, superiority not shown" and f(0.001, 0.0) == "non-inferior, superiority not shown"
    assert f(0.9, 0.5) == "non-inferiority not shown"


def test_the_decomposition_on_literal_numbers_and_its_identity():
    """Catches a component computed against the wrong arm and a broken identity. Two seeds: O [22, 30], A1 [10, 12], O_none [13, 15], O_score [15, 19], O_sizing [18, 20] ->
    T [12, 18], R [3, 3], S [2, 4], Z [5, 5], I [22-15-18+13, 30-19-20+15] = [2, 6]; and T = R + S + Z + I (3 + 2 + 5 + 2 = 12; 3 + 4 + 5 + 6 = 18)."""
    parts = L.decompose({"O": [22, 30], "A1": [10, 12], "O_none": [13, 15], "O_score": [15, 19], "O_sizing": [18, 20]})
    assert parts == {"T": [12, 18], "R": [3, 3], "S": [2, 4], "Z": [5, 5], "I": [2, 6]}
    assert L.identity_error(parts) == 0
    broken = dict(parts, Z=[5, 6])
    assert L.identity_error(broken) == 1
    with pytest.raises(ValueError):
        L.decompose({"O": [1], "A1": [1]})
    with pytest.raises(ValueError):
        L.decompose({"O": [1, 2], "A1": [1], "O_none": [1, 2], "O_score": [1, 2], "O_sizing": [1, 2]})


def test_the_component_summary_matches_a_hand_calculation():
    """Catches a wrong mean, sd or t-interval: [1, 2, 3, 4] -> mean 2.5, sd 1.290994, 95 % interval 2.5 +/- 3.182446 x 1.290994 / 2 = [0.4458, 4.5542] (t table, df 3)."""
    s = L.component_summary([1, 2, 3, 4])
    assert s["n"] == 4 and s["mean"] == 2.5 and s["sd"] == pytest.approx(1.290994, abs=1e-6)
    assert s["ci95_low"] == pytest.approx(0.4458, abs=2e-4) and s["ci95_high"] == pytest.approx(4.5542, abs=2e-4)


def test_unpaired_or_too_small_inputs_are_refused():
    """Catches silently comparing unmatched arms or a test on one pair."""
    with pytest.raises(ValueError):
        L.paired_differences([1, 2, 3], [1, 2])
    with pytest.raises(ValueError):
        L.ni_test([1.0], [0.0], 0.1)

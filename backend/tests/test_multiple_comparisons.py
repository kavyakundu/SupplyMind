import pytest

from supplymind import mcstats as S


def test_paired_t_test_by_hand_and_against_the_table():
    # differences 1, 3, 0 -> mean 4/3, sd sqrt(7/3), t = (4/3)/(sd/sqrt 3), df 2
    r = S.paired_t_test([(10, 11), (12, 15), (14, 14)])
    assert r["n"] == 3 and r["df"] == 2 and r["mean"] == pytest.approx(4 / 3) and r["t"] == pytest.approx((4 / 3) / ((7 / 3) ** 0.5 / 3 ** 0.5))
    assert 0.2 < r["p"] < 0.3                                                          # t = 1.512 with 2 df: p about 0.27
    # a t of exactly the 97.5 % table value gives p = 0.05 (df 9: 2.2621572)
    assert 2.0 * (1.0 - S.t_cdf(2.2621572, 9)) == pytest.approx(0.05, abs=1e-6)
    d = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]
    r = S.paired_t_test([(0, x) for x in d])
    assert r["t"] == pytest.approx(5.5 / (3.0276503540974917 / 10 ** 0.5)) and r["p"] < 0.001


def test_degenerate_and_missing_cases():
    assert S.paired_t_test([(1, 1), (2, 2), (3, 3)])["p"] == 1.0                      # no difference at all
    assert S.paired_t_test([(1, 2), (2, 3), (3, 4)])["p"] == 0.0                      # constant non-zero difference: no spread
    assert S.paired_t_test([(1, 2)])["p"] is None and S.paired_t_test([])["p"] is None
    assert S.paired_t_test([(1, None), (2, float("nan")), (3, 5), (4, 4)])["n"] == 2   # incomplete pairs are dropped, never zero-filled


def test_holm_by_hand():
    # p = .01, .04, .03, .005 (m = 4): sorted .005, .01, .03, .04 -> x4, x3, x2, x1 = .02, .03, .06, .04 -> running max .02, .03, .06, .06
    adj = S.holm_adjust([0.01, 0.04, 0.03, 0.005])
    assert adj == pytest.approx([0.03, 0.06, 0.06, 0.02])
    assert S.holm_adjust([0.5]) == [0.5] and S.holm_adjust([0.4, 0.6]) == pytest.approx([0.8, 0.8])
    assert S.holm_adjust([0.2, None, 0.01]) == pytest.approx([0.2, None, 0.02])      # untestable entries are excluded from m
    assert all(a >= p for a, p in zip(S.holm_adjust([0.001, 0.2, 0.03]), [0.001, 0.2, 0.03]))
    assert S.holm_adjust([0.4] * 3) == pytest.approx([1.0, 1.0, 1.0])


def test_holm_is_never_less_conservative_than_unadjusted_and_never_more_than_bonferroni():
    import random
    rnd = random.Random(1)
    for _ in range(100):
        ps = [rnd.random() ** 3 for _ in range(rnd.randint(1, 12))]
        h = S.holm_adjust(ps)
        for p, a in zip(ps, h):
            assert p <= a <= min(1.0, p * len(ps)) + 1e-12

"""边界构造仅用于校验算法，不与正式试验样本合并。"""
import numpy as np
import pandas as pd
import pytest
from delivery.prepare import haversine, quality_mask, rider_state, training_masks, window_count
from delivery.analysis import cube, matched
from delivery.train import cluster_delta, metrics


def test_state_ties_and_order():
    c = np.array([1,1,2,1,1,1,1])
    g = np.array([5,10,9,10,12,14,18])
    p = np.array([10,12,10,15,15,16,19])
    a = np.array([14,18,12,21,20,19,20])
    truth = []
    for i in range(len(g)):
        mask = (c == c[i]) & (g < g[i]) & (a > g[i])
        truth.append([mask.sum(), (mask & (p <= g[i])).sum(), ((c == c[i]) & (g == g[i])).sum()-1])
    for ix in [np.arange(len(c)), np.array([5,2,3,4,6,0,1])]:
        out = rider_state(c[ix], g[ix], p[ix], a[ix])
        assert np.array_equal(np.asarray(out).T, np.asarray(truth)[ix])


def test_bad_events():
    with pytest.raises(ValueError):
        rider_state([0], [2], [2], [4])
    x = pd.DataFrame(dict(platform_order_time=[2,1,1,0,1], grab_time=[1,2,2,3,4],
                          fetch_time=[2,3,3,4,6], arrive_time=[3,0,4,6,7]))
    assert quality_mask(x).tolist() == [False,False,True,False,True]


def test_purge():
    x = pd.DataFrame(dict(grab_time=[8,9,9,10,11], arrive_time=[9,10,12,13,15]))
    fit, gap = training_masks(x, 10)
    assert fit.tolist() == [True,False,False,False,False]
    assert gap.tolist() == [False,True,True,False,False]


def test_window_edges():
    a = window_count([1,1,1,2,1,1], [0,900,900,900,901,1800])
    assert a.tolist() == [0,1,1,0,2,3]


def test_geo():
    np.testing.assert_allclose(haversine([0,0],[0,0],[0,0],[0,1000000]), [0,111.19508023], atol=1e-6)


def test_cube_boundaries():
    n = 30
    y = np.tile([9., 10., 40., 41., 50.], 6)
    x = pd.DataFrame(dict(day=[17]*n, period=0, hour=4, dist_bin=1, load_bin=0, before=y/2, after=y/2, total=y))
    rows = cube(x)
    main = next(r for r in rows if all(r[k] == -1 for k in ["day","hour","period","dist_bin","load_bin"]))
    assert main["n"] == 30 and main["tail"] == 12 and main["hist"] == [6,6,0,0,0,0,0,12,6]
    assert main["p50"] == 40


def test_strata_weight_and_matched_coverage():
    x = pd.DataFrame(dict(courier_id=[1,1,2,2,2,3], period=0, shop_km=.2, drop_km=1.1,
                          active=[0,3,0,0,4,4], total=[10.,12.,12.,12.,19.,55.]))
    x["before"], x["after"] = x.total*.4, x.total*.6
    result = matched(x, "active", n_boot=100)
    r = result[0]
    assert (r["riders"],r["strata"],r["low_n"],r["high_n"]) == (2,2,3,2)
    assert r["delta"] == pytest.approx((.5*2 + 2/3*7)/(.5 + 2/3))
    assert result[1]["delta"] + result[2]["delta"] == pytest.approx(r["delta"])
    assert matched(x, "active", n_boot=100) == result


def test_cluster_and_metrics():
    z = cluster_delta([1,1,1], [2,2,3], 50)
    assert z["mean"] == z["low"] == z["high"] == 1 and z["clusters"] == 2
    m = metrics([0,1,2], [1,1,1])
    assert m["bias"] == 0 and m["r2"] == 0 and m["mae"] == pytest.approx(2/3)

"""分层比较、按骑手重采样、时间截断敏感性及展示用汇总。"""
from __future__ import annotations

from itertools import combinations

import numpy as np
import pandas as pd

from .settings import (BANDS, CACHE, DATA, LOADS, PERIODS, REPORTS, SEED,
                       START, TARGETS, write_csv, write_json)


def describe(d):
    return dict(n=int(len(d)), mean=float(d.total.mean()), p50=float(d.total.median()),
                p90=float(d.total.quantile(.9)), before=float(d.before.mean()),
                after=float(d.after.mean()), tail=float((d.total > 40).mean()),
                shop_km=float(d.shop_km.mean()), drop_km=float(d.drop_km.mean()))


def matched(x, mode, width=.5, *, restrict="全部", n_boot=1000):
    """在同骑手、时段、两段距离箱内比较两组，按两组样本量调和权重合并。

    台账在接单之前构造，结果使用实际时长。分层可以减轻可见构成差异，
    不能消除所有混杂。重抽样时以骑手为整体，保留每层内部样本。
    """
    if mode == "active":
        low = x.active == 0
        high = x.active >= 3
    elif mode == "picked":
        low = x.active.between(1, 4) & (x.picked == 0)
        high = x.active.between(1, 4) & (x.picked == x.active)
    else:
        raise ValueError(mode)
    use = low | high
    columns = ["courier_id", "period", "active", "drop_km", "shop_km"] + TARGETS
    g = x.loc[use, columns].copy()
    g["high"] = high.loc[use].astype(int)
    g["shop"] = np.floor(g.shop_km / width).astype(int)
    g["dest"] = np.floor(g.drop_km / width).astype(int)
    keys = ["courier_id", "period", "shop", "dest"]
    if mode == "picked":
        keys.append("active")
    group = g.groupby(keys + ["high"], sort=True, observed=True)
    means = group[TARGETS].mean().unstack("high")
    sizes = group.size().unstack("high").dropna()
    if sizes.empty:
        raise ValueError("两组没有共同层")
    means = means.loc[sizes.index]
    weights = sizes[0] * sizes[1] / (sizes[0] + sizes[1])
    left = means.xs(0, axis=1, level="high")[TARGETS]
    right = means.xs(1, axis=1, level="high")[TARGETS]
    diff = right - left
    gdiff = x.loc[high, TARGETS].mean() - x.loc[low, TARGETS].mean()
    w0 = np.average(left, axis=0, weights=weights)
    w1 = np.average(right, axis=0, weights=weights)
    by_rider = diff.mul(weights, axis=0).assign(w=weights).groupby(level=0).sum()
    a = by_rider.to_numpy()
    rng = np.random.default_rng(SEED)
    boot = np.empty((n_boot, len(TARGETS)))
    for r in range(n_boot):
        m = a[rng.integers(len(a), size=len(a))].sum(axis=0)
        boot[r] = m[:-1] / m[-1]
    limits = np.quantile(boot, [.025, .975], axis=0)
    info = dict(mode=mode, scope=restrict, width=width, strata=len(weights),
                riders=len(by_rider), low_n=int(sizes[0].sum()), high_n=int(sizes[1].sum()),
                low_all=int(low.sum()), high_all=int(high.sum()), reps=n_boot)
    rows = []
    for j, outcome in enumerate(TARGETS):
        rows.append(dict(**info, outcome=outcome, raw=float(gdiff[outcome]),
                         adjusted_low=float(w0[j]), adjusted_high=float(w1[j]), delta=float(w1[j] - w0[j]),
                         low=float(limits[0, j]), high=float(limits[1, j])))
    return rows


def cube(x):
    """每个筛选组合直接从逐单数据计算分位数，无分位数二次平均。

    -1 表示本维度汇总。小于 30 单的组合只发布样本量，屏蔽时长。
    该表只含统计单元，无商户、骑手、订单编号或坐标。
    """
    levels = ["day", "period", "dist_bin", "load_bin"]
    prepared = x[levels + ["hour", "before", "after", "total"]].copy()
    prepared["tail"] = (x.total > 40).astype(int)
    edges = [10, 15, 20, 25, 30, 35, 40, 50]
    h = np.searchsorted(edges, x.total, side="right")
    for i in range(9):
        prepared[f"h{i}"] = (h == i).astype(int)
    prepared["all_rows"] = 0
    rows = []
    # 时段表用于筛选，小时表中用当日小时单独切片，两类汇总互不叠加。
    for kind in ["segment", "hour"]:
        dims = levels if kind == "segment" else ["day", "dist_bin", "load_bin"]
        for count in range(len(dims) + 1):
            for subset in combinations(dims, count):
                keys = list(subset) + (["hour"] if kind == "hour" else [])
                grp = prepared.groupby(keys or ["all_rows"], sort=True)
                z = grp.agg(n=("total", "size"), before=("before", "mean"),
                            after=("after", "mean"), mean=("total", "mean"),
                            p50=("total", "median"), tail=("tail", "sum"))
                z["p90"] = grp.total.quantile(.9)
                if kind == "segment":
                    z = z.join(grp[[f"h{i}" for i in range(9)]].sum())
                for rec in z.reset_index().to_dict("records"):
                    n = int(rec["n"])
                    head = {k: int(rec.get(k, -1)) for k in [*levels, "hour"]}
                    head["n"] = n
                    for k in ("before", "after", "mean", "p50", "p90", "tail"):
                        head[k] = (round(float(rec[k]), 8) if k != "tail" else int(rec[k])) if n >= 30 else None
                    head["hist"] = [int(rec[f"h{i}"]) for i in range(9)] if kind == "segment" and n >= 30 else None
                    rows.append(head)
    return rows


def run():
    full = pd.read_parquet(CACHE)
    x = full.loc[full.main]
    print("分层与敏感性分析", flush=True)
    contrasts = matched(x, "active") + matched(x, "picked")
    for width in (.25, 1.0):
        for mode in ("active", "picked"):
            contrasts += matched(x, mode, width=width)
    for label, mask in (("剔除首15分钟", x.grab_time >= START + 900),
                        ("剔除超过120分钟", x.total <= 120),
                        ("排除同秒多接单", x.simultaneous == 0),
                        ("仅周末", x.weekend == 1),
                        ("仅工作日", x.weekend == 0)):
        contrasts += matched(x.loc[mask], "active", restrict=label)
    write_csv(REPORTS / "07_同骑手分层对照.csv", contrasts)
    descriptive = {
        "main": describe(x), "prebook": describe(full.loc[full.is_prebook == 1]),
        "all": describe(full), "left_removed": describe(x.loc[x.grab_time >= START + 900]),
        "tail_removed": describe(x.loc[x.total <= 120]), "contrasts": contrasts,
    }
    rows = []
    for key, title, labels in [
        ("day", "接单日", None), ("hour", "接单小时", None), ("period", "时段", PERIODS),
        ("dist_bin", "商客距离", BANDS), ("load_bin", "在手单量", LOADS), ("weekend", "接单日类型", ["工作日", "周末"]),
    ]:
        segments = []
        for k, sub in x.groupby(key, sort=True):
            row = {"id": int(k), "name": labels[int(k)] if labels else str(k), **describe(sub)}
            rows.append({"维度": title, **row})
            segments.append(row)
        descriptive[key] = segments
    write_csv(REPORTS / "08_分组描述统计.csv", rows)
    write_csv(REPORTS / "09_口径敏感性.csv", [{"scope": tag, **descriptive[k]} for tag, k in [
        ("非预约八日", "main"), ("预约", "prebook"), ("全部时序有效", "all"),
        ("剔除首15分钟", "left_removed"), ("剔除超过120分钟", "tail_removed")]])
    write_json(DATA / "analysis.json", descriptive)
    cells = cube(x)
    write_json(DATA / "cells.json", cells, compact=True)
    print(f"生成 {len(cells)} 条多维汇总，主样本 {len(x):,}。", flush=True)
    print("主样本", descriptive["main"])
    for line in contrasts[:6]:
        print(line)


if __name__ == "__main__":
    run()

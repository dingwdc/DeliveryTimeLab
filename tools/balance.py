"""在仓库根目录运行 python -m tools.balance。先运行 delivery.prepare 和 delivery.analysis。

独立按订单赋权，复算原共同层对照，并分别增加同日、同商户限制。
使用 --check-only 可复核已发布的三份汇总，不写出逐单记录或标识符。
"""
from __future__ import annotations

import argparse
import csv

import numpy as np
import pandas as pd

from delivery.settings import CACHE, REPORTS, SEED, TARGETS, read_json, write_csv, write_json


FIELDS = {
    "shop_km": ("接单点到店距离", "千米"),
    "drop_km": ("商客距离", "千米"),
    "age_min": ("下单至接单已耗时", "分钟"),
    "merchant_15": ("商户前15分钟接单量", "单"),
    "area_15": ("商区前15分钟接单量", "单"),
    "weekend": ("周末接单占比", "比例"),
    "simultaneous": ("同骑手同秒其他接单数", "单"),
}
KEYS = ["courier_id", "period", "shop", "dest"]
VARIANTS = {"原共同层": [], "原共同层加同日": ["day"], "原共同层加同商户": ["poi_id"]}
WIDTH = 0.5
REPS = 1000
CSV_BALANCE = REPORTS / "11_共同层平衡诊断.csv"
CSV_RESULTS = REPORTS / "12_附加分层.csv"
JSON_REPORT = REPORTS / "共同层诊断.json"


def bootstrap(sub, weight):
    """骑手的分子合并各层带符号的时长，分母取一侧权重即可。"""
    sign = np.where(sub.high, 1.0, -1.0)
    weighted = sub[TARGETS].mul(sign * weight, axis=0)
    weighted["w"] = np.where(sub.high, weight, 0.0)
    clusters = weighted.groupby(sub.courier_id, sort=True).sum().to_numpy()
    rng = np.random.default_rng(SEED)
    boot = np.empty((REPS, len(TARGETS)))
    for i in range(REPS):
        draw = clusters[rng.integers(len(clusters), size=len(clusters))].sum(axis=0)
        boot[i] = draw[:-1] / draw[-1]
    j, k, l = (TARGETS.index(col) for col in ("total", "before", "after"))
    np.testing.assert_allclose(boot[:, j], boot[:, k] + boot[:, l], atol=1e-10, rtol=0)
    return len(clusters), np.quantile(boot, [0.025, 0.975], axis=0)


def estimate(x, label, extra, raw, scale, n_main):
    # 第 h 层第 g 组的每单权重 = 对侧样本量 / 层总数。
    # 两组的层内权重和都等于 n0*n1/(n0+n1)。单侧层内每单权重自然为 0。
    grouped = x.groupby(KEYS + extra, sort=False, observed=True)["high"]
    total = grouped.transform("size")
    n1 = grouped.transform("sum")
    w = np.where(x.high, total - n1, n1) / total.to_numpy()
    keep = w > 0
    if not keep.any():
        raise ValueError(f"{label}无共同层")
    sub, w = x.loc[keep], w[keep]
    arms = sub.high.to_numpy()
    np.testing.assert_allclose(w[~arms].sum(), w[arms].sum(), rtol=1e-12)
    cols = [*FIELDS, *TARGETS]
    low, high = [pd.Series(np.average(sub.loc[mask, cols], axis=0, weights=w[mask]), index=cols)
                 for mask in (~arms, arms)]
    delta = high - low
    np.testing.assert_allclose(delta.total, delta.before + delta.after, atol=1e-10, rtol=0)
    if "day" in extra:
        np.testing.assert_allclose(delta.weekend, 0, atol=1e-12, rtol=0)
        delta.weekend = 0.0
    n_riders, limits = bootstrap(sub, w)
    n0, n1 = int((~arms).sum()), int(arms.sum())
    all0, all1 = int((~x.high).sum()), int(x.high.sum())
    info = dict(scope=label, width=WIDTH, strata=len(sub.drop_duplicates(KEYS + extra)),
                riders=n_riders, low_n=n0, high_n=n1, low_all=all0, high_all=all1,
                low_coverage=n0 / all0, high_coverage=n1 / all1,
                covered_n=len(sub), coverage=len(sub) / len(x), share_main=len(sub) / n_main)
    balance, results = [], []
    for col, (name, unit) in FIELDS.items():
        initial = raw.at[True, col] - raw.at[False, col]
        balance.append(dict(
            scope=label, field=col, name=name, unit=unit, fixed_sd=float(scale[col]),
            raw_low=float(raw.at[False, col]), raw_high=float(raw.at[True, col]),
            raw_smd=float(initial / scale[col]), adjusted_low=float(low[col]),
            adjusted_high=float(high[col]), adjusted_smd=float(delta[col] / scale[col]),
            abs_smd_change=float((abs(delta[col]) - abs(initial)) / scale[col])))
    for j, target in enumerate(TARGETS):
        results.append(dict(**info, outcome=target,
                            raw=float(raw.at[True, target] - raw.at[False, target]),
                            adjusted_low=float(low[target]), adjusted_high=float(high[target]),
                            delta=float(delta[target]), low=float(limits[0, j]),
                            high=float(limits[1, j]), reps=REPS))
    return balance, results


def check_baseline(rows):
    table = pd.read_csv(REPORTS / "07_同骑手分层对照.csv")
    baseline = table.loc[(table["mode"] == "active") & (table.width == WIDTH)
                         & (table.scope == "全部")].set_index("outcome", verify_integrity=True)
    if set(baseline.index) != set(TARGETS):
        raise ValueError("原始对照表的结果指标不齐")
    for row in rows:
        ref = baseline.loc[row["outcome"]]
        for key in ("strata", "riders", "low_n", "high_n", "low_all", "high_all", "reps",
                    "raw", "adjusted_low", "adjusted_high", "delta", "low", "high"):
            np.testing.assert_allclose(row[key], ref[key], atol=1e-10, rtol=0,
                                       err_msg=f"原对照表的 {row['outcome']} / {key} 不符")


def run(check_only=False):
    cols = ["order_id", "courier_id", "period", "active", "day", "poi_id", *FIELDS, *TARGETS]
    main = pd.read_parquet(CACHE, columns=cols, filters=[("main", "=", True)], use_threads=False)
    if not main.order_id.is_unique or not np.isfinite(main.to_numpy()).all():
        raise ValueError("主样本存在重复订单或非有限值")
    x = main.loc[(main.active == 0) | (main.active >= 3)].copy()
    x["high"] = x.active >= 3
    x["shop"] = np.floor(x.shop_km / WIDTH).astype(int)
    x["dest"] = np.floor(x.drop_km / WIDTH).astype(int)
    arms = x.groupby("high")
    raw = arms[[*FIELDS, *TARGETS]].mean()
    scale = np.sqrt(arms[list(FIELDS)].var(ddof=1).mean())
    if not np.isfinite(scale).all() or not (scale > 0).all():
        raise ValueError("全组标准化分母无效")

    balances, results = [], []
    for label, extra in VARIANTS.items():
        diagnostic, outcomes = estimate(x, label, extra, raw, scale, len(main))
        if not extra:
            check_baseline(outcomes)
        balances.extend(diagnostic)
        results.extend(outcomes)
        print(label, outcomes[0]["covered_n"], f"{outcomes[0]['coverage']:.2%}")
        for row in outcomes:
            print(f"  {row['outcome']} {row['delta']:.6f} [{row['low']:.6f}, {row['high']:.6f}]")

    report = dict(
        main_n=len(main), eligible_n=len(x), seed=SEED, reps=REPS,
        protocol=[
            "沿用主样本。低组接单前在手0单，高组至少3单。所有差值为高组减低组，时长单位为分钟。",
            "全组均值和标准差基于各组全部候选订单，包含未进入共同层的订单，不包含在手1至2单的订单。",
            "标准化均差 SMD = 两组均值差 / sqrt((s0² + s1²) / 2)。s0²和s1²是全组内未加权样本方差，各自以组内样本量减1为分母。所有方案固定沿用该分母，周末也按0和1计算。",
            "abs_smd_change 是加权后绝对SMD减去全组绝对SMD，正值表示两组在该变量上的均值差异扩大。",
            "原层要求同骑手、同接单时段，到店距离和商客距离分别落在相同的0.5千米左闭右开区间。两项附加限制各自叠加在原层上，互不叠加。接单日期按北京时间判定。",
            "只计两组均有订单的层。每层两组均值各按 n0×n1/(n0+n1) 加权。订单权重等于层内另一组订单占比。",
            "coverage 为两组进入共同层的订单数合计除以两组候选总数，low_coverage 和 high_coverage 按各组单独计算。share_main 的分母是全部主样本。占比均在0至1之间。",
            "按共同层内骑手等概率有放回抽取与原骑手数相同的骑手，重复1000次。每次保留抽中骑手的所有共同层，重新合并加权分子与分母。low 和 high 为2.5%和97.5%分位数。",
            "同商户限制覆盖很低，仅用于敏感性检验。各方案保留的骑手与订单构成不同，不能把方案间差值归因于某一变量。分层后仍有可见差异，结果仅描述关联。",
        ],
        checks=["逐单赋权复算原共同层，样本数、均值、时长差及区间与07表一致，绝对容差1e-10。",
                "每次骑手重抽样的两段时长差之和均与总时长差一致。同日限制下周末加权均值相等。"],
        balance=balances, outcomes=results)
    if check_only:
        if read_json(JSON_REPORT) != report:
            raise ValueError("JSON 与本次重算结果不一致")
        for path, rows in ((CSV_BALANCE, balances), (CSV_RESULTS, results)):
            with path.open(encoding="utf-8-sig", newline="") as stream:
                if list(csv.DictReader(stream)) != [{k: str(v) for k, v in r.items()} for r in rows]:
                    raise ValueError(f"{path.name} 与本次重算结果不一致")
        print("两份 CSV 和一份 JSON 均与本次重算一致")
    else:
        write_csv(CSV_BALANCE, balances)
        write_csv(CSV_RESULTS, results)
        write_json(JSON_REPORT, report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true", help="重算并核对已发布结果，不写文件")
    run(parser.parse_args().check_only)

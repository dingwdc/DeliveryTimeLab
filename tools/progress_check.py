"""在仓库根目录运行 python -m tools.progress_check，需先生成清洗表及07号表。

从共同层的原始分子、分母恢复进度对照的合并权重，并考察对接单环境的额外限制。
只导出组级统计，不包含骑手、商户、订单标识或位置。
"""
from __future__ import annotations

import argparse
import numpy as np
import pandas as pd
from delivery.settings import CACHE, REPORTS, SEED, TARGETS, write_csv

KEYS = ["courier_id", "period", "shop_bin", "customer_bin"]
EXTRA = ["simultaneous", "merchant_15", "area_15"]
REPS = 1000
SPLIT_TABLE = REPORTS / "15_取餐进度按在手量分解.csv"
CONTEXT_TABLE = REPORTS / "16_接单环境附加分层.csv"


def fit(x, keys):
    """层内先算两组均值，分开聚合，避免把不同在手量的订单当成同层。"""
    grouped = x.groupby([*keys, "arm"], sort=True, observed=True)
    nums = grouped.size().unstack("arm", fill_value=0)
    nums = nums[(nums[0] > 0) & (nums[1] > 0)]
    if not len(nums):
        raise ValueError("没有共同层")
    a, b = nums[0].astype(float), nums[1].astype(float)
    wt = a * b / (a + b)
    sums = grouped[[*TARGETS, *EXTRA]].sum().unstack("arm").loc[nums.index]
    gap = sums.xs(1, level="arm", axis=1).div(b, axis=0) - sums.xs(0, level="arm", axis=1).div(a, axis=0)
    diff = gap.mul(wt, axis=0).sum() / wt.sum()
    by = gap[TARGETS].mul(wt, axis=0).assign(weight=wt).groupby(level="courier_id").sum().to_numpy()
    rng = np.random.default_rng(SEED)
    boot = np.empty((REPS, len(TARGETS)))
    for i in range(REPS):
        draw = by[rng.integers(len(by), size=len(by))].sum(axis=0)
        boot[i] = draw[:-1] / draw[-1]
    np.testing.assert_allclose(boot[:, 0], boot[:, 1]+boot[:, 2], atol=1e-10, rtol=0)
    low, high = np.quantile(boot[:, 0], [.025, .975])
    return dict(候选订单数=len(x), 共同层数=len(wt), 骑手数=len(by), 低组保留=int(a.sum()), 高组保留=int(b.sum()),
                保留单数=int(a.sum()+b.sum()), 覆盖率=float((a.sum()+b.sum())/len(x)), 权重和=float(wt.sum()),
                取餐前差=float(diff.before), 取餐后差=float(diff.after), 总差=float(diff.total),
                总差区间下限=float(low), 总差区间上限=float(high),
                同秒其他接单数差=float(diff.simultaneous), 商户近期接单量差=float(diff.merchant_15),
                业务区近期接单量差=float(diff.area_15))


def check_reference(base, mode):
    ref = pd.read_csv(REPORTS/"07_同骑手分层对照.csv")
    r = ref[(ref["mode"] == mode) & (ref["scope"] == "全部") & (ref.width == .5)].set_index("outcome")
    for field, key in (("总差","total"), ("取餐前差","before"), ("取餐后差","after")):
        np.testing.assert_allclose(base[field],r.at[key, "delta"], atol=1e-10, rtol=0)
    for field, key in (("低组保留","low_n"),("高组保留","high_n"),("共同层数","strata"),("骑手数","riders"),
                       ("总差区间下限","low"),("总差区间上限","high")):
        np.testing.assert_allclose(base[field],r.at["total",key],atol=1e-10,rtol=0)


def run(check_only=False):
    cols = ["order_id","courier_id","period","shop_km","drop_km","active","picked",*EXTRA,*TARGETS]
    main = pd.read_parquet(CACHE, columns=cols, filters=[("main","=",True)], use_threads=False)
    if not main.order_id.is_unique or not np.isfinite(main.to_numpy()).all():
        raise ValueError("订单重复或存在非有限值")
    main["shop_bin"] = np.floor(main.shop_km*2).astype(int)
    main["customer_bin"] = np.floor(main.drop_km*2).astype(int)
    # 将同秒新任务数精确匹配。商户和业务区分别以2单、50单分箱，均含左端、不含右端。
    main["merchant_bin"] = main.merchant_15 // 2
    main["area_bin"] = main.area_15 // 50
    n = main.active
    progress = main[n.between(1,4) & ((main.picked==0) | (main.picked==n))].copy()
    progress["arm"] = (progress.picked==progress.active).astype(int)
    quantity = main[(n==0)|(n>=3)].copy()
    quantity["arm"] = (quantity.active>=3).astype(int)
    split, contexts = [], []
    for mode, name, x, keys in (("active","至少3单减0单",quantity,KEYS),
                                ("picked","全部已取减均未取",progress,[*KEYS,"active"])):
        base = fit(x,keys)
        check_reference(base,mode)
        if mode=="picked":
            for count,y in x.groupby("active"):
                row = fit(y,keys)
                split.append(dict(在手单数=int(count),权重占比=row["权重和"]/base["权重和"],**row))
            for field in ("候选订单数","共同层数","保留单数","低组保留","高组保留"):
                if sum(r[field] for r in split)!=base[field]:
                    raise ArithmeticError(field + "分解不一致")
            for field in ("取餐前差","取餐后差","总差"):
                np.testing.assert_allclose(sum(r[field]*r["权重占比"] for r in split),base[field],atol=1e-10,rtol=0)
            np.testing.assert_allclose(sum(r["权重占比"] for r in split),1,atol=1e-12,rtol=0)
        for scope,extra in (("原共同层",[]),("另限同秒数相同",["simultaneous"]),
                            ("另限同秒数相同及两项接单量同档",["simultaneous","merchant_bin","area_bin"])):
            row = fit(x,keys+extra) if extra else base
            if extra:
                np.testing.assert_allclose(row["同秒其他接单数差"],0,atol=1e-12,rtol=0)
            if "merchant_bin" in extra and (abs(row["商户近期接单量差"])>1 or abs(row["业务区近期接单量差"])>49):
                raise ArithmeticError("分档后均值差超过理论上界")
            contexts.append(dict(对照=name,限制=scope,**row))
    for path, rows in ((SPLIT_TABLE,split),(CONTEXT_TABLE,contexts)):
        if check_only:
            old = pd.read_csv(path)
            pd.testing.assert_frame_equal(old,pd.DataFrame(rows),check_exact=False,atol=1e-10,rtol=1e-12)
        else:
            write_csv(path,rows)
        print(path.name, len(rows),"行，已复核")
    print("差值为高组减低组，时长单位为分钟。组内按骑手重抽样1000次。限制改变样本构成，不作因果推断。")


if __name__ == "__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check-only",action="store_true",help="重新计算并只读核对两份补充表")
    run(ap.parse_args().check_only)

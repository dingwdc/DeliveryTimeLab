"""距离与接单负荷交叉统计、按预测值分箱的校准诊断与分段残差恒等式。"""
from __future__ import annotations
import numpy as np
import pandas as pd
from delivery.settings import BANDS, CACHE, DATA, LOADS, LOCAL, REPORTS, read_json, write_csv, write_json


def main():
    x = pd.read_parquet(CACHE, filters=[("main", "=", True)])
    test = pd.read_parquet(LOCAL / "test_predictions.parquet")
    evidence = read_json(DATA / "evaluation.json")
    if not test.order_id.is_unique or not x.order_id.is_unique:
        raise ValueError("订单键重复")
    y = test.merge(x[["order_id", "total", "dist_bin"]], on="order_id", validate="one_to_one", suffixes=("", "_check"))
    if len(y) != evidence["models"]["staged"]["n"] or not (y.total == y.total_check).all():
        raise ValueError("主样本和测试样本未能按订单对齐")
    # 5 km 以上在手 3 单与 4+ 单分别只有两笔，交叉图统一合并为 4 km 及以上。
    x["dist_bin"] = x.dist_bin.clip(upper=4)
    labels = BANDS[:4] + ["4 km 及以上"]
    grid = []
    for (b, l), frame in x.groupby(["dist_bin", "load_bin"], sort=True):
        if len(frame) < 30:
            raise ValueError("交叉样本量小于发布阈值")
        grid.append(dict(商客距离=labels[b], 在手单量=LOADS[l], 样本量=len(frame),
                         取餐前均值=frame.before.mean(), 取餐后均值=frame.after.mean(),
                         总时长均值=frame.total.mean(), 中位时长=frame.total.median(),
                         P90=frame.total.quantile(.9), 超过40分钟比例=(frame.total > 40).mean()))
    if sum(r["样本量"] for r in grid) != len(x):
        raise ValueError("分组总计错误")
    write_csv(REPORTS / "13_距离与负荷.csv", grid)
    # 依据预测值而非实际值分箱，避免根据已知结果选样后解释预测偏差。
    rows = []
    bins = [0, 15, 20, 25, 30, 35, 40, np.inf]
    for model in ("direct", "staged"):
        for a,b in zip(bins, bins[1:]):
            group = y.loc[(y[model] >= a) & (y[model] < b)]
            if len(group) < 30:
                raise ValueError("样本量小于发布阈值")
            err = group[model] - group.total
            rows.append(dict(模型=model, 预测分钟下界=a, 预测分钟上界="无上界" if np.isinf(b) else b,
                             单数=len(group), 预测均值=group[model].mean(), 实际均值=group.total.mean(),
                             平均偏差=err.mean(), MAE=err.abs().mean(), 实际超过40分钟比例=(group.total>40).mean()))
    write_csv(REPORTS / "14_预测分箱诊断.csv", rows)
    e1 = y.pred_before - y.before
    e2 = y.pred_after - y.after
    e = y.staged - y.total
    if not np.allclose(e1 + e2, e, rtol=0, atol=1e-9):
        raise ValueError("残差不满足分段恒等式")
    pre_mse, post_mse, cross = float((e1**2).mean()), float((e2**2).mean()), float(2*(e1*e2).mean())
    if abs(evidence["models"]["staged"]["rmse"]**2 - pre_mse - post_mse - cross) > 1e-7:
        raise ValueError("均方误差分解不成立")
    late = y.total > 40
    pred = y.staged > 40
    diag = dict(样本数=len(y), 取餐前均方误差=pre_mse, 取餐后均方误差=post_mse,
                两倍残差乘积均值=cross, 总均方误差=float((e**2).mean()),
                残差相关系数=float(e1.corr(e2)), 两段误差异号比例=float((e1*e2<0).mean()),
                分段误差绝对值之和均值=float((e1.abs()+e2.abs()).mean()), 总误差绝对值均值=float(e.abs().mean()),
                实际超过40单数=int(late.sum()), 分段点估计超过40单数=int(pred.sum()), 两者均超过40单数=int((late & pred).sum()),
                解释="40分钟是分布诊断界线。实际值筛选与预测值分组含义不同，模型没有学习是否违约。")
    write_json(REPORTS / "分段残差诊断.json", diag)
    print(diag)


if __name__ == "__main__":
    main()

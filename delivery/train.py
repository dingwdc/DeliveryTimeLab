"""时间外推、分段回归、特征组消融及骑手级成对重采样。"""
from __future__ import annotations

import platform
import sys
from time import perf_counter

import lightgbm as lgb
import numpy as np
import pandas as pd
import sklearn
from sklearn.linear_model import Ridge
from sklearn.metrics import r2_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .inference import export_models, score
from .prepare import training_masks
from .settings import (CACHE, DATA, FEATURE_GROUPS, FEATURES, LOCAL, REPORTS, SEED,
                       TARGETS, TEST_START, VAL_START, write_csv, write_json)

ROUNDS = [80, 160, 320]
PARAMS = dict(objective="regression", learning_rate=.055, num_leaves=31,
              min_data_in_leaf=120, lambda_l2=1.0, verbosity=-1,
              seed=SEED, deterministic=True, force_col_wise=True, num_threads=4)


def metrics(y, p):
    err = np.asarray(p) - np.asarray(y)
    return dict(n=int(len(err)), mae=float(np.mean(np.abs(err))),
                rmse=float(np.sqrt(np.mean(err ** 2))), r2=float(r2_score(y, p)),
                p90_abs=float(np.quantile(np.abs(err), .9)), bias=float(err.mean()))


def cluster_delta(loss_diffs, groups, n_boot=1000, seed=SEED):
    """每次按骑手有放回抽取，分子、分母同步变化，统计量仍按订单加权。"""
    codes, unique = pd.factorize(np.asarray(groups), sort=True)
    totals = np.bincount(codes, weights=loss_diffs)
    counts = np.bincount(codes)
    rng = np.random.default_rng(seed)
    values = []
    for _ in range(n_boot):
        idx = rng.integers(0, len(unique), size=len(unique))
        values.append(totals[idx].sum() / counts[idx].sum())
    return dict(mean=float(np.mean(loss_diffs)), low=float(np.quantile(values, .025)),
                high=float(np.quantile(values, .975)), clusters=len(unique), reps=n_boot)


def fit(frame, label, features, iterations):
    data = lgb.Dataset(frame[features], label=frame[label].values, feature_name=features)
    return lgb.train(PARAMS, data, num_boost_round=iterations)


def estimate(model, frame, cols, n=None):
    return np.maximum(0.0, model.predict(frame[cols], num_iteration=n, num_threads=4))


def train(out_features=FEATURES):
    started = perf_counter()
    x = pd.read_parquet(CACHE, filters=[("main", "=", True)])
    trainmask, _ = training_masks(x, VAL_START)
    fitmask, _ = training_masks(x, TEST_START)
    v = x.loc[(x.grab_time >= VAL_START) & (x.grab_time < TEST_START) & (x.arrive_time < TEST_START)]
    tr = x.loc[trainmask]
    final = x.loc[fitmask]
    test = x.loc[x.grab_time >= TEST_START]
    assert tr.arrive_time.max() < v.grab_time.min() and final.arrive_time.max() < test.grab_time.min()
    chosen, validlog = {}, []
    for label in TARGETS:
        est = fit(tr, label, out_features, max(ROUNDS))
        scores = {}
        for n in ROUNDS:
            result = metrics(v[label], estimate(est, v, out_features, n))
            validlog.append(dict(target=label, rounds=n, **result))
            scores[n] = result["mae"]
        chosen[label] = min(scores, key=scores.get)
        print(f"验证  {label}  {scores}  选 {chosen[label]} 轮", flush=True)
    write_csv(REPORTS / "02_验证集迭代轮次.csv", validlog)
    boosters, times = {}, {}
    for label in TARGETS:
        t0 = perf_counter()
        boosters[label] = fit(final, label, out_features, chosen[label])
        times[label] = perf_counter() - t0
    phat = {k: estimate(model, test, out_features) for k, model in boosters.items()}
    y = test.total.to_numpy()
    constant = np.full(len(test), float(final.total.median()))
    linear = make_pipeline(StandardScaler(), Ridge(alpha=1.0)).fit(final[out_features], final.total)
    predictions = {"median": constant, "ridge": np.maximum(0, linear.predict(test[out_features])),
                   "direct": phat["total"], "staged": phat["before"] + phat["after"]}
    model_names = {"median": "训练集中位数", "ridge": "岭回归", "direct": "直接提升树", "staged": "分段提升树"}
    model_metrics = {code: metrics(y, p) for code, p in predictions.items()}
    print("测试", model_metrics, flush=True)
    write_csv(REPORTS / "03_时间外测试.csv", [dict(model=model_names[k], **v) for k, v in model_metrics.items()])
    segment_metrics = {k: metrics(test[k], phat[k]) for k in ("before", "after")}
    seg_err = [phat[k] - test[k].to_numpy() for k in ("before", "after")]
    stage_correlation = float(np.corrcoef(*seg_err)[0, 1])
    diff = np.abs(predictions["staged"] - y) - np.abs(predictions["direct"] - y)
    ci = cluster_delta(diff, test.courier_id)
    bundle = export_models(boosters, DATA / "trees.json.gz")
    # 随机样本逐树重算，核对演示程序与正式模型的数值一致性。
    ix = np.random.default_rng(SEED).choice(len(test), 1024, replace=False)
    check = test[out_features].to_numpy()[ix]
    maxdiff = {k: float(np.max(np.abs(np.array([score(bundle[k], row) for row in check]) - phat[k][ix])))
               for k in TARGETS}
    if max(maxdiff.values()) > 1e-8:
        raise RuntimeError("树模型导出一致性检查失败")
    test_out = test[["order_id", "courier_id", "day", "total", "before", "after", "active"]].copy()
    for k, pred in predictions.items():
        test_out[k] = pred
    test_out["pred_before"] = phat["before"]
    test_out["pred_after"] = phat["after"]
    test_out.to_parquet(LOCAL / "test_predictions.parquet", index=False)
    unseen = ~test.courier_id.isin(final.courier_id)
    group_masks = {
        "10月23日": test.day == 23, "10月24日": test.day == 24,
        "训练期见过的骑手": ~unseen, "训练期未见骑手": unseen,
        "在手0单": test.active == 0, "在手1至2单": test.active.isin([1, 2]),
        "在手至少3单": test.active >= 3, "实际超过40分钟": test.total > 40,
        "实际不超过120分钟": test.total <= 120, "排除同秒多接单": test.simultaneous == 0,
    }
    groups = []
    for label, mask in group_masks.items():
        if not mask.any():
            continue
        for code in ("direct", "staged"):
            groups.append(dict(group=label, model=code, **metrics(y[mask], predictions[code][mask])))
    write_csv(REPORTS / "04_分组误差.csv", groups)
    # 仅用已锁定的模型配置重训，移除整组而不调参，不将测试集用于选轮次。
    ablation = []
    for label, removed in FEATURE_GROUPS.items():
        cols = [f for f in out_features if f not in removed]
        part = {}
        for target in TARGETS:
            reduced = fit(final, target, cols, chosen[target])
            part[target] = estimate(reduced, test, cols)
        for code, pred in [("direct", part["total"]), ("staged", part["before"] + part["after"])]:
            losses = np.abs(y - pred) - np.abs(y - predictions[code])
            delta = cluster_delta(losses, test.courier_id)
            row = dict(group=label, model=code, mae=float(np.mean(np.abs(y - pred))),
                       delta_mae=delta["mean"], low=delta["low"], high=delta["high"],
                       delta_rmse=metrics(y, pred)["rmse"] - model_metrics[code]["rmse"],
                       delta_before=float(np.mean(np.abs(test.before - part["before"]))) - segment_metrics["before"]["mae"],
                       delta_after=float(np.mean(np.abs(test.after - part["after"]))) - segment_metrics["after"]["mae"])
            ablation.append(row)
        print(f"消融  {label}  分段总误差变化 {row['delta_mae']:.5f}", flush=True)
    write_csv(REPORTS / "05_分组消融.csv", ablation)
    # 均匀不放回抽取测试订单，计算分段树原生局部加性贡献后再合并同组变量。
    ii = np.random.default_rng(SEED).choice(len(test), 8192, replace=False)
    subset = test.iloc[ii][out_features]
    contributions = {label: boosters[label].predict(subset, pred_contrib=True, num_threads=4)
                     for label in ("before", "after")}
    errors = [np.max(np.abs(contributions[k].sum(axis=1) - boosters[k].predict(subset, num_threads=4)))
              for k in contributions]
    if max(errors) > 1e-6:
        raise RuntimeError("贡献值不能还原原始模型输出")
    attribs = []
    for group, group_cols in FEATURE_GROUPS.items():
        indices = [out_features.index(col) for col in group_cols]
        pre, post = [contributions[k][:, indices].sum(axis=1) for k in ("before", "after")]
        attribs.append({"group": group, "before": float(abs(pre).mean()),
                        "after": float(abs(post).mean()), "total": float(abs(pre + post).mean())})
    write_csv(REPORTS / "06_分段贡献.csv", attribs)
    hist = np.histogram(predictions["staged"] - y, bins=[-np.inf, -20, -15, -10, -5, 0, 5, 10, 15, 20, np.inf])[0]
    report = {
        "params": PARAMS, "features": out_features, "feature_groups": FEATURE_GROUPS, "chosen": chosen,
        "validation": validlog, "models": model_metrics, "model_names": model_names, "segments": segment_metrics,
        "error_correlation": stage_correlation, "staged_minus_direct": ci, "groups": groups, "ablation": ablation,
        "contributions": attribs, "contribution_rows": len(ii), "contribution_error": float(max(errors)),
        "clipped_counts": {k: int((v0 == 0).sum()) for k, v0 in phat.items()},
        "offline_check": maxdiff, "offline_n": len(ix), "constant": float(constant[0]),
        "residual_n": [int(a) for a in hist],
        "environment": dict(python=sys.version.split()[0], os=platform.system(), pandas=pd.__version__,
                            numpy=np.__version__, lightgbm=lgb.__version__, sklearn=sklearn.__version__),
    }
    write_json(DATA / "evaluation.json", report)
    write_json(REPORTS / "模型运行耗时.json", {"fit_seconds": times, "total_seconds": perf_counter() - started})
    print(f"完成全部实验，用时 {perf_counter() - started:.1f} 秒", flush=True)
    return report


if __name__ == "__main__":
    train()

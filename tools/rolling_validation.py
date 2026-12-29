"""逐日扩展训练窗口的回顾性补充验证。

在完成 delivery.prepare 后，从仓库根目录运行 python -m tools.rolling_validation。
沿用主实验的特征、种子、模型、候选轮数和指标。仅写入汇总结果，不覆盖主实验。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import platform

import lightgbm as lgb
import numpy as np
import pandas as pd
import sklearn
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from delivery.prepare import training_masks
from delivery.settings import (CACHE, END, FEATURES, REPORTS, SEED, START, TARGETS,
                               TEST_START, write_csv, write_json)
from delivery.train import PARAMS, ROUNDS, estimate, fit, metrics

DAY = 86400
ZONE = timezone(timedelta(hours=8))
FIRST_TEST = START + 3 * DAY
MODELS = {"median": "训练集中位数", "ridge": "岭回归",
          "direct": "直接提升树", "staged": "分段提升树"}


def date_text(second):
    return datetime.fromtimestamp(second, ZONE).date().isoformat()


def split_day(frame, cutoff):
    """初训、验证和重训只读取各自截止时点以前已完成的订单。"""
    start_valid = cutoff - DAY
    warm, warm_out = training_masks(frame, start_valid)
    final, final_out = training_masks(frame, cutoff)
    valid_day = (frame.grab_time >= start_valid) & (frame.grab_time < cutoff)
    valid = valid_day & final
    test = (frame.grab_time >= cutoff) & (frame.grab_time < cutoff + DAY)
    train, val, refit, holdout = (frame.loc[m] for m in (warm, valid, final, test))
    if any(d.empty for d in (train, val, refit, holdout)):
        raise ValueError("初训、验证、重训和测试都需要有效记录")
    if not (train.grab_time.max() < start_valid and train.arrive_time.max() < start_valid
            <= val.grab_time.min() and val.grab_time.max() < cutoff and val.arrive_time.max() < cutoff
            and refit.grab_time.max() < cutoff and refit.arrive_time.max() < cutoff
            <= holdout.grab_time.min() and holdout.grab_time.max() < cutoff + DAY):
        raise ValueError("时间分界检查未通过")
    info = dict(test_date=date_text(cutoff), valid_date=date_text(start_valid),
                train_n=len(train), train_purge=int(warm_out.sum()),
                valid_n=len(val), valid_purge=int((valid_day & final_out).sum()),
                fit_n=len(refit), fit_purge=int(final_out.sum()),
                main_test_overlap_n=int((holdout.grab_time >= TEST_START).sum()))
    if len(train) + info["train_purge"] + len(val) + info["valid_purge"] != len(refit) + info["fit_purge"]:
        raise ValueError("初训和重训窗口的接单总数不一致")
    return info, train, val, refit, holdout


def choose_rounds(train, val):
    chosen, log = {}, []
    for label in TARGETS:
        model = fit(train, label, FEATURES, max(ROUNDS))
        scores = {}
        for num in ROUNDS:
            p = estimate(model, val, FEATURES, num)
            scores[num] = metrics(val[label], p)["mae"]
            log.append(dict(target=label, rounds=num, mae=scores[num]))
        chosen[label] = min(scores, key=scores.get)
    return chosen, log


def predict_day(refit, holdout, chosen):
    constant = float(refit.total.median())
    linear = make_pipeline(StandardScaler(), Ridge(alpha=1.0))
    linear.fit(refit[FEATURES], refit.total)
    stages = {}
    for label in TARGETS:
        model = fit(refit, label, FEATURES, chosen[label])
        stages[label] = estimate(model, holdout, FEATURES)
    return {
        "median": np.full(len(holdout), constant),
        "ridge": np.maximum(0.0, linear.predict(holdout[FEATURES])),
        "direct": stages["total"],
        "staged": stages["before"] + stages["after"],
    }


def report_metrics(y, predictions):
    return {model: metrics(y, predictions[model]) for model in MODELS}


def report_rows(scope, info, chosen, summary):
    for key, name in MODELS.items():
        yield dict(scope=scope, **info, code=key, model=name,
                   rounds_total=chosen.get("total") if key == "direct" else None,
                   rounds_before=chosen.get("before") if key == "staged" else None,
                   rounds_after=chosen.get("after") if key == "staged" else None,
                   **summary[key])


def run():
    columns = ["order_id", "grab_time", "arrive_time", *FEATURES, *TARGETS]
    frame = pd.read_parquet(CACHE, columns=columns, filters=[("main", "=", True)])
    if (not frame.order_id.is_unique or not frame.grab_time.is_monotonic_increasing
            or not frame.grab_time.between(START, END - 1).all()
            or not (frame.grab_time < frame.arrive_time).all()):
        raise ValueError("请核对 features.parquet 的订单唯一性、时间范围与排序")
    observations, daily, rows = [], [], []
    predicted = {key: [] for key in MODELS}
    # 各日串行执行。提升树沿用主实验的四线程设置，线性回归的 BLAS 限为单线程。
    with threadpool_limits(limits=1, user_api="blas"):
        for cutoff in range(FIRST_TEST, END, DAY):
            info, train, val, refit, holdout = split_day(frame, cutoff)
            print(info, flush=True)
            chosen, log = choose_rounds(train, val)
            p = predict_day(refit, holdout, chosen)
            y = holdout.total.to_numpy(copy=True)
            summary = report_metrics(y, p)
            diff = summary["staged"]["mae"] - summary["direct"]["mae"]
            daily.append(dict(**info, chosen=chosen, validation=log, models=summary,
                              staged_minus_direct_mae=diff))
            rows.extend(report_rows("逐日", info, chosen, summary))
            observations.append(y)
            for key in MODELS:
                predicted[key].append(p[key])
            print(info["test_date"], chosen, {k: v["mae"] for k, v in summary.items()}, flush=True)
            del train, val, refit, holdout

    # 每天的测试集互斥，先拼接逐单真值与预测值再计算指标，避免平均每日 R² 或 RMSE。
    actual = np.concatenate(observations)
    if len(actual) != int((frame.grab_time >= FIRST_TEST).sum()):
        raise ValueError("滚动测试没有完整覆盖目标日期")
    pooled = report_metrics(actual, {key: np.concatenate(v) for key, v in predicted.items()})
    overlap = int((frame.grab_time >= TEST_START).sum())
    if overlap != sum(x["main_test_overlap_n"] for x in daily):
        raise ValueError("与主测试重叠的计数不一致")
    total_info = dict.fromkeys(info)
    total_info["main_test_overlap_n"] = overlap
    rows.extend(report_rows("五日合并", total_info, {}, pooled))
    report = dict(
        design="回顾性补充分析。10月23、24日的测试订单与主实验重叠，不能视为新增独立测试或替代主测试。",
        protocol=[
            "按北京时间逐日移动。每轮用测试日前一天作验证，初训截止验证日零点，重训截止测试日零点。",
            "训练订单接单、送达均严格早于相应截止时刻。验证订单在验证日接单并在测试日零点前送达。",
            "train_purge、valid_purge、fit_purge 分别按各自窗口统计尚未送达数，三个数不能相加。",
            "各目标依据验证 MAE 独立选轮次。重训纳入测试日前全部已完成主样本，当日测试覆盖所有主样本接单，含跨日送达订单。",
            "每日模型固定。接单状态按原特征表更新，同秒其他接单数以该秒事件收齐为前提。",
            "23日沿用与主实验相同的分界。24日已用23日作验证并重新训练，主实验则在23日零点冻结模型。",
            "时间连续且历史窗口重叠，各日结果相关。合并指标逐单重算，偏差等于预测减实际，时长单位为分钟。",
        ],
        first_train_date=date_text(START), first_test_date=date_text(FIRST_TEST),
        last_test_date=date_text(END - DAY), main_test_overlap_n=overlap,
        environment=dict(python=platform.python_version(), pandas=pd.__version__, numpy=np.__version__,
                         lightgbm=lgb.__version__, sklearn=sklearn.__version__),
        features=FEATURES, seed=SEED, params=PARAMS, rounds=ROUNDS, model_names=MODELS,
        daily=daily, pooled=pooled,
        staged_minus_direct_mae=pooled["staged"]["mae"] - pooled["direct"]["mae"],
    )
    write_csv(REPORTS / "10_逐日滚动验证.csv", rows)
    write_json(REPORTS / "逐日滚动验证.json", report)
    print("五日合并", pooled, flush=True)
    return report


if __name__ == "__main__":
    run()

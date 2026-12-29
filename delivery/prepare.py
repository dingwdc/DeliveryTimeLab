"""从运单恢复已接单订单，按北京时间重建接单瞬间的历史状态。

原始身份字段和坐标不进入展示库。生成的逐单中间表仅留在 .local 目录。
"""
from __future__ import annotations

import zipfile

import numpy as np
import pandas as pd

from .acquire import acquire
from .settings import (CACHE, DATA, END, FEATURES, MEMBER, REPORTS, START,
                       TARGETS, TEST_START, VAL_START, write_csv, write_json)

RADIUS = 6371.0088


def haversine(lat1, lon1, lat2, lon2):
    """输入为微度；输出为球面最短距离，单位为千米。"""
    a, b, c, d = [np.deg2rad(np.asarray(x, dtype=np.float64) / 1_000_000.0)
                  for x in (lat1, lon1, lat2, lon2)]
    z = np.sin((c - a) / 2) ** 2 + np.cos(a) * np.cos(c) * np.sin((d - b) / 2) ** 2
    return 2 * RADIUS * np.arcsin(np.sqrt(np.clip(z, 0, 1)))


def rider_state(courier, grab, fetch, arrive):
    """按骑手在时间轴上的三个累计事件数作差。同秒新接单另记。

    每组的时间映到不相交的整数区间，避免逐行查找和跨日重置。
    已完成指 arrive <= t。在手指 grab < t 且 arrive > t。
    已取未交指 fetch <= t 且 arrive > t。要求所有 fetch 严格晚于 grab。
    """
    c, g, p, a = [np.asarray(v, dtype=np.int64) for v in (courier, grab, fetch, arrive)]
    if np.any(g >= p) or np.any(p >= a):
        raise ValueError("重建状态需要有效且严格递增的三个时点")
    base = (c - c.min()) * (a.max() - g.min() + 2)
    now = base + g
    ordered = np.sort(now)
    before = np.searchsorted(ordered, now, side="left")
    simultaneous = np.searchsorted(ordered, now, side="right") - before - 1
    delivered = np.searchsorted(np.sort(base + a), now, side="right")
    active = before - delivered
    picked = np.searchsorted(np.sort(base + p), now, side="right") - delivered
    if ((picked > active) | (picked < 0) | (simultaneous < 0)).any():
        raise ValueError("骑手状态计数越界")
    return active, picked, simultaneous


def window_count(group, when, seconds=900):
    """同组 [t−seconds, t) 的接单次数，不含任一同秒事件。"""
    group = np.asarray(group, dtype=np.int64)
    when = np.asarray(when, dtype=np.int64)
    width = when.max() - when.min() + seconds + 2
    key = (group - group.min()) * width + when
    ordered = np.sort(key)
    return (np.searchsorted(ordered, key, side="left") -
            np.searchsorted(ordered, key - seconds, side="left"))


def quality_mask(d):
    return ((d.grab_time > 0) & (d.grab_time < d.fetch_time) & (d.fetch_time < d.arrive_time)
            & (d.platform_order_time > 0) & (d.platform_order_time <= d.grab_time))


def training_masks(x, cutoff):
    """在时间边界前尚未送达的订单不能提供当时的训练标签。"""
    before = x.grab_time < cutoff
    return before & (x.arrive_time < cutoff), before & (x.arrive_time >= cutoff)


def build():
    with zipfile.ZipFile(acquire()) as z, z.open(MEMBER) as source:
        src = pd.read_csv(source, index_col=0)
    n = len(src)
    if src.isna().any().any() or not src.waybill_id.is_unique:
        raise ValueError("原始字段缺失或运单编号重复，请复核版本")
    if not set(src.is_courier_grabbed.unique()) <= {0, 1}:
        raise ValueError("接单标志异常")
    accepted = src.loc[src.is_courier_grabbed == 1].copy()
    if not accepted.order_id.is_unique or len(accepted) != src.order_id.nunique():
        raise ValueError("一订单对应一条接单运单的前提未满足")
    d = accepted.loc[quality_mask(accepted)].copy()
    coords = d[["grab_lat", "grab_lng", "sender_lat", "sender_lng", "recipient_lat", "recipient_lng"]]
    if (coords == 0).any().any() or (coords.iloc[:, ::2].abs() > 90e6).any().any() or (coords.iloc[:, 1::2].abs() > 180e6).any().any():
        raise ValueError("坐标异常")
    x = d[["order_id", "waybill_id", "courier_id", "poi_id", "da_id", "grab_time",
           "fetch_time", "arrive_time", "is_prebook"]].copy()
    # 先用全部有效接单事件重建状态，再筛选非预约目标订单。
    x["active"], x["picked"], x["simultaneous"] = rider_state(
        x.courier_id, x.grab_time, x.fetch_time, x.arrive_time)
    x["merchant_15"] = window_count(x.poi_id, x.grab_time)
    x["area_15"] = window_count(x.da_id, x.grab_time)
    x["age_min"] = (x.grab_time - d.platform_order_time) / 60.0
    x["shop_km"] = haversine(d.grab_lat, d.grab_lng, d.sender_lat, d.sender_lng)
    x["drop_km"] = haversine(d.sender_lat, d.sender_lng, d.recipient_lat, d.recipient_lng)
    local = pd.to_datetime(x.grab_time, unit="s", utc=True).dt.tz_convert("Asia/Shanghai")
    x["day"] = local.dt.day
    x["hour"] = local.dt.hour
    x["weekend"] = (local.dt.dayofweek >= 5).astype("int8")
    x["period"] = np.searchsorted([6, 10, 14, 17, 20], x.hour, side="right")
    angle = 2 * np.pi * ((x.grab_time + 28800) % 86400) / 86400
    x["sin_time"], x["cos_time"] = np.sin(angle), np.cos(angle)
    x["load_bin"] = x.active.clip(upper=4)
    x["dist_bin"] = np.floor(x.drop_km).astype(int).clip(upper=5)
    x["before"] = (x.fetch_time - x.grab_time) / 60.0
    x["after"] = (x.arrive_time - x.fetch_time) / 60.0
    x["total"] = (x.arrive_time - x.grab_time) / 60.0
    if not np.allclose(x.before + x.after, x.total, rtol=0, atol=1e-10):
        raise ValueError("分段求和与总时长不相等")
    if not np.isfinite(x[FEATURES + TARGETS].values).all():
        raise ValueError("有非有限值")
    within = (x.grab_time >= START) & (x.grab_time < END)
    x["main"] = within & (x.is_prebook == 0)
    m = x.loc[x.main]
    vfit, vpurge = training_masks(m, VAL_START)
    tfit, tpurge = training_masks(m, TEST_START)
    val = (m.grab_time >= VAL_START) & (m.grab_time < TEST_START) & (m.arrive_time < TEST_START)
    test = m.grab_time >= TEST_START
    q = {
        "waybills": n, "orders": int(src.order_id.nunique()), "riders_raw": int(src.courier_id.nunique()),
        "merchants_raw": int(src.poi_id.nunique()), "rejected": n - len(accepted),
        "multiple_waybills": int((src.groupby("order_id").size() > 1).sum()),
        "accepted": len(accepted), "invalid": len(accepted) - len(d),
        "arrival_zero": int((accepted.arrive_time == 0).sum()), "valid": len(x),
        "valid_prebook": int(x.is_prebook.sum()), "outside": int((~within).sum()),
        "main": len(m), "riders": int(m.courier_id.nunique()), "merchants": int(m.poi_id.nunique()),
        "areas": int(m.da_id.nunique()), "date_mismatch_valid": int((local.dt.strftime("%Y%m%d").astype(int) != d.dt).sum()),
        "weekend_mismatch_valid": int((x.weekend != d.is_weekend).sum()),
        "same_second_main": int((m.simultaneous > 0).sum()),
        "extreme_120": int((m.total > 120).sum()), "over_40": int((m.total > 40).sum()),
        "valid_train": int(vfit.sum()), "valid_purge": int(vpurge.sum()), "valid_eval": int(val.sum()),
        "fit": int(tfit.sum()), "fit_purge": int(tpurge.sum()), "test": int(test.sum()),
        "day_n": {str(k): int(v) for k, v in m.groupby("day").size().items()},
        "feature_quantiles": {col: [float(a) for a in m[col].quantile([0, .01, .5, .99, 1])]
                              for col in FEATURES + TARGETS},
        "duplicate_waybill_id": int(src.waybill_id.duplicated().sum()),
        "duplicate_accepted_order_id": int(accepted.order_id.duplicated().sum()),
        "unique_ids_in_main": int(m.order_id.nunique()),
    }
    if not (len(m) == m.order_id.nunique() and len(m) > 20000):
        raise ValueError("研究样本不足或订单重复")
    # 唯一性与原始表逐项对照后，按接单时刻稳定排序，便于重复拟合。
    x.sort_values(["grab_time", "waybill_id"], inplace=True)
    x.reset_index(drop=True, inplace=True)
    CACHE.parent.mkdir(exist_ok=True, parents=True)
    x.to_parquet(CACHE, index=False, compression="zstd")
    write_json(DATA / "quality.json", q)
    stages = [
        ("原始运单", n, 0, n),
        ("已接单", n, q["rejected"], q["accepted"]),
        ("时序有效", q["accepted"], q["invalid"], q["valid"]),
        ("非预约", q["valid"], q["valid_prebook"], int((x.is_prebook == 0).sum())),
        ("接单在八个自然日内", int((x.is_prebook == 0).sum()), int((~within & (d.is_prebook == 0)).sum()), len(m)),
    ]
    write_csv(REPORTS / "01_清洗流水.csv", [dict(步骤=k, 进入=a, 排除=b, 保留=c) for k, a, b, c in stages])
    print(f"原始运单 {n:,} → 完整订单 {len(x):,} → 主样本 {len(m):,} → 日期外测试 {q['test']:,}")
    return q


if __name__ == "__main__":
    build()

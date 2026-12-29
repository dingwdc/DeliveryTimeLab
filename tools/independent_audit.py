"""从原始压缩包独立复核清洗、逐单特征、时间划分和汇总指标。

在仓库根目录执行 python tools/independent_audit.py 。加 --check-only 只核对不写文件。
依赖 numpy、pyarrow，需先按项目说明取得原始文件并生成 features.parquet。
不导入项目处理模块。输出只含汇总结果，不含运单、订单、骑手或商户编号。
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import zipfile

import numpy as np
import pyarrow.csv as acsv
import pyarrow.parquet as apq


ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "results" / "独立复核.json"
RAW = ROOT / ".local" / "raw" / "all_waybill_info_meituan_0322.csv.zip"
CACHE = ROOT / ".local" / "features.parquet"
ZONE = timezone(timedelta(hours=8))
EPOCH0 = date(1970, 1, 1)
START, VALID, TEST, END = [
    int(datetime(2022, 10, d, tzinfo=ZONE).timestamp()) for d in (17, 22, 23, 25)
]
DIST_TOL = 1e-8  # 千米，相当于 0.01 毫米
NUM_TOL = 1e-10


def count(mask):
    return int(np.count_nonzero(mask))


def digest(stream):
    h = sha256()
    for chunk in iter(lambda: stream.read(1 << 20), b""):
        h.update(chunk)
    return h.hexdigest()


def read_raw():
    """先查压缩包和成员摘要，再用 Arrow 解析，避免复用主程序的 CSV 读取过程。"""
    spec = json.loads((ROOT / "data" / "source.json").read_text(encoding="utf-8-sig"))
    with RAW.open("rb") as file:
        file_hash = digest(file)
    if file_hash != spec["sha256"] or RAW.stat().st_size != spec["archive_bytes"]:
        raise ValueError("原始压缩包版本不匹配。")
    with zipfile.ZipFile(RAW) as archive:
        name = RAW.stem
        if name != spec["member"] or archive.namelist().count(name) != 1:
            raise ValueError("压缩包成员不符。")
        with archive.open(name) as f:
            csv_hash = digest(f)
        if csv_hash != spec["member_sha256"] or archive.getinfo(name).file_size != spec["member_bytes"]:
            raise ValueError("原始 CSV 摘要或字节数不符。")
        with archive.open(name) as f:
            tab = acsv.read_csv(f, read_options=acsv.ReadOptions(use_threads=False))
    if len(set(tab.column_names)) != tab.num_columns:
        raise ValueError("CSV 包含重复字段。")
    raw = {k: tab[k].to_numpy() for k in tab.column_names if k}
    checks = {
        "压缩包SHA256": file_hash, "成员SHA256": csv_hash,
        "字段数_不含无名索引": len(raw),
        "缺失单元格数_不含无名索引": sum(tab[k].null_count for k in raw),
    }
    return raw, checks


def local_day(seconds):
    """用固定东八区的 Unix 日序号计算，不调用 pandas 日期转换。"""
    return np.floor_divide(seconds + 8 * 3600, 86400)


def day_labels(days):
    idx, inv = np.unique(days, return_inverse=True)
    cal = [EPOCH0 + timedelta(days=int(d)) for d in idx]
    ymd = np.array([d.year * 10000 + d.month * 100 + d.day for d in cal])
    weekend = np.array([int(d.weekday() in (5, 6)) for d in cal])
    return ymd[inv], weekend[inv]


def sphere_km(lat_a, lon_a, lat_b, lon_b):
    """单位球面上用两个三维向量的和、差长度计算夹角，与半正矢法交叉核实。"""
    def point(lat, lon):
        lat = lat * (np.pi / 180_000_000)
        lon = lon * (np.pi / 180_000_000)
        return np.column_stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)))

    a, b = point(lat_a, lon_a), point(lat_b, lon_b)
    angle = 2 * np.arctan2(np.linalg.norm(a - b, axis=1), np.linalg.norm(a + b, axis=1))
    return 6371.0088 * angle


def linear_quantiles(v, probs):
    """手工按排序位置做线性插值，和主程序的 DataFrame 分位数比较。"""
    a = np.sort(v.astype(np.float64))
    out = []
    for p in probs:
        pos = float(p) * (len(a) - 1)
        lo = int(pos)
        delta = pos - lo
        out.append(float(a[lo] + delta * (a[min(lo + 1, len(a) - 1)] - a[lo])))
    return out


def replay(d):
    """按全局秒批量回放。在同秒接单全部查询完以前不加入本秒事件。

    骑手直接保留尚未完成的工作单集合，窗口使用双端队列。完全不依赖
    主程序的分组键平移、累计事件数差分及 searchsorted。
    """
    g = d["grab_time"]
    n = len(g)
    if np.any(g[1:] < g[:-1]):
        raise ValueError("独立回放输入未按接单秒排序。")
    fields = ("active", "picked", "simultaneous", "merchant_15", "area_15")
    out = {k: np.zeros(n, np.int32) for k in fields}
    active, picked, same, shop, area = (out[k] for k in fields)
    cases = Counter()
    pending = defaultdict(list)
    shop_history, area_history = defaultdict(deque), defaultdict(deque)

    # 每个窗口按接单时间顺序只入队和出队一次。先查再写，左端恰好 900 秒的事件保留。
    def previous(queue, t, midnight, prefix):
        low = t - 900
        while queue and queue[0] < low:
            queue.popleft()
        if queue:
            cases[prefix + "恰好含900秒前接单"] += int(queue[0] == low)
            cases[prefix + "含跨日接单"] += int(queue[0] < midnight)
        return len(queue)

    left = 0
    while left < n:
        t = int(g[left])
        midnight = ((t + 28800) // 86400) * 86400 - 28800
        right = left + 1
        while right < n and g[right] == t:
            right += 1
        batch = defaultdict(list)
        for i in range(left, right):
            batch[int(d["courier_id"][i])].append(i)
            shop[i] = previous(shop_history[int(d["poi_id"][i])], t, midnight, "商户")
            area[i] = previous(area_history[int(d["da_id"][i])], t, midnight, "业务区")
        for courier, jobs in batch.items():
            size = len(jobs)
            alive = []
            fetched = 0
            just_fetched = just_arrived = cross_day = booked = False
            for t0, ft, at, pre in pending[courier]:
                if at <= t:
                    just_arrived |= at == t
                    continue
                alive.append((t0, ft, at, pre))
                fetched += int(ft <= t)
                just_fetched |= ft == t
                cross_day |= t0 < midnight
                booked |= pre
            cases["先前订单在当前秒送达_已排除"] += size * int(just_arrived)
            cases["先前订单在当前秒取餐_已计入"] += size * int(just_fetched)
            cases["含跨日在手订单"] += size * int(cross_day)
            cases["含预约在手订单"] += size * int(booked)
            cases["骑手同秒接多单"] += size * int(size > 1)
            for i in jobs:
                active[i], picked[i], same[i] = len(alive), fetched, size - 1
            for i in jobs:
                alive.append((t, int(d["fetch_time"][i]), int(d["arrive_time"][i]),
                              bool(d["is_prebook"][i])))
            pending[courier] = alive
        for i in range(left, right):
            shop_history[int(d["poi_id"][i])].append(t)
            area_history[int(d["da_id"][i])].append(t)
        left = right
    return out, dict(cases)


def summary(seconds):
    q = linear_quantiles(seconds, (0, .25, .5, .75, .9, .95, .99, 1))
    return {
        "样本量": len(seconds), "时长合计_秒": int(np.sum(seconds, dtype=np.int64)),
        "均值_分钟": round(float(seconds.mean()) / 60, 6),
        "分位数_分钟": {k: round(v / 60, 6)
                    for k, v in zip(("最小", "P25", "P50", "P75", "P90", "P95", "P99", "最大"), q)},
    }


def audit():
    raw, source = read_raw()
    faults = []

    def require(test, name):
        if not test:
            faults.append(name)

    require(source["缺失单元格数_不含无名索引"] == 0, "源表缺失值")
    take = raw["is_courier_grabbed"] == 1
    refused = raw["is_courier_grabbed"] == 0
    require(np.all(take | refused), "接单标志取值")
    require(np.all(np.isin(raw["is_prebook"], [0, 1])), "预约标志取值")
    order_keys, multiplicity = np.unique(raw["order_id"], return_counts=True)
    chosen, per_order = np.unique(raw["order_id"][take], return_counts=True)
    one_each = np.array_equal(order_keys, chosen) and np.all(per_order == 1)
    require(one_each, "每个订单恰好一条接单运单")
    n = len(take)
    unique_bills = len(np.unique(raw["waybill_id"]))
    require(n == unique_bills, "原始运单号唯一")
    # 先计算反例的并集，再取其补集，避免把相互重叠的异常重复扣除。
    bad = {
        "下单非正": raw["platform_order_time"] <= 0,
        "接单非正": raw["grab_time"] <= 0,
        "下单晚于接单": raw["platform_order_time"] > raw["grab_time"],
        "接单不早于取餐": raw["grab_time"] >= raw["fetch_time"],
        "取餐不早于送达": raw["fetch_time"] >= raw["arrive_time"],
    }
    invalid = take & np.logical_or.reduce(tuple(bad.values()))
    # 即便没有可用的送达标签，接单事件本身也可能真实发生。
    # 保留足以估计这一回顾性筛选影响的字段，始终只在内存中使用。
    partial = [
        (int(raw["grab_time"][i]), raw["courier_id"][i], raw["poi_id"][i], raw["da_id"][i])
        for i in np.flatnonzero(invalid & (raw["grab_time"] > 0) & (raw["arrive_time"] == 0))
    ]
    selected = np.flatnonzero(take & ~invalid)
    # 同秒只按输入顺序排列。与缓存对读时再用运单号对齐，独立于其排序方式。
    order = selected[np.argsort(raw["grab_time"][selected], kind="stable")]
    d = {k: v[order] for k, v in raw.items()}
    rejected_fields = ["grab_time", "fetch_time", "arrive_time", "grab_lat", "grab_lng"]
    rejected_nonzero = count(refused & np.logical_or.reduce([raw[c] != 0 for c in rejected_fields]))
    source.update({
        "接单运单与原始订单一一对应": bool(one_each),
        "拒单记录中接取送时间及接单坐标未全置零的行数": rejected_nonzero,
        "无效接单条件命中数_各项可重叠": {key: count(take & val) for key, val in bad.items()},
        "每单原始运单数最大值": int(multiplicity.max()),
    })
    require(rejected_nonzero == 0, "未接单记录零值约定")
    counts = {
        "waybills": n, "orders": len(order_keys), "riders_raw": len(np.unique(raw["courier_id"])),
        "merchants_raw": len(np.unique(raw["poi_id"])), "rejected": count(refused),
        "multiple_waybills": count(multiplicity >= 2), "accepted": count(take),
        "invalid": count(invalid), "arrival_zero": count(take & (raw["arrive_time"] == 0)),
        "valid": len(order), "duplicate_waybill_id": n - unique_bills,
        "duplicate_accepted_order_id": count(take) - len(chosen),
    }
    del raw, bad, selected, chosen, per_order, order_keys, multiplicity
    g, p, a = d["grab_time"], d["fetch_time"], d["arrive_time"]
    days = local_day(g)
    ymd, weekend = day_labels(days)
    submitted_dates, submitted_weekends = day_labels(local_day(d["platform_order_time"]))
    booked = d["is_prebook"] == 1
    within = (ymd >= 20221017) & (ymd <= 20221024)
    main = within & ~booked
    require(np.array_equal(within, (g >= START) & (g < END)), "自然日与时间戳筛选一致")
    sec = {"before": p - g, "after": a - p, "total": a - g}
    require(np.array_equal(sec["total"], sec["before"] + sec["after"]), "总秒数等于两段之和")
    require(np.all((sec["before"] > 0) & (sec["after"] > 0)), "分段秒数严格为正")
    first_quarter = main & (g < START + 900)
    test = main & (ymd >= 20221023)
    vfit = main & (a < VALID)
    vpurge = main & (g < VALID) & ~vfit
    val = main & (ymd == 20221022) & (a < TEST)
    fit = main & (a < TEST)
    purge = main & (g < TEST) & ~fit
    require(np.array_equal(fit | purge | test, main) and not np.any((fit | purge) & test),
            "拟合、跨界和测试划分")
    require(not np.any(vfit & (g >= VALID)), "验证前训练无晚于切点的接单")
    require(not np.any(fit & (g >= TEST)), "测试前训练无晚于切点的接单")
    counts.update({
        "valid_prebook": count(booked), "outside": count(~within), "main": count(main),
        "riders": len(np.unique(d["courier_id"][main])), "merchants": len(np.unique(d["poi_id"][main])),
        "areas": len(np.unique(d["da_id"][main])), "date_mismatch_valid": count(ymd != d["dt"]),
        "weekend_mismatch_valid": count(weekend != d["is_weekend"]),
        "extreme_120": count(main & (sec["total"] > 7200)), "over_40": count(main & (sec["total"] > 2400)),
        "valid_train": count(vfit), "valid_purge": count(vpurge), "valid_eval": count(val),
        "fit": count(fit), "fit_purge": count(purge), "test": count(test),
        "day_n": {str(day): count(main & (ymd == 20221000 + day)) for day in range(17, 25)},
        "unique_ids_in_main": len(np.unique(d["order_id"][main])),
    })
    require(count(main) == counts["unique_ids_in_main"] and count(main) >= 20000, "主样本唯一性和规模")
    require(sum(counts["day_n"].values()) == count(main), "按日合计")
    require(count(main) == count(fit) + count(purge) + count(test), "主样本划分计数平衡")
    require(count(main) == count(vfit) + count(vpurge) + count(main & (ymd == 20221022)) + count(test),
            "验证划分计数平衡")
    restored_shop, restored_area, later_today = (np.zeros(len(g), dtype=bool) for _ in range(3))
    for stamp, rider, poi, district in partial:
        # 对后来的这一单，缺失送达记录的接单秒需落在 [t-900,t)。
        window = main & (g > stamp) & (g <= stamp + 900)
        restored_shop |= window & (d["poi_id"] == poi)
        restored_area |= window & (d["da_id"] == district)
        later_today |= (main & (g > stamp) & (days == local_day(stamp)) & (d["courier_id"] == rider))
    boundary = {
        "口径": "固定东八区。主样本按接单自然日划分，日界采用左闭右开。模型拟合须在切点前已送达。",
        "预约且接单窗外": count(booked & ~within), "非预约且接单窗外": count(~booked & ~within),
        "有效接单_原日期与平台下单日不一致": count(submitted_dates != d["dt"]),
        "有效接单_原周末标志与平台下单日不一致": count(submitted_weekends != d["is_weekend"]),
        "有效接单_原周末标志与接单日不一致": count(weekend != d["is_weekend"]),
        "主样本_周末接单": count(main & (weekend == 1)),
        "主样本_原周末标志与接单日不一致": count(main & (weekend != d["is_weekend"])),
        "主样本_接单与送达不在同一日": count(main & (days != local_day(a))),
        "主样本_接单与取餐不在同一日": count(main & (days != local_day(p))),
        "主样本_接单在窗内且送达在窗外": count(main & (a >= END)),
        "验证日接单但在测试切点前未送达": count(main & (ymd == 20221022) & (a >= TEST)),
        "主样本_恰在验证切点送达": count(main & (a == VALID)),
        "主样本_恰在测试切点送达": count(main & (a == TEST)),
        "主样本_恰在测试切点接单": count(main & (g == TEST)),
        "主样本_恰好40分钟": count(main & (sec["total"] == 2400)),
        "主样本_恰好120分钟": count(main & (sec["total"] == 7200)),
        "历史左截断": "首日00:15前的15分钟窗口缺少前一天的接单记录。更早的在途任务亦可能不可观察。",
        "主样本_首日00时15分前": count(first_quarter),
        "排除首日最初15分钟后的主样本总时长": summary(sec["total"][main & ~first_quarter]),
        "无送达时间事件的回顾性筛选影响": {
            "有接单且送达为零的记录数": len(partial),
            "若只将其接单事件补回_商户窗口变化的主样本行数": count(restored_shop),
            "若只将其接单事件补回_业务区窗口变化的主样本行数": count(restored_area),
            "若只将其接单事件补回_任一窗口变化的主样本行数": count(restored_shop | restored_area),
            "同一骑手当天稍后接单的主样本行数": count(later_today),
            "说明": "主流程先限定完整事件，再重建历史。此处只测试15分钟计数的变化，不补造送达时间或训练标签。",
        },
    }
    coords = {}
    for tag in ("grab", "sender", "recipient"):
        lat, lon = d[tag + "_lat"], d[tag + "_lng"]
        invalid_xy = count((lat == 0) | (lon == 0) | (np.abs(lat) > 90_000_000) |
                           (np.abs(lon) > 180_000_000))
        coords[tag] = {"超出微度范围或为零的行数": invalid_xy,
                       "原始纬度绝对值中位数的十进制数量级": int(np.floor(np.log10(np.median(np.abs(lat))))),
                       "原始经度绝对值中位数的十进制数量级": int(np.floor(np.log10(np.median(np.abs(lon)))))}
        require(invalid_xy == 0, "微度坐标范围_" + tag)
    km1 = sphere_km(d["grab_lat"], d["grab_lng"], d["sender_lat"], d["sender_lng"])
    km2 = sphere_km(d["sender_lat"], d["sender_lng"], d["recipient_lat"], d["recipient_lng"])
    coords.update({
        "尺度": "经纬度为微度，先换算为弧度。利用单位球上三维向量的和差求夹角，再乘6371.0088千米。",
        "解释": "官方勘误第2.1节说明经纬度统一平移且未缩放。距离为脱敏坐标的球面最短距离，不能充当真实路程。",
        "主样本_接单点与商家坐标相同": count(main & (km1 == 0)),
        "主样本_商家与顾客坐标相同": count(main & (km2 == 0)),
        "主样本_到店距离中位数_千米": round(float(np.median(km1[main])), 6),
        "主样本_商客距离中位数_千米": round(float(np.median(km2[main])), 6),
    })

    events, cases = replay(d)
    counts["same_second_main"] = count(main & (events["simultaneous"] > 0))
    require(np.all(events["active"] >= events["picked"]), "已取未达数不超过在手数")
    sec_midnight = (g - (days * 86400 - 28800)).astype(np.int64)
    hour = sec_midnight // 3600
    clock = np.exp(1j * (np.pi / 43200.0) * sec_midnight)
    period = np.repeat(np.arange(6), [6, 4, 4, 3, 3, 4])[hour]
    fields = {k: d[k] for k in ("order_id", "waybill_id", "courier_id", "poi_id", "da_id",
                                "grab_time", "fetch_time", "arrive_time", "is_prebook")}
    fields.update(events)
    fields.update({
        "age_min": (g - d["platform_order_time"]) / 60.0, "shop_km": km1, "drop_km": km2,
        "day": ymd % 100, "hour": hour, "weekend": weekend, "period": period,
        "sin_time": clock.imag, "cos_time": clock.real, "load_bin": np.minimum(events["active"], 4),
        "dist_bin": sum((km2 >= k).astype(np.int16) for k in range(1, 6)), "main": main,
        **{name: values / 60.0 for name, values in sec.items()},
    })
    # 运单集合先对齐，再逐字段检查；缓存的计数值和标志均不参与独立计算。
    saved = apq.read_table(CACHE, use_threads=False)
    require(saved.num_rows == len(order), "缓存有效行数")
    require(len(saved.column_names) == len(fields) and set(saved.column_names) == set(fields), "缓存字段集合")
    rekey = np.argsort(d["waybill_id"])
    cached_keys = saved["waybill_id"].to_numpy()
    cached_order = np.argsort(cached_keys)
    if not np.array_equal(cached_keys[cached_order], d["waybill_id"][rekey]):
        raise ValueError("缓存与独立筛选的运单集合不一致。")
    by_key = np.empty_like(rekey)
    by_key[rekey] = cached_order
    cached_stamp = saved["grab_time"].to_numpy()
    require(not np.any((cached_stamp[1:] < cached_stamp[:-1]) |
                       ((cached_stamp[1:] == cached_stamp[:-1]) & (cached_keys[1:] < cached_keys[:-1]))),
            "缓存按接单时间和同秒运单号排序")
    mismatch, main_mismatch, error = {}, {}, {}
    any_diff = np.zeros(len(order), dtype=bool)
    for name, value in fields.items():
        target = saved[name].to_numpy()[by_key]
        if value.dtype.kind == "f":
            delta = np.abs(value - target)
            off = ~np.isfinite(delta) | (delta > (DIST_TOL if name in ("shop_km", "drop_km") else NUM_TOL))
            error[name] = float(np.max(delta)) if np.all(np.isfinite(delta)) else None
        else:
            off = value != target
        mismatch[name] = count(off)
        main_mismatch[name] = count(off & main)
        any_diff |= off
        require(not np.any(off), "缓存重算差异_" + name)
    expected = json.loads((ROOT / "data" / "quality.json").read_text(encoding="utf-8-sig"))
    numeric = {k: v for k, v in expected.items() if k != "feature_quantiles"}
    count_diff = sorted(key for key in set(counts) | set(numeric) if counts.get(key) != numeric.get(key))
    require(not count_diff, "汇总计数")
    probs = (0, .01, .5, .99, 1)
    q_diff, compared = [], 0
    keys = ("shop_km", "drop_km", "active", "picked", "simultaneous", "sin_time", "cos_time",
            "weekend", "merchant_15", "area_15", "age_min", "total", "before", "after")
    require(set(expected["feature_quantiles"]) == set(keys), "统计分位数字段集合")
    for name in keys:
        q = linear_quantiles(fields[name][main], probs)
        exp = expected["feature_quantiles"][name]
        tolerance = DIST_TOL if name in ("shop_km", "drop_km") else NUM_TOL
        compared += len(q)
        if len(exp) != len(q) or not np.allclose(q, exp, rtol=0, atol=tolerance):
            q_diff.append(name)
    require(not q_diff, "汇总分位数")
    return {
        "复核结果": "通过" if not faults else "发现差异", "异常项": faults,
        "复核方法": "从原始ZIP以Arrow独立读取。按全局接单秒回放任务集合与两个滚动队列，按运单号与缓存对齐。复算阶段不读取主程序处理函数或缓存特征。",
        "源文件核对": source,
        "独立复算计数": counts,
        "汇总对照": {"与quality.json不符的计数字段": count_diff, "分位数核对值数": compared,
                  "分位数不一致字段": q_diff, "分位点": list(probs)},
        "分段时长": {k: summary(v[main]) for k, v in sec.items()},
        "跨日与边界": boundary,
        "空间检查": coords,
        "事件回放": {
            "样本": "全体时序有效接单，预约和接单日期落在研究窗外的记录也参与状态回放。",
            "在手": "先前接单且当前秒尚未送达的记录。已取还要求取餐秒不晚于当前秒。",
            "同秒": "同骑手本秒接单量减一。同秒任务先查询后写入，互不计入此前在手。",
            "窗口": "商户和业务区分别统计 [t−900,t) 的有效接单事件。跨日延续，不把预约记录提前剔除。",
            "实际边界覆盖_按当前接单行计_可重叠": cases,
            "有效样本逐列差异行数": {k: mismatch[k] for k in events},
            "主样本逐列差异行数": {k: main_mismatch[k] for k in events},
        },
        "缓存全量对照": {
            "核对行数": len(order), "核对列数": len(fields), "至少一列不一致的行数": count(any_diff),
            "整数与标志": "逐值相等", "距离绝对容差_千米": DIST_TOL, "其余浮点绝对容差": NUM_TOL,
            "各字段不一致行数": mismatch, "浮点最大绝对差": error,
        },
        "限制": "只验证可观察的运单记录、计算口径与文件的一致性。无法恢复观察窗之前的任务、未入表订单或实际道路路径。",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true", help="只复算，不写报告")
    opt = parser.parse_args()
    result = audit()
    if not opt.check_only:
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                          encoding="utf-8")
    c = result["缓存全量对照"]
    print(f"独立复核{result['复核结果']}，全量 {c['核对行数']:,} 行 × {c['核对列数']} 列，"
          f"差异 {c['至少一列不一致的行数']:,} 行。")
    if result["异常项"]:
        raise SystemExit("、".join(result["异常项"]))


if __name__ == "__main__":
    main()

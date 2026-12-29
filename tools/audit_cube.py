"""独立复算全部图表切片并逐项验证查询和导出。先执行 python -m delivery.prepare。
从仓库根目录执行 python -m tools.audit_cube，或追加 --check-only 只读校验。
"""

from __future__ import annotations

import argparse
import codecs
from collections import Counter
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
from itertools import product
import json
import math
from pathlib import Path
import tempfile

import numpy as np
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
REPORT = ROOT / "results" / "图表切片复核.json"
DIMS = ("day", "period", "dist_bin", "load_bin", "hour")
LEVELS = (range(17, 25), range(6), range(6), range(5), range(24))
PERIOD_OF_HOUR = (0,) * 6 + (1,) * 4 + (2,) * 4 + (3,) * 3 + (4,) * 3 + (5,) * 4
MINUTES = ("before", "after", "mean", "p50", "p90")
METRICS = MINUTES + ("tail", "hist")
ALLOWED = {*DIMS, "n", *METRICS}
EDGES = (10, 15, 20, 25, 30, 35, 40, 50)
HIST_BINS = np.asarray((0, *EDGES, np.inf)) * 60
TOL = 5.001e-9   # cells.json 保留八位小数，容许末位半个单位及浮点舍入误差


def require(ok, context):
    if not ok:
        raise ValueError(f"图表复核不通过，检查 {context}")


def read_source():
    """仅读取时间戳、预约标志、商客距离和在手数，不复用汇总代码或已分好的箱。"""
    columns = ["grab_time", "fetch_time", "arrive_time", "is_prebook", "drop_km", "active"]
    tab = pq.ParquetFile(ROOT / ".local" / "features.parquet").read(columns=columns, use_threads=False)
    require(all(c.null_count == 0 for c in tab.columns), "逐单数据有空值")
    grab, fetch, arrive, booked, distance, load = (tab[c].to_numpy() for c in columns)
    start = int(datetime(2022, 10, 17, tzinfo=timezone(timedelta(hours=8))).timestamp())
    offsets = grab - start
    keep = (booked == 0) & (offsets >= 0) & (offsets < 8 * 86400)
    require(np.all((grab < fetch) & (fetch < arrive)), "接取送时间先后")
    require(np.all((load >= 0) & np.isfinite(distance) & (distance >= 0)), "在手单量和距离")
    times = offsets[keep]
    day = times // 86400 + 17
    hour = (times // 3600) % 24
    period = np.asarray(PERIOD_OF_HOUR)[hour]
    dist_bin = sum(distance[keep] >= i for i in range(1, 6))
    load_bin = np.minimum(load[keep], 4)
    pre = fetch[keep] - grab[keep]
    post = arrive[keep] - fetch[keep]
    total = pre + post
    # 按总时长进行一次全局排序。后续稳定分组保留组内顺序，直接取分位点两端。
    order = total.argsort(kind="stable")
    dims = tuple(a[order].astype(np.int8) for a in (day, period, dist_bin, load_bin, hour))
    return dims, pre[order], post[order], total[order]


def quantile(seconds, tenths):
    """线性分位数。位置按整数十分位计算，最后从秒换算为分钟。"""
    j, r = divmod((len(seconds) - 1) * tenths, 10)
    return (int(seconds[j]) * (10 - r) + int(seconds[j + bool(r)]) * r) / 600


def cells_from_events():
    dims, pre, post, total = read_source()
    n = len(total)
    require(n > 0, "主样本为空")
    for i, arr in enumerate(dims):
        require(set(np.unique(arr)) <= set(LEVELS[i]), f"{DIMS[i]} 的取值")
    result = {}
    for day, dist, load in product((False, True), repeat=3):
        # 时间轴只可选择全部、时段或小时。用 25 进制键排序，不使用 pandas 分组或分位数。
        for kind in ("all", "period", "hour"):
            included = (day, kind == "period", dist, load, kind == "hour")
            code = np.zeros(n, dtype=np.int32)
            for i, group in enumerate(included):
                if group:
                    code *= 25
                    code += dims[i]
            order = code.argsort(kind="stable")
            labels = code[order]
            edges = np.r_[0, np.flatnonzero(labels[1:] != labels[:-1]) + 1, n]
            for left, right in zip(edges, edges[1:]):
                idx = order[left:right]
                key = tuple(int(dims[i][idx[0]]) if keep else -1 for i, keep in enumerate(included))
                size = len(idx)
                row = dict(zip(DIMS, key), n=size)
                if size < 30:
                    row.update(dict.fromkeys(METRICS))
                else:
                    t = total[idx]
                    row.update(
                        before=int(pre[idx].sum()) / (60 * size),
                        after=int(post[idx].sum()) / (60 * size),
                        mean=int(t.sum()) / (60 * size),
                        p50=quantile(t, 5),
                        p90=quantile(t, 9),
                        tail=int(np.count_nonzero(t > 2400)),
                        hist=np.histogram(t, bins=HIST_BINS)[0].tolist() if key[-1] == -1 else None,
                    )
                require(key not in result, "重复的独立切片")
                result[key] = row
    boundary = {str(m): int(np.count_nonzero(total == 60 * m)) for m in EDGES}
    return result, boundary


def cells_from_file(expected):
    rows = json.loads((DATA / "cells.json").read_text(encoding="utf-8-sig"))
    require(len(rows) == len(expected), "汇总行数")
    observed, maxima = {}, dict.fromkeys(MINUTES, 0.0)
    for row in rows:
        require(set(row) == ALLOWED, "汇总字段白名单")
        require(all(type(row[field]) is int for field in (*DIMS, "n")), "键与样本量类型")
        key = tuple(row[d] for d in DIMS)
        require(key in expected and key not in observed, f"缺失或重复的键 {key}")
        ref = expected[key]
        require(row["n"] == ref["n"], f"{key} 样本量")
        if ref["n"] < 30:
            require(all(row[c] is None for c in METRICS), f"{key} 小样本屏蔽")
        else:
            require(type(row["tail"]) is int and row["tail"] == ref["tail"], f"{key} 超过40分钟")
            require(row["hist"] == ref["hist"], f"{key} 直方图")
            if row["hist"] is not None:
                require(all(type(n) is int for n in row["hist"]), f"{key} 直方图类型")
            for name in MINUTES:
                v = row[name]
                require(type(v) in (int, float) and math.isfinite(v), f"{key} {name} 类型")
                error = abs(v - ref[name])
                require(error <= TOL, f"{key} {name} 精度")
                maxima[name] = max(maxima[name], error)
        observed[key] = row
    return observed, maxima


def verify_margins(expected):
    """与同样用于页面加载的 analysis.json 单维汇总交叉核对。"""
    src = json.loads((DATA / "analysis.json").read_text(encoding="utf-8-sig"))
    margins = {(-1,) * 5: src["main"]}
    for i, dim in enumerate(DIMS):
        require([r["id"] for r in src[dim]] == list(LEVELS[i]), f"{dim} 边际表取值")
        for row in src[dim]:
            key = [-1] * 5
            key[i] = row["id"]
            margins[tuple(key)] = row
    for key, row in margins.items():
        ref = expected[key]
        require(row["n"] == ref["n"] and ref["n"] >= 30, f"{key} 边际数量")
        require(abs(row["tail"] * row["n"] - ref["tail"]) <= 1e-8, f"{key} 边际比例")
        require(all(abs(row[k] - ref[k]) < 1e-10 for k in MINUTES), f"{key} 边际时长")
    return len(margins)


def lookup_reference(cells, filters):
    """枚举合法单元键。四个切面各自取消本维的限制，小时曲线保留时段。"""
    key = (*filters, -1)
    empty = dict(zip(DIMS, key), n=0, **dict.fromkeys(METRICS))
    result = {"summary": cells.get(key, empty)}
    for i, name in enumerate(DIMS[:4]):
        keys = (key[:i] + (value,) + key[i+1:] for value in LEVELS[i])
        result[name] = [cells[k] for k in keys if k in cells]
    d, p, b, l = filters
    hours = [(d, -1, b, l, h) for h in LEVELS[4] if p == -1 or PERIOD_OF_HOUR[h] == p]
    result["hour"] = [cells[k] for k in hours if k in cells]
    require(sum(r["n"] for r in result["hour"]) == result["summary"]["n"], "分时合计")
    for i, name in enumerate(DIMS[:4]):
        total = cells.get(key[:i] + (-1,) + key[i+1:], empty)["n"]
        require(sum(r["n"] for r in result[name]) == total, f"{name} 切面合计")
    return result


# 按接口规范显式列出可见列和标签，避免直接复用服务端的列定义。
CSV_HEADER = (
    "切面", "日期", "时段", "商客距离", "在手单量", "小时", "单量", "均值_分钟", "中位数_分钟",
    "P90_分钟", "接单至取餐均值_分钟", "取餐至送达均值_分钟", "超过40分钟单量", "超过40分钟比例",
    *(f"[{a},{b})分钟_单量" for a, b in zip((0, *EDGES), (*EDGES, "+∞"))),
)
TITLES = ("所选总体", "接单日", "接单时段", "商客距离", "在手单量", "接单小时")
PERIODS = ("凌晨 00–06", "早餐 06–10", "午餐 10–14", "午后 14–17", "晚餐 17–20", "夜间 20–24")
BANDS = ("不足 1 km", "1–2 km", "2–3 km", "3–4 km", "4–5 km", "5 km 及以上")
LOADS = ("0 单", "1 单", "2 单", "3 单", "4 单及以上")


def check_csv(response, expected, filters, counts):
    require(response.status_code == 200 and response.mimetype == "text/csv", f"导出状态 {filters}")
    require(response.data.startswith(codecs.BOM_UTF8), "导出字符编码")
    stream = io.StringIO(response.data.decode("utf-8-sig"), newline="")
    rows = csv.reader(stream, strict=True)
    require(next(rows, []) == list(CSV_HEADER), "导出字段白名单")
    for title, dim in zip(TITLES, ("summary", *DIMS)):
        for r in ([expected["summary"]] if dim == "summary" else expected[dim]):
            data = next(rows, [])
            d, p, b, l, h = (r[k] for k in DIMS)
            labels = [
                title, "全部" if d < 0 else f"2022-10-{d}",
                "按小时" if h >= 0 else "全部" if p < 0 else PERIODS[p],
                "全部" if b < 0 else BANDS[b], "全部" if l < 0 else LOADS[l],
                "全部" if h < 0 else f"{h:02d}时", str(r["n"]),
            ]
            require(len(data) == len(CSV_HEADER) and data[:7] == labels, f"导出维度和样本量 {filters}")
            counts["导出数据行"] += 1
            if r["n"] < 30:
                require(not any(data[7:]), f"导出小样本 {filters}")
                counts["导出仅保留维度和数量的行"] += 1
                continue
            measures = [str(r[k]) for k in ("mean", "p50", "p90", "before", "after", "tail")]
            require(data[7:13] == measures, f"导出时长及长尾数 {filters}")
            rate = r["tail"] / r["n"]
            require(data[13] == str(round(rate, 8)) and abs(float(data[13]) - rate) <= TOL,
                    f"导出长尾占比 {filters}")
            bins = [""] * 9 if h >= 0 else list(map(str, r["hist"]))
            require(data[14:] == bins, f"导出直方图 {filters}")
    require(next(rows, None) is None, "导出多余记录")
    counts["导出文件"] += 1


def check_store(cells, folder):
    from delivery.storage import Store
    from delivery.web import create_app

    db = Store("sqlite", folder=folder)
    counts = Counter()
    outputs = Counter()
    try:
        client = create_app(db).test_client()
        for filters in product(*[(-1, *r) for r in LEVELS[:4]]):
            expected = lookup_reference(cells, filters)
            actual = db.lookup(*filters)
            require(actual == expected, f"SQLite 查询 {filters}")
            query = dict(zip(DIMS[:4], filters))
            response = client.get("/api/explore", query_string=query)
            require(response.status_code == 200 and response.get_json() == expected, f"联动查询 {filters}")
            outputs["联动查询"] += 1
            check_csv(client.get("/api/export.csv", query_string=query), expected, filters, outputs)
            size = expected["summary"]["n"]
            counts["筛选组合"] += 1
            counts["空结果" if not size else "小样本" if size < 30 else "展示时长"] += 1
            for dim in DIMS:
                counts[dim] += len(expected[dim])
    finally:
        db.close()
    return dict(counts), dict(outputs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true", help="不写报告")
    parser.add_argument("--scratch", type=Path, help="临时库上级目录，默认使用系统临时目录")
    args = parser.parse_args()
    if args.scratch:
        args.scratch.mkdir(parents=True, exist_ok=True)
    expected, boundary = cells_from_events()
    cells, error = cells_from_file(expected)
    margins = verify_margins(expected)
    overall = cells[(-1,) * 5]
    at_least_40 = sum(overall["hist"][-2:])
    require(at_least_40 - overall["tail"] == boundary["40"], "40 分钟边界")
    with tempfile.TemporaryDirectory(dir=args.scratch, prefix="check_cube_") as folder:
        queries, outputs = check_store(cells, Path(folder).resolve())
    n = Counter(v["n"] for v in cells.values())
    result = {
        "复核结果": "通过",
        "异常项": [],
        "范围": "从本地时序有效订单重新取样与分箱，独立计算每个切片。用临时 SQLite 数据库逐项核对返回内容和顺序。",
        "方法": "按整数秒排序和稳定分组，分位数按（样本量减一）乘概率的位置线性插值。9 个直方图区间左闭右开，超过 40 分钟严格排除整 40 分钟。",
        "汇总文件SHA256": hashlib.sha256((DATA / "cells.json").read_bytes()).hexdigest(),
        "主样本量": expected[(-1,) * 5]["n"],
        "非空切片": len(cells),
        "时段及其汇总": sum(k[4] == -1 for k in cells),
        "小时切片": sum(k[4] >= 0 for k in cells),
        "屏蔽时长的切片": sum(v for k, v in n.items() if k < 30),
        "屏蔽边界数量": {str(k): n[k] for k in (1, 29, 30)},
        "带直方图的切片": sum(v["hist"] is not None for v in cells.values()),
        "恰在各直方图边界上的订单数_分钟": boundary,
        "40分钟阈值核对": {"直方图最后两组之和": at_least_40, "恰好40分钟": boundary["40"],
                         "严格超过40分钟": overall["tail"]},
        "演示核对样例": {"条件": "10月23日10时至14时前，商客距离1至不足2千米，在手0单",
                       "汇总": cells[(23, 2, 1, 0, -1)]},
        "分组时长绝对容差_分钟": TOL,
        "分组时长最大绝对差_分钟": error,
        "边际统计交叉核对行数": margins,
        "SQLite查询及各切面返回行数": queries,
        "Flask测试客户端穷举复核": outputs,
        "导出列数": len(CSV_HEADER),
        "导出复核口径": "逐文件对照 UTF-8 签名、23 列白名单、维度、样本量、各时长、长尾与分布。0 至 29 单切片只允许维度与数量。数据行合计按查询累加，可重复。",
        "限制": "验证数值一致性、字段范围与样本量阈值。重叠汇总可相减，本检查不证明形式化隐私保障。"
    }
    body = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2)
    if not args.check_only:
        REPORT.parent.mkdir(exist_ok=True, parents=True)
        REPORT.write_text(body + "\n", encoding="utf-8")
    print(body)


if __name__ == "__main__":
    main()

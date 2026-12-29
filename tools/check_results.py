"""离线复核公开汇总结果。仅使用标准库，不加载逐单文件，不启动服务，不写文件。

在仓库根目录运行 python -X utf8 -B -m tools.check_results。
退出码 0 表示全部校验通过。遇到首个不一致处时提示表号或字段并返回非零。
"""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
import gzip
from hashlib import sha256
from itertools import product
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
REPORTS = ROOT / "results"
MODELS = {"median": "训练集中位数", "ridge": "岭回归", "direct": "直接提升树", "staged": "分段提升树"}
TARGETS = ("total", "before", "after")
METRICS = ("n", "mae", "rmse", "r2", "p90_abs", "bias")
TOL = 1e-9


def require(ok, label):
    if not ok:
        raise ValueError(label)


def same(x, y, label, tol=TOL):
    """逐字段比较。整数精确相等。浮点公式容许十亿分之一的绝对舍入差。"""
    if isinstance(x, dict) and isinstance(y, dict):
        require(x.keys() == y.keys(), f"{label} 字段不一致 {x.keys() ^ y.keys()}")
        for k in x:
            same(x[k], y[k], f"{label}/{k}", tol)
    elif isinstance(x, list) and isinstance(y, list):
        require(len(x) == len(y), f"{label} 行数不一致")
        for i, (a, b) in enumerate(zip(x, y), 1):
            same(a, b, f"{label}/第{i}行", tol)
    elif type(x) in (float, int) and type(y) in (float, int):
        ok = x == y if type(x) is type(y) is int else math.isclose(x, y, rel_tol=0, abs_tol=tol)
        require(ok, f"{label} 的两个结果不一致，{x} 与 {y}")
    else:
        require(type(x) is type(y) and x == y, f"{label} 内容不一致")


def read(path):
    if not path.is_file():
        raise ValueError("缺少 " + path.name)
    return json.loads(path.read_text(encoding="utf-8-sig"))


def parse(text, field):
    if not text:
        return None
    if field != "name":
        for kind in (int, float):
            try:
                v = kind(text)
            except ValueError:
                continue
            require(math.isfinite(v), f"字段 {field} 含非有限数值")
            return v
    return text


def table(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        fields = reader.fieldnames
        require(fields and len(set(fields)) == len(fields), path.name + " 表头异常")
        result = []
        for row in reader:
            require(None not in row and None not in row.values(), f"{path.name} 第{reader.line_num}行列数异常")
            result.append({k: parse(v, k) for k, v in row.items()})
    require(result, path.name + " 无数据")
    return result


def load_tables():
    tables = {}
    for i in range(1, 17):
        files = list(REPORTS.glob(f"{i:02d}_*.csv"))
        require(len(files) == 1, f"需要唯一的 {i:02d} 号 CSV")
        tables[i] = table(files[0])
    return tables


def grouped(rows, *fields):
    out = defaultdict(list)
    for r in rows:
        key = tuple(r[k] for k in fields)
        out[key[0] if len(key) == 1 else key].append(r)
    return dict(out)


def index(rows, *fields):
    groups = grouped(rows, *fields)
    require(len(rows) == len(groups), f"重复分组键 {fields}")
    return {k: values[0] for k, values in groups.items()}


def take(row, keys):
    return {k: row[k] for k in keys}


def average(rows, field, weight="n", power=1):
    return math.fsum(r[field] ** power * r[weight] for r in rows) / math.fsum(r[weight] for r in rows)


def count_from_rate(n, rate, label):
    require(0 <= rate <= 1 and n > 0, label + " 比例或分母无效")
    same(n * rate, round(n * rate), label + " 应对应整数单量")
    return round(n * rate)


def performance():
    raw = table(REPORTS / "接口性能逐次记录.csv")
    report = read(REPORTS / "接口性能.json")["汇总"]
    groups = grouped(raw, "数据库", "并发")
    totals = index(report, "数据库", "客户端并发")
    labels = ("全样本", "四维筛选", "情景估算", "小样本筛选", "汇总CSV")
    require(groups.keys() == totals.keys() == set(product(("MySQL", "SQLite"), (1, 8))), "性能分组")
    same(len(raw), 1600, "逐次性能记录数")
    print("接口性能核对（最近秩，单位为毫秒）。五类请求包括" + "、".join(labels) + "。")
    for key, rows in sorted(groups.items()):
        label = f"{key[0]} 并发 {key[1]}"
        total = totals[key]
        same(len(rows), 400, label + " 批量")
        same(len(rows), total["请求数"], label + " 请求数")
        same(sorted(r["序号"] for r in rows), list(range(1, 401)), label + " 请求序号")
        same(Counter(r["类别"] for r in rows), dict.fromkeys(labels, 80), label + " 五类计数")
        good = [r["毫秒"] for r in rows if r["成功"] == 1 and r["HTTP"] == 200 and r["异常"] is None]
        require(all(r["毫秒"] > 0 for r in rows), label + " 响应耗时")
        same(len(rows) - len(good), total["失败"], label + " 失败数")
        require(len(good) == len(rows), label + " 存在失败请求")
        good.sort()
        pct = []
        for p in (50, 95, 99):
            # ceil(n*p/100) 为从 1 开始的秩，全程使用整数算术。
            rank = (len(good) * p + 99) // 100
            ms = round(good[rank - 1], 3)
            same(ms, total[f"P{p}毫秒"], f"{label} P{p}")
            pct.append(f"P{p} {ms:.3f}")
        # 公开实耗只保留4位小数，不能把它当成未舍入的秒数。
        secs, throughput = total["实耗秒"], total["成功每秒"]
        require(secs > 0.00005 and len(good) / (secs + 0.00005) - 0.005 <= throughput
                <= len(good) / (secs - 0.00005) + 0.005, label + " 吞吐量舍入范围")
        print(f"  {label}，5 类各 80 次，" + "，".join(pct))


def sample(t, q, a):
    check = read(REPORTS / "独立复核.json")
    same(check["独立复算计数"], {k: v for k, v in q.items() if k != "feature_quantiles"}, "独立计数")
    source = read(DATA / "source.json")
    hashes = check["源文件核对"]
    same(source["sha256"], hashes["压缩包SHA256"], "来源版本与原始压缩包校验记录")
    same(source["member_sha256"], hashes["成员SHA256"], "来源版本与原始 CSV 校验记录")
    n = q["waybills"]
    stages = (0, q["rejected"], q["invalid"], q["valid_prebook"], q["outside"])
    same(len(t[1]), len(stages), "01 清洗步骤")
    for row, removed in zip(t[1], stages):
        same([row[k] for k in ("进入", "排除", "保留")], [n, removed, n - removed], "01 " + row["步骤"])
        n -= removed
    same(n, q["main"], "01 主样本")
    same(n, q["fit"] + q["fit_purge"] + q["test"], "主样本时间边界")
    same(q["accepted"], q["orders"], "接单与订单数")
    scopes = {"非预约八日": "main", "预约": "prebook", "全部时序有效": "all",
              "剔除首15分钟": "left_removed", "剔除超过120分钟": "tail_removed"}
    same(t[9], [dict(scope=k, **a[v]) for k, v in scopes.items()], "09 与 analysis")
    same([r["n"] for r in t[9]], [n, q["valid_prebook"], q["valid"],
         n - check["跨日与边界"]["主样本_首日00时15分前"], n - q["extreme_120"]], "09 样本量")
    main = a["main"]
    for target in TARGETS:
        sec = check["分段时长"][target]["时长合计_秒"]
        same(sec / (60 * n), main["mean" if target == "total" else target], f"{target} 按秒复核")
    names = {"接单日": "day", "接单小时": "hour", "时段": "period",
             "商客距离": "dist_bin", "在手单量": "load_bin", "接单日类型": "weekend"}
    same(t[8], [dict(维度=name, **r) for name, k in names.items() for r in a[k]], "08 与 analysis")
    for row in t[8] + t[9]:
        same(row["before"] + row["after"], row["mean"], "08/09 两段均值")
    for name, rows in grouped(t[8], "维度").items():
        same(sum(r["n"] for r in rows), n, f"08 {name} 样本量")
        for k in ("mean", "before", "after", "shop_km", "drop_km"):
            same(average(rows, k), main[k], f"08 {name} 加权 {k}")
        same(sum(count_from_rate(r["n"], r["tail"], name) for r in rows), q["over_40"], "08 长时单量")
    same(main["tail"], q["over_40"] / n, "长时占比")
    same({str(r["id"]): r["n"] for r in a["day"]}, q["day_n"], "按日单量")
    grid = t[13]
    same(len(index(grid, "商客距离", "在手单量")), 25, "13 交叉样本")
    for row in grid:
        same(row["取餐前均值"] + row["取餐后均值"], row["总时长均值"], "13 两段加和")
    for label, rows in grouped(grid, "在手单量").items():
        ref = index(a["load_bin"], "name")[label]
        same(sum(r["样本量"] for r in rows), ref["n"], f"13 {label} 单量")
        for k, field in (("总时长均值", "mean"), ("取餐前均值", "before"), ("取餐后均值", "after"),
                         ("超过40分钟比例", "tail")):
            same(average(rows, k, "样本量"), ref[field], f"13 {label} {k}")
    print(f"样本核对通过。主样本 {n:,} 单，平均 {main['mean']:.4f} 分钟，超过 40 分钟 {q['over_40']:,} 单。")


def best_rounds(rows):
    g = grouped(rows, "target")
    require(g.keys() == set(TARGETS), "验证目标")
    result = {}
    for target, values in g.items():
        same(sorted(v["rounds"] for v in values), [80, 160, 320], "验证轮次集合")
        result[target] = min(values, key=lambda r: r["mae"])["rounds"]
    return result


def pooled(rows, ref, label, means=None):
    """重算合并误差。已知各日实际均值时，以组内和组间平方和恢复合并 R²。"""
    n = sum(r["n"] for r in rows)
    same(n, ref["n"], label + " 单量")
    for k in ("mae", "bias"):
        same(average(rows, k), ref[k], label + " " + k)
    mse = average(rows, "rmse", power=2)
    same(math.sqrt(mse), ref["rmse"], label + " RMSE")
    if means is not None:
        mu = math.fsum(m * r["n"] for m, r in zip(means, rows)) / n
        sst = math.fsum(r["n"] * (r["rmse"] ** 2 / (1 - r["r2"]) + (m - mu) ** 2)
                        for m, r in zip(means, rows))
        same(1 - n * mse / sst, ref["r2"], label + " R²")


def models(t, q, a, e):
    for number, name in [(2, "validation"), (4, "groups"), (5, "ablation"), (6, "contributions")]:
        same(t[number], e[name], f"{number:02d} 与 evaluation/{name}")
    same(e["model_names"], MODELS, "模型名称")
    same(best_rounds(t[2]), e["chosen"], "02 最低验证 MAE 轮次")
    require(all(r["n"] == q["valid_eval"] for r in t[2]), "02 验证样本")
    with gzip.open(DATA / "trees.json.gz", "rt", encoding="utf-8") as stream:
        trees = json.load(stream)
    same(trees["features"], e["features"], "离线树特征顺序")
    same({k: len(trees[k]) for k in TARGETS}, e["chosen"], "导出树数量")
    same(t[3], [dict(model=label, **e["models"][code]) for code, label in MODELS.items()], "03 与 evaluation")
    baselines = index(t[3], "model")
    main = {k: baselines[v] for k, v in MODELS.items()}
    v = main["median"]["rmse"] ** 2 - main["median"]["bias"] ** 2
    for name, row in main.items():
        same(row["n"], q["test"], "03 测试单量")
        same(1 - row["rmse"] ** 2 / v, row["r2"], "03 " + name + " 共享真值方差")
    gr = index(t[4], "model", "group")
    dates = index(a["day"], "id")
    same(e["constant"] - main["median"]["bias"], average([dates[23], dates[24]], "mean"), "03 中位数基线与测试均值")
    for code in ("direct", "staged"):
        for labels in [("10月23日", "10月24日"), ("训练期见过的骑手", "训练期未见骑手"),
                       ("在手0单", "在手1至2单", "在手至少3单")]:
            means = [dates[d]["mean"] for d in (23, 24)] if labels[0] == "10月23日" else None
            pooled([gr[code, k] for k in labels], main[code], f"04 {code} {labels[0]} 等", means)
    gap = main["staged"]["mae"] - main["direct"]["mae"]
    same(gap, e["staged_minus_direct"]["mean"], "预测 MAE 差")
    same(sum(e["residual_n"]), q["test"], "残差分布单量")
    groups = e["feature_groups"]
    same([x for names in groups.values() for x in names], e["features"], "六组特征")
    require(len(groups) == 6 and len(set(e["features"])) == 11, "特征组数或数量")
    ablated = index(t[5], "group", "model")
    require(ablated.keys() == set(product(groups, ("direct", "staged"))), "05 消融组合")
    for (name, code), row in ablated.items():
        same(row["mae"] - main[code]["mae"], row["delta_mae"], f"05 {name} {code} 增量")
        require(row["low"] <= row["high"], f"05 {name} 区间")
        for k in ("delta_before", "delta_after"):
            same(row[k], ablated[name, "staged"][k], f"05 {name} 分段消融")
    require(index(t[6], "group").keys() == groups.keys(), "06 特征贡献组别")
    for row in t[6]:
        x, y, z = row["before"], row["after"], row["total"]
        require(abs(x - y) - TOL <= z <= x + y + TOL, "06 两段合并贡献不满足三角不等式")
    top = max((r for r in t[5] if r["model"] == "staged"), key=lambda r: r["delta_mae"])
    print(f"主测试 {q['test']:,} 单。分段 MAE {main['staged']['mae']:.6f} 分钟，"
          f"较直接模型相差 {60*gap:+.3f} 秒。")
    print(f"两种提升树的 12 行消融通过。分段模型去掉{top['group']}后 MAE 增加 {top['delta_mae']:.6f} 分钟。")


def residual(t, q, a, e, diag):
    pre, post = (e["segments"][k] for k in ("before", "after"))
    combined = e["models"]["staged"]
    same(diag["样本数"], q["test"], "残差样本数")
    for p, r in [("取餐前", pre), ("取餐后", post), ("总", combined)]:
        same(r["rmse"] ** 2, diag[p + "均方误差"], p + " MSE")
    cross = diag["两倍残差乘积均值"]
    same(pre["rmse"] ** 2 + post["rmse"] ** 2 + cross, combined["rmse"] ** 2, "分段残差恒等式")
    same(pre["bias"] + post["bias"], combined["bias"], "分段平均偏差加和")
    same(pre["mae"] + post["mae"], diag["分段误差绝对值之和均值"], "分段绝对误差和")
    same(combined["mae"], diag["总误差绝对值均值"], "分段模型总 MAE")
    x, y = pre["bias"], post["bias"]
    corr = (cross / 2 - x*y) / math.sqrt((pre["rmse"]**2 - x*x) * (post["rmse"]**2 - y*y))
    same(corr, diag["残差相关系数"], "分段残差相关系数")
    same(corr, e["error_correlation"], "evaluation 残差相关系数")
    actual, pred, tp = (diag[k] for k in ("实际超过40单数", "分段点估计超过40单数", "两者均超过40单数"))
    overall = [r for r in a["day"] if r["id"] >= 23]
    same(sum(count_from_rate(r["n"], r["tail"], "08 测试日") for r in overall), actual, "实际长时订单数")
    groups = index(t[4], "model", "group")
    bins = grouped(t[14], "模型")
    require(bins.keys() == {"direct", "staged"}, "14 校准模型")
    for code, rows in bins.items():
        model = e["models"][code]
        same([r["预测分钟下界"] for r in rows], [0, 15, 20, 25, 30, 35, 40], "14 分箱下界")
        same([r["预测分钟上界"] for r in rows], [15, 20, 25, 30, 35, 40, "无上界"], "14 分箱上界")
        same(groups[code, "实际超过40分钟"]["n"], actual, "04 实际长时数")
        same(sum(r["单数"] for r in rows), model["n"], "14 校准单量")
        same(average(rows, "MAE", "单数"), model["mae"], "14 加权 MAE")
        same(average(rows, "平均偏差", "单数"), model["bias"], "14 加权偏差")
        same(average(rows, "实际均值", "单数"), average(overall, "mean"), "14 真实均值")
        positives = []
        for row in rows:
            same(row["预测均值"] - row["实际均值"], row["平均偏差"], "14 预测减实际")
            positives.append(count_from_rate(row["单数"], row["实际超过40分钟比例"], "14 实际长时比例"))
        same(sum(positives), actual, "14 实际长时总数")
        if code == "staged":
            # 14 表最后一箱是 ≥40。严格 >40 的诊断计数相等时，才可直接从该箱复算。
            same(rows[-1]["单数"], pred, "本批预测的 ≥40 和 >40 单量需相同")
            same(positives[-1], tp, "14 命中长时单数")
    fp, fn = pred - tp, actual - tp
    tn = q["test"] - tp - fp - fn
    require(min(tp, fp, fn, tn) >= 0 and pred and actual, "长时阈值混淆矩阵")
    print(f"分段模型超过 40 分钟的诊断结果。命中 {tp:,}，误报 {fp:,}，漏报 {fn:,}，正确排除 {tn:,}。")
    print(f"  精确率 {tp}/{pred} = {tp/pred:.2%}，召回率 {tp}/{actual} = {tp/actual:.2%}。")


def matched(t, q, a):
    same(t[7], a["contrasts"], "07 与 analysis")
    report = read(REPORTS / "共同层诊断.json")
    same(t[11], report["balance"], "11 共同层诊断")
    same(t[12], report["outcomes"], "12 附加分层")
    same(q["main"], report["main_n"], "12 主样本")
    for rows, fields in ((t[7], ("mode", "scope", "width")), (t[12], ("scope",))):
        for group, triad in grouped(rows, *fields).items():
            by = index(triad, "outcome")
            require(by.keys() == set(TARGETS), f"07/12 {group} 缺少分段")
            for k in ("raw", "adjusted_low", "adjusted_high", "delta"):
                same(by["before"][k] + by["after"][k], by["total"][k], f"07/12 {group} {k} 分段加和")
            for r in triad:
                same(r["adjusted_high"] - r["adjusted_low"], r["delta"], "07/12 组间差")
                require(r["low"] <= r["high"] and r["reps"] == 1000, "07/12 骑手重抽样")
                for k in ("strata", "riders", "low_n", "high_n", "low_all", "high_all"):
                    same(r[k], by["total"][k], f"07/12 {group} {k}")
    base = index([r for r in t[7] if r["width"] == .5 and r["scope"] == "全部"], "mode", "outcome")
    load = index(a["load_bin"], "id")
    high = [load[3], load[4]]
    real = base["active", "total"]
    same(real["high_all"], sum(r["n"] for r in high), "07 高组数量")
    same(real["low_all"], load[0]["n"], "07 低组数量")
    same(real["raw"], average(high, "mean") - load[0]["mean"], "07 未分层时长差")
    scopes = ("原共同层", "原共同层加同日", "原共同层加同商户")
    require(index(t[12], "scope", "outcome").keys() == set(product(scopes, TARGETS)), "12 附加分层组合")
    for r in t[12]:
        ref = base["active", r["outcome"]]
        if r["scope"] == scopes[0]:
            keys = set(ref) - {"scope", "mode"}
            same(take(r, keys), take(ref, keys), "07 与 12 基准结果")
        den = r["low_all"] + r["high_all"]
        same(den, report["eligible_n"], "12 候选量")
        same(r["covered_n"], r["low_n"] + r["high_n"], "12 保留量")
        for arm in ("low", "high"):
            same(r[arm+"_all"], ref[arm+"_all"], "12 候选组")
            same(r[arm+"_n"] / r[arm+"_all"], r[arm+"_coverage"], "12 组内覆盖率")
        same(r["coverage"], r["covered_n"] / den, "12 共同层覆盖率")
        same(r["share_main"], r["covered_n"] / q["main"], "12 主样本占比")
        if r["outcome"] == "total":
            print(f"{r['scope']}，{r['covered_n']:,}/{den:,} = {r['coverage']:.2%}，时长差 {r['delta']:+.4f} 分钟。")
    balance = index(t[11], "scope", "field")
    require(len(balance) == 21, "11 平衡诊断行数")
    for (scope, field), r in balance.items():
        sd = r["fixed_sd"]
        require(sd > 0, "11 标准差")
        same(sd, balance[scopes[0], field]["fixed_sd"], "11 固定分母")
        for k in ("raw", "adjusted"):
            same((r[k+"_high"] - r[k+"_low"]) / sd, r[k+"_smd"], f"11 {scope} {field} {k}")
        same(abs(r["adjusted_smd"]) - abs(r["raw_smd"]), r["abs_smd_change"], "11 绝对均差变化")
    same(balance[scopes[1], "weekend"]["adjusted_smd"], 0, "11 同日周末差")
    context(t, base, balance)


def context(t, base, balance):
    progress = t[15]
    arms = {"至少3单减0单": "active", "全部已取减均未取": "picked"}
    levels = ("原共同层", "另限同秒数相同", "另限同秒数相同及两项接单量同档")
    groups = index(t[16], "对照", "限制")
    require(groups.keys() == set(product(arms, levels)), "16 两类对照与附加条件")
    for r in progress + t[16]:
        same(r["低组保留"] + r["高组保留"], r["保留单数"], "15/16 保留量")
        require(0 < r["保留单数"] <= r["候选订单数"] and r["权重和"] > 0, "15/16 分母")
        same(r["保留单数"] / r["候选订单数"], r["覆盖率"], "15/16 覆盖率")
        same(r["取餐前差"] + r["取餐后差"], r["总差"], "15/16 阶段加和")
        require(r["总差区间下限"] <= r["总差区间上限"], "15/16 区间顺序")
    for name, mode in arms.items():
        baseline, exact, both = (groups[name, level] for level in levels)
        ref = base[mode, "total"]
        for field, target in zip(("总差", "取餐前差", "取餐后差"), TARGETS):
            same(baseline[field], base[mode, target]["delta"], f"07/16 {name} {field}")
        for field, key in (("共同层数", "strata"), ("骑手数", "riders"), ("低组保留", "low_n"),
                           ("高组保留", "high_n"), ("总差区间下限", "low"), ("总差区间上限", "high")):
            same(baseline[field], ref[key], f"07/16 {field}")
        for r in (baseline, exact, both):
            same(r["候选订单数"], ref["low_all"] + ref["high_all"], "07/16 分母一致")
        for r in (exact, both):
            same(r["同秒其他接单数差"], 0, "16 同秒精确限定")
        require(abs(both["商户近期接单量差"]) <= 1 and abs(both["业务区近期接单量差"]) <= 49, "16 同档上界")
        require(baseline["覆盖率"] >= exact["覆盖率"] >= both["覆盖率"], "16 逐步收窄后的覆盖率")
        print(f"{name}，原层、同秒限制、另加两项密度限制的覆盖率分别为 "
              f"{baseline['覆盖率']:.2%}、{exact['覆盖率']:.2%}、{both['覆盖率']:.2%}。")
    env = ("同秒其他接单数差", "商户近期接单量差", "业务区近期接单量差")
    for k, field in zip(env, ("simultaneous", "merchant_15", "area_15")):
        b = balance["原共同层", field]
        same(groups["至少3单减0单", "原共同层"][k], b["adjusted_high"] - b["adjusted_low"], "11/16 环境差")
    combined = groups["全部已取减均未取", "原共同层"]
    same([r["在手单数"] for r in progress], [1, 2, 3, 4], "15 在手单数")
    # 每组独立算出的共同层权重和是合并分母。骑手可跨组，不相加骑手数和区间。
    for field in ("候选订单数", "共同层数", "低组保留", "高组保留", "保留单数", "权重和"):
        same(sum(r[field] for r in progress), combined[field], f"15/16 {field}")
    weights = [r["权重和"] / combined["权重和"] for r in progress]
    same(sum(weights), 1, "15 权重归一化")
    same(weights, [r["权重占比"] for r in progress], "15 各组权重")
    for field in ("总差", "取餐前差", "取餐后差", *env):
        same(average(progress, field, "权重和"), combined[field], f"15 加权还原 {field}")
    print("取餐进度 1 至 4 单的权重依次为 " + "、".join(f"{w:.2%}" for w in weights)
          + f"，合并时长差 {combined['总差']:+.6f} 分钟。")


def rolling(t, q, a, e):
    report = read(REPORTS / "逐日滚动验证.json")
    for k in ("features", "params", "model_names"):
        same(report[k], e[k], f"滚动与主实验 {k}")
    entries = index(t[10], "test_date", "code")
    days = [f"2022-10-{d}" for d in range(20, 25)]
    require(entries.keys() == set(product([*days, None], MODELS)), "10 验证日期与模型")
    same([r["test_date"] for r in report["daily"]], days, "滚动报告日期")
    daily = index(a["day"], "id")
    day23 = index(t[4], "group", "model")
    meta = ("test_date", "valid_date", "train_n", "train_purge", "valid_n",
            "valid_purge", "fit_n", "fit_purge", "main_test_overlap_n")
    for d, day in enumerate(report["daily"], 20):
        date = day["test_date"]
        same(day["valid_date"], f"2022-10-{d-1}", "10 验证日")
        same(day["train_n"] + day["train_purge"], sum(daily[j]["n"] for j in range(17, d-1)), "10 初训窗")
        same(day["valid_n"] + day["valid_purge"], daily[d-1]["n"], "10 验证窗")
        same(day["fit_n"] + day["fit_purge"], sum(daily[j]["n"] for j in range(17, d)), "10 重训窗")
        same(day["main_test_overlap_n"], daily[d]["n"] if d >= 23 else 0, "10 主测试重叠")
        chosen = best_rounds(day["validation"])
        same(chosen, day["chosen"], "滚动验证最优轮次")
        for code, name in MODELS.items():
            r = entries[date, code]
            same([r["scope"], r["model"], r["n"]], ["逐日", name, daily[d]["n"]], "10 模型与数量")
            same(take(r, meta), take(day, meta), "10 窗口与隔离量")
            same(take(r, METRICS), day["models"][code], "10 逐日指标")
            for key in TARGETS:
                used = (code == "direct" and key == "total") or (code == "staged" and key != "total")
                same(r["rounds_"+key], chosen[key] if used else None, "10 轮次")
        gap = entries[date, "staged"]["mae"] - entries[date, "direct"]["mae"]
        same(gap, day["staged_minus_direct_mae"], "10 每日 MAE 差")
        if d == 23:
            same(chosen, e["chosen"], "23日主模型轮次")
            same([day["train_n"], day["train_purge"], day["valid_n"], day["fit_n"], day["fit_purge"]],
                 [q[k] for k in ("valid_train", "valid_purge", "valid_eval", "fit", "fit_purge")], "23日切点")
            for code in ("direct", "staged"):
                same(take(entries[date, code], METRICS), take(day23["10月23日", code], METRICS), "04/10 同一切点")
    overlap = sum(r["main_test_overlap_n"] for r in report["daily"])
    same(overlap, q["test"], "10 与主测试重叠的去重单量")
    same(overlap, report["main_test_overlap_n"], "10 滚动报告重叠量")
    for code, name in MODELS.items():
        row = entries[None, code]
        same([row["scope"], row["model"], row["main_test_overlap_n"]], ["五日合并", name, overlap], "10 合并口径")
        same(take(row, METRICS), report["pooled"][code], "10 与滚动报告合并值")
        pooled([entries[date, code] for date in days], row, "10 " + name, [daily[j]["mean"] for j in range(20, 25)])
    pooled_stage = entries[None, "staged"]
    same(pooled_stage["mae"] - entries[None, "direct"]["mae"], report["staged_minus_direct_mae"], "10 合并 MAE 差")
    print(f"五日滚动共 {pooled_stage['n']:,} 单，其中 {overlap:,} 单与主测试重叠。"
          f"分段 MAE {pooled_stage['mae']:.6f} 分钟，RMSE {pooled_stage['rmse']:.6f} 分钟。")


def dashboard(t, q, a, diag):
    extra = read(DATA / "extended.json")
    same(extra, {
        "balance": [r for r in t[12] if r["outcome"] == "total"],
        "rolling": [r for r in t[10] if r["code"] in ("direct", "staged")],
        "diagnostics": diag,
        "calibration": [r for r in t[14] if r["模型"] == "staged"],
        "progress": t[15], "context": t[16],
    }, "extended 展示数据")
    cells = (DATA / "cells.json").read_bytes()
    cube = read(REPORTS / "图表切片复核.json")
    same(sha256(cells).hexdigest(), cube["汇总文件SHA256"], "图表汇总文件与复核版本")
    keys = ("day", "period", "dist_bin", "load_bin", "hour")
    data = index(json.loads(cells), *keys)
    same(len(data), cube["非空切片"], "展示切片数")
    whole = data[(-1,) * 5]
    same(whole["n"], q["main"], "图表主样本")
    same(whole["tail"], q["over_40"], "图表长时单量")
    same(sum(whole["hist"][-2:]) - whole["tail"], cube["40分钟阈值核对"]["恰好40分钟"], "40 分钟边界")
    same(data[23, 2, 1, 0, -1], cube["演示核对样例"]["汇总"], "演示筛选样例")
    for i, dim in enumerate(keys):
        for r in a[dim]:
            key = tuple(r["id"] if j == i else -1 for j in range(5))
            cell = data[key]
            same(cell["n"], r["n"], f"{dim} 样本数")
            same(cell["tail"], count_from_rate(r["n"], r["tail"], dim), f"{dim} 长时数")
            for field in ("before", "after", "mean", "p50", "p90"):
                same(cell[field], r[field], f"{dim} {field}", tol=5.001e-9)
    print(f"展示数据核对通过。extended 的 6 项补充资料及 {len(data):,} 个切片的文件版本与报告一致。")


def main():
    t = load_tables()
    q, a, e = (read(DATA / f"{k}.json") for k in ("quality", "analysis", "evaluation"))
    diag = read(REPORTS / "分段残差诊断.json")
    performance()
    sample(t, q, a)
    models(t, q, a, e)
    residual(t, q, a, e, diag)
    matched(t, q, a)
    rolling(t, q, a, e)
    dashboard(t, q, a, diag)
    print("离线复核通过。覆盖 01—16 号实验表及 1,600 次性能记录。")
    print("本次按公开汇总表复算，未访问逐单数据，未重训模型、重抽样或重新压测。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, csv.Error, ValueError, KeyError, IndexError, TypeError, ArithmeticError) as exc:
        raise SystemExit(f"离线复核失败。{exc}") from None

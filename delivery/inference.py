"""只用标准库计算 LightGBM 数值分裂树，供离线演示与导出一致性检查。"""
from __future__ import annotations

import gzip
import json
import math
from functools import lru_cache

from .settings import DATA, FEATURES, clock_features


def flatten(node):
    # 训练输入无缺失，且只使用数值特征，序列化时拒绝其他决策规则。
    if "leaf_value" in node:
        return float(node["leaf_value"])
    if node["decision_type"] != "<=":
        raise ValueError("导出仅支持数值型 ≤ 分裂")
    return [int(node["split_feature"]), float(node["threshold"]),
            flatten(node["left_child"]), flatten(node["right_child"])]


def export_models(boosters, path):
    pack = {"features": FEATURES}
    for label, estimator in boosters.items():
        if estimator.feature_name() != FEATURES:
            raise ValueError("模型特征顺序改变")
        pack[label] = [flatten(t["tree_structure"]) for t in estimator.dump_model()["tree_info"]]
    blob = json.dumps(pack, separators=(",", ":"), allow_nan=False).encode("utf-8")
    path.write_bytes(gzip.compress(blob, compresslevel=8, mtime=0))
    return pack


@lru_cache(maxsize=1)
def get_model():
    model = json.loads(gzip.decompress((DATA / "trees.json.gz").read_bytes()))
    if model["features"] != FEATURES:
        raise RuntimeError("离线树文件与本地输入字段不一致")
    return model


def score(trees, x):
    result = 0.0
    for node in trees:
        while isinstance(node, list):
            node = node[2 if x[node[0]] <= node[1] else 3]
        result += node
    return max(0.0, result)


# 演示输入限制在样本中常见的范围附近，避免极端外推。
RANGES = {
    "shop_km": (0, 4), "drop_km": (0, 8), "active": (0, 8), "picked": (0, 8),
    "simultaneous": (0, 3), "hour": (0, 23.99), "weekend": (0, 1),
    "merchant_15": (0, 20), "area_15": (0, 800), "age_min": (0, 45),
}
INT_COLS = {"active", "picked", "simultaneous", "weekend", "merchant_15", "area_15"}


def predict(values):
    if not isinstance(values, dict) or set(values) != set(RANGES):
        raise ValueError("须完整提供规定的接单时输入")
    clean = {}
    for col, (lo, hi) in RANGES.items():
        raw = values[col]
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not lo <= raw <= hi or not math.isfinite(raw):
            raise ValueError(f"{col} 应在 {lo} 到 {hi} 之间")
        if col in INT_COLS and not float(raw).is_integer():
            raise ValueError(f"{col} 应为整数")
        clean[col] = raw
    if clean["picked"] > clean["active"]:
        raise ValueError("已取未送单数不能大于在手单数")
    clean["sin_time"], clean["cos_time"] = clock_features(clean.pop("hour"))
    row = [clean[f] for f in FEATURES]
    model = get_model()
    before = score(model["before"], row)
    after = score(model["after"], row)
    return {"before": before, "after": after, "total": before + after, "direct": score(model["total"], row)}

"""统一口径。路径取决于项目位置，与当前终端目录无关。"""
from __future__ import annotations

import csv
import json
import math
import os
import sys
from pathlib import Path

ROOT = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
RAW = LOCAL / "raw"
DATA = ROOT / "data"
REPORTS = ROOT / "results"
CACHE = LOCAL / "features.parquet"
ARCHIVE = "all_waybill_info_meituan_0322.csv.zip"
MEMBER = ARCHIVE[:-4]
PERIODS = ["凌晨", "早餐", "午餐", "午后", "晚餐", "夜间"]
RANGES = ["00–06", "06–10", "10–14", "14–17", "17–20", "20–24"]
LOADS = ["0 单", "1 单", "2 单", "3 单", "4 单及以上"]
BANDS = ["不足 1 km", "1–2 km", "2–3 km", "3–4 km", "4–5 km", "5 km 及以上"]
DAYS = list(range(17, 25))
TARGETS = ["total", "before", "after"]
FEATURE_GROUPS = {
    "到店距离": ["shop_km"],
    "商客距离": ["drop_km"],
    "在手与同秒接单": ["active", "picked", "simultaneous"],
    "时段与周末": ["sin_time", "cos_time", "weekend"],
    "近期接单密度": ["merchant_15", "area_15"],
    "接单前已耗时": ["age_min"],
}
FEATURES = sum(FEATURE_GROUPS.values(), [])
SEED = 20261228
START = 1665936000           # 北京时间 2022-10-17 00:00
VAL_START = START + 5 * 86400
TEST_START = START + 6 * 86400
END = START + 8 * 86400


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path, data, *, compact=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    opts = dict(separators=(",", ":")) if compact else dict(indent=2)
    tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, **opts) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def write_csv(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as h:
        writer = csv.DictWriter(h, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def clock_features(hour):
    angle = 2 * math.pi * hour / 24
    return math.sin(angle), math.cos(angle)

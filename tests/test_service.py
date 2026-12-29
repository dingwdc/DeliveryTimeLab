"""接口用例中使用的是聚合查询与情景输入，不扩充原始订单。"""
import csv
import io
import json
import math
import sqlite3

import pytest
from delivery.storage import Store
from delivery.web import create_app
from delivery.inference import predict

EX = dict(shop_km=.5, drop_km=1.5, active=1, picked=0, simultaneous=0,
          hour=12, weekend=0, merchant_15=1, area_15=88, age_min=3.2)


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    s = Store("sqlite", tmp_path_factory.mktemp("test"))
    yield s
    s.close()


@pytest.fixture(scope="module")
def client(store):
    return create_app(store).test_client()


def test_metadata(client):
    data = client.get("/api/meta").get_json()
    assert data["backend"] == "SQLite" and data["days"] == list(range(17, 25))
    assert data["quality"]["main"] == data["analysis"]["main"]["n"] == 546302
    assert data["evaluation"]["models"]["staged"]["n"] == data["quality"]["test"] == 139779
    assert data["source"]["commit"] in data["source"]["download"]
    assert client.get("/api/health").json["status"] == "ok"


def test_db_is_readonly(store):
    db = store.connect()
    try:
        with pytest.raises(sqlite3.OperationalError):
            db.execute("UPDATE cells SET n=n WHERE n<0")
    finally:
        db.close()


def test_summary(client):
    rows = client.get("/api/explore").json
    s = rows["summary"]
    assert s["n"] == sum(s["hist"]) == 546302 and s["p50"] == 23.7
    assert math.isclose(s["mean"], s["before"] + s["after"], abs_tol=2e-8)
    assert s["tail"] == 48164 and sum(s["hist"][-2:]) - s["tail"] == 114
    for key in ("hour", "day", "period", "dist_bin", "load_bin"):
        assert sum(r["n"] for r in rows[key]) == s["n"]


def test_specific_slice(client):
    rows = client.get("/api/explore?day=23&period=2&dist_bin=1&load_bin=0").json
    s = rows["summary"]
    assert s["n"] == 3383 and s["tail"] == 139 and s["p50"] == 22.35
    assert round(s["mean"], 2) == 23.54
    assert [r["hour"] for r in rows["hour"]] == [10, 11, 12, 13]
    assert sum(h["n"] for h in rows["hour"]) == s["n"]
    assert all(r["dist_bin"] == 1 and r["load_bin"] == 0 for r in rows["period"])


@pytest.mark.parametrize("params,n", [("day=17&period=0&dist_bin=3&load_bin=4", 0), ("day=21&period=1&dist_bin=5", 29)])
def test_small_groups(client, params, n):
    row = client.get("/api/explore?" + params).json["summary"]
    assert row["n"] == n
    assert all(row[k] is None for k in ("p50", "p90", "mean", "before", "after", "hist", "tail"))


@pytest.mark.parametrize("params", ["day=16", "day=", "day=21&day=21", "period=6", "dist_bin=9", "load_bin=-2", "hour=7", "day=17.0"])
def test_invalid_filters(client, params):
    for path in ["/api/explore?", "/api/export.csv?"]:
        res = client.get(path + params)
        assert res.status_code == 400 and "error" in res.json


def test_csv(client):
    res = client.get("/api/export.csv?day=21&period=1&dist_bin=5")
    assert res.status_code == 200 and res.data.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(res.data.decode("utf-8-sig"))))
    assert rows[1][6] == "29" and not any(rows[1][7:])
    assert all(len(row) == 23 for row in rows)
    assert b"courier_id" not in res.data and b"order_id" not in res.data


def test_prediction(client):
    res = client.post("/api/predict", json=EX)
    assert res.status_code == 200
    data = res.json
    assert data == predict(EX) and data["total"] == data["before"] + data["after"]
    assert data["total"] == pytest.approx(26.7182708163, abs=1e-6)
    assert data["direct"] == pytest.approx(26.5789443722, abs=1e-6)


@pytest.mark.parametrize("edit", [dict(active=1.5), dict(picked=2), dict(age_min=-1), dict(hour=24),
                                  dict(weekend=True), dict(shop_km=None), dict(drop_km="2"), dict(sid=1),
                                  dict(area_15=float("nan")), dict(merchant_15=float("inf"))])
def test_bad_scenario(client, edit):
    res = client.post("/api/predict", json={**EX, **edit})
    assert res.status_code == 400 and res.json["error"]


def test_payload_and_methods(client):
    assert client.post("/api/predict", json={}).status_code == 400
    assert client.post("/api/predict", data="html").status_code == 415
    assert client.post("/api/predict", data=b"{", content_type="application/json").status_code == 400
    dup = json.dumps(EX)[:-1] + ',"hour":13}'
    assert client.post("/api/predict", data=dup, content_type="application/json").status_code == 400
    assert client.post("/api/predict", json={"text": "a"*5000}).status_code == 413
    assert client.get("/api/predict").status_code == 405
    assert client.get("/.local/features.parquet").status_code == 404
    assert client.get("/api/meta", headers={"Host": "example.org"}).status_code == 400
    assert client.get("/api/explore").headers["X-Frame-Options"] == "DENY"

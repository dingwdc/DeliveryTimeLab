"""在回环地址上用真实 HTTP 请求测量分析服务。无须连接外网或原始订单表。"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import http.client
from importlib.metadata import version
import io
import json
import logging
import math
import platform
import threading
from time import perf_counter

from waitress import create_server
from delivery.settings import REPORTS, write_csv, write_json
from delivery.storage import Store
from delivery.web import create_app


def pct(values, frac):
    """nearest-rank 定义。"""
    if not values:
        return None
    return round(sorted(values)[math.ceil(len(values)*frac)-1], 3)


def one(port, i):
    which = i % 5
    name = ["全样本", "四维筛选", "情景估算", "小样本筛选", "汇总CSV"][which]
    path = ["/api/explore", "/api/explore?day=23&period=2&dist_bin=1&load_bin=0",
            "/api/predict", "/api/explore?day=21&period=1&dist_bin=5",
            "/api/export.csv?day=23&period=2&dist_bin=1&load_bin=0"][which]
    payload = dict(shop_km=.5, drop_km=1.5, active=1, picked=0, simultaneous=0,
                   hour=12, weekend=0, merchant_15=1, area_15=88, age_min=3.2)
    start = perf_counter()
    con = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    ok, error, status = False, "", 0
    try:
        if which == 2:
            con.request("POST", path, body=json.dumps(payload), headers={"Content-Type": "application/json"})
        else:
            con.request("GET", path)
        res = con.getresponse()
        status = res.status
        raw = res.read()
        elapsed = (perf_counter() - start) * 1000
        if which == 4:
            first = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))[1]
            ok = first[6] == "3383" and first[12] == "139"
        elif which == 2:
            data = json.loads(raw)
            ok = abs(data["total"] - 26.7182708163) < 1e-6
        else:
            row = json.loads(raw)["summary"]
            ok = row["n"] == {0:546302, 1:3383, 3:29}[which] and (which != 3 or row["p50"] is None)
        ok = status == 200 and ok
        error = "" if ok else "结果或状态码不符"
    except Exception as exc:
        elapsed = (perf_counter() - start) * 1000
        error = type(exc).__name__
    finally:
        con.close()
    return dict(序号=i+1, 类别=name, HTTP=status, 成功=int(ok), 毫秒=round(elapsed, 5), 异常=error)


def run(backend, levels=(1, 8), requests=400):
    store = Store(backend)
    try:
        if store.backend == "MySQL":
            with store.connect() as db, db.cursor() as cur:
                cur.execute("SELECT VERSION() AS v")
                dbversion = cur.fetchone()["v"]
                cur.execute("SHOW GRANTS")
                grants = [next(iter(v.values())) for v in cur.fetchall()]
                if not any("GRANT SELECT ON" in s for s in grants):
                    raise RuntimeError("缺少只读账号")
                if any(not x.startswith(("GRANT USAGE ", "GRANT SELECT ")) for x in grants):
                    raise RuntimeError("查询账号权限超出只读范围")
        else:
            import sqlite3
            dbversion = sqlite3.sqlite_version
        server = create_server(create_app(store), host="127.0.0.1", port=0, threads=6, asyncore_loop_timeout=.1)
        port = int(server.effective_port)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        summaries, all_rows = [], []
        try:
            warm = [one(port, i) for i in range(25)]
            if not all(row["成功"] for row in warm):
                raise RuntimeError("预热失败")
            for c in levels:
                with ThreadPoolExecutor(max_workers=c) as pool:
                    t0 = perf_counter()
                    rows = list(pool.map(lambda i: one(port, i), range(requests)))
                    seconds = perf_counter() - t0
                times = [r["毫秒"] for r in rows if r["成功"]]
                item = dict(数据库=store.backend, 版本=dbversion, 客户端并发=c, 请求数=len(rows), 失败=len(rows)-len(times),
                            P50毫秒=pct(times,.5), P95毫秒=pct(times,.95), P99毫秒=pct(times,.99),
                            实耗秒=round(seconds,4), 成功每秒=round(len(times)/seconds,2))
                summaries.append(item)
                all_rows.extend(dict(数据库=store.backend, 并发=c, **r) for r in rows)
                print(item, flush=True)
        finally:
            server.close()
            server.task_dispatcher.shutdown()
            thread.join(timeout=3)
        return summaries, all_rows
    finally:
        store.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engines", choices=["mysql","sqlite"], nargs="+", default=["mysql","sqlite"])
    parser.add_argument("--requests", type=int, default=400)
    args = parser.parse_args()
    if args.requests < 5 or args.requests % 5:
        parser.error("请求数应为 5 的正整数倍")
    report = dict(环境=dict(操作系统=platform.platform(), 处理器=platform.processor(), Python=platform.python_version(),
                          **{k:version(k) for k in ("Flask","waitress","PyMySQL")}),
                  设计="同机127.0.0.1，Waitress 6线程。每库预热25次，每次新建HTTP连接，计时至读取完整响应。五类请求等频，逐次验证返回值。最近秩分位数只统计成功响应。吞吐量包括客户端校验时间。未计程序启动、建表、浏览器绘制或公网延迟。",
                  汇总=[])
    logging.getLogger("waitress.queue").setLevel(logging.ERROR)
    raw = []
    for engine in args.engines:
        summary, rows = run(engine, requests=args.requests)
        report["汇总"].extend(summary)
        raw.extend(rows)
    write_json(REPORTS.parent / ".local" / "benchmark" / "接口性能.json", report)
    write_csv(REPORTS.parent / ".local" / "benchmark" / "接口性能逐次记录.csv", raw)
    if any(r["失败"] for r in report["汇总"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

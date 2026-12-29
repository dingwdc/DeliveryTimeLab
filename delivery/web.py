"""本地只读分析服务。模型推理和图表汇总使用已核验的离线成果。"""
from __future__ import annotations

import _thread
import argparse
import atexit
import csv
import io
import json
from pathlib import Path
import sys
import threading
import webbrowser

from flask import Flask, Response, jsonify, request
from waitress import create_server
from werkzeug.exceptions import HTTPException

from .inference import get_model, predict
from .settings import BANDS, DATA, DAYS, LOADS, PERIODS, RANGES, read_json
from .storage import Store

FILTERS = {"day": DAYS, "period": range(len(PERIODS)), "dist_bin": range(len(BANDS)), "load_bin": range(len(LOADS))}
HIST = ["[0,10)", "[10,15)", "[15,20)", "[20,25)", "[25,30)", "[30,35)", "[35,40)", "[40,50)", "[50,+∞)"]
CUTS = {"summary": "所选总体", "day": "接单日", "period": "接单时段", "dist_bin": "商客距离", "load_bin": "在手单量", "hour": "接单小时"}
HEADER = ["切面", "日期", "时段", "商客距离", "在手单量", "小时", "单量", "均值_分钟", "中位数_分钟", "P90_分钟",
          "接单至取餐均值_分钟", "取餐至送达均值_分钟", "超过40分钟单量", "超过40分钟比例"] + [s + "分钟_单量" for s in HIST]


def filters():
    if set(request.args) - FILTERS.keys():
        raise ValueError("含不支持的筛选项")
    values = []
    for name, valid in FILTERS.items():
        raw = request.args.getlist(name)
        if not raw:
            raw = ["-1"]
        if len(raw) != 1 or raw[0] not in {"-1", *map(str, valid)}:
            raise ValueError(f"筛选项 {name} 无效或重复")
        values.append(int(raw[0]))
    return values


def cell_to_row(key, r):
    day, period, dist, load, hour = (r[k] for k in ("day", "period", "dist_bin", "load_bin", "hour"))
    return [CUTS[key], "全部" if day < 0 else f"2022-10-{day:02d}",
            ("按小时" if hour >= 0 else "全部") if period < 0 else PERIODS[period] + " " + RANGES[period],
            "全部" if dist < 0 else BANDS[dist], "全部" if load < 0 else LOADS[load],
            "全部" if hour < 0 else f"{hour:02d}时", r["n"], r["mean"], r["p50"], r["p90"],
            r["before"], r["after"], r["tail"], None if r["tail"] is None else round(r["tail"] / r["n"], 8),
            *(r["hist"] or [None] * len(HIST))]


def export_csv(data):
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(HEADER)
    for key in CUTS:
        rows = [data[key]] if key == "summary" else data[key]
        for row in rows:
            writer.writerow(cell_to_row(key, row))
    return buf.getvalue().encode("utf-8-sig")


def unique_keys(pairs):
    data = {}
    for key, val in pairs:
        if key in data:
            raise ValueError("重复字段")
        data[key] = val
    return data


def create_app(store: Store):
    app = Flask(__name__, static_folder=str(Path(__file__).resolve().parent / "static"), static_url_path="/static")
    app.config.update(MAX_CONTENT_LENGTH=4096, TRUSTED_HOSTS=["127.0.0.1", "localhost"])
    app.json.ensure_ascii = False
    app.json.sort_keys = False
    meta = {name: read_json(DATA / (name + ".json")) for name in ("quality", "analysis", "evaluation", "source")}
    meta.update(backend=store.backend, note=store.note, periods=PERIODS, ranges=RANGES, loads=LOADS, bands=BANDS, days=DAYS)
    if (DATA / "extended.json").exists():
        meta["extra"] = read_json(DATA / "extended.json")
    get_model()

    @app.after_request
    def headers(response):
        response.headers.update({
            "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store", "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; "
            "style-src 'self' 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; object-src 'none'",
        })
        return response

    @app.errorhandler(HTTPException)
    def http_error(exc):
        tips = {400: "请求格式错误", 404: "资源不存在", 405: "请求方法不支持", 413: "请求体过大", 415: "需要 JSON"}
        return jsonify(error=tips.get(exc.code, "服务暂时不可用")), exc.code

    @app.errorhandler(ValueError)
    def invalid(exc):
        return jsonify(error=str(exc)), 400

    @app.get("/")
    def home():
        return app.send_static_file("index.html")

    @app.get("/favicon.ico")
    def icon():
        return "", 204

    @app.get("/api/health")
    def health():
        return jsonify(status="ok", backend=store.backend, main=meta["quality"]["main"])

    @app.get("/api/meta")
    def metadata():
        return jsonify(meta)

    @app.get("/api/explore")
    def explore():
        return jsonify(store.lookup(*filters()))

    @app.get("/api/export.csv")
    def download():
        data = store.lookup(*filters())
        return Response(export_csv(data), content_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="delivery-summary.csv"'})

    @app.post("/api/predict")
    def evaluate():
        if not request.is_json:
            return jsonify(error="请以 JSON 提交数值"), 415
        try:
            vals = json.loads(request.get_data(), object_pairs_hook=unique_keys)
        except (ValueError, RecursionError):
            return jsonify(error="JSON 格式错误或字段重复"), 400
        return jsonify(predict(vals))

    return app


def _exit_on_enter():
    try:
        input()
    except (EOFError, OSError):
        return
    _thread.interrupt_main()


def serve(engine="auto", port=0, browser=True):
    print("正在打开本机配送时长分析系统 …", flush=True)
    store = Store(engine)
    atexit.register(store.close)
    server = None
    try:
        server = create_server(create_app(store), host="127.0.0.1", port=port, threads=6,
                               max_request_body_size=16384, asyncore_loop_timeout=0.3)
        address = f"http://127.0.0.1:{server.effective_port}/"
        print(f"访问地址  {address}", flush=True)
        print("保留此窗口。按回车键或 Ctrl+C 退出并关闭本项目的数据库实例。", flush=True)
        if browser:
            threading.Timer(0.4, webbrowser.open, args=(address,)).start()
        if sys.stdin and sys.stdin.isatty():
            threading.Thread(target=_exit_on_enter, daemon=True).start()
        server.run()
    finally:
        if server is not None:
            server.close()
        store.close()
        atexit.unregister(store.close)
        print("分析系统已关闭。", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=["auto", "mysql", "sqlite"], default="auto")
    parser.add_argument("--port", type=int, default=0, help="默认由操作系统分配空闲端口")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开默认浏览器")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("端口应在 0 到 65535 之间")
    try:
        serve(args.engine, args.port, not args.no_browser)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

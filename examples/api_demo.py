"""Verify the five local endpoints with a single standard-library client."""
import argparse
import csv
from io import StringIO
import json
from math import isclose
from pathlib import Path
from urllib.error import URLError
from urllib.request import build_opener, ProxyHandler, Request


HERE = Path(__file__).resolve().parent
FILTER = "day=23&period=2&dist_bin=1&load_bin=0"


def expect(condition, message):
    if not condition:
        raise ValueError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765, help="local HTTP port, default 8765")
    port = parser.parse_args().port
    if not 1 <= port <= 65535:
        parser.error("端口应在 1 到 65535 之间")
    base = f"http://127.0.0.1:{port}/api/"
    http = build_opener(ProxyHandler({}))

    def request(path, body=None):
        headers = {"Content-Type": "application/json"} if body is not None else {}
        with http.open(Request(base + path, data=body, headers=headers), timeout=10) as response:
            return response.read()

    health = json.loads(request("health"))
    expect(health["status"] == "ok" and health["main"] == 546302, "主样本数量不符")
    print(f"{health['backend']}  {health['main']:,} 单")
    meta = json.loads(request("meta"))
    expect(meta["days"] == list(range(17, 25)), "日期范围不符")
    print("接单日期", meta["source"]["period"])
    data = json.loads(request("explore?" + FILTER))
    summary = data["summary"]
    expect((summary["n"], summary["tail"]) == (3383, 139), "筛选计数不符")
    expect(sum(r["n"] for r in data["hour"]) == summary["n"], "按小时相加与总体不符")
    print(f"午餐筛选得到 {summary['n']:,} 单，平均 {summary['mean']:.2f} 分钟")
    report = request("export.csv?" + FILTER)
    expect(report == (HERE / "lunch.csv").read_bytes(), "导出结果与示例有差异")
    rows = list(csv.DictReader(StringIO(report.decode("utf-8-sig"))))
    expect(int(rows[0]["单量"]) == summary["n"], "CSV 首行单量不符")
    print(f"导出含 {len(rows)} 条统计记录，内容与 examples/lunch.csv 逐字节一致")
    forecast = json.loads(request("predict", (HERE / "scenario.json").read_bytes()))
    expect(isclose(forecast["total"], forecast["before"] + forecast["after"]), "分段求和错误")
    expect(isclose(forecast["total"], 26.7182708163, abs_tol=1e-6), "分段模型结果有差异")
    print(f"分段估计 {forecast['total']:.2f} 分钟，直接估计 {forecast['direct']:.2f} 分钟")
    print("五个接口均通过检查。")


if __name__ == "__main__":
    try:
        main()
    except (URLError, TimeoutError) as exc:
        raise SystemExit(f"请确认服务在运行，且 --port 和控制台一致。{exc}") from None
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(f"核对失败。{exc}") from None

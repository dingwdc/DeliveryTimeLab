"""逐项重做计算。建议在仓库目录的副本中运行，保留原报告供比对。"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter

from delivery.settings import ROOT, LOCAL, REPORTS, DATA, write_json, read_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core", action="store_true", help="只跑主实验、独立复算、校准诊断、汇总与接口测试")
    parser.add_argument("--offline", action="store_true", help="要求已有校验通过的本地原始 ZIP")
    args = parser.parse_args()
    LOCAL.mkdir(exist_ok=True)
    REPORTS.mkdir(exist_ok=True)
    q0 = read_json(DATA / "quality.json") if (DATA / "quality.json").exists() else None
    baseline = read_json(DATA / "evaluation.json") if (DATA / "evaluation.json").exists() else None
    commands = [
        ("原始文件", ["delivery.acquire"] + (["--verify"] if args.offline else [])),
        ("订单与特征", ["delivery.prepare"]),
        ("独立复算", ["tools.independent_audit"]),
        ("分层与汇总", ["delivery.analysis"]),
        ("时间划分与建模", ["delivery.train"]),
        ("残差与交叉诊断", ["tools.diagnostics"]),
        ("图表切片复核", ["tools.audit_cube"]),
        ("算法与服务测试", ["pytest", "-p", "no:cacheprovider", "-q", "tests"]),
    ]
    if not args.core:
        commands += [("逐日滚动验证", ["tools.rolling_validation"]), ("共同层平衡诊断", ["tools.balance"]),
                     ("进度分解与接单环境检查", ["tools.progress_check"]),
                     ("整理补充结果", ["tools.extra"])]
    records = []
    for name, module in commands:
        print("执行", name, flush=True)
        tag = module[0].replace(".", "-")
        t0 = perf_counter()
        cmd = [sys.executable, "-X", "utf8", "-B", "-m", *module]
        log = LOCAL / (tag + ".log")
        with log.open("w", encoding="utf8") as fh:
            res = subprocess.run(cmd, cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT,
                                 env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        body = log.read_text(encoding="utf8", errors="replace")
        if res.returncode:
            print(body[-2000:])
            raise SystemExit(name + "失败，完整日志位于 .local/" + log.name)
        if module[0] == "pytest":
            (REPORTS / "自动化测试.txt").write_text(body, encoding="utf8")
        records.append(dict(步骤=name, 模块=" ".join(module), 退出码=res.returncode, 秒=round(perf_counter()-t0, 3)))
        print("通过", name, records[-1]["秒"], "秒", flush=True)
    q1, latest = read_json(DATA / "quality.json"), read_json(DATA / "evaluation.json")
    diff = None
    if baseline:
        diff = {k: latest["models"][k]["mae"] - v["mae"] for k, v in baseline["models"].items()}
    summary = {
        "完成UTC": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "环境": latest["environment"], "主样本": q1["main"], "步骤": records,
        "与运行前样本量一致": None if not q0 else q0["main"] == q1["main"],
        "各模型MAE较运行前改变_分钟": diff,
        "说明": "若没有旧报告，对照项留空。轮次、区间、分组等以对应实验表为准。"
    }
    write_json(REPORTS / "复现运行记录.json", summary)
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

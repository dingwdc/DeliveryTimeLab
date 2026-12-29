"""从仓库根目录执行 python -m tools.audit_backends。需可用的本地 MySQL 8.0/8.4 程序。

仅使用 data 下的汇总成果。两个数据库在不同的临时目录初始化，MySQL 不允许降级。
遍历全部合法组合，逐字节核对 Flask 联动查询与 CSV，关闭专属实例并清理临时库。
"""
from __future__ import annotations

import argparse
import codecs
import configparser
from contextlib import closing
import csv
from hashlib import sha256
import io
from itertools import product
import json
from pathlib import Path
import sqlite3
import tempfile

import pymysql

from delivery.settings import DATA, LOCAL, REPORTS, write_json
from delivery.storage import Store
from delivery.web import create_app

KEYS = ("day", "period", "dist_bin", "load_bin")
LEVELS = ((-1, *range(17, 25)), (-1, *range(6)), (-1, *range(6)), (-1, *range(5)))
ROUTES = ("/api/explore", "/api/export.csv")
BAD = ("day=16", "day=25", "day=-2", "day=17&day=17", "period=6", "period=0&period=1",
       "dist_bin=6", "load_bin=5", "load_bin=1.0", "period=", "extra=1", "hour=7")
METRICS = ("before", "after", "mean", "p50", "p90", "tail", "hist")
REPORT = REPORTS / "双库一致性复核.json"


def require(ok, message):
    if not ok:
        raise RuntimeError("双库核验未通过，检查" + message)


def verify_readers(sqlite, mysql, base):
    """核对实际连接目标、实例身份、TLS 和只读权限。测试语句匹配零行。"""
    server = mysql.server
    require(sqlite.backend == "SQLite" and mysql.backend == "MySQL", "数据库类型")
    require(server and server.verified and server.proc.poll() is None, "独立 MySQL 实例")
    require(server.directory.resolve().is_relative_to(base / "mysql"), "MySQL 临时数据目录")
    identity = configparser.ConfigParser()
    identity.read(server.directory / "auto.cnf", encoding="ascii")
    zero = "UPDATE cells SET n=n WHERE 0=1"
    with closing(sqlite.connect()) as db:
        file = Path(db.execute("PRAGMA database_list").fetchone()["file"]).resolve()
        require(file == sqlite.path and file.is_relative_to(base / "sqlite"), "SQLite 临时文件")
        try:
            db.execute(zero)
        except sqlite3.OperationalError as error:
            require(error.sqlite_errorcode == sqlite3.SQLITE_READONLY, "SQLite 只读返回码")
        else:
            raise RuntimeError("SQLite 查询连接可写")
        finally:
            db.rollback()
    with closing(mysql.connect()) as db, closing(db.cursor()) as cur:
        cur.execute("SELECT @@bind_address AS addr, @@port AS tcp, @@server_uuid AS sid, "
                    "VERSION() AS v, CURRENT_USER() AS acc, DATABASE() AS catalog")
        state = cur.fetchone()
        require(state["addr"] == "127.0.0.1" and state["tcp"] == server.port, "MySQL 回环端口")
        require(state["sid"] == identity.get("auto", "server-uuid"), "MySQL 实例编号")
        require(state["acc"] == "viewer@127.0.0.1" and state["catalog"] == "delivery_lab", "MySQL 读库")
        cur.execute("SHOW SESSION STATUS LIKE 'Ssl_cipher'")
        require(bool(cur.fetchone()["Value"]), "MySQL 加密连接")
        cur.execute("SHOW GRANTS")
        grants = [next(iter(row.values())) for row in cur.fetchall()]
        require(any(g.startswith("GRANT SELECT ON") for g in grants)
                and all(g.startswith(("GRANT USAGE ", "GRANT SELECT ")) for g in grants), "MySQL 查询权限")
        try:
            cur.execute(zero)
        except pymysql.MySQLError as error:
            require(error.args[0] == 1142, "MySQL 只读返回码")
        else:
            raise RuntimeError("MySQL 查询账号可写")
        finally:
            db.rollback()
    return {"MySQL": state["v"], "SQLite": sqlite3.sqlite_version,
            "独立实例核对": "MySQL 仅绑定回环地址，端口和实例编号与新建临时实例一致，读取连接使用 TLS。SQLite 文件位于另一临时目录。",
            "读连接测试": "匹配零行的 UPDATE 在两库均被拒绝，MySQL 返回 1142，SQLite 返回 8。已回滚。"}


def check_rows(store, source):
    """独立检查导入元数据和每个数据库单元，包括不在时长图上显示的小样本。"""
    sql = "SELECT d,p,b,l,h,n,pre_min,post_min,avg_min,p50,p90,tail,hist FROM cells"
    with closing(store.connect()) as db, closing(db.cursor()) as cur:
        cur.execute("SELECT digest FROM metadata WHERE item='version'")
        require(cur.fetchone()["digest"] == store.digest, "库内版本")
        cur.execute(sql)
        seen = set()
        for r in cur:
            key = tuple(r[c] for c in ("d", "p", "b", "l", "h"))
            require(key in source and key not in seen, "库表主键")
            values = tuple(r[c] for c in ("n", "pre_min", "post_min", "avg_min", "p50", "p90", "tail"))
            hist = None if r["hist"] is None else json.loads(r["hist"])
            require((*values, hist) == source[key], f"{store.backend} 单元 {key}")
            seen.add(key)
    require(len(seen) == len(source), "库内汇总单元总数")


def client(store):
    app = create_app(store)
    app.testing = True
    c = app.test_client()
    require(c.get("/api/health").get_json()["backend"] == store.backend, "应用后端标识")
    return c


def pair(clients, route, query, status=200):
    left, right = (c.get(route, query_string=query) for c in clients)
    require(left.status_code == right.status_code == status, f"{route} {query} 状态码")
    require(left.content_type == right.content_type, f"{route} {query} 类型")
    require(left.data == right.data, f"{route} {query} 正文")
    if status == 400:
        require(bool(left.get_json()["error"]), "无效参数提示")
    return left.data


def compare(sqlite, mysql, source):
    clients = (client(sqlite), client(mysql))
    for route in ROUTES:
        for bad in BAD:
            pair(clients, route, bad, status=400)
        require(pair(clients, route, {}) == pair(clients, route, dict.fromkeys(KEYS, -1)), "默认筛选")

    stats = {"组合": 0, "空结果": 0, "1至29单": 0, "至少30单": 0,
             "恰好1单": 0, "恰好29单": 0, "恰好30单": 0, "CSV数据行": 0}
    digests = [sha256(), sha256()]
    for key in product(*LEVELS):
        query = dict(zip(KEYS, key))
        raw = [pair(clients, route, query) for route in ROUTES]
        for body, digest in zip(raw, digests):
            digest.update(len(body).to_bytes(8, "big"))
            digest.update(body)
        result = json.loads(raw[0])
        row = result["summary"]
        size = row["n"]
        expected = source.get((*key, -1), (0,) + (None,) * len(METRICS))
        require((size, *(row[c] for c in METRICS)) == expected, f"{key} 所选总体")
        require(sum(r["n"] for r in result["hour"]) == size, f"{key} 小时合计")
        require(raw[1].startswith(codecs.BOM_UTF8), "CSV 签名")
        csv_rows = list(csv.reader(io.StringIO(raw[1].decode("utf-8-sig"), newline=""), strict=True))
        n_rows = 1 + sum(len(result[k]) for k in (*KEYS, "hour"))
        require(len(csv_rows) - 1 == n_rows and int(csv_rows[1][6]) == size, f"{key} CSV 行与单量")
        if size < 30:
            require(all(row[k] is None for k in METRICS) and not any(csv_rows[1][7:]), "小样本屏蔽")
        stats["组合"] += 1
        stats["空结果" if size == 0 else "1至29单" if size < 30 else "至少30单"] += 1
        if size in (1, 29, 30):
            stats[f"恰好{size}单"] += 1
        stats["CSV数据行"] += n_rows
        if stats["组合"] % 500 == 0:
            print(f"已核对 {stats['组合']:,} 组查询和导出。", flush=True)

    return {"四维筛选": stats,
            "逐字节一致的JSON响应对": stats["组合"], "逐字节一致的CSV响应对": stats["组合"],
            "补充测试": {"省略参数等价于全选的接口数": len(ROUTES),
                         "非法参数类别数": len(BAD), "双库同时返回400且正文一致的响应对": len(BAD) * len(ROUTES)},
            "摘要计算": "按日、时段、距离、在手量依次嵌套遍历，每维先选全部再按编号升序。每段响应体前拼接8字节大端无符号长度，按接口各算一次 SHA-256。仅包括合法组合。",
            "响应体SHA256": {k: v.hexdigest() for k, v in zip(ROUTES, digests)}}


def audit(scratch=None):
    parent = Path(scratch or tempfile.gettempdir()).resolve()
    require(not parent.is_relative_to(LOCAL.resolve()), "请使用 .local 之外的临时目录")
    parent.mkdir(parents=True, exist_ok=True)
    raw = (DATA / "cells.json").read_bytes()
    records = json.loads(raw)
    source = {tuple(row[k] for k in (*KEYS, "hour")): tuple(row[k] for k in ("n", *METRICS))
              for row in records}
    require(len(source) == len(records), "汇总文件主键")
    digest = sha256(raw).hexdigest()
    with tempfile.TemporaryDirectory(dir=parent, prefix="delivery_compare_") as work:
        base = Path(work).resolve()
        with closing(Store("sqlite", folder=base / "sqlite")) as sqlite, \
                closing(Store("mysql", folder=base / "mysql")) as mysql:
            info = verify_readers(sqlite, mysql, base)
            process = mysql.server.proc
            for store in (sqlite, mysql):
                require(store.digest == digest, "汇总文件版本")
                check_rows(store, source)
            data = compare(sqlite, mysql, source)
        require(process.poll() == 0, "MySQL 独立子进程正常退出")
    require(not base.exists(), "临时数据清理")
    return {
        "复核结果": "通过", "异常项": [], "命令": "python -m tools.audit_backends",
        "方法": "分别导入两个空白临时库，逐行回读核对。通过两个 Flask 测试客户端逐字节比较查询和 CSV 正文。CSV 数据行按每次导出累加，含重复切面。",
        "汇总文件SHA256": digest, "每库回读比对单元": len(source), "数据库核对": info,
        **data, "独立MySQL退出码": process.returncode, "临时目录已清除": True,
        "范围": "验证双库结果一致性。逐单统计正确性见图表切片复核，真实 HTTP 性能见接口性能记录。"
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scratch", type=Path, help="临时文件上级目录，默认使用系统临时目录")
    parser.add_argument("--check-only", action="store_true", help="核对完成后不覆盖报告")
    args = parser.parse_args()
    report = audit(args.scratch)
    if not args.check_only:
        write_json(REPORT, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

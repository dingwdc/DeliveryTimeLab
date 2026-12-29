"""读写分离的本地统计库。MySQL 与 SQLite 采用同一份预计算单元。"""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import sqlite3

from .mysql_local import LocalServer, find_server
from .settings import DATA, LOCAL, read_json

FIELDS = ["day", "period", "dist_bin", "load_bin", "hour", "n", "before", "after", "mean", "p50", "p90", "tail", "hist"]
COLUMNS = "d,p,b,l,h,n,pre_min,post_min,avg_min,p50,p90,tail,hist"
DDL = """CREATE TABLE IF NOT EXISTS cells (
    d SMALLINT NOT NULL, p SMALLINT NOT NULL, b SMALLINT NOT NULL, l SMALLINT NOT NULL, h SMALLINT NOT NULL,
    n INTEGER NOT NULL, pre_min DOUBLE, post_min DOUBLE, avg_min DOUBLE, p50 DOUBLE, p90 DOUBLE,
    tail INTEGER, hist VARCHAR(256), PRIMARY KEY(d,p,b,l,h)
)"""
SCHEMA = "CREATE TABLE IF NOT EXISTS metadata (item VARCHAR(24) PRIMARY KEY, digest VARCHAR(64) NOT NULL)"


def unpack(row):
    vals = [row[c] for c in COLUMNS.split(",")]
    vals[-1] = json.loads(vals[-1]) if vals[-1] else None
    return dict(zip(FIELDS, vals))


class Store:
    def __init__(self, engine="auto", folder=LOCAL):
        self.folder = folder.resolve()
        self.server = None
        self.backend = "SQLite"
        self.note = ""
        self.path = self.folder / "delivery.sqlite3"
        self.digest = hashlib.sha256((DATA / "cells.json").read_bytes()).hexdigest()
        self.folder.mkdir(parents=True, exist_ok=True)
        if engine not in ("auto", "mysql", "sqlite"):
            raise ValueError(engine)
        if engine in ("mysql", "auto"):
            server = find_server()
            if server:
                try:
                    self.server = LocalServer(server, self.folder).start()
                    self.backend = "MySQL"
                    self.prepare()
                    return
                except Exception as exc:
                    self.close()
                    if engine == "mysql":
                        raise
                    self.backend = "SQLite"
                    self.note = "独立 MySQL 启动失败，已切换 SQLite。"
                    print(self.note, type(exc).__name__, str(exc)[:180], flush=True)
            elif engine == "mysql":
                raise FileNotFoundError("未找到 MySQL 8 的 mysqld 程序")
        self.prepare()

    def close(self):
        if self.server:
            self.server.stop()
            self.server = None

    def connect(self, admin=False):
        if self.server:
            return self.server.connect(admin)
        db = sqlite3.connect(self.path, timeout=10) if admin else sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        return db

    def sql(self, template):
        return template.replace("?", "%s") if self.server else template

    def prepare(self):
        cells = read_json(DATA / "cells.json")
        with closing(self.connect(True)) as db, closing(db.cursor()) as cur:
            cur.execute(DDL)
            cur.execute(SCHEMA)
            cur.execute("SELECT digest FROM metadata WHERE item='version'")
            old = cur.fetchone()
            cur.execute("SELECT COUNT(*) AS size_n FROM cells")
            count = cur.fetchone()["size_n"]
            if not old or old["digest"] != self.digest or count != len(cells):
                rows = [tuple(r[k] for k in FIELDS[:-1]) + (json.dumps(r["hist"]) if r["hist"] else None,) for r in cells]
                cur.execute("DELETE FROM cells")
                ins = self.sql("INSERT INTO cells (" + COLUMNS + ") VALUES (" + ",".join("?" for _ in FIELDS) + ")")
                cur.executemany(ins, rows)
                cur.execute("DELETE FROM metadata WHERE item='version'")
                cur.execute(self.sql("INSERT INTO metadata(item,digest) VALUES ('version',?)"), (self.digest,))
                db.commit()
        control = self.lookup(-1, -1, -1, -1)
        if control["summary"]["n"] != read_json(DATA / "quality.json")["main"]:
            raise RuntimeError("展示库控制总数与主样本不符")
        print(f"{self.backend} 已就绪，{len(cells):,} 个汇总单元", flush=True)

    def lookup(self, day, period, dist_bin, load_bin):
        filters = [day, period, dist_bin, load_bin]
        # 一次查询取出当前汇总、四种切面及小时曲线，分位数由原始样本直接计算。
        clauses, args = [], []
        for i, col in enumerate("dpbl"):
            cols = list("dpbl")
            cols.pop(i)
            clauses.append("(" + " AND ".join(c + "=?" for c in cols) + " AND h=-1)")
            args.extend(filters[:i] + filters[i+1:])
        clauses += ["(d=? AND p=-1 AND b=? AND l=? AND h>=0)"]
        args += [day, dist_bin, load_bin]
        query = "SELECT " + COLUMNS + " FROM cells WHERE " + " OR ".join(clauses)
        with closing(self.connect()) as db, closing(db.cursor()) as cur:
            cur.execute(self.sql(query), tuple(args))
            rows = [unpack(row) for row in cur.fetchall()]
        out = {name: [] for name in FIELDS[:5]}
        out["summary"] = dict.fromkeys(FIELDS)
        out["summary"].update(dict(zip(FIELDS[:4], filters)), hour=-1, n=0)
        for row in rows:
            if row["hour"] >= 0:
                if period == -1 or [0, 6, 10, 14, 17, 20][period] <= row["hour"] < [6, 10, 14, 17, 20, 24][period]:
                    out["hour"].append(row)
                continue
            vals = [row[k] for k in FIELDS[:4]]
            if vals == filters:
                out["summary"] = row
            for i, key in enumerate(FIELDS[:4]):
                if vals[i] >= 0 and (vals[:i] + vals[i+1:]) == (filters[:i] + filters[i+1:]):
                    out[key].append(row)
        for key in FIELDS[:5]:
            out[key].sort(key=lambda r: r[key])
        return out

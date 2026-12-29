"""为演示开单独的 MySQL 数据目录与回环端口，绝不连接或改动原有服务。"""
from __future__ import annotations

import contextlib
import configparser
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import time

from .settings import LOCAL


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def find_server():
    path = shutil.which("mysqld")
    if path:
        return Path(path)
    if os.name == "nt":
        for base in [Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "MySQL"]:
            for p in sorted(base.glob("MySQL Server 8*/bin/mysqld.exe"), reverse=True):
                return p
    return None


class LocalServer:
    def __init__(self, binary, folder=LOCAL):
        self.binary = Path(binary)
        self.home = folder / "mysql8"
        self.conf = self.home / "local.json"
        self.directory = self.home / "data"
        self.verified = False
        self.console_guard = None
        self.proc = None
        self.port = free_port()
        self.admin = None
        self.reader = None

    def _close_guard(self):
        # 单击终端关闭按钮时，Python 可能收不到 KeyboardInterrupt。
        # 只有本程序拉起并核对身份的实例才能接收正常关库指令。
        if os.name != "nt":
            return
        import ctypes
        from ctypes import wintypes
        self._register = ctypes.windll.kernel32.SetConsoleCtrlHandler
        callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

        @callback
        def on_console(event):
            if event in (2, 5, 6):  # 关闭、注销、系统关闭
                self.stop()
                return True
            return False

        if self._register(on_console, True):
            self.console_guard = on_console

    def start(self):
        import pymysql
        self.home.mkdir(exist_ok=True, parents=True)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        base = [str(self.binary), "--no-defaults", f"--basedir={self.binary.parent.parent.as_posix()}",
                f"--datadir={self.directory.as_posix()}", "--skip-log-bin", "--mysqlx=OFF",
                "--innodb-buffer-pool-size=48M", "--performance-schema=OFF",
                "--local-infile=OFF", "--secure-file-priv=NULL", "--console"]
        version = subprocess.check_output([str(self.binary), "--no-defaults", "--version"],
                                          creationflags=flags).decode(errors="replace")
        if not any(tag in version for tag in ("Ver 8.0.", "Ver 8.4.")):
            raise RuntimeError("独立演示实例适配 MySQL 8.0/8.4")
        with (self.home / "server.log").open("ab") as log:
            if not self.conf.exists():
                if self.directory.exists() and any(self.directory.iterdir()):
                    raise RuntimeError("专用目录已有未识别数据，保留目录并停止初始化")
                self.directory.mkdir(exist_ok=True)
                passwords = {"admin": secrets.token_hex(24), "reader": secrets.token_hex(24)}
                self.conf.write_text(json.dumps(passwords), encoding="ascii")
                self.conf.chmod(0o600)
            passwords = json.loads(self.conf.read_text(encoding="ascii"))
            self.admin, self.reader = passwords["admin"], passwords["reader"]
            if not (self.directory / "mysql").is_dir():
                subprocess.run([*base, "--initialize-insecure"], cwd=self.home, check=True,
                               stdout=log, stderr=log, timeout=90, creationflags=flags)
            ident = configparser.ConfigParser()
            ident.read(self.directory / "auto.cnf", encoding="ascii")
            uuid = ident.get("auto", "server-uuid")
            first = self.home / "provision.sql"
            if not (self.home / "ready").exists():
                # 首次启动用 init-file 在接收本地请求前设置专属口令。
                sql = [
                    f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{self.admin}';",
                    "CREATE DATABASE IF NOT EXISTS delivery_lab CHARACTER SET utf8mb4;",
                    f"CREATE USER IF NOT EXISTS 'viewer'@'127.0.0.1' IDENTIFIED BY '{self.reader}';",
                    "GRANT SELECT ON delivery_lab.* TO 'viewer'@'127.0.0.1';",
                ]
                first.write_text("\n".join(sql) + "\n", encoding="ascii")
                first.chmod(0o600)
            args = [*base, *(["--no-monitor"] if os.name == "nt" else []), "--bind-address=127.0.0.1",
                    f"--port={self.port}", "--max-connections=40", "--innodb-flush-log-at-trx-commit=2"]
            if first.exists():
                args.append(f"--init-file={first.as_posix()}")
            self.proc = subprocess.Popen(args, cwd=self.home, stdout=log, stderr=log, creationflags=flags)
        limit = time.monotonic() + 55
        try:
            while time.monotonic() < limit:
                if self.proc.poll() is not None:
                    raise RuntimeError(f"独立 MySQL 未启动（{self.proc.returncode}），请查看 .local/mysql8/server.log")
                try:
                    with self.connect(admin=True) as db:
                        with db.cursor() as cur:
                            cur.execute("SELECT @@port AS port_no, @@server_uuid AS server_id")
                            v = cur.fetchone()
                            if v["port_no"] != self.port or v["server_id"] != uuid:
                                raise RuntimeError("并非本项目独立库，拒绝使用")
                    self.verified = True
                    self._close_guard()
                    (self.home / "ready").touch()
                    return self
                except pymysql.err.OperationalError as exc:
                    if exc.args[0] not in (2003, 2013):
                        raise
                    time.sleep(.35)
            raise TimeoutError("MySQL 独立实例未就绪")
        except BaseException:
            self.stop()
            raise
        finally:
            first.unlink(missing_ok=True)

    def connect(self, admin=False):
        import pymysql
        return pymysql.connect(
            host="127.0.0.1", port=self.port, database="delivery_lab",
            user="root" if admin else "viewer", password=self.admin if admin else self.reader,
            charset="utf8mb4", connect_timeout=3, read_timeout=10, write_timeout=15,
            ssl_ca=str(self.directory / "ca.pem"), ssl_verify_cert=True, ssl_verify_identity=False,
            cursorclass=pymysql.cursors.DictCursor, autocommit=False,
        )

    def stop(self):
        if self.console_guard is not None:
            self._register(self.console_guard, False)
            self.console_guard = None
        if self.proc is None or self.proc.poll() is not None:
            return
        if self.verified:
            with contextlib.suppress(Exception):
                with self.connect(admin=True) as db:
                    with db.cursor() as cur:
                        cur.execute("SHUTDOWN")
        else:
            self.proc.terminate()
        try:
            self.proc.wait(timeout=12)
        except subprocess.TimeoutExpired:
            if self.proc.poll() is None:
                self.proc.terminate()
                self.proc.wait(timeout=10)

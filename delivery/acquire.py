"""下载研究使用的美团公开版本。只读指定 CSV，不展开文件系统路径。"""
from __future__ import annotations

import argparse
import hashlib
import os
import time
import zipfile
from pathlib import Path

from .settings import ARCHIVE, DATA, MEMBER, RAW, read_json


def check(path):
    spec = read_json(DATA / "source.json")
    path = Path(path)
    if path.stat().st_size != spec["archive_bytes"]:
        raise ValueError("压缩包长度与锁定版本不符")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != spec["sha256"]:
            raise ValueError("压缩包 SHA-256 不符，请检查文件版本")
    with zipfile.ZipFile(path) as z:
        if z.namelist().count(MEMBER) != 1 or z.getinfo(MEMBER).file_size != spec["member_bytes"]:
            raise ValueError("主数据成员缺失、重复或长度异常")
        with z.open(MEMBER) as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != spec["member_sha256"]:
                raise ValueError("CSV SHA-256 不符")
    return path


def acquire():
    dest = RAW / ARCHIVE
    if dest.exists():
        return check(dest)
    import requests
    RAW.mkdir(exist_ok=True, parents=True)
    spec = read_json(DATA / "source.json")
    print(spec["terms"], spec["license"], sep="\n")
    url = spec["download"]
    if not url.startswith("https://raw.githubusercontent.com/meituan/Meituan-INFORMS-TSL-Research-Challenge/"):
        raise ValueError("来源不在指定的美团仓库")
    partial = dest.with_suffix(".zip.part")
    for attempt in range(3):
        try:
            with requests.get(url, stream=True, timeout=(15, 180)) as res:
                res.raise_for_status()
                with partial.open("wb") as h:
                    for chunk in res.iter_content(512 * 1024):
                        h.write(chunk)
                        if h.tell() > spec["archive_bytes"]:
                            raise ValueError("文件过大，取消采集")
            check(partial)
            os.replace(partial, dest)
            return dest
        except requests.RequestException:
            if attempt == 2:
                raise
            time.sleep(3 * (attempt + 1))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="只检查本地文件")
    arg = parser.parse_args()
    file = check(RAW / ARCHIVE) if arg.verify else acquire()
    print(f"{file.name} 压缩包与 CSV 双重校验通过")

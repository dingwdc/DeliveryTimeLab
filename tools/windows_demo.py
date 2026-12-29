"""Install only the verified Windows demo wheels into the project-local, embedded Python."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / ".local" / "demo-3.13.7"
LOCK = Path(__file__).with_name("windows-packages.json")
DOWNLOADS = ROOT / ".local" / "wheels"


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(item):
    url = urlsplit(item["url"])
    if url.scheme != "https" or url.netloc != "files.pythonhosted.org" or not url.path.endswith(".whl"):
        raise ValueError("未知的依赖包来源")
    dest = DOWNLOADS / Path(url.path).name
    if dest.is_file() and checksum(dest) == item["sha256"]:
        return dest
    print(f"获取并核验 {item['name']} {item['version']}", flush=True)
    part = dest.with_suffix(".part")
    subprocess.run(
        ["curl.exe", "--fail", "--silent", "--show-error", "--location",
         "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "20",
         "--retry", "2", "--max-time", "120", item["url"], "--output", str(part)],
        check=True,
    )
    if checksum(part) != item["sha256"]:
        raise ValueError("依赖包 SHA-256 不一致，请检查网络和来源 " + dest.name)
    part.replace(dest)
    return dest


def main():
    if Path(sys.executable).resolve() != (DEMO / "python.exe").resolve():
        raise SystemExit("请使用 start.cmd 启动。自行配置 Python 可用 requirements-demo.txt。")
    entries = json.loads(LOCK.read_text(encoding="utf-8-sig"))
    if sys.version.split()[0] != entries[0]["version"]:
        raise SystemExit("便携解释器与版本清单不匹配。")
    packages = "packages-" + checksum(LOCK)[:16]
    target = DEMO / packages
    pth = DEMO / "python313._pth"
    config = f"python313.zip\n.\n{packages}\n..\\..\n"
    if not (target / ".ready").is_file():
        DOWNLOADS.mkdir(parents=True, exist_ok=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            wheels = list(pool.map(fetch, entries[1:]))
        with tempfile.TemporaryDirectory(dir=DEMO) as tmp:
            stage = Path(tmp) / "packages"
            stage.mkdir()
            for path in wheels:
                with ZipFile(path) as bundle:
                    if any(not (stage / n).resolve().is_relative_to(stage.resolve()) for n in bundle.namelist()):
                        raise ValueError("压缩包成员路径越界")
                    # The locked wheels contain only top-level purelib/platlib files.
                    if any(".data/" in n for n in bundle.namelist()):
                        raise ValueError("此安装方式不支持带 .data 目录的 wheel")
                    bundle.extractall(stage)
            (stage / ".ready").write_text(checksum(LOCK), encoding="ascii")
            stage.rename(target)
    if pth.read_text(encoding="ascii") != config:
        new = pth.with_suffix(".part")
        new.write_text(config, encoding="ascii")
        new.replace(pth)


if __name__ == "__main__":
    main()

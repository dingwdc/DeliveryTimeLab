"""Check the demo environment without network access or a pip subprocess."""
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def main():
    spec = Path(__file__).resolve().parents[1] / "requirements-demo.txt"
    for line in spec.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, wanted = line.strip().split("==")
        try:
            if version(name) != wanted:
                return 1
        except PackageNotFoundError:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

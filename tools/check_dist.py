"""配布物が公開用ファイルだけを含み、ソースと一致していることを確認する。"""

from __future__ import annotations

import hashlib
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from muplay import __version__  # noqa: E402


def check_dist() -> None:
    base = f"muplay-{__version__}"
    wheel = ROOT / "dist" / f"{base}-py3-none-any.whl"
    sdist = ROOT / "dist" / f"{base}.tar.gz"
    if set(wheel.parent.iterdir()) != {wheel, sdist}:
        raise ValueError("dist 内の配布物が過不足なくそろっているか確認してください")
    package = ROOT / "src" / "muplay"
    files = {p.relative_to(ROOT / "src").as_posix() for p in package.rglob("*.py")}
    files |= {"muplay/py.typed", "muplay/fgo/data/fgo-data.json"}
    with zipfile.ZipFile(wheel) as z:
        names = set(z.namelist())
        actual = {p for p in names if not p.startswith(f"{base}.dist-info/")}
        if actual != files:
            raise ValueError(f"wheel の内容に差があります {actual ^ files}")
        for name in files:
            if z.read(name) != (ROOT / "src" / name).read_bytes():
                raise ValueError(f"wheel 内のファイルがソースと異なります {name}")
    source = {"src/" + p for p in files}
    source |= {p.relative_to(ROOT).as_posix() for p in (ROOT / "tests").glob("test_*.py")}
    source |= {
        ".gitignore", "LICENSE", "README.md", "CHANGELOG.md", "pyproject.toml", "PKG-INFO",
        "examples/fgo_farm.toml", "examples/fgo_santa.toml", "examples/manual_check.py", "tools/check_dist.py",
        "tools/js_out.json", "tools/parity_calc.py", "tools/parity_calc.js",
    }
    with tarfile.open(sdist) as t:
        names = set(t.getnames())
        expected = {f"{base}/{p}" for p in source}
        if names != expected or any(not m.isfile() for m in t):
            raise ValueError(f"sdist の内容に差があります {expected ^ names}")
    for artifact in (sdist, wheel):
        print(artifact.name, hashlib.sha256(artifact.read_bytes()).hexdigest())


if __name__ == "__main__":
    check_dist()

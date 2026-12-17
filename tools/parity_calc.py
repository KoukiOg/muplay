"""パーシティテスト Python 側。

``tools/parity_calc.js`` が書き出した ``tools/js_out.json``（JS の ``FGOCalc`` による期待値）を読み、
同じ入力辞書 ``S`` で ``src/muplay/fgo/calc.py`` の ``compute`` を呼んで比較する。

実行:
    python -X utf8 tools/parity_calc.py [ケース数]

比較対象: ``np{min,avg,max,base,card,oc}``, ``rows[*]{label,card,crit,b,flat,min,avg,max}``,
``total``, ``flags``, ``kill.np``, ``kill.chain``, ``npMulti``, ``atk``, ``autoAtk``, ``oc``,
``classAtk``, ``aff``, ``autoAff``, ``attr``, ``lv``, ``items[*]{key,grp,val,used,applicable,enabled,on}``。
float は絶対誤差 1e-9 以内、int / bool / str / None は完全一致。全一致で exit 0、不一致で exit 1。
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CALC = ROOT / "src" / "muplay" / "fgo" / "calc.py"
DATA = ROOT / "src" / "muplay" / "fgo" / "data" / "fgo-data.json"
JS_OUT = ROOT / "tools" / "js_out.json"
TOL = 1e-9


def load_calc() -> Any:
    """公開パッケージと同じ相対インポートで計算機を読む。"""
    sys.path.insert(0, str(ROOT / "src"))
    from muplay.fgo import calc

    return calc


def payload(R: dict | None) -> dict | None:
    """JS 側の ``payload()`` と同一形状に正規化する。"""
    if R is None:
        return None
    kill = R["kill"]
    np = R["np"]
    npMulti = R["npMulti"]
    return {
        "kill": None if kill is None else {"np": kill["np"], "chain": kill["chain"]},
        "npMulti": None
        if npMulti is None
        else {"n": npMulti["n"], "min": npMulti["min"], "avg": npMulti["avg"], "max": npMulti["max"]},
        "np": None
        if np is None
        else {
            "min": np["min"],
            "avg": np["avg"],
            "max": np["max"],
            "base": np["base"],
            "card": np["card"],
            "oc": np["oc"],
            "parts": [
                {
                    "mult": p["mult"],
                    "se": p["se"],
                    "seKind": p["seKind"],
                    "seAuto": p["seAuto"],
                    "max": p["max"],
                    "npMod": p["npMod"],
                }
                for p in np["parts"]
            ],
        },
        "rows": [
            {
                "label": r["label"],
                "card": r.get("card"),
                "crit": r.get("crit"),
                "b": r.get("b"),
                "flat": r.get("flat"),
                "min": r["min"],
                "avg": r["avg"],
                "max": r["max"],
            }
            for r in R["rows"]
        ],
        "total": R["total"],
        "flags": {
            "mighty": R["flags"]["mighty"],
            "bChain": R["flags"]["bChain"],
            "same": R["flags"]["same"],
            "firstB": R["flags"]["firstB"],
        },
        "atk": R["atk"],
        "autoAtk": R["autoAtk"],
        "oc": R["oc"],
        "classAtk": R["classAtk"],
        "aff": R["aff"],
        "autoAff": R["autoAff"],
        "attr": R["attr"],
        "lv": R["lv"],
        "Tbase": R["Tbase"],
        "Tnp": R["Tnp"],
        "items": [
            {
                "key": i["key"],
                "grp": i["grp"],
                "val": i.get("val"),
                "used": i.get("used"),
                "applicable": i.get("applicable"),
                "enabled": i.get("enabled"),
                "on": i.get("on"),
            }
            for i in R["items"]
        ],
    }


def diff(a: Any, b: Any, path: str, out: list[str]) -> None:
    """``a`` = JS 期待値, ``b`` = Python 実測。不一致を ``out`` に accumulate する。"""
    if isinstance(a, dict) and isinstance(b, dict):
        ka, kb = sorted(a.keys()), sorted(b.keys())
        if ka != kb:
            out.append(f"{path}: key set differs js={ka} py={kb}")
            return
        for k in ka:
            diff(a[k], b[k], f"{path}.{k}", out)
        return
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(f"{path}: length differs js={len(a)} py={len(b)}")
            return
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            diff(x, y, f"{path}[{i}]", out)
        return
    # bool は int と区別する（JS の true/false と 1/0 を同一視しない）
    if isinstance(a, bool) != isinstance(b, bool):
        out.append(f"{path}: bool/type mismatch js={a!r} py={b!r}")
        return
    if a is None or b is None:
        if a is not b:
            out.append(f"{path}: js={a!r} py={b!r}")
        return
    if isinstance(a, str) or isinstance(b, str):
        if a != b:
            out.append(f"{path}: js={a!r} py={b!r}")
        return
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if isinstance(a, int) and isinstance(b, int):
            if a != b:
                out.append(f"{path}: js={a} py={b}")
            return
        if not math.isnan(a) and not math.isnan(b):
            if not (abs(a - b) <= TOL):
                out.append(f"{path}: js={a!r} py={b!r} delta={a - b!r}")
        elif not (math.isnan(a) and math.isnan(b)):
            out.append(f"{path}: nan js={a!r} py={b!r}")
        return
    if a != b:
        out.append(f"{path}: js={a!r} py={b!r}")


def main() -> int:
    calc = load_calc()
    D = json.loads(DATA.read_text(encoding="utf-8"))
    if not JS_OUT.exists():
        print(f"{JS_OUT} が無い。先に node tools/parity_calc.js を実行してください", file=sys.stderr)
        return 2
    doc = json.loads(JS_OUT.read_text(encoding="utf-8"))
    cases: list[dict] = doc["cases"]
    if not cases or len(cases) != doc["n"]:
        raise ValueError("比較ケースが空か件数が一致しません")
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else len(cases)
    cases = cases[:limit]

    failures = 0
    checked = 0
    for c in cases:
        checked += 1
        try:
            R = calc.compute(D, c["S"])
        except Exception as exc:  # noqa: BLE001 - パーティ比較では例外も不一致として扱う
            print(f"[case {c['i']}] {c.get('label')} 例外: {type(exc).__name__}: {exc}")
            failures += 1
            continue
        py = payload(R)
        out: list[str] = []
        diff(c["out"], py, "out", out)
        if out:
            failures += 1
            print(f"[case {c['i']}] {c.get('label')} 不一致 {len(out)} 件")
            for line in out[:12]:
                print("  " + line)
            if len(out) > 12:
                print(f"  … 他 {len(out) - 12} 件")
    print(f"一致 {checked - failures}/{checked} ケース")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

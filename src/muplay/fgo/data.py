"""同梱データ ``data/fgo-data.json`` の読み込みと検索。

計算用データの出典と権利表記は README と LICENSE を参照。出典は Chaldea / Atlas Academy の JP データで、
``ver`` が更新時点（UTC、例 ``2026-12-17T09:01:17``）。

含まれるもの: サーヴァント 477 騎（``svt``）、魔術礼装 28（``mc``）、クラス 17 と職相性
（``cls`` / ``rel``）、天地人相性（``attr``）、成長曲線 23 種（``cur``）、クラス/グランド
スコア（``cs`` / ``gs``）。**敵データ・概念礼装・コマンドコードは含まれない**ため、敵は
設定ファイル（``muplay.config.EnemyConfig``）か画面認識で供給する。
"""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from typing import Any

__all__ = ["DATA_PATH", "class_names", "data_version", "find_servant", "index_by_id", "load_data"]

DATA_PATH = Path(__file__).with_name("data") / "fgo-data.json"

_CACHE: dict[str, dict[str, Any]] = {}


def load_data(path: str | Path | None = None) -> dict[str, Any]:
    """同梱データを読む。同一パスは 1 回だけデコードする。"""
    target = Path(path) if path is not None else DATA_PATH
    key = str(target)
    if key not in _CACHE:
        with target.open("rb") as fh:
            data = json.load(fh)
        if "svt" not in data:
            raise ValueError(f"{target} は fgo-data JSON ではありません（svt がありません）")
        _CACHE[key] = data
    return _CACHE[key]


def data_version(data: dict[str, Any] | None = None) -> str:
    """データ取得時点（``ver``）。"""
    return str((data or load_data()).get("ver", "unknown"))


def index_by_id(data: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """サーヴァント ID → サーヴァント辞書。"""
    return {int(s["i"]): s for s in data["svt"]}


def _norm(text: str) -> str:
    """名前検索用。NFKC 正規化＋空白と記号を落とした文字列。"""
    out = []
    for ch in unicodedata.normalize("NFKC", str(text)).lower():
        if ch.isspace():
            continue
        if unicodedata.category(ch).startswith("P"):
            continue
        out.append(ch)
    return "".join(out)


def find_servant(data: dict[str, Any], name: str) -> dict[str, Any] | None:
    """名前でサーヴァントを引く。完全一致 → かな読み/部分一致の順。"""
    target = _norm(name)
    if not target:
        return None
    exact: list[dict[str, Any]] = [s for s in data["svt"] if _norm(s.get("n", "")) == target]
    if exact:
        return exact[0]
    readings: list[dict[str, Any]] = [s for s in data["svt"] if _norm(s.get("ru", "")) == target]
    if readings:
        return readings[0]
    partial = [s for s in data["svt"] if target in _norm(s.get("n", "")) or target in _norm(s.get("ru", ""))]
    return partial[0] if len(partial) == 1 else None


def class_names(data: dict[str, Any]) -> dict[int, str]:
    """クラス ID → 名称（敵クラス指定の確認用）。"""
    return {int(k): str(v["n"]) for k, v in data["cls"].items()}

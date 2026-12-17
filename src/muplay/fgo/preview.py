"""初回実行時の「編成 × 各敵」予想最低火力表。

:func:`muplay.fgo.calc.compute` は元の HTML ツールの計算例と照合する（検証:
``tools/parity_calc.py``）。このモジュールは設定ファイルから入力状態 ``S`` を組み立てて、
敵ごとに呼び出し、最低値（乱数下限 0.9 + 固定ダメージ）を表にする。

**敵データは同梱 JSON に無い**ため、敵は設定ファイルの ``[[enemies]]`` で定義する。
"""

from __future__ import annotations

import json
import unicodedata
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import Config, EnemyConfig, FormationConfig
from ..errors import ConfigError
from ..logs import get_logger
from .calc import compute
from .data import find_servant, index_by_id, load_data

__all__ = [
    "PreviewRow",
    "build_state",
    "default_state",
    "describe_state",
    "format_preview",
    "preview_header",
    "preview_min_damage",
    "state_for_enemy",
]

_ATTRN = ["人", "天", "地", "星", "獣"]
_CARDN = {1: "Arts", 2: "Buster", 3: "Quick", 4: "Extra"}

#: HTML ツールの既定 chain（宝具 → Buster → Buster + Extra）。``[formation.chain]`` で変えられる。
DEFAULT_CHAIN: dict[str, Any] = {"cards": ["NP", "B", "B"], "crit": [False, False, False], "ex": True}
#: 攻撃枠の既定。プレイヤー側は何も解放していない状態を想定して保守寄りに置く。
DEFAULT_ATT: dict[str, Any] = {
    "lv": None,          # None → サーヴァントの上限 Lv を使う
    "fou": 0,
    "ce": 0,
    "npv": 0,
    "nplv": 1,
    "oc": 1,
    "append": False,
    "cs": False,
    "gs": False,
    "hp": 100,
    "se": None,
    "seN": 0,
    "atkOv": 0,
}


@dataclass(frozen=True)
class PreviewRow:
    """1 敵ぶんの結果。"""

    enemy_name: str
    count: int = 1
    chain_min: int = 0
    chain_avg: int = 0
    chain_max: int = 0
    np_min: int | None = None
    np_avg: int | None = None
    np_max: int | None = None
    np_multi: int | None = None
    first_min: int = 0
    kill_chain: float | None = None
    kill_np: float | None = None
    oc: int = 1


def default_state() -> dict[str, Any]:
    """入力の最小骨格（元 HTML の ``fresh()`` 相当。編成以外のデモ値は持たせない）。"""
    return {
        "slots": [
            {"id": None, "ver": [0, 0, 0], "used": [False, False, False], "lv": [10, 10, 10]} for _ in range(3)
        ],
        "atkSlot": 0,
        "att": dict(DEFAULT_ATT),
        "mc": {"id": 1, "lv": 10, "used": [False, False, False]},
        "enemy": {"cls": None, "attr": -1, "aff": "auto", "spdef": 0, "hp": 0, "n": 1},
        "extra": {"ev": 0, "atk": 0, "def": 0, "b": 0, "a": 0, "q": 0, "np": 0, "pow": 0, "crit": 0, "flat": 0, "spd": 0},
        "ov": {},
        "chain": deepcopy(DEFAULT_CHAIN),
    }


def _slot_ids(data: dict[str, Any], formation: FormationConfig) -> list[int]:
    by_id = index_by_id(data)
    ids: list[int] = []
    for name in formation.slots:
        if isinstance(name, int) and name in by_id:
            ids.append(int(name))
            continue
        servant = find_servant(data, str(name))
        if servant is None:
            raise ConfigError(f"編成のサーヴァントが見つかりません: {name}")
        ids.append(int(servant["i"]))
    if not ids:
        raise ConfigError("編成（formation.slots）が未定義です。火力プレビューには編成が必要です。")
    return ids


def build_state(data: dict[str, Any], formation: FormationConfig, *, state_file: str | Path | None = None) -> dict[str, Any]:
    """設定から FGOCalc の入力状態 ``S`` を作る。``state_file`` があればそれを優先する。"""
    if state_file is not None:
        path = Path(state_file)
        if not path.exists():
            # 任意の追加設定なので、無いなら [formation] にフォールバックする（設定の失敗で落ちない）
            get_logger("fgo.preview").warning("state_file が見つからないため [formation] を使います: %s", path)
        else:
            try:
                with path.open("rb") as fh:
                    loaded = json.load(fh)
            except (ValueError, OSError) as exc:
                raise ConfigError(f"状態ファイルを読み込めません: {path}") from exc
            if not isinstance(loaded, dict) or "slots" not in loaded:
                raise ConfigError(f"{path} は FGOCalc の状態 JSON ではありません（slots がありません）")
            base = default_state()
            for key, value in loaded.items():
                if key in {"att", "mc", "enemy", "extra", "chain", "ov"}:
                    if not isinstance(value, dict):
                        raise ConfigError(f"状態ファイルの {key} はオブジェクトで指定してください")
                    base[key].update(value)
                else:
                    base[key] = value
            slots = base["slots"]
            if not isinstance(slots, list) or len(slots) != 3 or not all(isinstance(slot, dict) for slot in slots):
                raise ConfigError("状態ファイルの slots には 3 枠を指定してください")
            return base

    state = default_state()
    ids = _slot_ids(data, formation)
    for i, slot_id in enumerate(ids[:3]):
        state["slots"][i] = {
            "id": slot_id,
            "ver": [0, 0, 0],
            "used": list(formation.skills_used[i]) if i < len(formation.skills_used) else [False, False, False],
            "lv": list(formation.skill_levels[i]) if i < len(formation.skill_levels) else [10, 10, 10],
        }
    for i in range(len(ids), 3):
        state["slots"][i] = {"id": None, "ver": [0, 0, 0], "used": [False, False, False], "lv": [10, 10, 10]}
    state["atkSlot"] = formation.atk_slot
    state["mc"]["id"] = formation.master_craft
    state["att"].update(formation.attack)
    state["chain"].update(formation.chain)
    state["extra"].update({k: float(v) for k, v in formation.extra.items()})
    return state


def state_for_enemy(state: dict[str, Any], enemy: EnemyConfig) -> dict[str, Any]:
    """同じ編成に敵情報だけ差し替えた状態を返す（浅い複製）。"""
    copied = dict(state)
    copied["enemy"] = {
        "cls": enemy.cls,
        "attr": -1 if enemy.attr is None else enemy.attr,
        "aff": enemy.aff,
        "spdef": enemy.spdef,
        "hp": enemy.hp,
        "n": enemy.count,
    }
    return copied


def _total_min(result: dict[str, Any]) -> int:
    return int((result.get("total") or {}).get("min", 0))


def _resolve(base_dir: Path | None, value: str | Path) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ((base_dir or Path.cwd()) / path)


def describe_state(data: dict[str, Any], state: dict[str, Any]) -> str:
    """表の頭に添える一行（どの編成・chain・OC で計算したかを残す）。"""
    by_id = index_by_id(data)
    parts: list[str] = []
    for i, slot in enumerate(state.get("slots") or []):
        sid = slot.get("id")
        servant = by_id.get(int(sid)) if sid is not None else None
        if servant is None:
            continue
        mark = "←攻撃枠" if i == state.get("atkSlot") else ""
        parts.append(f"{i + 1}番目 {servant['n']}{mark}")
    chain = "/".join(str(c) for c in (state.get("chain") or {}).get("cards", []))
    att = state.get("att") or {}
    return "編成: " + " / ".join(parts) + f" ｜ chain {chain} ｜ OC {att.get('oc', 1)}"


def preview_min_damage(config: Config, enemies: tuple[EnemyConfig, ...] | None = None) -> list[PreviewRow]:
    """編成 × 各敵で計算する。敵が未定義なら ``ConfigError``。"""
    data = load_data()
    if config.formation is None and not config.damage_preview.state_file:
        raise ConfigError("設定に [formation] または state_file が必要です。")
    targets = tuple(config.enemies) if enemies is None else tuple(enemies)
    if not targets:
        raise ConfigError("[[enemies]] が無いため火力プレビューを出せません。敵を 1 体以上定義してください。")

    state_file = config.damage_preview.state_file
    state = build_state(data, config.formation or FormationConfig(), state_file=_resolve(config.base_dir, state_file) if state_file else None)
    rows: list[PreviewRow] = []
    for enemy in targets:
        result = compute(data, state_for_enemy(state, enemy))
        if result is None:
            raise ConfigError(f"攻撃枠（atk_slot={state['atkSlot']}）のサーヴァントが未定義です。")
        np = result.get("np") or {}
        first = result["rows"][0] if result["rows"] else {"min": 0}
        kill = result.get("kill") or {}
        multi = result.get("npMulti") or {}
        rows.append(
            PreviewRow(
                enemy_name=enemy.name,
                count=enemy.count,
                chain_min=_total_min(result),
                chain_avg=int((result.get("total") or {}).get("avg", 0)),
                chain_max=int((result.get("total") or {}).get("max", 0)),
                np_min=None if not np else int(np.get("min", 0)),
                np_avg=None if not np else int(np.get("avg", 0)),
                np_max=None if not np else int(np.get("max", 0)),
                np_multi=int(multi.get("min") or 0) if multi else None,
                first_min=int(first.get("min", 0)),
                kill_chain=kill.get("chain"),
                kill_np=kill.get("np"),
                oc=int(result.get("oc", 1)),
            )
        )
    return rows


def preview_header(config: Config) -> str:
    """表の頭に添える説明行（設定ファイル・編成・状態ファイル）。

    どの条件で計算したかがログに残るようにする。編成を組み立てられない場合は
    設定行だけ返す（本体の計算側で同じエラーを詳しく出すため、ここでは黙る）。
    """
    parts: list[str] = []
    if config.path is not None:
        parts.append(f"設定: {config.path}")
    if config.formation is not None or config.damage_preview.state_file:
        try:
            data = load_data()
            state_file = config.damage_preview.state_file
            state = build_state(
                data,
                config.formation or FormationConfig(),
                state_file=_resolve(config.base_dir, state_file) if state_file else None,
            )
            parts.append(describe_state(data, state))
        except (ConfigError, KeyError, OSError, TypeError, ValueError):
            pass
    if config.damage_preview.state_file is not None:
        parts.append(f"状態: {_resolve(config.base_dir, config.damage_preview.state_file)}")
    return "\n".join(parts)


def _fmt(value: int | None) -> str:
    return "-" if value is None else f"{value:,}"


def _pct(value: float | None) -> str:
    if value is None:
        return "-"
    if value >= 1:
        return "100%"
    if value <= 0:
        return "0%"
    return f"{value * 100:.1f}%"


def _cells(text: str) -> int:
    """表示桁数（日本語は 2 桁扱い）。"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("F", "W") else 1 for ch in text)


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _cells(text))


def format_preview(rows: list[PreviewRow], *, header: str | None = None) -> str:
    """表として出力する（コンソール・ログで読める幅に収める）。"""
    lines: list[str] = []
    if header:
        lines.append(header)
    lines.append(_pad("敵名", 34) + " 宝具最低   宝具平均  1枚目最低  全体最低   撃破率")
    for row in rows:
        multi = "" if row.np_multi is None else f"  ({row.count}体合計 {row.np_multi:,})"
        lines.append(
            _pad(row.enemy_name[:30], 34)
            + f" {_fmt(row.np_min):>9} {_fmt(row.np_avg):>9} {_fmt(row.first_min):>9} {_fmt(row.chain_min):>9}"
            + f" {_pct(row.kill_chain):>7}{multi}"
        )
    return "\n".join(lines)

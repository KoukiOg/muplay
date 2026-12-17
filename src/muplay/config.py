"""設定ファイル（TOML）の読み込み。

``[device]`` / ``[loop]`` / ``[damage_preview]`` / ``[[enemies]]`` / ``[formation]`` を読む。
すべて省略可能で、既定値は「MuMu 自動検出＋火力プレビュー ON（初回のみ）」になる。
"""

from __future__ import annotations

import codecs
import math
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import ConfigError

__all__ = [
    "Config",
    "DamagePreviewConfig",
    "DeviceConfig",
    "EnemyConfig",
    "FormationConfig",
    "LoopConfig",
    "default_config",
    "load_config",
]


@dataclass(frozen=True)
class DeviceConfig:
    serial: str | None = None  # 省略時は MuMu 自動検出
    adb: str | None = None
    connect_timeout: float = 30.0
    adb_timeout: float = 20.0


@dataclass(frozen=True)
class LoopConfig:
    laps: int | None = None
    quest_timeout: float | None = None
    unknown_limit: int = 50
    sleep_jitter: float = 0.1
    coord_jitter: int = 0
    dump_unknown: bool = True
    unknown_dir: str = "calib"
    unknown_interval: float = 10.0
    stop_app_on_exit: bool = True
    #: ``Device.run`` でステップが失敗したときに周回を中断するか（既定 True）
    stop_on_fail: bool = True


@dataclass(frozen=True)
class DamagePreviewConfig:
    """初回実行時の「敵ごとの予想最低火力」。"""

    enabled: bool = True
    #: True のあいだは 1 度だけ出力する（完了を marker に記録する）
    first_run_only: bool = True
    marker: str = ".muplay/preview-done.json"
    #: 編成状態のファイル（无ければ examples の形を期待する）
    state_file: str | None = None


@dataclass(frozen=True)
class EnemyConfig:
    name: str
    cls: int | None = None
    attr: int | None = None  # 0=人 1=天 2=地 3=星 4=獣
    aff: float | str = "auto"
    hp: float = 0.0
    spdef: float = 0.0
    count: int = 1


@dataclass(frozen=True)
class FormationConfig:
    """FGOCalc の入力状態 ``S`` のうち、設定ファイルで固定する部分。"""

    slots: list[str] = field(default_factory=list)  # サーヴァント名（最大3枠）
    atk_slot: int = 2
    skill_levels: list[list[int]] = field(default_factory=list)
    skills_used: list[list[bool]] = field(default_factory=list)
    master_craft: int = 1
    #: FGOCalc の `att` にそのままマージする（lv / fou / oc / nplv / append / cs / gs / atkOv など）
    attack: dict[str, Any] = field(default_factory=dict)
    #: FGOCalc の `chain` にそのままマージする（cards / crit / ex）。既定は HTML ツールと同じ
    chain: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, float] = field(default_factory=dict)
    enemy_overrides: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Config:
    path: Path | None = None
    base_dir: Path | None = None
    device: DeviceConfig = field(default_factory=DeviceConfig)
    loop: LoopConfig = field(default_factory=LoopConfig)
    damage_preview: DamagePreviewConfig = field(default_factory=DamagePreviewConfig)
    enemies: tuple[EnemyConfig, ...] = ()
    formation: FormationConfig | None = None


def _table(data: dict[str, Any], key: str) -> dict[str, Any]:
    value = data.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"[{key}] はテーブルである必要があります（{type(value).__name__}）")
    return value


def _str_or_none(table: dict[str, Any], key: str, path: str) -> str | None:
    value = table.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{path}: {key} は文字列で指定してください")
    return value.strip()


def _num(table: dict[str, Any], key: str, default: float) -> float:
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{key} は数値で指定してください")
    result = float(value)
    if not math.isfinite(result):
        raise ConfigError(f"{key} は有限の数値で指定してください")
    return result


def _int(table: dict[str, Any], key: str, default: int | None) -> int | None:
    value = table.get(key, default)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{key} は整数で指定してください")
    return int(value)


def _bool(table: dict[str, Any], key: str, default: bool) -> bool:
    value = table.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"{key} は true / false で指定してください")
    return value


def _device(table: dict[str, Any]) -> DeviceConfig:
    return DeviceConfig(
        serial=_str_or_none(table, "serial", "device"),
        adb=_str_or_none(table, "adb", "device"),
        connect_timeout=_num(table, "connect_timeout", 30.0),
        adb_timeout=_num(table, "adb_timeout", 20.0),
    )


def _loop(table: dict[str, Any]) -> LoopConfig:
    return LoopConfig(
        laps=_int(table, "laps", None),
        quest_timeout=None if table.get("quest_timeout") is None else _num(table, "quest_timeout", 900.0),
        unknown_limit=_int(table, "unknown_limit", 50) or 50,
        sleep_jitter=_num(table, "sleep_jitter", 0.1),
        coord_jitter=_int(table, "coord_jitter", 0) or 0,
        dump_unknown=_bool(table, "dump_unknown", True),
        unknown_dir=_str_or_none(table, "unknown_dir", "loop") or "calib",
        unknown_interval=_num(table, "unknown_interval", 10.0),
        stop_app_on_exit=_bool(table, "stop_app_on_exit", True),
        stop_on_fail=_bool(table, "stop_on_fail", True),
    )


def _preview(table: dict[str, Any]) -> DamagePreviewConfig:
    return DamagePreviewConfig(
        enabled=_bool(table, "enabled", True),
        first_run_only=_bool(table, "first_run_only", True),
        marker=_str_or_none(table, "marker", "damage_preview") or ".muplay/preview-done.json",
        state_file=_str_or_none(table, "state_file", "damage_preview"),
    )


def parse_affinity(value: Any) -> float:
    """相性の手動倍率を有限な数値として読む。"""
    message = 'aff は "auto" または有限の数値で指定してください'
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ConfigError(message)
    try:
        if isinstance(value, str):
            value = value.strip()
            if re.fullmatch(r"0(?:[xX][0-9a-fA-F]+|[bB][01]+|[oO][0-7]+)", value):
                value = int(value, 0)
            elif not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value):
                raise ConfigError(message)
        result = float(value)
    except (OverflowError, ValueError) as exc:
        raise ConfigError(message) from exc
    if not math.isfinite(result):
        raise ConfigError(message)
    return result


def _enemy(table: dict[str, Any], index: int) -> EnemyConfig:
    name = table.get("name") or f"enemy{index + 1}"
    cls = table.get("cls")
    if cls is not None and (isinstance(cls, bool) or not isinstance(cls, int)):
        raise ConfigError(f"enemies[{index}].cls はクラス ID の整数で指定してください")
    attr = table.get("attr")
    if attr is not None and (isinstance(attr, bool) or not isinstance(attr, int) or not -1 <= attr <= 4):
        raise ConfigError(f"enemies[{index}].attr は -1（指定なし）..4（人/天/地/星/獣）で指定してください")
    aff = table.get("aff", "auto")
    if aff != "auto":
        aff = parse_affinity(aff)
    count = table.get("count", 1)
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 6:
        raise ConfigError(f"enemies[{index}].count は 1..6 です")
    return EnemyConfig(
        name=str(name),
        cls=cls,
        attr=attr,
        aff=aff,
        hp=_num(table, "hp", 0.0),
        spdef=_num(table, "spdef", 0.0),
        count=count,
    )


def _formation(table: dict[str, Any]) -> FormationConfig:
    slots = table.get("slots", [])
    if not isinstance(slots, list) or len(slots) > 3:
        raise ConfigError("formation.slots は 1〜3 件の文字列リストです")
    atk_slot = table.get("atk_slot", 2)
    if isinstance(atk_slot, bool) or not isinstance(atk_slot, int) or not 0 <= atk_slot <= 2:
        raise ConfigError("formation.atk_slot は 0..2 です")
    return FormationConfig(
        slots=[str(s) for s in slots],
        atk_slot=atk_slot,
        skill_levels=list(table.get("skill_levels", [])),
        skills_used=list(table.get("skills_used", [])),
        master_craft=int(table.get("craft", 1)),
        attack=_table(table, "attack"),
        chain=_table(table, "chain"),
        extra={str(k): float(v) for k, v in _table(table, "extra").items()},
        enemy_overrides=_table(table, "enemy"),
    )


def load_config(path: str | Path) -> Config:
    """TOML を読む。ファイルが無ければ既定値（プレビュー ON / MuMu 自動検出）。"""
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"設定ファイルがありません: {p}")
    with p.open("rb") as fh:
        raw = fh.read()
    # Windows のエディタが BOM を付けることがあるため落としてから読む
    if raw.startswith(codecs.BOM_UTF8):
        raw = raw[len(codecs.BOM_UTF8) :]
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"{p} が TOML として読めません: {exc}") from exc
    targets = data.get("enemies", [])
    if not isinstance(targets, list) or not all(isinstance(t, dict) for t in targets):
        raise ConfigError("敵は [[enemies]] で指定してください")
    return Config(
        path=p,
        base_dir=p.parent,
        device=_device(_table(data, "device")),
        loop=_loop(_table(data, "loop")),
        damage_preview=_preview(_table(data, "damage_preview")),
        enemies=tuple(_enemy(t, i) for i, t in enumerate(targets)),
        formation=_formation(_table(data, "formation")) if "formation" in data else None,
    )


def default_config() -> Config:
    return Config()

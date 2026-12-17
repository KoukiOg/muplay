"""エミュレータ（MuMuPlayer 優先）と adb 実行ファイルの自動検出。

MuMu の接続情報は ``MuMuManager.exe info -v all`` が確実（adb 起動待ちを自前ループで
回さないため）。出力は JSON で、``adb_host_ip`` / ``adb_port`` / ``is_android_started``
を含む。ポートは ``16384 + 32 * index`` の規則性を持つので、起動前でも推定できる。
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import AdbNotFoundError

__all__ = [
    "MUMU_PORT_BASE",
    "MUMU_PORT_STRIDE",
    "EmulatorTarget",
    "default_target",
    "find_adb",
    "mumu_manager",
    "mumu_targets",
    "parse_mumu_info",
]

#: MuMu の adb ポート = 基準値 + 32 × index
MUMU_PORT_BASE = 16384
MUMU_PORT_STRIDE = 32

#: MuMuManager.exe / adb.exe が同梱される場所（nx_main）
_MUMU_ROOTS = (
    Path(r"C:\Program Files\Netease\MuMuPlayer"),
    Path(r"C:\Program Files (x86)\Netease\MuMuPlayer"),
    Path(r"D:\Program Files\Netease\MuMuPlayer"),
)
_NOX_ADB = Path(r"C:\Program Files (x86)\NoxPlayer\bin64\nox_adb.exe")
_BLUESTACKS_ADB = Path(r"C:\Program Files\BlueStacks_nxt\HD-Adb.exe")
_LDPLAYER_ADB = Path(r"C:\Program Files\ldplayer9box\adb.exe")

_HOST_KEYS = ("adb_host_ip", "adb_host", "host", "ip")
_PORT_KEYS = ("adb_port", "port")
_INDEX_KEYS = ("index", "vm_index", "vm_idx")
_NAME_KEYS = ("name", "display_name", "vm_name")
_STARTED_KEYS = ("is_android_started", "android_started", "started")


@dataclass(frozen=True)
class EmulatorTarget:
    """adb に渡せるシリアルと、その接続情報。"""

    serial: str
    name: str = ""
    adb: Path | None = None
    index: int | None = None
    started: bool | None = None
    source: str = "manual"

    @property
    def connectable(self) -> bool:
        return self.started is not False


def _exe_in(root: Path, name: str) -> Path | None:
    for candidate in (root / "nx_main" / name, root / name):
        if candidate.is_file():
            return candidate
    return None


def mumu_manager() -> Path | None:
    """MuMuManager.exe の位置（無ければ None）。"""
    for root in _MUMU_ROOTS:
        found = _exe_in(root, "MuMuManager.exe")
        if found is not None:
            return found
    return None


def find_adb() -> Path:
    """使うべき adb 実行ファイル。PATH → MuMu 同梱 → 既知のエミュレータ同梱の順。"""
    on_path = shutil.which("adb")
    if on_path:
        return Path(on_path)
    for root in _MUMU_ROOTS:
        found = _exe_in(root, "adb.exe")
        if found is not None:
            return found
    for known in (_NOX_ADB, _BLUESTACKS_ADB, _LDPLAYER_ADB):
        if known.is_file():
            return known
    raise AdbNotFoundError("adb.exe が見つかりません。device.adb で明示してください。")


def _first(mapping: dict[str, Any], keys: tuple[str, ...]) -> object | None:
    for key in keys:
        value: object = mapping.get(key)
        if value is not None and value != "":
            return value
    return None


def _as_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def parse_mumu_info(text: str) -> list[EmulatorTarget]:
    """``MuMuManager.exe info -v all`` の出力を EmulatorTarget に変換する。

    JSON が list / dict のどちらの形でも、また複数行に杂念テキストが混ざっても許容する。
    """
    text = text.strip()
    start = text.find("{")
    bracket = text.find("[")
    if start < 0 and bracket < 0:
        return []
    cut = min(x for x in (start, bracket) if x >= 0)
    payload = text[cut:]
    end = max(payload.rfind("}"), payload.rfind("]"))
    if end < 0:
        return []
    try:
        raw = json.loads(payload[: end + 1])
    except json.JSONDecodeError:
        return []

    entries: list[dict[str, Any]] = []
    if isinstance(raw, list):
        entries = [x for x in raw if isinstance(x, dict)]
    elif isinstance(raw, dict):
        for value in raw.values():
            if isinstance(value, dict):
                entries.append(value)
        if any(_first(x, _PORT_KEYS) is not None for x in entries):
            pass
        elif isinstance(raw.get("data"), dict):
            entries.append(raw["data"])

    out: list[EmulatorTarget] = []
    for entry in entries:
        index = _as_int(_first(entry, _INDEX_KEYS))
        host = _first(entry, _HOST_KEYS)
        port = _as_int(_first(entry, _PORT_KEYS))
        started = _first(entry, _STARTED_KEYS)
        name = _first(entry, _NAME_KEYS)
        if port is None:
            if index is None:
                continue
            port = MUMU_PORT_BASE + MUMU_PORT_STRIDE * index
        if host is None:
            host = "127.0.0.1"
        out.append(
            EmulatorTarget(
                serial=f"{host}:{port}",
                name=str(name) if name else f"MuMu#{index if index is not None else 0}",
                index=index,
                started=started if isinstance(started, bool) else True,
                source="mumumanager",
            )
        )
    return out


def mumu_targets(timeout: float = 20.0) -> list[EmulatorTarget]:
    """起動中の MuMu インスタンス一覧。MuMuManager が無い／応答しない場合は []。"""
    manager = mumu_manager()
    if manager is None:
        return []
    try:
        done = subprocess.run(
            [str(manager), "info", "-v", "all"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    targets = parse_mumu_info(done.stdout or "")
    adb = _exe_in(manager.parent, "adb.exe") or _exe_in(manager.parent.parent, "adb.exe")
    return [
        EmulatorTarget(
            serial=t.serial,
            name=t.name,
            adb=adb,
            index=t.index,
            started=t.started,
            source=t.source,
        )
        for t in targets
    ]


def default_target(prefer: str | None = None, timeout: float = 20.0) -> EmulatorTarget:
    """設定でシリアルが指定されていない場合の接続先。MuMu を優先する。"""
    if prefer:
        return EmulatorTarget(serial=prefer, name=prefer, adb=find_adb(), source="config")
    for target in mumu_targets(timeout=timeout):
        if target.connectable:
            if target.adb is None:
                target = EmulatorTarget(**{**target.__dict__, "adb": find_adb()})
            return target
    return EmulatorTarget(serial="", name="", adb=find_adb(), started=False, source="none")

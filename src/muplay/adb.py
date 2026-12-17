"""adb の低レイヤー。戻り値とタイムアウトを検証する。

既存ライブラリは ``subprocess.call`` の戻り値を捨ててタイムアウトも無かったため、
adb がハングするとスクリプトが永久停止した。ここでは全呼び出しにタイムアウトと
終了コード検証を入れ、失敗は ``AdbError`` / ``AdbTimeoutError`` に変換する。
"""

from __future__ import annotations

import re
import shlex
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .emulators import EmulatorTarget, find_adb
from .errors import AdbError, AdbTimeoutError, DeviceNotFoundError
from .logs import get_logger

__all__ = ["ADBKEYBOARD", "Adb", "DeviceInfo"]

log = get_logger("adb")

#: テキスト入力に使う IME（未導入なら ``input text`` にフォールバックする）
ADBKEYBOARD = "com.android.adbkeyboard/.AdbIME"
ADBKEYBOARD_PACKAGE = "com.android.adbkeyboard"

#: ``wm size`` の 1 行から寸法を取り出す（"1080x1920" / "1080 x 1920" 両対応）
_SIZE_RE = re.compile(r"(\d+)\s*x\s*(\d+)")


@dataclass(frozen=True)
class DeviceInfo:
    serial: str
    state: str  # device | unauthorized | offline | …


class Adb:
    """1 つの adb サーバ／デバイスに対する薄いラッパ。"""

    def __init__(
        self,
        serial: str | None = None,
        *,
        adb: str | Path | None = None,
        timeout: float = 20.0,
        target: EmulatorTarget | None = None,
    ) -> None:
        self._adb = str(adb) if adb is not None else str(target.adb if target and target.adb else find_adb())
        self.serial = serial or (target.serial if target else "")
        self.timeout = float(timeout)

    @property
    def path(self) -> str:
        """使っている adb 実行ファイルのパス（診断表示用）。"""
        return self._adb

    # ---------- 基盤 ----------
    def _exec(self, args: list[str], *, timeout: float | None = None, check: bool = True) -> bytes:
        """adb を 1 回実行し、stdout を bytes で返す。失敗は ``AdbError`` / ``AdbTimeoutError``。"""
        try:
            done = subprocess.run(
                [self._adb, *(["-s", self.serial] if self.serial else []), *args],
                capture_output=True,
                timeout=self.timeout if timeout is None else timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise AdbTimeoutError(
                f"adb {' '.join(args)} がタイムアウト",
                argv=args,
                stderr=str(exc.stderr or ""),
            ) from exc
        except OSError as exc:
            raise AdbError(f"adb が実行できません: {exc}", argv=args) from exc
        if check and done.returncode != 0:
            raise AdbError(
                f"adb {' '.join(args)} が失敗 (exit {done.returncode})",
                argv=args,
                code=done.returncode,
                stderr=(done.stderr or b"").decode("utf-8", "replace"),
            )
        return bytes(done.stdout or b"")

    def _run(self, args: list[str], *, timeout: float | None = None, check: bool = True) -> str:
        """テキストとして読む（改行・非 UTF-8 は ``replace`` で生き残る）。"""
        return self._exec(args, timeout=timeout, check=check).decode("utf-8", "replace")

    def _run_binary(self, args: list[str], *, timeout: float | None = None, check: bool = True) -> bytes:
        """PNG などバイト列をそのまま読む。"""
        return self._exec(args, timeout=timeout, check=check)

    # ---------- デバイス ----------
    def devices(self) -> list[DeviceInfo]:
        """``adb devices`` を読む。daemon 起動メッセージは無視し、unauthorized/offline も返す。"""
        out = self._run(["devices"], check=False)
        result: list[DeviceInfo] = []
        for line in out.splitlines():
            line = line.strip()
            if not line or line.startswith(("List of devices", "*")):
                continue
            parts = line.split()
            if len(parts) == 2:
                result.append(DeviceInfo(serial=parts[0], state=parts[1]))
        return result

    def connect(self, serial: str | None = None, *, timeout: float | None = None) -> str:
        """``adb connect``（MuMu の ``127.0.0.1:16448`` 等）。戻り値文字列をそのまま返す。"""
        target = serial or self.serial
        if not target:
            raise DeviceNotFoundError("接続先が指定されていません")
        return self._run(["connect", target], timeout=timeout, check=False).strip()

    def disconnect(self, serial: str | None = None) -> str:
        return self._run(["disconnect", serial or self.serial], check=False).strip()

    def wait_for_device(self, timeout: float = 60.0, *, interval: float = 1.0) -> None:
        """デバイスが ``device`` 状態になるまで待つ（エミュレータ起動中に即落ちしないため）。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if any(d.serial == self.serial and d.state == "device" for d in self.devices()):
                return
            time.sleep(interval)
        raise DeviceNotFoundError(f"{self.serial} が {timeout}s 経っても device 状態になりません")

    # ---------- 情報 ----------
    def shell(self, command: str, *, timeout: float | None = None) -> str:
        return self._run(["shell", command], timeout=timeout)

    def rotation(self) -> int:
        """画面回転（0=縦 / 1=横 / 2=縦逆 / 3=横逆）。読めなければ 0。

        MuMu は FGO 用に横画面へ回転させるが ``wm size`` は物理（縦）寸法を返すため、
        スクショとタップ座標を突き合わせるには回転情報が必須になる。
        新しい Android は ``dumpsys display`` の ``mCurrentOrientation``、
        古いものは ``dumpsys window`` の ``mRotation`` にしか出ないため両方見る。
        """
        for command, field in (("dumpsys display", "mCurrentOrientation"), ("dumpsys window", "mRotation")):
            try:
                output = self.shell(command)
            except AdbError:
                continue
            pattern = rf"\b{field}\s*=\s*([0-3]|ROTATION_(?:0|90|180|270))(?=$|[\s,}}])"
            match = re.search(pattern, output, re.IGNORECASE)
            if match:
                token = match.group(1)
                return int(token) if token.isdigit() else int(token.split("_")[1]) // 90
        return 0

    def screen_size(self) -> tuple[int, int]:
        """``wm size`` から (width, height)。回転していれば上下を入れ替える。

        MuMu などは ``Physical size`` と ``Override size`` の両方を返すため、
        スクリーンショットの実際の寸法である Override を優先する（1 行ずつ見て、
        2 行の数字を連結しない）。``mRotation`` が 1 / 3 のときは ``wm size`` が
        物理（縦）寸法なので、スクショの実寸に合わせて入れ替える。
        """
        out = self.shell("wm size")
        override = physical = fallback = ""
        for line in out.splitlines():
            lowered = line.lower()
            if "override" in lowered:
                override = line
            elif "physical" in lowered:
                physical = line
            elif not fallback:
                fallback = line
        for line in (override, physical, fallback, out):
            match = _SIZE_RE.search(line)
            if match:
                w, h = int(match.group(1)), int(match.group(2))
                return (h, w) if self.rotation() in (1, 3) else (w, h)
        raise AdbError(f"wm size が読めません: {out!r}")

    def screencap(self) -> bytes:
        """PNG をそのまま bytes で返す（ファイルを経由しない高速経路）。"""
        return self._run_binary(["exec-out", "screencap", "-p"])

    _POWER = re.compile(
        r"\b(?:mWakefulness\s*=\s*(awake|asleep|dozing)"
        r"|mWakeState\s*=\s*(on|off)|mScreenOn\s*=\s*(true|false)"
        r"|Display\s+Power(?:\s+State\s*:|\s*:\s*state\s*=)\s*(on|off))\b",
        re.IGNORECASE,
    )

    def power_state(self) -> bool:
        """点灯を確認する。消灯情報を優先し、未知の書式は False。通信失敗は AdbError。"""
        states = {value.lower() for match in self._POWER.finditer(self.shell("dumpsys power"))
                  for value in match.groups() if value}
        if states & {"asleep", "dozing", "off", "false"}:
            return False
        return bool(states & {"awake", "on", "true"})

    def current_activity(self) -> str:
        """前面の Activity を ``package/activity`` で返す（アプリ落ち・移行の検知）。

        新しめの Android は ``dumpsys activity activities`` の ``ResumedActivity``、
        古いもの/一部エミュレータは ``dumpsys window windows`` の ``mCurrentFocus`` にしか
        出ないため、両方を見る。読めなければ AdbError。
        """
        for command, marker in (
            ("dumpsys activity activities", "ResumedActivity"),
            ("dumpsys window windows", "mCurrentFocus"),
            ("dumpsys window", "mCurrentFocus"),
        ):
            out = self.shell(command)
            for line in out.splitlines():
                if marker not in line:
                    continue
                tail = line.split(marker, 1)[1]
                for token in tail.replace(",", " ").split():
                    if "/" in token and not token.startswith("{"):
                        return token.strip("}").strip(")")
        raise AdbError("前面の Activity が読めませんでした（dumpsys の形式が変わった可能性）")

    # ---------- 操作 ----------
    def tap(self, x: int, y: int) -> None:
        self.shell(f"input tap {int(x)} {int(y)}")

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 200) -> None:
        self.shell(f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(duration_ms)}")

    def keyevent(self, code: int | str) -> None:
        """キーコード数値直書きを防ぐ（``KEYCODE_HOME`` 等の文字も受け付ける）。"""
        self.shell(f"input keyevent {shlex.quote(str(code))}")

    def ime_list(self) -> list[str]:
        """インストール済み IME のコンポーネント名（``ime list -s``）。"""
        return [line.strip() for line in self._run(["shell", "ime", "list", "-s"], check=False).split() if "/" in line]

    def has_adbkeyboard(self) -> bool:
        """ADBkeyboard（``com.android.adbkeyboard``）が入っているか。"""
        return any(line.startswith(ADBKEYBOARD_PACKAGE) for line in self.ime_list())

    def input_text(self, text: str, *, adbkeyboard: bool | None = None) -> None:
        """テキスト入力。``input text`` は空白・日本語・特殊文字で壊れるため、

        ADBkeyboard があればそれ（broadcast で素の文字列を送る）を、無ければ
        空白を ``%s`` に escapes した ``input text`` にフォールバックする。
        後者の場合、日本語は化けるので警告ログを出す。
        """
        if not text:
            return
        use = self.has_adbkeyboard() if adbkeyboard is None else bool(adbkeyboard)
        if use:
            self.shell(f"ime enable {ADBKEYBOARD}")
            self.shell(f"ime set {ADBKEYBOARD}")
            self._run(["shell", "am", "broadcast", "-a", "ADB_INPUT_TEXT", "--es", "msg", shlex.quote(text)])
            return
        if any(ord(ch) > 127 for ch in text) or " " in text:
            log.warning("input text を使います。日本語は正しく入力できない可能性があります")
        escaped = text.replace(" ", "%s")
        self.shell(f"input text {shlex.quote(escaped)}")

    def drag(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 400) -> None:
        """長押しを伴う移動。Android の ``input`` には drag が無いので長めの swipe で代用する。"""
        self.swipe(x1, y1, x2, y2, duration_ms)

    def pinch(self, center: tuple[int, int], distance0: int, distance1: int, duration_ms: int = 300) -> None:
        """2 指ジェスチャの近似。``distance0`` → ``distance1`` が指の中心からの距離。

        adb の ``input`` はマルチタッチ非対応なので、左右 2 本指の swipe を順に送る
        （``distance1 > distance0`` で拡大方向）。アプリ側が 2 本の連続入力を 1 ジスチャに
        まとめないことがある点は割り切りとして明記しておく。
        """
        cx, cy = int(center[0]), int(center[1])
        d0, d1 = int(distance0), int(distance1)
        self.swipe(cx - d0, cy, cx - d1, cy, duration_ms)
        self.swipe(cx + d0, cy, cx + d1, cy, duration_ms)

    # ---------- アプリ ----------
    def start(self, component: str) -> None:
        self.shell(f"am start -n {shlex.quote(component)}")

    def stop(self, package: str) -> None:
        self.shell(f"am force-stop {shlex.quote(package)}")

    def clear(self, package: str) -> None:
        self.shell(f"pm clear {shlex.quote(package)}")

    def list_packages(self) -> list[str]:
        return [line.partition(":")[2].strip() for line in self.shell("pm list packages").splitlines() if line.startswith("package:")]

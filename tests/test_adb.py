"""``muplay.adb`` のモック単体テスト（実機・実 adb は不要）。

``subprocess.run`` をスタブに置き換え、argv の組み立て・戻り値パース・
タイムアウトと終了コードの例外変換だけを検証する。
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from muplay.adb import ADBKEYBOARD, Adb, DeviceInfo  # noqa: E402
from muplay.emulators import EmulatorTarget  # noqa: E402
from muplay.errors import AdbError, AdbNotFoundError, AdbTimeoutError, DeviceNotFoundError  # noqa: E402

ADB = r"C:\fake\adb.exe"
SERIAL = "127.0.0.1:16448"


@dataclass
class Reply:
    stdout: bytes = b""
    returncode: int = 0
    stderr: bytes = b""


def _key(argv: list[str]) -> str:
    """adb 実行ファイルと ``-s <serial`` を除いた、実コマンドの文字列。"""
    parts = list(argv[1:])
    if len(parts) >= 2 and parts[0] == "-s":
        parts = parts[2:]
    return " ".join(parts)


class FakeRun:
    """``subprocess.run`` の置き物。呼ばれた argv を記録し Reply を返す。"""

    def __init__(self, replies: dict[str, Reply] | None = None, default: Reply | None = None, raises: Exception | None = None) -> None:
        self.replies = replies or {}
        self.default = default or Reply()
        self.raises = raises
        self.calls: list[list[str]] = []

    def __call__(self, argv, **kwargs):  # noqa: ANN001, ANN003
        self.calls.append([str(x) for x in argv])
        if self.raises is not None:
            raise self.raises
        reply = self.replies.get(_key([str(x) for x in argv]), self.default)
        return SimpleNamespace(returncode=reply.returncode, stdout=reply.stdout, stderr=reply.stderr)

    @property
    def commands(self) -> list[str]:
        return [_key(argv) for argv in self.calls]

    def last(self) -> str:
        return self.commands[-1]


@contextmanager
def fake_run(replies: dict[str, Reply] | None = None, *, default: Reply | None = None, raises: Exception | None = None):
    stub = FakeRun(replies, default, raises)
    with patch("muplay.adb.subprocess.run", stub):
        yield stub


def adb(serial: str | None = SERIAL) -> Adb:
    return Adb(serial, adb=ADB, timeout=5.0)


class TestBasics(unittest.TestCase):
    def test_path_and_serial_from_target(self) -> None:
        target = EmulatorTarget(serial=SERIAL, name="Kanki", adb=Path(ADB), index=2, source="mumumanager")
        client = Adb(target=target, timeout=5.0)
        self.assertEqual(client.path, ADB)
        self.assertEqual(client.serial, SERIAL)

    def test_find_adb_prefers_path(self) -> None:
        import muplay.emulators as emulators

        with patch.object(emulators.shutil, "which", lambda name: r"C:\tools\adb.exe"):
            self.assertEqual(emulators.find_adb(), Path(r"C:\tools\adb.exe"))

    def test_find_adb_raises_when_nothing_found(self) -> None:
        import muplay.emulators as emulators

        with patch.object(emulators.shutil, "which", lambda name: None), patch.object(Path, "is_file", lambda self: False):
            with self.assertRaises(AdbNotFoundError):
                emulators.find_adb()

    def test_serial_flag_is_inserted_once(self) -> None:
        with fake_run() as stub:
            adb().tap(10, 20)
        self.assertEqual(stub.calls[0][0], ADB)
        self.assertEqual(stub.calls[0][1:3], ["-s", SERIAL])
        self.assertEqual(stub.last(), "shell input tap 10 20")

    def test_no_serial_flag_when_serial_empty(self) -> None:
        with fake_run() as stub:
            Adb(adb=ADB, timeout=5.0).tap(1, 2)
        self.assertEqual(stub.calls[0], [ADB, "shell", "input tap 1 2"])

    def test_timeout_becomes_adb_timeout_error(self) -> None:
        boom = subprocess.TimeoutExpired(cmd=[ADB, "exec-out", "screencap", "-p"], timeout=5.0)
        with fake_run(raises=boom):
            with self.assertRaises(AdbTimeoutError) as ctx:
                adb().screencap()
        self.assertIn("screencap", str(ctx.exception))
        self.assertEqual(ctx.exception.argv, ["exec-out", "screencap", "-p"])

    def test_oserror_becomes_adb_error(self) -> None:
        with fake_run(raises=FileNotFoundError(2, "adb.exe not found")):
            with self.assertRaises(AdbError) as ctx:
                adb().devices()
        self.assertNotIsInstance(ctx.exception, AdbTimeoutError)

    def test_nonzero_exit_becomes_adb_error_with_code(self) -> None:
        with fake_run(default=Reply(stdout=b"", returncode=1, stderr=b"error: device not found")):
            with self.assertRaises(AdbError) as ctx:
                adb().shell("wm size")
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("device not found", ctx.exception.stderr)

    def test_check_false_tolerates_nonzero(self) -> None:
        # devices は daemon 起動メッセージ等で non-zero を返すことがあるので例外にしない
        with fake_run(default=Reply(stdout=b"List of devices attached\n", returncode=1)):
            self.assertEqual(adb().devices(), [])


class TestDevices(unittest.TestCase):
    def test_parses_states_and_skips_daemon_noise(self) -> None:
        out = (
            b"List of devices attached\n"
            b"* daemon not running; starting now at tcp:5037\n"
            b"* daemon started successfully\n"
            b"127.0.0.1:16448\tdevice\n"
            b"emulator-5554\tunauthorized\n"
            b"0123456789ABCDEF\toffline\n"
            b"\n"
        )
        with fake_run({"devices": Reply(stdout=out)}):
            got = adb().devices()
        self.assertEqual(
            got,
            [
                DeviceInfo("127.0.0.1:16448", "device"),
                DeviceInfo("emulator-5554", "unauthorized"),
                DeviceInfo("0123456789ABCDEF", "offline"),
            ],
        )

    def test_empty_when_only_header(self) -> None:
        with fake_run({"devices": Reply(stdout=b"List of devices attached\n")}):
            self.assertEqual(adb().devices(), [])

    def test_wait_for_device_returns_when_ready(self) -> None:
        out = b"List of devices attached\n127.0.0.1:16448\tdevice\n"
        with fake_run({"devices": Reply(stdout=out)}):
            self.assertIsNone(adb().wait_for_device(timeout=1.0, interval=0.5))

    def test_wait_for_device_raises_when_never_ready(self) -> None:
        out = b"List of devices attached\n127.0.0.1:16448\toffline\n"
        with fake_run({"devices": Reply(stdout=out)}):
            with self.assertRaises(DeviceNotFoundError):
                adb().wait_for_device(timeout=0.0, interval=0.0)

    def test_connect_returns_stripped_text(self) -> None:
        with fake_run({"connect 127.0.0.1:16448": Reply(stdout=b"already connected to 127.0.0.1:16448\n")}) as stub:
            self.assertEqual(adb().connect(), "already connected to 127.0.0.1:16448")
        self.assertEqual(stub.last(), "connect 127.0.0.1:16448")

    def test_connect_other_serial_overrides(self) -> None:
        with fake_run({"connect 127.0.0.1:16384": Reply(stdout=b"connected to 127.0.0.1:16384")}) as stub:
            self.assertEqual(adb().connect("127.0.0.1:16384"), "connected to 127.0.0.1:16384")
        self.assertEqual(stub.last(), "connect 127.0.0.1:16384")

    def test_connect_without_target_raises(self) -> None:
        with self.assertRaises(DeviceNotFoundError):
            Adb(adb=ADB, timeout=5.0).connect()


class TestInfo(unittest.TestCase):
    def test_screen_size_physical(self) -> None:
        with fake_run({"shell wm size": Reply(stdout=b"Physical size: 1080x1920\n")}):
            self.assertEqual(adb().screen_size(), (1080, 1920))

    def test_screen_size_prefers_override(self) -> None:
        out = b"Physical size: 1080x1920\nOverride size: 1280x720\n"
        with fake_run({"shell wm size": Reply(stdout=out)}):
            self.assertEqual(adb().screen_size(), (1280, 720))

    def test_screen_size_spaces_are_tolerated(self) -> None:
        with fake_run({"shell wm size": Reply(stdout=b"Physical size: 720 x 1280\n")}):
            self.assertEqual(adb().screen_size(), (720, 1280))

    def test_screen_size_unreadable_raises(self) -> None:
        with fake_run({"shell wm size": Reply(stdout=b"failed to get size\n")}):
            with self.assertRaises(AdbError):
                adb().screen_size()

    def test_screencap_is_binary_exec_out(self) -> None:
        with fake_run({"exec-out screencap -p": Reply(stdout=b"\x89PNG\r\n\x1a\n")}) as stub:
            self.assertEqual(adb().screencap(), b"\x89PNG\r\n\x1a\n")
        self.assertEqual(stub.last(), "exec-out screencap -p")

    def test_power_state_on(self) -> None:
        with fake_run({"shell dumpsys power": Reply(stdout=b"mWakeState=ON\nmScreenOn=true\n")}):
            self.assertTrue(adb().power_state())

    def test_power_state_off(self) -> None:
        with fake_run({"shell dumpsys power": Reply(stdout=b"mWakeState=OFF\n")}):
            self.assertFalse(adb().power_state())

    def test_power_state_display_line(self) -> None:
        with fake_run({"shell dumpsys power": Reply(stdout=b"Display Power State: OFF\n")}):
            self.assertFalse(adb().power_state())

    def test_power_state_unknown_is_false(self) -> None:
        with fake_run({"shell dumpsys power": Reply(stdout=b"nothing here\n")}):
            self.assertFalse(adb().power_state())

    def test_power_state_mumu_wakefulness(self) -> None:
        # MuMu は mWakeState を出さないので mWakefulness / mScreenOn を見る
        awake = b"  mWakefulness=Awake\n  Display Power: com.android.server.power.PowerManagerService$1@a1f0fae\n"
        with fake_run({"shell dumpsys power": Reply(stdout=awake)}):
            self.assertTrue(adb().power_state())
        for marker in (b"mWakefulness=Asleep\n", b"mWakefulness=Dozing\n", b"mScreenOn=false\n"):
            with fake_run({"shell dumpsys power": Reply(stdout=marker)}):
                self.assertFalse(adb().power_state(), marker)

    def test_rotation_prefers_display_then_window(self) -> None:
        with fake_run({"shell dumpsys display": Reply(stdout=b"   mCurrentOrientation=1\n")}):
            self.assertEqual(adb().rotation(), 1)
        replies = {"shell dumpsys display": Reply(stdout=b"no hint\n"), "shell dumpsys window": Reply(stdout=b"  mRotation=3 mDeferredRotationPauseCount=0\n")}
        with fake_run(replies):
            self.assertEqual(adb().rotation(), 3)

    def test_rotation_defaults_to_zero(self) -> None:
        with fake_run(default=Reply(stdout=b"nothing\n")):
            self.assertEqual(adb().rotation(), 0)
        # dumpsys が失敗しても例外にはしない（点灯確認や接続を止めない）
        with fake_run(default=Reply(stdout=b"", returncode=1)):
            self.assertEqual(adb().rotation(), 0)

    def test_screen_size_swaps_when_rotated(self) -> None:
        # MuMu の横画面: wm size は物理の縦寸法、スクショとタップ座標は横
        replies = {
            "shell wm size": Reply(stdout=b"Physical size: 1080x1920\n"),
            "shell dumpsys display": Reply(stdout=b"   mCurrentOrientation=1\n"),
        }
        with fake_run(replies):
            self.assertEqual(adb().screen_size(), (1920, 1080))

    def test_screen_size_keeps_portrait_when_rotation_zero(self) -> None:
        replies = {
            "shell wm size": Reply(stdout=b"Physical size: 1080x1920\n"),
            "shell dumpsys display": Reply(stdout=b"   mCurrentOrientation=0\n"),
        }
        with fake_run(replies):
            self.assertEqual(adb().screen_size(), (1080, 1920))

    def test_current_activity_resumed(self) -> None:
        out = b"  mResumedActivity: ActivityRecord{7a9b1c u0 com.example/.MainActivity t123}\n"
        with fake_run({"shell dumpsys activity activities": Reply(stdout=out)}):
            self.assertEqual(adb().current_activity(), "com.example/.MainActivity")

    def test_current_activity_focus_fallback(self) -> None:
        out = b"  mCurrentFocus=Window{f8ad605 u0 com.netease.nemu.vlauncher/.MainActivity}\n"
        with fake_run({"shell dumpsys window windows": Reply(stdout=out)}):
            self.assertEqual(adb().current_activity(), "com.netease.nemu.vlauncher/.MainActivity")

    def test_current_activity_raises_when_absent(self) -> None:
        with fake_run(default=Reply(stdout=b"nothing useful\n")):
            with self.assertRaises(AdbError):
                adb().current_activity()

    def test_list_packages(self) -> None:
        out = b"package:com.android.settings\npackage:com.example.app\n\n"
        with fake_run({"shell pm list packages": Reply(stdout=out)}):
            self.assertEqual(adb().list_packages(), ["com.android.settings", "com.example.app"])


class TestInput(unittest.TestCase):
    def test_tap_swipe_keyevent_strings(self) -> None:
        with fake_run() as stub:
            client = adb()
            client.tap(12.7, 34.2)
            client.swipe(0, 0, 100, 100, 250)
            client.keyevent("KEYCODE_HOME")
            client.keyevent(3)
        self.assertEqual(stub.commands, ["shell input tap 12 34", "shell input swipe 0 0 100 100 250", "shell input keyevent KEYCODE_HOME", "shell input keyevent 3"])

    def test_ime_list_keeps_only_components(self) -> None:
        out = b"com.android.adbkeyboard/.AdbIME\nandroid/.SoftKeyboard\n\nno slash here\n"
        with fake_run({"shell ime list -s": Reply(stdout=out)}):
            self.assertEqual(adb().ime_list(), ["com.android.adbkeyboard/.AdbIME", "android/.SoftKeyboard"])

    def test_has_adbkeyboard_true_and_false(self) -> None:
        with fake_run({"shell ime list -s": Reply(stdout=b"com.android.adbkeyboard/.AdbIME\n")}):
            self.assertTrue(adb().has_adbkeyboard())
        with fake_run({"shell ime list -s": Reply(stdout=b"android/.SoftKeyboard\n")}):
            self.assertFalse(adb().has_adbkeyboard())

    def test_input_text_prefers_adbkeyboard(self) -> None:
        replies = {"shell ime list -s": Reply(stdout=b"com.android.adbkeyboard/.AdbIME\n")}
        with fake_run(replies) as stub:
            adb().input_text("こんにちは 世界")
        self.assertIn("shell ime enable " + ADBKEYBOARD, stub.commands)
        self.assertIn("shell ime set " + ADBKEYBOARD, stub.commands)
        self.assertEqual(stub.last(), "shell am broadcast -a ADB_INPUT_TEXT --es msg 'こんにちは 世界'")

    def test_input_text_fallback_escapes_spaces(self) -> None:
        replies = {"shell ime list -s": Reply(stdout=b"android/.SoftKeyboard\n")}
        with fake_run(replies) as stub:
            adb().input_text("abc & (1)")
        self.assertEqual(stub.last(), "shell input text 'abc%s&%s(1)'")
        self.assertNotIn("shell ime set " + ADBKEYBOARD, stub.commands)

    def test_input_text_can_force_adbkeyboard_off(self) -> None:
        replies = {"shell ime list -s": Reply(stdout=b"com.android.adbkeyboard/.AdbIME\n")}
        with fake_run(replies) as stub:
            adb().input_text("hi", adbkeyboard=False)
        self.assertEqual(stub.commands, ["shell input text hi"])

    def test_input_text_empty_is_noop(self) -> None:
        with fake_run() as stub:
            adb().input_text("")
        self.assertEqual(stub.calls, [])

    def test_drag_is_a_long_swipe(self) -> None:
        with fake_run() as stub:
            adb().drag(10, 10, 60, 90, 400)
        self.assertEqual(stub.last(), "shell input swipe 10 10 60 90 400")

    def test_pinch_sends_two_swipes(self) -> None:
        with fake_run() as stub:
            adb().pinch((100, 100), 20, 60, 300)
        self.assertEqual(stub.commands[-2:], ["shell input swipe 80 100 40 100 300", "shell input swipe 120 100 160 100 300"])


class TestApp(unittest.TestCase):
    def test_start_stop_clear(self) -> None:
        with fake_run() as stub:
            client = adb()
            client.start("com.example/.Main")
            client.stop("com.example")
            client.clear("com.example")
        self.assertEqual(stub.commands, ["shell am start -n com.example/.Main", "shell am force-stop com.example", "shell pm clear com.example"])


if __name__ == "__main__":
    unittest.main(verbosity=1)

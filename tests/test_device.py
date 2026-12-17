"""``Device`` のテスト。adb は偽物に差し替えて実機なしで動かす。

一時ディレクトリは `.scratch/` に作る（Windows のサンドボックスでは %TEMP% が書けない）。
"""

from __future__ import annotations

import shutil
import sys
import unittest
from contextlib import contextmanager
from itertools import count
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

SCRATCH = ROOT / ".scratch"

try:
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover
    cv2 = None  # type: ignore[assignment]
    np = None  # type: ignore[assignment]

from muplay.adb import DeviceInfo  # noqa: E402
from muplay.device import Device  # noqa: E402
from muplay.errors import ConfigError, OperationTimeout, ScreenUnreadableError  # noqa: E402
from muplay.logs import get_logger  # noqa: E402

_HAS_CV2 = cv2 is not None and np is not None
_SKIP = "opencv / numpy が無いためスキップ（pip install 'muplay[dev,vision]'）"
EXAMPLE = ROOT / "examples" / "fgo_farm.toml"

_SEQ = count(1)


@contextmanager
def tmpdir():
    SCRATCH.mkdir(exist_ok=True)
    path = SCRATCH / f"d{next(_SEQ)}"
    path.mkdir(parents=True, exist_ok=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def canvas(width: int = 1280, height: int = 720, seed: int = 3) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.integers(0, 256, size=(height, width, 3), dtype=np.uint8)


def patch(size: int = 24, seed: int = 5) -> np.ndarray:
    rng = np.random.default_rng(seed)
    tpl = rng.integers(0, 256, size=(size, size, 3), dtype=np.uint8)
    grid = ((np.arange(size)[:, None] + np.arange(size)[None, :]) % 2) * 120
    tpl[:, :, 2] = np.clip(tpl[:, :, 2] + grid, 0, 255).astype(np.uint8)
    return tpl


class FakeAdb:
    """Adb と同じ顔を持つ偽実装。呼ばれた操作を記録する。"""

    def __init__(
        self,
        frames: list[np.ndarray],
        *,
        serial: str = "127.0.0.1:16448",
        size: tuple[int, int] | None = None,
    ) -> None:
        self.frames = frames
        self.index = 0
        self.serial = serial
        self.size = size  # 指定すると wm size の返す値を固定できる（横画面の再現用）
        self.path = r"C:\fake\adb.exe"
        self.taps: list[tuple[int, int]] = []
        self.drags: list[tuple[int, int, int, int, int]] = []
        self.keys: list[str | int] = []
        self.texts: list[str] = []
        self.shells: list[str] = []
        self.started: list[str] = []
        self.stopped: list[str] = []
        self.connects: list[str] = []

    # ---- 接続 ----
    def devices(self) -> list[DeviceInfo]:
        return [DeviceInfo(serial=self.serial, state="device")]

    def connect(self, serial: str | None = None, *, timeout: float | None = None) -> str:
        self.connects.append(serial or self.serial)
        return "connected to " + (serial or self.serial)

    def wait_for_device(self, timeout: float = 60.0, *, interval: float = 1.0) -> None:
        return None

    # ---- 情報 ----
    def screen_size(self) -> tuple[int, int]:
        if self.size is not None:
            return self.size
        frame = self.frames[self.index % len(self.frames)]
        return (frame.shape[1], frame.shape[0])

    def screencap(self) -> bytes:
        frame = self.frames[self.index % len(self.frames)]
        self.index += 1
        ok, buf = cv2.imencode(".png", frame)
        assert ok
        return buf.tobytes()

    def shell(self, command: str, *, timeout: float | None = None) -> str:
        self.shells.append(command)
        return ""

    def current_activity(self) -> str:
        return "com.anip.fgo/.MainActivity"

    # ---- 操作 ----
    def tap(self, x: int, y: int) -> None:
        self.taps.append((int(x), int(y)))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 200) -> None:
        self.drags.append((int(x1), int(y1), int(x2), int(y2), int(duration_ms)))

    def drag(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 400) -> None:
        self.swipe(x1, y1, x2, y2, duration_ms)

    def pinch(self, center: tuple[int, int], distance0: int, distance1: int, duration_ms: int = 300) -> None:
        self.drags.append((center[0] - distance0, center[1], center[0] - distance1, center[1], duration_ms))
        self.drags.append((center[0] + distance0, center[1], center[0] + distance1, center[1], duration_ms))

    def keyevent(self, code: int | str) -> None:
        self.keys.append(code)

    def input_text(self, text: str, *, adbkeyboard: bool | None = None) -> None:
        self.texts.append(text)

    # ---- アプリ ----
    def start(self, component: str) -> None:
        self.started.append(component)

    def stop(self, package: str) -> None:
        self.stopped.append(package)


def make_device(
    tmp: Path,
    *,
    frames: list[np.ndarray],
    config_text: str = "",
    name: str = "スクショ設定.toml",
    size: tuple[int, int] | None = None,
) -> tuple[Device, FakeAdb]:
    fake = FakeAdb(frames, size=size)
    config_path = tmp / name
    config_path.write_text(config_text, encoding="utf-8")
    return Device(config_path, adb=fake), fake


def ok_step(dev: Device) -> bool:
    """成功するステップ。``assertLogs`` が「ログ皆無」で失敗しないよう 1 行出す。"""
    get_logger("test").info("step-ok")
    return True


@unittest.skipUnless(_HAS_CV2, _SKIP)
class TestConnect(unittest.TestCase):
    def test_auto_connect_on_first_use(self) -> None:
        with tmpdir() as tmp:
            device, fake = make_device(tmp, frames=[canvas(320, 200)])
            self.assertIsNone(device.serial)
            image = device.screenshot()
            self.assertEqual(image.shape, (200, 320, 3))
            self.assertEqual(device.serial, "127.0.0.1:16448")
            self.assertEqual(device.screen_size, (320, 200))
            self.assertEqual(fake.connects, ["127.0.0.1:16448"])

    def test_context_manager(self) -> None:
        with tmpdir() as tmp:
            device, fake = make_device(tmp, frames=[canvas(200, 150)])
            with device as connected:
                self.assertIs(connected, device)
                self.assertIsNotNone(device.screen_size)
            self.assertIsNone(device.screen_size)

    def test_no_ready_device(self) -> None:
        from muplay.errors import DeviceNotFoundError

        class NoDevice(FakeAdb):
            def devices(self) -> list[DeviceInfo]:
                return [DeviceInfo(serial="emulator-5554", state="unauthorized")]

        with tmpdir() as tmp:
            path = tmp / "c.toml"
            path.write_text("", encoding="utf-8")
            device = Device(path, adb=NoDevice([canvas(60, 40)]))
            with self.assertRaises(DeviceNotFoundError) as ctx:
                device.connect()
            self.assertIn("unauthorized", str(ctx.exception))

    def test_serial_from_config_is_used(self) -> None:
        with tmpdir() as tmp:
            device, fake = make_device(tmp, frames=[canvas(60, 40)], config_text='[device]\nserial = "127.0.0.1:16416"\n')
            device.connect()
            self.assertEqual(device.serial, "127.0.0.1:16416")
            self.assertEqual(fake.connects, ["127.0.0.1:16416"])


@unittest.skipUnless(_HAS_CV2, _SKIP)
class TestScreenshot(unittest.TestCase):
    def test_save_with_japanese_name(self) -> None:
        with tmpdir() as tmp:
            device, _ = make_device(tmp, frames=[canvas(120, 80)])
            target = tmp / "保存先" / "画面.png"
            image = device.screenshot(target)
            self.assertTrue(target.exists())
            from muplay.vision import imread_u

            self.assertTrue(np.array_equal(imread_u(target), image))

    def test_flat_screen_raises(self) -> None:
        with tmpdir() as tmp:
            flat = np.full((100, 160, 3), 7, dtype=np.uint8)
            device, _ = make_device(tmp, frames=[flat])
            with self.assertRaises(ScreenUnreadableError) as ctx:
                device.screenshot()
            self.assertIn("単色", str(ctx.exception))

    def test_frame_is_reused(self) -> None:
        with tmpdir() as tmp:
            device, fake = make_device(tmp, frames=[canvas(80, 60)])
            first = device.screenshot()
            second = device.frame()
            self.assertIs(first, second)
            self.assertEqual(fake.index, 1)  # 撮影は 1 回だけ


@unittest.skipUnless(_HAS_CV2, _SKIP)
class TestRecognize(unittest.TestCase):
    def _scene(self, tmp: Path):
        tpl = patch(24)
        frame = canvas(400, 300, seed=9)
        frame[120:144, 250:274] = tpl
        png = tmp / "templates" / "攻撃ボタン.png"
        png.parent.mkdir(parents=True, exist_ok=True)
        ok, buf = cv2.imencode(".png", tpl)
        assert ok
        buf.tofile(str(png))
        return frame, "templates/攻撃ボタン.png", (250, 120, 24, 24)

    def test_match_reports_position_and_score(self) -> None:
        with tmpdir() as tmp:
            _, template, spot = self._scene(tmp)
            frame = canvas(400, 300, seed=9)
            frame[spot[1] : spot[1] + spot[3], spot[0] : spot[0] + spot[2]] = patch(24)
            device, fake = make_device(tmp, frames=[frame])
            result = device.match(template)
            self.assertTrue(result.found)
            self.assertEqual((result.x, result.y), (spot[0], spot[1]))
            self.assertGreaterEqual(result.score, 0.99)

    def test_match_on_reuses_one_frame(self) -> None:
        with tmpdir() as tmp:
            frame, template, spot = self._scene(tmp)
            device, fake = make_device(tmp, frames=[frame])
            result = device.match_on(frame, template, roi=spot)
            self.assertTrue(result.found)
            self.assertEqual(fake.index, 0)  # 自前画像なので撮影しない

    def test_not_found_is_not_an_error(self) -> None:
        with tmpdir() as tmp:
            _, template, _ = self._scene(tmp)
            device, _ = make_device(tmp, frames=[canvas(400, 300, seed=41)])
            result = device.match(template, threshold=0.999)
            self.assertFalse(result.found)

    def test_touch_taps_center(self) -> None:
        with tmpdir() as tmp:
            frame, template, spot = self._scene(tmp)
            device, fake = make_device(tmp, frames=[frame])
            self.assertTrue(device.touch(template))
            self.assertEqual(fake.taps, [(spot[0] + 12, spot[1] + 12)])

    def test_touch_offset_and_times(self) -> None:
        with tmpdir() as tmp:
            frame, template, spot = self._scene(tmp)
            device, fake = make_device(tmp, frames=[frame])
            self.assertTrue(device.touch(template, offset=(5, -3), times=2))
            self.assertEqual(fake.taps, [(spot[0] + 17, spot[1] + 9)] * 2)

    def test_touch_missing_returns_false(self) -> None:
        with tmpdir() as tmp:
            _, template, _ = self._scene(tmp)
            device, fake = make_device(tmp, frames=[canvas(400, 300, seed=43)])
            self.assertFalse(device.touch(template))
            self.assertEqual(fake.taps, [])

    def test_find_all(self) -> None:
        with tmpdir() as tmp:
            tpl = patch(20, seed=13)
            png = tmp / "templates" / "紋章.png"
            png.parent.mkdir(parents=True, exist_ok=True)
            ok, buf = cv2.imencode(".png", tpl)
            assert ok
            buf.tofile(str(png))
            frame = canvas(300, 200, seed=17)
            for x, y in [(10, 10), (120, 60), (200, 120)]:
                frame[y : y + 20, x : x + 20] = tpl
            device, _ = make_device(tmp, frames=[frame])
            found = device.find_all("templates/紋章.png", threshold=0.9, min_distance=5)
            self.assertEqual({(m.x, m.y) for m in found}, {(10, 10), (120, 60), (200, 120)})

    def test_check_templates_reports_broken(self) -> None:
        with tmpdir() as tmp:
            device, _ = make_device(tmp, frames=[canvas(80, 60)])
            tpl_dir = tmp / "templates"
            tpl_dir.mkdir(exist_ok=True)
            ok, buf = cv2.imencode(".png", patch(12))
            assert ok
            buf.tofile(str(tpl_dir / "ok.png"))
            (tpl_dir / "bad.png").write_bytes(b"xxx")
            self.assertEqual([p.name for p in device.check_templates("templates")], ["bad.png"])


@unittest.skipUnless(_HAS_CV2, _SKIP)
class TestInput(unittest.TestCase):
    def test_tap_clamps_out_of_range(self) -> None:
        # 範囲外は端に寄せられる。寄った先は端なのでスワイプにフォールバックする（MuMu 対策）。
        with tmpdir() as tmp:
            device, fake = make_device(tmp, frames=[canvas(200, 150)])
            device.connect()
            device.tap(9999, -5)
            self.assertEqual(fake.taps, [])
            self.assertEqual(fake.drags, [(198, 1, 199, 2, 40)])

    def test_tap_inside_is_plain_tap(self) -> None:
        with tmpdir() as tmp:
            device, fake = make_device(tmp, frames=[canvas(200, 150)])
            device.connect()
            device.tap(120, 80)
            self.assertEqual(fake.taps, [(120, 80)])
            self.assertEqual(fake.drags, [])

    def test_tap_after_screenshot_uses_frame_size_when_landscape(self) -> None:
        # MuMu の横画面再現: wm size は縦寸法 (1080,1920) を返すのに実画面は 1920x1080。
        # スクショを撮った後はスクショ実寸が基準になるので、1500 は範囲外ではなく
        # 中央付近。補正も端スワイプ置換も起きず、座標はそのまま送出される。
        with tmpdir() as tmp:
            device, fake = make_device(tmp, frames=[canvas(1920, 1080)], size=(1080, 1920))
            device.connect()
            self.assertEqual(device.screen_size, (1080, 1920))
            frame = device.screenshot()
            self.assertEqual((frame.shape[1], frame.shape[0]), (1920, 1080))
            device.tap(1500, 500)
            self.assertEqual(fake.taps, [(1500, 500)])
            self.assertEqual(fake.drags, [])

    def test_tap_before_screenshot_falls_back_to_wm_size(self) -> None:
        # 未取得のうちは wm size が基準。横画面でも範囲外の x は従来どおり補正される。
        with tmpdir() as tmp:
            device, fake = make_device(tmp, frames=[canvas(1920, 1080)], size=(1080, 1920))
            device.connect()
            device.tap(1500, 500)
            self.assertEqual(fake.taps, [])
            self.assertEqual(fake.drags, [(1078, 500, 1079, 501, 40)])

    def test_edge_tap_becomes_swipe(self) -> None:
        with tmpdir() as tmp:
            device, fake = make_device(tmp, frames=[canvas(200, 150)])
            device.connect()
            device.tap(1, 74)
            self.assertEqual(fake.taps, [])
            self.assertEqual(fake.drags, [(1, 74, 2, 75, 40)])

    def test_safe_false_keeps_edge_tap(self) -> None:
        with tmpdir() as tmp:
            device, fake = make_device(tmp, frames=[canvas(200, 150)])
            device.connect()
            device.tap(1, 74, safe=False)
            self.assertEqual(fake.taps, [(1, 74)])

    def test_swipe_pinch_key_text(self) -> None:
        with tmpdir() as tmp:
            device, fake = make_device(tmp, frames=[canvas(200, 150)])
            device.connect()
            device.swipe(10, 10, 10, 120, ms=400)
            device.pinch(100, 75, out=True, distance=180, ms=200)
            device.key("BACK")
            device.type_text("Hello FGO")
            self.assertEqual(fake.drags[0], (10, 10, 10, 120, 400))
            self.assertEqual(fake.drags[1], (60, 75, -80, 75, 200))
            self.assertEqual(fake.keys, ["BACK"])
            self.assertEqual(fake.texts, ["Hello FGO"])

    def test_app_helpers(self) -> None:
        with tmpdir() as tmp:
            device, fake = make_device(tmp, frames=[canvas(200, 150)])
            device.connect()
            device.app_start("com.anip.fgo")
            device.app_start("com.anip.fgo", ".MainActivity")
            device.app_stop("com.anip.fgo")
            self.assertEqual(device.app_current(), "com.anip.fgo/.MainActivity")
            self.assertEqual(fake.started, ["com.anip.fgo/.MainActivity"])
            self.assertEqual(fake.stopped, ["com.anip.fgo"])
            self.assertIn("monkey -p com.anip.fgo", fake.shells[0])


@unittest.skipUnless(_HAS_CV2, _SKIP)
class TestWait(unittest.TestCase):
    def _tpl_file(self, tmp: Path) -> tuple[str, np.ndarray]:
        tpl = patch(20, seed=23)
        png = tmp / "templates" / "待った.png"
        png.parent.mkdir(exist_ok=True)
        ok, buf = cv2.imencode(".png", tpl)
        assert ok
        buf.tofile(str(png))
        return "templates/待った.png", tpl

    def test_wait_found_after_a_while(self) -> None:
        with tmpdir() as tmp:
            template, tpl = self._tpl_file(tmp)
            without = canvas(200, 150, seed=29)
            with_ = canvas(200, 150, seed=29)
            with_[60:80, 100:120] = tpl
            device, _ = make_device(tmp, frames=[without, without, with_])
            result = device.wait_img(template, timeout=5, interval=0.01)
            self.assertTrue(result.found)
            self.assertEqual((result.x, result.y), (100, 60))

    def test_wait_gone(self) -> None:
        with tmpdir() as tmp:
            template, tpl = self._tpl_file(tmp)
            with_ = canvas(200, 150, seed=31)
            with_[60:80, 100:120] = tpl
            without = canvas(200, 150, seed=31)
            device, _ = make_device(tmp, frames=[with_, without])
            result = device.wait_img(template, timeout=5, interval=0.01, gone=True)
            self.assertFalse(result.found)

    def test_wait_timeout_carries_score_and_dump(self) -> None:
        with tmpdir() as tmp:
            template, _ = self._tpl_file(tmp)
            device, _ = make_device(tmp, frames=[canvas(200, 150, seed=37)])
            dump = tmp / "未知画面"
            with self.assertRaises(OperationTimeout) as ctx:
                device.wait_img(template, timeout=0.2, interval=0.05, dump_dir=dump)
            self.assertIsNotNone(ctx.exception.last_score)
            self.assertTrue(dump.exists())
            self.assertTrue(list(dump.glob("*.png")))


@unittest.skipUnless(_HAS_CV2, _SKIP)
class TestRun(unittest.TestCase):
    def test_steps_are_sequential(self) -> None:
        with tmpdir() as tmp:
            device, _ = make_device(tmp, frames=[canvas(80, 60)])
            calls: list[str] = []

            def one(dev: Device) -> bool:
                calls.append("one")
                return True

            def two(dev: Device) -> bool:
                calls.append("two")
                return True

            report = device.run([one, two], rounds=2)
            self.assertEqual(calls, ["one", "two", "one", "two"])
            self.assertTrue(report.ok)
            self.assertIn("4/4", report.summary())

    def test_stop_on_fail_default(self) -> None:
        with tmpdir() as tmp:
            device, _ = make_device(tmp, frames=[canvas(80, 60)])

            def bad(dev: Device) -> bool:
                return False

            def never(dev: Device) -> bool:  # pragma: no cover - 呼ばれない
                raise AssertionError("呼ばれるべきではない")

            report = device.run([bad, never])
            self.assertFalse(report.ok)
            self.assertEqual(len(report.steps), 1)

    def test_stop_on_fail_false_continues_and_catches_errors(self) -> None:
        with tmpdir() as tmp:
            device, _ = make_device(tmp, frames=[canvas(80, 60)])

            def boom(dev: Device) -> bool:
                raise ScreenUnreadableError("だめ")

            def ok(dev: Device) -> bool:
                return True

            report = device.run([boom, ok], stop_on_fail=False)
            self.assertEqual(len(report.steps), 2)
            self.assertIn("ScreenUnreadableError", report.steps[0][3])

    def test_run_connects(self) -> None:
        with tmpdir() as tmp:
            device, fake = make_device(tmp, frames=[canvas(80, 60)])
            device.run([ok_step])
            self.assertIsNotNone(device.screen_size)
            self.assertEqual(fake.connects, ["127.0.0.1:16448"])


@unittest.skipUnless(_HAS_CV2, _SKIP)
class TestPreviewThroughDevice(unittest.TestCase):
    def test_first_run_only(self) -> None:
        with tmpdir() as tmp:
            text = EXAMPLE.read_text(encoding="utf-8")
            device, _ = make_device(tmp, frames=[canvas(200, 150)], config_text=text, name="fgo.toml")
            first = device.preview_damage()
            self.assertIn("敵名", first)
            self.assertIn("宝具最低", first)
            self.assertTrue((tmp / ".muplay" / "preview-done.json").exists())
            self.assertEqual(device.preview_damage(), "")  # 2 回目は何も出さない
            self.assertIn("敵名", device.preview_damage(force=True))

    def test_no_enemies_is_a_config_error(self) -> None:
        with tmpdir() as tmp:
            text = EXAMPLE.read_text(encoding="utf-8").split("[[enemies]]")[0]
            device, _ = make_device(tmp, frames=[canvas(200, 150)], config_text=text)
            with self.assertRaises(ConfigError):
                device.preview_damage()

    def test_disabled_returns_empty(self) -> None:
        with tmpdir() as tmp:
            text = EXAMPLE.read_text(encoding="utf-8").replace("enabled = true", "enabled = false", 1)
            device, _ = make_device(tmp, frames=[canvas(200, 150)], config_text=text)
            self.assertEqual(device.preview_damage(), "")
            self.assertIn("敵名", device.preview_damage(force=True))


@unittest.skipUnless(_HAS_CV2, _SKIP)
class TestAutoPreviewOnRun(unittest.TestCase):
    """``run()`` 開始時の自動火力プレビュー（初回のみ・未設定なら静かにスキップ）。"""

    def _device(self, tmp: Path, text: str, *, damage_preview: bool = True) -> tuple[Device, FakeAdb]:
        fake = FakeAdb([canvas(200, 150)])
        path = tmp / "fgo.toml"
        path.write_text(text, encoding="utf-8")
        return Device(path, adb=fake, damage_preview=damage_preview), fake

    def test_first_run_prints_and_marks(self) -> None:
        with tmpdir() as tmp:
            device, _ = self._device(tmp, EXAMPLE.read_text(encoding="utf-8"))
            with self.assertLogs("muplay", level="INFO") as cm:
                report = device.run([ok_step])
            self.assertTrue(report.ok)
            self.assertTrue(any("敵名" in line for line in cm.output), cm.output)
            self.assertTrue((tmp / ".muplay" / "preview-done.json").exists())

    def test_second_run_stays_silent(self) -> None:
        with tmpdir() as tmp:
            device, _ = self._device(tmp, EXAMPLE.read_text(encoding="utf-8"))
            device.run([ok_step])
            with self.assertLogs("muplay", level="INFO") as cm:
                device.run([ok_step])
            self.assertTrue(any("step-ok" in line for line in cm.output), cm.output)
            self.assertFalse(any("敵名" in line for line in cm.output), cm.output)

    def test_missing_enemies_is_silent_skip(self) -> None:
        with tmpdir() as tmp:
            text = EXAMPLE.read_text(encoding="utf-8").split("[[enemies]]")[0]
            device, _ = self._device(tmp, text)
            with self.assertLogs("muplay", level="INFO") as cm:
                report = device.run([ok_step])
            self.assertTrue(report.ok)
            self.assertFalse(any("敵名" in line for line in cm.output), cm.output)
            self.assertFalse((tmp / ".muplay" / "preview-done.json").exists())

    def test_missing_formation_is_silent_skip(self) -> None:
        with tmpdir() as tmp:
            full = EXAMPLE.read_text(encoding="utf-8")
            # [formation] 節だけ落とす（[[enemies]] は残す）
            text = full[: full.index("[formation]")] + full[full.index("[[enemies]]") :]
            device, _ = self._device(tmp, text)
            with self.assertLogs("muplay", level="INFO") as cm:
                report = device.run([ok_step])
            self.assertTrue(report.ok)
            self.assertFalse(any("敵名" in line for line in cm.output), cm.output)
            self.assertFalse((tmp / ".muplay" / "preview-done.json").exists())

    def test_constructor_flag_skips(self) -> None:
        with tmpdir() as tmp:
            device, _ = self._device(tmp, EXAMPLE.read_text(encoding="utf-8"), damage_preview=False)
            with self.assertLogs("muplay", level="INFO") as cm:
                report = device.run([ok_step])
            self.assertTrue(report.ok)
            self.assertFalse(any("敵名" in line for line in cm.output), cm.output)
            self.assertFalse((tmp / ".muplay" / "preview-done.json").exists())

    def test_config_flag_skips(self) -> None:
        with tmpdir() as tmp:
            text = EXAMPLE.read_text(encoding="utf-8").replace("enabled = true", "enabled = false", 1)
            device, _ = self._device(tmp, text)
            with self.assertLogs("muplay", level="INFO") as cm:
                report = device.run([ok_step])
            self.assertTrue(report.ok)
            self.assertFalse(any("敵名" in line for line in cm.output), cm.output)
            self.assertFalse((tmp / ".muplay" / "preview-done.json").exists())

    def test_first_run_only_false_repeats(self) -> None:
        with tmpdir() as tmp:
            text = EXAMPLE.read_text(encoding="utf-8").replace("first_run_only = true", "first_run_only = false", 1)
            device, _ = self._device(tmp, text)
            for _ in range(2):
                with self.assertLogs("muplay", level="INFO") as cm:
                    device.run([ok_step])
                self.assertTrue(any("敵名" in line for line in cm.output), cm.output)

    def test_broken_formation_does_not_stop_the_loop(self) -> None:
        with tmpdir() as tmp:
            text = EXAMPLE.read_text(encoding="utf-8").replace("マーリン", "存在しないサーヴァント", 1)
            device, _ = self._device(tmp, text)
            with self.assertLogs("muplay", level="INFO") as cm:
                report = device.run([ok_step])
            self.assertTrue(report.ok)
            self.assertTrue(any("火力プレビューを出せませんでした" in line for line in cm.output), cm.output)
            self.assertFalse((tmp / ".muplay" / "preview-done.json").exists())


if __name__ == "__main__":
    unittest.main()

"""公開前監査で確認した条件を実機なしで再現する。"""

from __future__ import annotations

import copy
import importlib.util
import json
import math
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from muplay import Device  # noqa: E402
from muplay.adb import Adb, DeviceInfo  # noqa: E402
from muplay.config import Config, EnemyConfig, FormationConfig, parse_affinity  # noqa: E402
from muplay.emulators import EmulatorTarget  # noqa: E402
from muplay.errors import ConfigError, DeviceNotFoundError, ScreenUnreadableError, TemplateTooLargeError  # noqa: E402
from muplay.fgo.calc import compute, gv, sum_effects  # noqa: E402
from muplay.fgo.data import load_data  # noqa: E402
from muplay.fgo.preview import default_state, preview_min_damage  # noqa: E402

HAS_VISION = importlib.util.find_spec("cv2") and importlib.util.find_spec("numpy")


class RegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_data()
        cls.cases = json.loads((ROOT / "tools" / "js_out.json").read_bytes())["cases"]

    def state(self, index):
        return copy.deepcopy(self.cases[index]["S"])

    def test_import_fgo_in_clean_process(self):
        subprocess.run(
            [sys.executable, "-B", "-c", "import sys;sys.path.insert(0, 'src');from muplay import fgo;assert fgo.compute"],
            cwd=ROOT, check=True,
        )

    def test_default_cards_are_independent(self):
        first = default_state()
        first["chain"]["cards"][0] = "Q"
        self.assertEqual(default_state()["chain"]["cards"][0], "NP")

    def test_negative_count_damage_and_kill(self):
        state = self.state(77)
        state["att"]["seN"] = -1
        state["enemy"]["hp"] = 90000
        result = compute(self.data, state)
        self.assertEqual(result["np"]["min"], 98566)
        self.assertEqual(result["npMulti"]["min"], 295698)
        self.assertEqual(result["kill"]["np"], 1.0)

    def test_count_lower_bound_all_servants(self):
        state = self.state(77)
        state["enemy"]["hp"] = 0
        count = 0
        for servant in self.data["svt"]:
            for i, np in enumerate(servant["np"]):
                if not any(e["k"] == "dmg" and "v2" in e and e.get("co") for e in np["f"]):
                    continue
                count += 1
                state["slots"][2]["id"] = servant["i"]
                state["att"].update(npv=i, seN=-1)
                negative = compute(self.data, state)["np"]
                state["att"]["seN"] = 0
                self.assertEqual(negative, compute(self.data, state)["np"])
        self.assertEqual(count, 17)

    def test_float_override_keys(self):
        state = self.state(75)
        state["att"]["npv"] = 1.0
        state["ov"] = {"n303200.1.0": False}
        self.assertEqual(compute(self.data, state)["np"]["min"], 69409)
        state = self.state(78)
        state["slots"][0]["ver"][0] = 1.0
        state["ov"] = {"s0.0.1.2": False}
        self.assertEqual(compute(self.data, state)["oc"], 3)

    def test_numeric_keys_and_traits(self):
        state = self.state(75)
        state["att"]["npv"] = 1
        state["enemy"]["attr"] = "2"
        state["slots"][2]["id"] = "303200"
        self.assertTrue(compute(self.data, state)["np"]["parts"][0]["seAuto"])
        state["enemy"]["cls"] = 1.0
        self.assertEqual(compute(self.data, state)["aff"], 0.5)

    def test_non_finite_values(self):
        self.assertEqual(gv([7, 8], math.nan), 7)
        for value in (math.nan, math.inf, "1_2", "bad", True):
            with self.assertRaises(ConfigError):
                parse_affinity(value)
        self.assertEqual(parse_affinity("0x2"), 2)
        self.assertEqual(parse_affinity("1.2"), 1.2)

    def test_invalid_array_levels(self):
        for key, value in (("nplv", -1), ("nplv", 1.5), ("lv", 1.5)):
            state = self.state(75)
            state["att"][key] = value
            with self.assertRaises(ConfigError):
                compute(self.data, state)

    def test_boost_is_max(self):
        buffs = [{"on": True, "val": v, "e": {"k": "boost"}} for v in (800, 300)]
        self.assertEqual(sum_effects(buffs)["boost"], 0.8)

    def test_first_card_not_first_damaging_card(self):
        cfg = Config(formation=FormationConfig(slots=["マーリン"], atk_slot=0), enemies=(EnemyConfig("敵"),))
        self.assertEqual(preview_min_damage(cfg)[0].first_min, 0)

    def test_power_marker_precedence(self):
        adb = Adb(adb="mock")
        for output, expected in (
            ("mWakefulness=Awake\nDisplay Power: state=OFF", False),
            ("Display Power: state=ON", True),
            ("mWakeState=ONLINE", False),
            ("mWakefulness = Awake", True),
            ("mWakefulness=Dozing\nmScreenOn=true", False),
        ):
            with patch.object(adb, "shell", return_value=output):
                self.assertEqual(adb.power_state(), expected)

    def test_rotation_fallback(self):
        adb = Adb(adb="mock")
        with patch.object(adb, "shell", side_effect=["mCurrentOrientation=4", "mRotation=ROTATION_270"]):
            self.assertEqual(adb.rotation(), 3)

    def test_rotation_matrix(self):
        for rotation in range(4):
            for use_override in (False, True):
                adb = Adb(adb="mock")
                size = "Physical size: 1080x1920" + ("\nOverride size: 720x1280" if use_override else "")
                dims = (720, 1280) if use_override else (1080, 1920)
                with patch.object(adb, "shell", side_effect=[size, f"mCurrentOrientation={rotation}"]):
                    self.assertEqual(adb.screen_size(), dims[::-1] if rotation % 2 else dims)

    def test_ambiguous_adb_selection(self):
        adb = Mock()
        adb.devices.return_value = [DeviceInfo("phone", "device"), DeviceInfo("emulator", "device")]
        with self.assertRaises(DeviceNotFoundError):
            Device(adb=adb).tap(25, 30)
        adb.tap.assert_not_called()

    def test_mumu_priority(self):
        target = EmulatorTarget("127.0.0.1:16448", started=True, adb=Path("mock"))
        with patch("muplay.device.mumu_targets", return_value=[target]), patch("muplay.device.Adb") as factory:
            factory.return_value.screen_size.return_value = (1920, 1080)
            self.assertEqual(Device().connect().serial, target.serial)
            factory.return_value.devices.assert_not_called()

    def test_edge_and_rotation_refresh(self):
        adb = Mock()
        adb.screen_size.return_value = (1080, 1920)
        device = Device(adb=adb, serial="emulator").connect()
        device._last_frame = Mock(shape=(1920, 1080, 3))
        device._size_checked_at -= 60
        adb.screen_size.return_value = (1920, 1080)
        device.tap(1500, 500)
        adb.tap.assert_called_once_with(1500, 500)
        self.assertEqual(device.screen_size, (1920, 1080))
        for coords in ((3, 500), (1916, 500), (500, 3), (500, 1076)):
            device.tap(*coords)
        self.assertEqual(adb.drag.call_count, 4)

    @unittest.skipUnless(HAS_VISION, "vision extra")
    def test_colored_frame_and_oversize_template(self):
        import numpy as np

        from muplay.vision import match_multi
        frame = np.full((108, 192, 3), (0, 0, 255), dtype=np.uint8)
        with self.assertRaises(ScreenUnreadableError):
            Device()._assert_readable(frame)
        for roi in ((170, 90, 12, 10), (130, 90, 50, 10)):
            with self.assertRaises(TemplateTooLargeError):
                match_multi(frame, frame[:30, :40], roi=roi)


if __name__ == "__main__":
    unittest.main()

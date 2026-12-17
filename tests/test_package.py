"""パッケージ基盤のテスト（stdlib の unittest で動く。pytest でも実行できる）。

サンドボックス制約で OS のテンポラリ（%TEMP%）が書けないため、一時ディレクトリは
ワークスペース内の `.scratch/` に作る。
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

import muplay  # noqa: E402

#: Windows のサンドボックスでは %TEMP% が書けず、``TemporaryDirectory`` の後片付け
#: （``chmod``）も拒否されるため、ワークスペース内の_scratch を手で作る。
_SEQ = count(1)


@contextmanager
def tmpdir():
    SCRATCH.mkdir(exist_ok=True)
    path = SCRATCH / f"t{next(_SEQ)}"
    path.mkdir(parents=True, exist_ok=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


class TestPackage(unittest.TestCase):
    def test_version_string(self) -> None:
        parts = muplay.__version__.split(".")
        self.assertGreaterEqual(len(parts), 2)
        self.assertTrue(all(p.isdigit() for p in parts))

    def test_errors_share_a_base(self) -> None:
        from muplay import errors

        for name in errors.__all__:
            self.assertTrue(issubclass(getattr(errors, name), errors.MuplayError), name)

    def test_lazy_exports_resolve(self) -> None:
        for name in ("Config", "Device", "MatchResult", "load_config", "default_target", "setup_logging", "fgo"):
            self.assertTrue(hasattr(muplay, name), name)


class TestConfig(unittest.TestCase):
    def test_defaults_have_preview_on(self) -> None:
        from muplay.config import default_config

        cfg = default_config()
        self.assertTrue(cfg.damage_preview.enabled)
        self.assertTrue(cfg.damage_preview.first_run_only)
        self.assertIsNone(cfg.device.serial)

    def test_load_example(self) -> None:
        from muplay.config import load_config

        cfg = load_config(ROOT / "examples" / "fgo_farm.toml")
        self.assertEqual(cfg.device.serial, "127.0.0.1:16448")
        self.assertTrue(cfg.enemies)
        self.assertEqual(cfg.enemies[0].attr, 2)
        self.assertEqual(cfg.enemies[1].attr, -1)
        self.assertEqual(cfg.enemies[1].count, 3)
        self.assertIsNotNone(cfg.formation)
        self.assertEqual(cfg.formation.atk_slot, 2)
        self.assertEqual(len(cfg.formation.slots), 3)

    def test_preview_can_be_disabled_in_config(self) -> None:
        from muplay.config import load_config

        with tmpdir() as tmp:
            cfg = load_config(write(tmp / "off.toml", "[damage_preview]\nenabled = false\n"))
            self.assertFalse(cfg.damage_preview.enabled)

    def test_bom_toml_is_readable(self) -> None:
        import codecs

        from muplay.config import load_config

        with tmpdir() as tmp:
            path = tmp / "bom.toml"
            path.write_bytes(codecs.BOM_UTF8 + b"[damage_preview]\nenabled = false\n")
            cfg = load_config(path)
            self.assertFalse(cfg.damage_preview.enabled)

    def test_bad_attr_raises(self) -> None:
        from muplay.config import load_config
        from muplay.errors import ConfigError

        with tmpdir() as tmp:
            path = write(tmp / "bad.toml", "[[enemies]]\nname = 'x'\nattr = 9\n")
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_bad_preview_flag_raises(self) -> None:
        from muplay.config import load_config
        from muplay.errors import ConfigError

        with tmpdir() as tmp:
            path = write(tmp / "bad2.toml", "[damage_preview]\nenabled = 'no'\n")
            with self.assertRaises(ConfigError):
                load_config(path)


class TestDevicePreviewFlag(unittest.TestCase):
    def _device(self, *, config_text: str, damage_preview: bool):
        from muplay.device import Device

        with tmpdir() as tmp:
            return Device(write(tmp / "c.toml", config_text), damage_preview=damage_preview)

    def test_on_by_default(self) -> None:
        self.assertTrue(self._device(config_text="", damage_preview=True).damage_preview)

    def test_off_by_constructor(self) -> None:
        self.assertFalse(self._device(config_text="", damage_preview=False).damage_preview)

    def test_off_by_config(self) -> None:
        self.assertFalse(self._device(config_text="[damage_preview]\nenabled = false\n", damage_preview=True).damage_preview)

    def test_first_run_only_marker(self) -> None:
        device = self._device(config_text="", damage_preview=True)
        self.assertTrue(device.preview_due())
        device.mark_preview_done()
        self.assertFalse(device.preview_due())

    def test_disabled_never_due(self) -> None:
        device = self._device(config_text="[damage_preview]\nenabled = false\n", damage_preview=True)
        self.assertFalse(device.preview_due())

    def test_force_ignores_disabled(self) -> None:
        device = self._device(config_text="[damage_preview]\nenabled = false\n", damage_preview=True)
        device.mark_preview_done()
        from muplay.errors import ConfigError

        with self.assertRaises(ConfigError):  # 無効でも force=True なら計算しようとする（編成未定義でエラー）
            device.preview_damage(force=True)


class TestEmulators(unittest.TestCase):
    def test_parse_list_form(self) -> None:
        from muplay.emulators import parse_mumu_info

        text = '[{"index":0,"name":"MuMuPlayer","adb_host_ip":"127.0.0.1","adb_port":16416,"is_android_started":true}]'
        targets = parse_mumu_info(text)
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0].serial, "127.0.0.1:16416")
        self.assertTrue(targets[0].connectable)

    def test_parse_dict_form_and_not_started(self) -> None:
        from muplay.emulators import MUMU_PORT_BASE, MUMU_PORT_STRIDE, parse_mumu_info

        targets = parse_mumu_info('{"0": {"index": 1, "name": "emu2", "is_android_started": false}}')
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0].serial, f"127.0.0.1:{MUMU_PORT_BASE + MUMU_PORT_STRIDE}")
        self.assertFalse(targets[0].connectable)

    def test_tolerates_noise(self) -> None:
        from muplay.emulators import parse_mumu_info

        self.assertEqual(parse_mumu_info("no json here"), [])
        self.assertEqual(parse_mumu_info(""), [])

    def test_port_formula(self) -> None:
        from muplay.emulators import MUMU_PORT_BASE, MUMU_PORT_STRIDE

        self.assertEqual(MUMU_PORT_BASE + MUMU_PORT_STRIDE * 0, 16384)
        self.assertEqual(MUMU_PORT_BASE + MUMU_PORT_STRIDE * 8, 16640)


class TestFgoData(unittest.TestCase):
    def test_bundled_data_shape(self) -> None:
        from muplay.fgo.data import data_version, index_by_id, load_data

        data = load_data()
        self.assertEqual(len(data["svt"]), 477)
        self.assertEqual(len(data["mc"]), 28)
        self.assertEqual(len(data["cur"]), 23)
        self.assertTrue(data_version(data).startswith("20"))
        self.assertIn(800100, index_by_id(data))

    def test_santa_ids_and_growth(self) -> None:
        from muplay.fgo import find_servant, load_data
        from muplay.fgo.calc import svt_atk

        data = load_data()
        self.assertEqual(len({s["i"] for s in data["svt"]}), len(data["svt"]))
        for name, identity, attack in [
            ("ジャンヌ・ダルク・オルタ・サンタ", (488, 306500, 3, 5, 0, 90), [1784, 6723, 11545, 14834]),
            ("天草四郎〔サンタ〕", (489, 506100, 5, 4, 0, 80), [1424, 5838, 8544, 12146]),
        ]:
            with self.subTest(name=name):
                s = find_servant(data, name)
                self.assertEqual(tuple(s[k] for k in ("no", "i", "c", "r", "a", "lm")), identity)
                self.assertEqual([svt_atk(data, s, lv) for lv in (1, 50, s["lm"], 120)], attack)
                self.assertEqual([len(s[k]) for k in ("sk", "np", "ap")], [3, 1, 3])
        self.assertEqual(find_servant(data, "ジャンヌ･ダルク･オルタ･サンタ")["no"], 488)
        self.assertEqual(find_servant(data, "ジャンヌ・ダルク・オルタ・サンタ・リリィ")["no"], 141)
        self.assertEqual(find_servant(data, "天草四郎")["no"], 93)

    def test_jeanne_santa_example(self) -> None:
        from muplay.fgo import preview_min_damage

        config = muplay.load_config(ROOT / "examples/fgo_santa.toml")
        row = preview_min_damage(config)[0]
        self.assertEqual((row.np_min, row.np_multi, row.chain_min), (24842, 74526, 52042))
        self.assertEqual((row.kill_np, row.kill_chain), (0, 1))
        config.formation.attack["se"] = True
        row = preview_min_damage(config)[0]
        self.assertEqual((row.np_min, row.np_multi, row.kill_np), (37263, 111789, 1))

    def test_jeanne_santa_oc_and_post_np_crit(self) -> None:
        from muplay.fgo import compute, default_state, load_data

        state = default_state()
        state["slots"][0].update(id=306500, used=[True, True, True])
        result = compute(load_data(), state)
        self.assertEqual(result["oc"], 2)
        self.assertAlmostEqual(result["Tnp"]["card"][1], 0.35)
        self.assertAlmostEqual(result["Tnp"]["np"], 0.3)
        after = [i for i in result["items"] if i["grp"] == "npPost"]
        self.assertEqual([(i["e"]["k"], i["val"], i["on"]) for i in after], [("crit", 500, False)])

    def test_amakusa_santa_support_np(self) -> None:
        from muplay.fgo import compute, default_state, load_data

        state = default_state()
        state["slots"][0]["id"] = 506100
        state["att"].update(nplv=4, oc=5)
        state["chain"]["cards"] = ["NP", "B", "A"]
        result = compute(load_data(), state)
        self.assertIsNone(result["np"])
        self.assertEqual(result["rows"][0]["min"], 0)
        self.assertGreater(result["rows"][1]["min"], 0)
        self.assertAlmostEqual(result["Tnp"]["card"][2], 0.5)
        self.assertAlmostEqual(result["Tnp"]["atk"], 0.1)
        self.assertAlmostEqual(result["Tnp"]["crit"], 0.4)
        traits = [i for i in result["items"] if i["e"]["k"] == "pow"]
        self.assertEqual([(i["e"]["oi"][0], i["val"], i["on"]) for i in traits],
                         [(300, 288, False), (303, 288, False), (10062, 288, False)])

    def test_find_servant_by_name(self) -> None:
        from muplay.fgo.data import find_servant, load_data

        data = load_data()
        self.assertEqual(find_servant(data, "マーリン")["n"], "マーリン")
        self.assertIsNotNone(find_servant(data, "光のコヤンスカヤ"))
        self.assertIsNone(find_servant(data, "この名前のサーヴァントは居ません"))


class TestCalc(unittest.TestCase):
    def test_returns_none_without_atk_slot(self) -> None:
        from muplay.fgo.calc import compute
        from muplay.fgo.data import load_data
        from muplay.fgo.preview import default_state

        state = default_state()
        state["slots"][0]["id"] = None
        self.assertIsNone(compute(load_data(), state))

    def test_min_is_lte_avg_is_lte_max(self) -> None:
        from muplay.fgo.calc import compute
        from muplay.fgo.data import index_by_id, load_data
        from muplay.fgo.preview import default_state

        data = load_data()
        ids = index_by_id(data)
        state = default_state()
        state["slots"][0] = {"id": 800100, "ver": [0, 0, 0], "used": [False, False, False], "lv": [10, 10, 10]}
        state["atkSlot"] = 0
        state["enemy"] = {"cls": 3, "attr": 2, "aff": "auto", "spdef": 0, "hp": 120000, "n": 1}
        result = compute(data, state)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertLessEqual(result["total"]["min"], result["total"]["avg"])
        self.assertLessEqual(result["total"]["avg"], result["total"]["max"])
        self.assertIn(ids[800100]["n"], result["svt"]["n"])
        self.assertGreaterEqual(result["kill"]["chain"], 0.0)
        self.assertLessEqual(result["kill"]["chain"], 1.0)

    def test_kill_prob_endpoints(self) -> None:
        from muplay.fgo.calc import kill_prob

        self.assertEqual(kill_prob([], 1000), 0.0)
        self.assertEqual(kill_prob([{"b": 100000.0, "flat": 0}], 1), 1.0)
        # 乱数 0.9..1.099 の中に境界がある場合は 0 と 1 の間になる
        mid = kill_prob([{"b": 100.0, "flat": 0}], 95)
        self.assertGreater(mid, 0.0)
        self.assertLess(mid, 1.0)


class TestPreview(unittest.TestCase):
    def test_preview_from_example(self) -> None:
        from muplay.config import load_config
        from muplay.fgo.preview import format_preview, preview_min_damage

        rows = preview_min_damage(load_config(ROOT / "examples" / "fgo_farm.toml"))
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertIsInstance(row.chain_min, int)
            self.assertGreaterEqual(row.chain_min, 0)
            self.assertTrue(row.np_min is None or row.np_min >= 0)
            self.assertTrue(row.kill_chain is None or 0.0 <= row.kill_chain <= 1.0)
        text = format_preview(rows)
        self.assertIn("宝具最低", text)

    def test_missing_formation_raises(self) -> None:
        from muplay.config import default_config
        from muplay.errors import ConfigError
        from muplay.fgo.preview import preview_min_damage

        cfg = default_config()
        with self.assertRaises(ConfigError):
            preview_min_damage(cfg)

    def test_unknown_servant_raises(self) -> None:
        from muplay.config import Config, DamagePreviewConfig, EnemyConfig, FormationConfig
        from muplay.errors import ConfigError
        from muplay.fgo.preview import preview_min_damage

        cfg = Config(
            damage_preview=DamagePreviewConfig(),
            enemies=(EnemyConfig(name="x"),),
            formation=FormationConfig(slots=["存在しない名前"], atk_slot=0),
        )
        with self.assertRaises(ConfigError):
            preview_min_damage(cfg)

    def test_state_file_override(self) -> None:
        from muplay.config import Config, DamagePreviewConfig, EnemyConfig, FormationConfig
        from muplay.fgo.preview import default_state, preview_min_damage

        with tmpdir() as tmp:
            import json

            state = default_state()
            state["slots"][0] = {"id": 800100, "ver": [0, 0, 0], "used": [False, False, False], "lv": [10, 10, 10]}
            (tmp / "state.json").write_text(json.dumps(state), encoding="utf-8")
            cfg = Config(
                base_dir=tmp,
                damage_preview=DamagePreviewConfig(state_file="state.json"),
                enemies=(EnemyConfig(name="x", cls=3, attr=2, hp=50000),),
                formation=FormationConfig(slots=[], atk_slot=0),
            )
            rows = preview_min_damage(cfg)
            self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()

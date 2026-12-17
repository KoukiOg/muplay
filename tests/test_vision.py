"""画像認識（muplay.vision）のテスト。

cv2 が無い環境では全体をスキップする（本体は無依存なので CI 用に許容）。
一時ディレクトリは OS のテンポラリではなくワークスペース内の `.scratch/` に作る
（Windows のサンドボックスでは %TEMP% が書けないため）。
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

try:  # cv2 は extras 依存
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover
    cv2 = None  # type: ignore[assignment]
    np = None  # type: ignore[assignment]

from muplay.errors import OperationTimeout, TemplateError, TemplateNotFoundError, TemplateTooLargeError  # noqa: E402
from muplay.vision import (  # noqa: E402
    MatchResult,
    TemplateCache,
    fill_ratio,
    hsv_class,
    imdecode,
    imread_u,
    match_multi,
    match_template,
    pixel,
    wait_stable,
)

_HAS_CV2 = cv2 is not None and np is not None
_SKIP = "opencv / numpy が無いためスキップ（pip install 'muplay[dev,vision]'）"

_SEQ = count(1)


@contextmanager
def tmpdir():
    SCRATCH.mkdir(exist_ok=True)
    path = SCRATCH / f"v{next(_SEQ)}"
    path.mkdir(parents=True, exist_ok=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def canvas(width: int = 200, height: int = 120, seed: int = 7) -> np.ndarray:
    """ノイズの背景画像（BGR）。一致探索の実験用に使う。"""
    rng = np.random.default_rng(seed)
    return rng.integers(0, 256, size=(height, width, 3), dtype=np.uint8)


def patch(size: int = 20, seed: int = 11) -> np.ndarray:
    """テンプレート用の目立つ模様（市松 + 勾配）。一様だと TM_CCOEFF_NORMED が 0 になる。"""
    rng = np.random.default_rng(seed)
    tpl = rng.integers(0, 256, size=(size, size, 3), dtype=np.uint8)
    grid = ((np.arange(size)[:, None] + np.arange(size)[None, :]) % 2) * 120
    tpl[:, :, 2] = np.clip(tpl[:, :, 2] + grid, 0, 255).astype(np.uint8)
    return tpl


def paste(image: np.ndarray, tpl: np.ndarray, x: int, y: int) -> np.ndarray:
    out = image.copy()
    out[y : y + tpl.shape[0], x : x + tpl.shape[1]] = tpl
    return out


def write_png(path: Path, image: np.ndarray) -> Path:
    ok, buf = cv2.imencode(".png", image)
    assert ok
    buf.tofile(str(path))
    return path


def solid(hue: int, sat: int = 220, value: int = 220, size: int = 40) -> np.ndarray:
    """単色の BGR 画像（HSV 判定用）。``hue`` は OpenCV の 0-179。"""
    hsv = np.zeros((size, size, 3), dtype=np.uint8)
    hsv[:, :, 0] = hue
    hsv[:, :, 1] = sat
    hsv[:, :, 2] = value
    return cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)


@unittest.skipUnless(_HAS_CV2, _SKIP)
class TestRead(unittest.TestCase):
    def test_japanese_path(self) -> None:
        with tmpdir() as d:
            image = canvas(60, 40)
            target = d / "敵のスクリーンショット.png"
            write_png(target, image)
            loaded = imread_u(target)
            self.assertEqual(loaded.shape, image.shape)
            self.assertTrue(np.array_equal(loaded, image))

    def test_missing_and_undecodable(self) -> None:
        with tmpdir() as d:
            with self.assertRaises(FileNotFoundError):
                imread_u(d / "無い.png")
            bad = d / "壊れ.png"
            bad.write_bytes(b"not an image")
            with self.assertRaises(ValueError):
                imread_u(bad)

    def test_imdecode_from_bytes(self) -> None:
        image = canvas(30, 20)
        ok, buf = cv2.imencode(".png", image)
        self.assertTrue(ok)
        self.assertTrue(np.array_equal(imdecode(buf.tobytes()), image))
        with self.assertRaises(TemplateError):
            imdecode(b"")


@unittest.skipUnless(_HAS_CV2, _SKIP)
class TestMatch(unittest.TestCase):
    def test_finds_exact_placement(self) -> None:
        tpl = patch(20)
        image = paste(canvas(200, 120), tpl, 73, 41)
        result = match_template(image, tpl, threshold=0.8)
        self.assertIsInstance(result, MatchResult)
        self.assertTrue(result.found)
        self.assertEqual((result.x, result.y), (73, 41))
        self.assertGreaterEqual(result.score, 0.99)
        self.assertEqual((result.width, result.height), (20, 20))
        self.assertEqual(result.center(), (83, 51))
        self.assertIsInstance(result.x, int)
        self.assertIsInstance(result.score, float)

    def test_reports_best_score_when_not_found(self) -> None:
        image = canvas(120, 80, seed=3)
        result = match_template(image, patch(16, seed=99), threshold=0.999)
        self.assertFalse(result.found)
        self.assertLess(result.score, 0.999)
        self.assertGreater(result.score, -2.0)  # 最高得点は記録されている

    def test_roi_offset_is_absolute(self) -> None:
        tpl = patch(16)
        image = paste(canvas(200, 120, seed=5), tpl, 120, 80)
        result = match_template(image, tpl, roi=(100, 60, 100, 60), threshold=0.8)
        self.assertTrue(result.found)
        self.assertEqual((result.x, result.y), (120, 80))

    def test_roi_out_of_range_raises(self) -> None:
        image = canvas(100, 60)
        with self.assertRaises(TemplateError):
            match_template(image, patch(10), roi=(95, 55, 40, 40))
        with self.assertRaises(TemplateError):
            match_template(image, patch(10), roi=(-1, 0, 10, 10))
        with self.assertRaises(TemplateError):
            match_template(image, patch(10), roi=(0, 0, 0, 10))

    def test_template_larger_than_image_raises(self) -> None:
        with self.assertRaises(TemplateTooLargeError):
            match_template(canvas(30, 20), patch(40))
        with self.assertRaises(TemplateTooLargeError):
            match_template(canvas(60, 40), patch(40), roi=(0, 0, 30, 30))

    def test_empty_input_raises(self) -> None:
        with self.assertRaises(TemplateError):
            match_template(np.zeros((0, 0, 3), dtype=np.uint8), patch(10))
        with self.assertRaises(TemplateError):
            match_template(canvas(50, 40), np.zeros((0, 0, 3), dtype=np.uint8))

    def test_unknown_method_raises(self) -> None:
        with self.assertRaises(TemplateError):
            match_template(canvas(50, 40), patch(10), method="TM_BANANA")

    def test_multi_scale(self) -> None:
        tpl = patch(24, seed=21)
        small = cv2.resize(tpl, (18, 18), interpolation=cv2.INTER_AREA)
        image = paste(canvas(160, 100, seed=13), small, 60, 40)
        single = match_template(image, tpl, threshold=0.8, scales=(1.0,))
        self.assertFalse(single.found)
        multi = match_template(image, tpl, threshold=0.7, scales=(1.0, 0.75))
        self.assertTrue(multi.found)
        self.assertEqual((multi.x, multi.y), (60, 40))
        self.assertEqual((multi.width, multi.height), (18, 18))

    def test_alpha_template_uses_mask(self) -> None:
        base = canvas(120, 80, seed=17)
        tpl = patch(16, seed=19)
        # 背景に埋め込むが、テンプレート自体は alpha で中央だけ有効にする
        image = paste(base, tpl, 50, 30)
        rgba = np.dstack([tpl, np.full((16, 16), 255, dtype=np.uint8)])
        rgba[:4, :, 3] = 0  # 上 4 行は無効
        result = match_template(image, rgba, threshold=0.8, method="TM_SQDIFF_NORMED")
        self.assertTrue(result.found)
        self.assertEqual((result.x, result.y), (50, 30))

    def test_mask_with_unsupported_method_raises(self) -> None:
        tpl = np.dstack([patch(12), np.full((12, 12), 255, dtype=np.uint8)])
        with self.assertRaises(TemplateError):
            match_template(canvas(80, 60), tpl, method="TM_CCOEFF_NORMED")

    def test_sqdiff_inverts_score(self) -> None:
        tpl = patch(16, seed=31)
        image = paste(canvas(120, 80, seed=23), tpl, 40, 20)
        result = match_template(image, tpl, threshold=0.9, method="TM_SQDIFF_NORMED")
        self.assertTrue(result.found)
        self.assertGreaterEqual(result.score, 0.9)
        self.assertEqual((result.x, result.y), (40, 20))


@unittest.skipUnless(_HAS_CV2, _SKIP)
class TestMatchMulti(unittest.TestCase):
    def test_three_placements_no_duplicates(self) -> None:
        tpl = patch(18, seed=41)
        image = canvas(220, 120, seed=29)
        spots = [(10, 10), (90, 40), (150, 80)]
        for x, y in spots:
            image = paste(image, tpl, x, y)
        found = match_multi(image, tpl, threshold=0.9, min_distance=6)
        self.assertEqual(len(found), 3)
        self.assertEqual({(m.x, m.y) for m in found}, set(spots))
        self.assertEqual([m.score for m in found], sorted((m.score for m in found), reverse=True))

    def test_no_hit_returns_empty(self) -> None:
        found = match_multi(canvas(100, 60, seed=33), patch(16, seed=57), threshold=0.999)
        self.assertEqual(found, ())

    def test_max_count_and_roi(self) -> None:
        tpl = patch(16, seed=43)
        image = canvas(200, 100, seed=37)
        for x, y in [(10, 10), (60, 10), (110, 10), (160, 10)]:
            image = paste(image, tpl, x, y)
        limited = match_multi(image, tpl, threshold=0.9, min_distance=5, max_count=2)
        self.assertEqual(len(limited), 2)
        inside = match_multi(image, tpl, threshold=0.9, min_distance=5, roi=(0, 0, 120, 60))
        self.assertEqual({(m.x, m.y) for m in inside}, {(10, 10), (60, 10)})


@unittest.skipUnless(_HAS_CV2, _SKIP)
class TestTemplateCache(unittest.TestCase):
    def test_load_caches_and_resolves_relative(self) -> None:
        with tmpdir() as d:
            image = canvas(40, 30)
            target = write_png(d / "button.png", image)
            cache = TemplateCache(base_dir=d)
            first = cache.load("button.png")
            self.assertTrue(np.array_equal(first, image))
            # 消してもキャッシュから返る＝ファイル読み込みは 1 回だけ
            target.unlink()
            again = cache.load("button.png")
            self.assertTrue(np.array_equal(again, image))
            self.assertEqual(len(cache), 1)
            cache.clear()
            self.assertEqual(len(cache), 0)
            with self.assertRaises(TemplateNotFoundError):
                cache.load("button.png")

    def test_preflight_reports_unreadable(self) -> None:
        with tmpdir() as d:
            (d / "templates").mkdir()
            write_png(d / "templates" / "ok.png", canvas(30, 20))
            (d / "templates" / "bad.png").write_bytes(b"\x00\x01not an image")
            (d / "templates" / "note.txt").write_text("txt is not a template", encoding="utf-8")
            cache = TemplateCache(base_dir=d)
            broken = cache.preflight("templates")
            self.assertEqual([p.name for p in broken], ["bad.png"])
            self.assertEqual(len(cache), 1)  # 読めたものはキャッシュ済み

    def test_preflight_missing_directory(self) -> None:
        with tmpdir() as d:
            cache = TemplateCache(base_dir=d)
            with self.assertRaises(TemplateNotFoundError):
                cache.preflight("nope")


@unittest.skipUnless(_HAS_CV2, _SKIP)
class TestColor(unittest.TestCase):
    def test_hsv_class_cards(self) -> None:
        # バスター=赤 / クイック=緑 / アーツ=青
        self.assertEqual(hsv_class(solid(0), (0, 0, 40, 40)), "B")
        self.assertEqual(hsv_class(solid(170), (0, 0, 40, 40)), "B")
        self.assertEqual(hsv_class(solid(60), (0, 0, 40, 40)), "Q")
        self.assertEqual(hsv_class(solid(110), (0, 0, 40, 40)), "A")

    def test_hsv_class_ambiguous(self) -> None:
        gray = np.full((40, 40, 3), 128, dtype=np.uint8)
        self.assertEqual(hsv_class(gray, (0, 0, 40, 40)), "X")
        dark = solid(0, sat=20, value=20)
        self.assertEqual(hsv_class(dark, (0, 0, 40, 40)), "X")

    def test_pixel(self) -> None:
        image = canvas(30, 20, seed=61)
        self.assertEqual(pixel(image, 5, 7), tuple(int(v) for v in image[7, 5]))
        with self.assertRaises(TemplateError):
            pixel(image, 30, 0)
        with self.assertRaises(TemplateError):
            pixel(image, -1, 0)

    def test_fill_ratio_half(self) -> None:
        image = canvas(40, 20, seed=67)
        image[:, 20:] = 200  # 右半分は彩度 0（fill_ratio は数えない）
        image[:, :20] = solid(120)[: image.shape[0], :20]  # 左半分だけ青
        ratio = fill_ratio(image, (0, 0, 40, 20), hue=(95, 135))
        self.assertAlmostEqual(ratio, 0.5, delta=0.02)
        full = fill_ratio(solid(120), (0, 0, 20, 20))
        self.assertGreater(full, 0.95)
        empty = fill_ratio(np.full((20, 20, 3), 200, dtype=np.uint8), (0, 0, 20, 20))
        self.assertEqual(empty, 0.0)

    def test_fill_ratio_roi_error(self) -> None:
        with self.assertRaises(TemplateError):
            fill_ratio(canvas(30, 20), (25, 15, 20, 20))


@unittest.skipUnless(_HAS_CV2, _SKIP)
class TestWaitStable(unittest.TestCase):
    def test_returns_after_stable(self) -> None:
        frames = [canvas(20, 10, seed=i) for i in range(3)]
        frames.append(frames[-1])
        calls = {"n": 0}

        def shoot():
            frame = frames[min(calls["n"], len(frames) - 1)]
            calls["n"] += 1
            return frame

        result = wait_stable(shoot, timeout=5.0, interval=0.01, stable_count=2)
        self.assertTrue(np.array_equal(result, frames[-1]))

    def test_timeout(self) -> None:
        def shoot():
            return canvas(20, 10, seed=next(_SEQ))

        with self.assertRaises(OperationTimeout):
            wait_stable(shoot, timeout=0.2, interval=0.05)

    def test_none_raises(self) -> None:
        with self.assertRaises(TemplateError):
            wait_stable(lambda: None, timeout=0.2, interval=0.05)


if __name__ == "__main__":
    unittest.main()

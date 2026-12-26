"""画像認識。日本語パス・スコア公開・最高得点/NMS・テンプレートキャッシュ。

cv2 / numpy はこのモジュールを import したときだけ読む（本体は無依存のまま維持）。
opencv が無い環境でも ``import muplay`` は成功し、認識関数を呼んだときに
``TemplateError`` が出る。

座系はすべて ``(x, y, width, height)``。ROI は画像の絶対座標で、結果の座標も
絶対座標（ROI オフセットを戻している）なので、呼び出し側が補正する必要は無い。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import OperationTimeout, TemplateError, TemplateNotFoundError, TemplateTooLargeError

__all__ = [
    "MatchResult",
    "TemplateCache",
    "fill_ratio",
    "hsv_class",
    "imread_u",
    "imwrite_u",
    "match_multi",
    "match_template",
    "pixel",
    "wait_stable",
]

#: テンプレートとして読む拡張子（preflight の対象判定にも使う）
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff")

#: ``method`` に使える名前。TM_CCOEFF_NORMED が既定（旧 getCenterPos も同じ）。
METHODS = (
    "TM_CCOEFF_NORMED",
    "TM_SQDIFF_NORMED",
    "TM_CCORR_NORMED",
    "TM_CCOEFF",
    "TM_SQDIFF",
)

#: cv2.matchTemplate が mask を受け付けるメソッド（OpenCV の制約）。
MASK_METHODS = ("TM_SQDIFF_NORMED", "TM_CCORR_NORMED")

#: FGO のカード色（OpenCV の色相 0-179）。赤は 0 を跨るので 2 範囲。
CARD_HUES: dict[str, tuple[tuple[int, int], ...]] = {
    "B": ((165, 179), (0, 12)),   # バスター（赤）
    "Q": ((35, 85),),              # クイック（緑）
    "A": ((95, 135),),             # アーツ（青）
}


def _cv2() -> Any:
    try:
        import cv2
    except ImportError as exc:  # pragma: no cover - 実行環境依存
        raise TemplateError(
            "画像認識には opencv が必要です。pip install 'muplay[vision]' で導入してください。"
        ) from exc
    return cv2


def _np() -> Any:
    try:
        import numpy as np
    except ImportError as exc:  # pragma: no cover - 実行環境依存
        raise TemplateError(
            "画像認識には numpy が必要です。pip install 'muplay[vision]' で導入してください。"
        ) from exc
    return np


@dataclass(frozen=True)
class MatchResult:
    """マッチング結果。``score`` を公開する（旧ライブラリは内部変数 ``maxVal``  only だった）。"""

    found: bool
    x: int = 0
    y: int = 0
    score: float = 0.0
    width: int = 0
    height: int = 0
    matches: tuple[MatchResult, ...] = ()

    def center(self) -> tuple[int, int]:
        return self.x + self.width // 2, self.y + self.height // 2


def imread_u(path: str | Path, *, flags: int | None = None) -> Any:
    """日本語パスでも読める ``cv2.imread``。

    ``cv2.imread`` は ASCII 前提のため日本語パスで ``None`` を返す。既存スクリプトは
    ``np.fromfile`` + ``cv2.imdecode`` と ``os.chdir(BASE_DIR)`` で回避していたので、
    ライブラリ側で吸収する。
    """
    cv2 = _cv2()
    np = _np()

    buf = np.fromfile(str(path), dtype=np.uint8)
    if buf.size == 0:
        raise FileNotFoundError(path)
    try:
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR if flags is None else flags)
    except Exception as exc:  # cv2.error（不正なバイト列）
        raise ValueError(f"画像がデコードできません: {path}") from exc
    if img is None:
        raise ValueError(f"画像がデコードできません: {path}")
    return img


def imwrite_u(
    path: str | Path,
    image: Any,
    *,
    params: Sequence[int] | None = None,
) -> Path:
    """日本語パスでも書ける ``cv2.imwrite``。

    親ディレクトリが存在しない場合は自動で作成し、``cv2.imencode`` 経由で書き込む。
    """
    cv2 = _cv2()
    if image is None or getattr(image, "size", 0) == 0:
        raise TemplateError("保存する画像が空です")
    target = Path(path)
    ext = target.suffix.lower()
    if ext not in IMAGE_SUFFIXES:
        raise TemplateError(f"未対応の画像拡張子です: {ext or '(なし)'}（使用可能: {', '.join(IMAGE_SUFFIXES)}）")
    encode_args = [int(p) for p in params] if params is not None else []
    ok, buf = cv2.imencode(ext, image, encode_args)
    if not ok:
        raise ValueError(f"画像をエンコードできません: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(buf.tobytes())
    return target


def imdecode(buf: bytes, *, flags: int | None = None) -> Any:
    """バイト列から画像へ（``adb exec-out screencap -p`` の結果をそのまま読む）。"""
    cv2 = _cv2()
    np = _np()

    try:
        img = cv2.imdecode(np.frombuffer(buf, dtype=np.uint8), cv2.IMREAD_COLOR if flags is None else flags)
    except Exception as exc:  # cv2.error（空のバイト列など）
        raise TemplateError("スクリーンショットがデコードできません（adb の出力が空の可能性）") from exc
    if img is None:
        raise TemplateError("スクリーンショットがデコードできません（adb の出力が空の可能性）")
    return img


def _method_code(cv2: Any, method: str) -> int:
    if method not in METHODS:
        raise TemplateError(f"未知のマッチングメソッド: {method}（使用可能: {', '.join(METHODS)}）")
    return int(getattr(cv2, method))


def _invert(method: str) -> bool:
    """TM_SQDIFF 系は「小さいほど一致」なのでスコアを反転する。"""
    return method.startswith("TM_SQDIFF")


def _ensure_image(img: Any, name: str) -> Any:
    """ndim とサイズを検証してそのまま返す（色を保持する側用）。"""
    if img is None or getattr(img, "size", 0) == 0:
        raise TemplateError(f"{name} が空です")
    if img.ndim == 2:
        cv2 = _cv2()
        return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    if img.ndim != 3 or img.shape[2] not in (3, 4):
        raise TemplateError(f"{name} の形状が不正です（ndim={img.ndim}）")
    return img


def _as_color(img: Any, name: str) -> Any:
    """BGR に揃える（4 バンドの alpha は落とす）。"""
    return _ensure_image(img, name)[:, :, :3]


def _to_gray(img: Any, name: str) -> tuple[Any, Any | None]:
    """グレースケール化し、4 バンドなら alpha を mask として取り出す。"""
    cv2 = _cv2()
    if img is None or getattr(img, "size", 0) == 0:
        raise TemplateError(f"{name} が空です")
    alpha = None
    if img.ndim == 3:
        bands = img.shape[2]
        if bands == 4:
            alpha = img[:, :, 3].copy()
            img = img[:, :, :3]
        elif bands != 3:
            raise TemplateError(f"{name} のバンド数が不正です（{bands}）")
        img = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    elif img.ndim != 2:
        raise TemplateError(f"{name} の形状が不正です（ndim={img.ndim}）")
    return img, alpha


def _crop(image: Any, roi: tuple[int, int, int, int] | None) -> tuple[Any, int, int]:
    """ROI を切って (画像, xオフセット, yオフセット)。範囲外は静かに空配列にしない。"""
    if roi is None:
        return image, 0, 0
    x, y, w, h = (int(v) for v in roi)
    if w <= 0 or h <= 0:
        raise TemplateError(f"ROI の幅/高さは正の整数が必要です: {roi}")
    if x < 0 or y < 0:
        raise TemplateError(f"ROI の開始座標は 0 以上が必要です: {roi}")
    hh, ww = image.shape[:2]
    if x + w > ww or y + h > hh:
        raise TemplateError(
            f"ROI が画像範囲を超えています: roi={roi} 画像={ww}x{hh}（座標は元画像基準です）"
        )
    return image[y : y + h, x : x + w], x, y


def _score_map(image: Any, template: Any, method: str, mask: Any | None) -> Any:
    """1 組のマッチング結果（大きいほど一致するスコア）を float64 で返す。"""
    cv2 = _cv2()
    np = _np()

    if template.shape[0] > image.shape[0] or template.shape[1] > image.shape[1]:
        raise TemplateTooLargeError("テンプレートが画像（または ROI）より大きいです")
    code = _method_code(cv2, method)
    if mask is not None:
        if method not in MASK_METHODS:
            raise TemplateError(f"mask は {method} では使えません（使用可能: {', '.join(MASK_METHODS)}）")
        if int(np.count_nonzero(mask)) == 0:
            raise TemplateError("mask が全 0 です（透明部分だけを抜いたテンプレート？）")
        res = cv2.matchTemplate(image, template, code, mask=mask)
    else:
        res = cv2.matchTemplate(image, template, code)
    if res is None or getattr(res, "size", 0) == 0:
        raise TemplateTooLargeError("テンプレートが画像（または ROI）より大きいです")
    scores = res.astype("float64", copy=True)
    if _invert(method):
        scores = 1.0 - scores
    # NaN は一致ゼロとして扱う（mask 使用時に一部領域で生じることがある）
    scores[~np.isfinite(scores)] = -1.0
    return scores


def _best_score(scores: Any) -> tuple[float, int, int]:
    np = _np()
    flat = scores.ravel()
    i = int(np.argmax(flat))
    width = scores.shape[1]
    return float(flat[i]), i % width, i // width


def _passes_brightness(
    subject: Any,
    template: Any,
    x: int,
    y: int,
    w: int,
    h: int,
    min_brightness_ratio: float | None,
) -> bool:
    """ダイアログ背後の暗転ボタンを除外するため、一致領域とテンプレートの平均輝度比を確認する。"""
    if min_brightness_ratio is None:
        return True
    tpl_mean = float(template.mean())
    if tpl_mean <= 0.0:
        return True
    patch = subject[y : y + h, x : x + w]
    return float(patch.mean()) >= float(min_brightness_ratio) * tpl_mean


def match_template(
    image: Any,
    template: Any,
    *,
    threshold: float = 0.8,
    roi: tuple[int, int, int, int] | None = None,
    method: str = "TM_CCOEFF_NORMED",
    mask: Any | None = None,
    scales: tuple[float, ...] = (1.0,),
    min_brightness_ratio: float | None = None,
) -> MatchResult:
    """最高得点の 1 件を返す（旧 ``getCenterPos`` の「閾値超え先頭画素」による誤タップを修正）。

    -found 判定は ``score >= threshold``。閾値未満でも ``score`` には最高得点が入る
    （閾値調整のとき、どれだけ近かったかを見られるように）。
    - ``scales`` を渡すとテンプレートを中心に縮小拡大して最良を選ぶ（解像度差対策）。
    - ``mask`` はテンプレートの alpha を自動で使う。メソッドは TM_SQDIFF_NORMED に寄る。
    - ``min_brightness_ratio`` を指定すると、一致領域の平均輝度がテンプレート平均輝度の
      指定倍率未満（暗転ダイアログ背後など）の候補を ``found=False`` として除外する。
    """
    cv2 = _cv2()

    gray_image, _ = _to_gray(image, "image")
    gray_template, alpha = _to_gray(template, "template")
    if mask is None:
        mask = alpha
    subject, ox, oy = _crop(gray_image, roi)

    th, tw = gray_template.shape[:2]
    best: tuple[float, int, int, int, int, Any] | None = None
    for scale in scales:
        s = float(scale)
        if s <= 0:
            raise TemplateError(f"scale は正の値が必要です: {scale}")
        tpl, msk = gray_template, mask
        if s != 1.0:
            nw, nh = round(tw * s), round(th * s)
            if nw < 1 or nh < 1:
                continue
            interp = cv2.INTER_AREA if s < 1.0 else cv2.INTER_LINEAR
            tpl = cv2.resize(gray_template, (nw, nh), interpolation=interp)
            if msk is not None:
                msk = cv2.resize(mask, (nw, nh), interpolation=cv2.INTER_NEAREST)
        if tpl.shape[0] > subject.shape[0] or tpl.shape[1] > subject.shape[1]:
            continue
        scores = _score_map(subject, tpl, method, msk)
        score, x, y = _best_score(scores)
        if best is None or score > best[0]:
            best = (score, x, y, tpl.shape[1], tpl.shape[0], tpl)
    if best is None:
        raise TemplateTooLargeError(
            f"テンプレートが画像（または ROI）より大きいです: テンプレート {tw}x{th} 対象 "
            f"{subject.shape[1]}x{subject.shape[0]}"
        )
    score, x, y, w, h, best_tpl = best
    bright = _passes_brightness(subject, best_tpl, int(x), int(y), int(w), int(h), min_brightness_ratio)
    return MatchResult(
        found=bool(score >= threshold and bright),
        x=int(x + ox),
        y=int(y + oy),
        score=float(score),
        width=int(w),
        height=int(h),
    )


def _overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    """2 箱の IoU（重複度）。0 で重なり無、1 で完全一致。"""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    if inter == 0:
        return 0.0
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 1.0


def _suppressed(box: tuple[int, int, int, int], kept: list[tuple[int, int, int, int]], *, min_distance: int, overlap: float) -> bool:
    cx = box[0] + box[2] // 2
    cy = box[1] + box[3] // 2
    for other in kept:
        ox = other[0] + other[2] // 2
        oy = other[1] + other[3] // 2
        if min_distance > 0 and abs(cx - ox) <= min_distance and abs(cy - oy) <= min_distance:
            return True
        if overlap > 0 and _overlap(box, other) > overlap:
            return True
    return False


def match_multi(
    image: Any,
    template: Any,
    *,
    threshold: float = 0.8,
    min_distance: int = 1,
    max_count: int | None = None,
    roi: tuple[int, int, int, int] | None = None,
    method: str = "TM_CCOEFF_NORMED",
    mask: Any | None = None,
    overlap: float = 0.3,
    min_brightness_ratio: float | None = None,
) -> tuple[MatchResult, ...]:
    """閾値超えを全件、得点順 + Non-Maximum Suppression で重複排除して返す。

    旧 ``findManyTemplates`` は隣り合う画素を別マッチとして数えていたため、同じアイコンが
    数十件になった。ここでは IoU と中心距離で抑圧する。
    """
    np = _np()

    gray_image, _ = _to_gray(image, "image")
    gray_template, alpha = _to_gray(template, "template")
    if mask is None:
        mask = alpha
    subject, ox, oy = _crop(gray_image, roi)
    scores = _score_map(subject, gray_template, method, mask)
    th, tw = gray_template.shape[:2]
    flat = scores.ravel()

    hits = np.flatnonzero(flat >= threshold)
    if hits.size == 0:
        return ()
    order = hits[np.argsort(flat[hits])[::-1]]
    width = scores.shape[1]
    kept: list[MatchResult] = []
    boxes: list[tuple[int, int, int, int]] = []
    for i in order:
        i = int(i)
        x, y = i % width, i // width
        if not _passes_brightness(subject, gray_template, x, y, tw, th, min_brightness_ratio):
            continue
        box = (x, y, tw, th)
        if _suppressed(box, boxes, min_distance=min_distance, overlap=overlap):
            continue
        boxes.append(box)
        kept.append(
            MatchResult(
                found=True,
                x=int(x + ox),
                y=int(y + oy),
                score=float(flat[i]),
                width=tw,
                height=th,
            )
        )
        if max_count is not None and len(kept) >= int(max_count):
            break
    return tuple(kept)


class TemplateCache:
    """テンプレートのファイル I/O を 1 回に抑える（旧実装は 954 箇所の ``touchImg`` が毎回読んでいた）。"""

    def __init__(self, base_dir: str | Path | None = None) -> None:
        self.base_dir = Path(base_dir) if base_dir is not None else Path.cwd()
        self._cache: dict[str, Any] = {}

    def __len__(self) -> int:
        return len(self._cache)

    def clear(self) -> None:
        self._cache.clear()

    def _candidate(self, path: str | Path) -> Path:
        """相対パスを ``base_dir`` 基準に直すだけ（存在は確認しない）。"""
        p = Path(path)
        return p if p.is_absolute() else self.base_dir / p

    def resolve(self, path: str | Path) -> Path:
        """相対パスを ``base_dir`` 基準に解決し、存在を確認する（キャッシュ済みでも存在を見る）。"""
        p = self._candidate(path)
        if not p.exists():
            raise TemplateNotFoundError(f"テンプレートが見つかりません: {p}", path=str(p))
        return p

    def load(self, path: str | Path) -> Any:
        """テンプレートを読む（2 回目以降はファイルを開かない）。"""
        p = self._candidate(path)
        key = str(p)
        img = self._cache.get(key)
        if img is not None:
            return img
        if not p.exists():
            raise TemplateNotFoundError(f"テンプレートが見つかりません: {p}", path=str(p))
        try:
            img = imread_u(p)
        except (OSError, ValueError) as exc:
            raise TemplateError(f"テンプレートを読み込めません: {p}", path=str(p)) from exc
        self._cache[key] = img
        return img

    def preflight(self, directory: str | Path) -> list[Path]:
        """ディレクトリ内の全テンプレートが cv2 で読めるか先に確認する（実行中の落ちるを予防）。

        読めたものはキャッシュにも入れるので、本番の 1 画面目はファイル読み込みをしない。
        戻り値は読めなかったファイル一覧（空なら OK）。
        """
        root = self._candidate(directory)
        if not root.is_dir():
            raise TemplateNotFoundError(f"テンプレートディレクトリが存在しません: {root}", path=str(root))
        broken: list[Path] = []
        for p in sorted(root.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in IMAGE_SUFFIXES:
                continue
            try:
                self._cache[str(p)] = imread_u(p)
            except (OSError, ValueError):
                broken.append(p)
        return broken


def _hsv(image: Any, roi: tuple[int, int, int, int] | None) -> Any:
    cv2 = _cv2()
    color = _as_color(image, "image")
    subject, _, _ = _crop(color, roi)
    return cv2.cvtColor(subject, cv2.COLOR_BGR2HSV)


def hsv_class(image: Any, roi: tuple[int, int, int, int]) -> str:
    """ROI の色相からカード種別を判定する。``B``=バスター / ``Q``=クイック / ``A``=アーツ / ``X``=判別不能。

    彩度・明度が低い画素（黒枠・白文字・影）は数えない。FGO のカードは枠色が強いので、
    有効画素の多数決で決め、件数が少なすぎる場合は ``X`` を返す（誤判定より正直な値）。
    """
    np = _np()
    hsv = _hsv(image, roi)
    sat = hsv[:, :, 1]
    val = hsv[:, :, 2]
    hue = hsv[:, :, 0]
    valid = (sat >= 60) & (val >= 60)
    if int(np.count_nonzero(valid)) < 20:
        return "X"
    hues = hue[valid]
    counts: dict[str, int] = {}
    for label, ranges in CARD_HUES.items():
        total = 0
        for lo, hi in ranges:
            total += int(np.count_nonzero((hues >= lo) & (hues <= hi)))
        counts[label] = total
    best = max(counts.items(), key=lambda kv: kv[1])
    if best[1] < 20:
        return "X"
    return best[0]


def pixel(image: Any, x: int, y: int) -> tuple[int, int, int]:
    """1 画素の BGR。範囲外は ``TemplateError``（旧実装は numpy の IndexError がそのまま出ていた）。"""
    color = _as_color(image, "image")
    x, y = int(x), int(y)
    hh, ww = color.shape[:2]
    if not (0 <= x < ww and 0 <= y < hh):
        raise TemplateError(f"座標が画像範囲外です: ({x}, {y}) 画像={ww}x{hh}")
    b, g, r = (int(v) for v in color[y, x][:3])
    return (b, g, r)


def fill_ratio(
    image: Any,
    roi: tuple[int, int, int, int],
    *,
    hue: tuple[int, int] | None = None,
    min_saturation: int = 60,
    min_value: int = 60,
) -> float:
    """ゲージの塗り割合（0.0-1.0）。AP 残量・HP ゲージなどの読み取りに使う。

    ``hue`` を指定するとその色相範囲の画素割合、未指定なら「彩色されていて明るい画素」の割合。
    ROI が空・範囲外なら ``TemplateError``。
    """
    cv2 = _cv2()
    np = _np()
    hsv = _hsv(image, roi)
    lo = np.array([hue[0] if hue else 0, min_saturation, min_value], dtype=hsv.dtype)
    hi = np.array([hue[1] if hue else 179, 255, 255], dtype=hsv.dtype)
    mask = cv2.inRange(hsv, lo, hi)
    total = int(mask.size)
    if total == 0:
        raise TemplateError("ROI が空です")
    return float(np.count_nonzero(mask)) / float(total)


def wait_stable(
    shoot: Callable[[], Any],
    *,
    timeout: float = 30.0,
    interval: float = 0.5,
    stable_count: int = 2,
) -> Any:
    """連続 ``stable_count`` 回まったく同じ画面になるまで ``shoot`` を呼び続ける。

    攻撃アニメーション・ロードの途中のように「まだ最終画面ではない」ケースを避ける。
    ``interval`` は撮影間隔。``timeout`` で ``OperationTimeout``。
    """
    np = _np()
    deadline = time.monotonic() + timeout
    last = None
    same = 0
    while time.monotonic() < deadline:
        frame = shoot()
        if frame is None:
            raise TemplateError("画面取得失敗: shoot() が None を返しました")
        digest = np.ascontiguousarray(frame).tobytes()
        if last is not None and digest == last:
            same += 1
            if same >= max(1, stable_count):
                return frame
        else:
            same = 0
        last = digest
        time.sleep(interval)
    raise OperationTimeout(f"{timeout}s の間に画面が安定しませんでした", waited=timeout)

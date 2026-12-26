"""``Device`` — スクリプトが使う主インターフェース（旧 ``AapoManager`` の置き換え）。

スクリプト側は ``connect`` を呼ばなくてもよい。画面操作の最初に自動で接続する。
``safe=True``（既定）で、端のタップをスワイプにフォールバックする（MuMu で端の tap が
効かないケースがあるため）。
"""

from __future__ import annotations

import json
import shlex
import time
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from . import vision
from .adb import Adb
from .config import Config, EnemyConfig, load_config
from .emulators import find_adb, mumu_targets
from .errors import (
    ConfigError,
    DeviceNotFoundError,
    MuplayError,
    OperationTimeout,
    ScreenUnreadableError,
)
from .logs import get_logger
from .vision import MatchResult, TemplateCache

__all__ = ["Device", "StepReport"]

log = get_logger("device")

#: 画面が真っ黒／真っ白（FLAG_SECURE 等）の判定しきい値。画素の標準偏差がこれ以下なら異常。
FLAT_STD = 1.0

#: 端のタップをスワイプに置き換える境界（px）。
EDGE_MARGIN = 3


class StepReport:
    """``Device.run`` の実行記録。"""

    def __init__(self) -> None:
        self.steps: list[tuple[str, bool, float, str]] = []

    @property
    def ok(self) -> bool:
        return all(done for _, done, _, _ in self.steps)

    def add(self, name: str, done: bool, took: float, note: str = "") -> None:
        self.steps.append((name, bool(done), float(took), note))

    def summary(self) -> str:
        done = sum(1 for _, ok, _, _ in self.steps if ok)
        lines = [f"ステップ {done}/{len(self.steps)} 成功"]
        for name, ok, took, note in self.steps:
            mark = "OK " if ok else "NG "
            lines.append(f"  {mark}{name} ({took:.1f}s) {note}".rstrip())
        return "\n".join(lines)


class Device:
    """1 台のエミュレータ／実機に対する操作窓口。"""

    def __init__(
        self,
        config: Config | str | Path | None = None,
        *,
        serial: str | None = None,
        adb: Adb | str | Path | None = None,
        damage_preview: bool = True,
        threshold: float = 0.8,
        safe: bool = True,
        base_dir: str | Path | None = None,
    ) -> None:
        if isinstance(config, Config):
            self.config = config
            self._config_source = None
        elif config is not None:
            self.config = load_config(config)
            self._config_source = Path(config)
        else:
            self.config = Config()
            self._config_source = None
        self.base_dir = Path(base_dir) if base_dir is not None else (self.config.base_dir or Path.cwd())
        self.threshold = float(threshold)
        self.safe = bool(safe)
        self._serial = serial or self.config.device.serial or (adb.serial if adb is not None and isinstance(adb, Adb) else None) or None
        self._adb_path: Path | None = Path(adb) if isinstance(adb, (str, Path)) else None
        #: ``Adb`` でなくても、同じ顔（devices/screencap を持つオブジェクト）をそのまま使う
        #: （テストや自作 adb クライアントの差し替え用）。
        self._adb: Any = None if isinstance(adb, (str, Path)) else adb
        #: constructor 引数と設定ファイルの両方を満たしたときだけ出す
        self.damage_preview = bool(damage_preview) and bool(self.config.damage_preview.enabled)
        self.loop = self.config.loop
        self._templates = TemplateCache(self.base_dir)
        self._connected = False
        self._screen_size: tuple[int, int] | None = None
        self._size_checked_at = 0.0
        self._last_frame: Any = None
        self._last_frame_at: float = 0.0

    # ---------------------------------------------------------------- 接続
    def connect(self) -> Device:
        """adb を見つけて接続し、デバイスが居なければ ``DeviceNotFoundError``。"""
        if self._connected:
            return self
        serial = self._serial
        if self._adb is None:
            candidate = None
            if not serial:
                active = [t for t in mumu_targets(timeout=self.config.device.connect_timeout) if t.connectable]
                if len(active) > 1:
                    raise DeviceNotFoundError("起動中の MuMu が複数あります。[device] serial を指定してください")
                if active:
                    candidate = active[0]
                    serial = candidate.serial
            path = self._adb_path or self.config.device.adb or (candidate.adb if candidate else None) or find_adb()
            self._adb = Adb(serial, adb=path, timeout=self.config.device.adb_timeout)
            self._serial = serial
        adb = self._adb
        if not serial:
            known = adb.devices()
            ready = [d for d in known if d.state == "device"]
            if not ready:
                detail = ", ".join(f"{d.serial}={d.state}" for d in known)
                raise DeviceNotFoundError(
                    "adb devices に使えるデバイスがありません"
                    + (f"（見つかった: {detail}）" if detail else "。エミュレータを起動してください")
                )
            if len(ready) != 1:
                raise DeviceNotFoundError("接続可能な端末が複数あります。[device] serial を指定してください")
            serial = ready[0].serial
        if serial is None:  # 上の分岐で必ず埋まる（型のためのガード）
            raise DeviceNotFoundError("接続先が指定されていません")
        adb.serial = serial
        self._serial = serial
        if ":" in serial:
            adb.connect(serial, timeout=self.config.device.connect_timeout)
        adb.wait_for_device(timeout=self.config.device.connect_timeout)
        size = adb.screen_size()
        self._screen_size = size
        self._size_checked_at = time.monotonic()
        self._connected = True
        log.info("接続しました: %s (%sx%s, adb=%s)", serial, size[0], size[1], adb.path)
        return self

    def ensure_connected(self) -> Adb:
        """操作の前に必ず接続を確保する（スクリプトは connect を呼ばなくてよい）。"""
        if not self._connected or self._adb is None:
            self.connect()
        assert self._adb is not None
        return cast("Adb", self._adb)

    @property
    def serial(self) -> str | None:
        return self._serial

    @property
    def screen_size(self) -> tuple[int, int] | None:
        """最新のスクショ実寸、未撮影時は接続時または更新時の寸法。"""
        return self._screen_size

    def refresh_screen_size(self) -> tuple[int, int]:
        """回転や解像度の変更後に、撮影せず ADB から寸法を更新する。"""
        size = self.ensure_connected().screen_size()
        self._screen_size = size
        self._size_checked_at = time.monotonic()
        self._last_frame = None
        return size

    def close(self) -> None:
        """接続状態を捨てる（adb 自体は停止しない）。"""
        self._connected = False
        self._last_frame = None
        self._screen_size = None

    def __enter__(self) -> Device:
        return self.connect()

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------- 画面取得
    def screenshot(self, path: str | Path | None = None, *, timestamp: bool = False) -> Any:
        """画面を ndarray で返す。``path`` に保存もする（日本語パス対応）。

        ``timestamp=True`` はファイル名に秒を追加する。真っ黒／真っ白の画面は
        ``ScreenUnreadableError``（FLAG_SECURE などの検出）。
        """
        adb = self.ensure_connected()
        data = adb.screencap()
        if len(data) < 100:
            raise ScreenUnreadableError(f"スクリーンショットが短すぎます（{len(data)} バイト）: adb の出力が空")
        image = vision.imdecode(data)
        self._assert_readable(image)
        self._last_frame = image
        self._last_frame_at = time.monotonic()
        self._size_checked_at = self._last_frame_at
        self._screen_size = (int(image.shape[1]), int(image.shape[0]))
        if path is not None:
            self._save(image, Path(path), timestamp=timestamp)
        return image

    def frame(self, *, max_age: float = 0.5) -> Any:
        """直近の画面を再利用する（同一ステップで複数回認識するときの撮影回数を抑える）。"""
        if self._last_frame is None or (time.monotonic() - self._last_frame_at) > max_age:
            return self.screenshot()
        return self._last_frame

    def _assert_readable(self, image: Any) -> None:
        _, deviations = vision._cv2().meanStdDev(image)
        std = float(deviations.max())
        if std < FLAT_STD:
            raise ScreenUnreadableError(f"画面が単色です（各色の最大標準偏差 {std:.2f}）。スクショ設定を確認してください")

    def _save(self, image: Any, path: Path, *, timestamp: bool) -> None:
        if path.is_dir() or path.suffix == "":
            path.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S") if timestamp else "screen"
            target = path / f"{stamp}.png"
        else:
            if timestamp:
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                target = path.with_stem(f"{path.stem}-{stamp}")
            else:
                target = path
        try:
            vision.imwrite_u(target, image)
        except ValueError as exc:
            raise ScreenUnreadableError(f"PNG に変換できません: {target}") from exc
        log.debug("保存: %s", target)

    # ------------------------------------------------------------- 認識
    def template(self, template: str | Path) -> Any:
        """テンプレートを読む（キャッシュ付き。相対パスは設定ファイル/base_dir 基準）。"""
        return self._templates.load(template)

    def match(
        self,
        template: str | Path,
        *,
        roi: tuple[int, int, int, int] | None = None,
        threshold: float | None = None,
        method: str = "TM_CCOEFF_NORMED",
        min_brightness_ratio: float | None = None,
    ) -> MatchResult:
        """現在の画面でテンプレートを探す。見つからなくても ``found=False`` を返す。"""
        image = self.screenshot()
        return self.match_on(
            image,
            template,
            roi=roi,
            threshold=threshold,
            method=method,
            min_brightness_ratio=min_brightness_ratio,
        )

    def match_on(
        self,
        image: Any,
        template: str | Path,
        *,
        roi: tuple[int, int, int, int] | None = None,
        threshold: float | None = None,
        method: str = "TM_CCOEFF_NORMED",
        min_brightness_ratio: float | None = None,
    ) -> MatchResult:
        """既にある画像に対して認識する（1 枚のスクショを何度も使うときに便利）。"""
        tpl = self.template(template)
        th = self.threshold if threshold is None else float(threshold)
        result = vision.match_template(
            image,
            tpl,
            threshold=th,
            roi=roi,
            method=method,
            min_brightness_ratio=min_brightness_ratio,
        )
        if result.found:
            log.debug("一致 %s (%d,%d) score=%.3f", template, result.x, result.y, result.score)
        else:
            log.debug("不一致 %s score=%.3f (閾値 %.2f)", template, result.score, th)
        return result

    def find_all(
        self,
        template: str | Path,
        *,
        roi: tuple[int, int, int, int] | None = None,
        threshold: float | None = None,
        min_distance: int = 1,
        max_count: int | None = None,
        min_brightness_ratio: float | None = None,
    ) -> tuple[MatchResult, ...]:
        """現在の画面で閾値超えを全件（NMS 済み）返す。"""
        image = self.screenshot()
        tpl = self.template(template)
        th = self.threshold if threshold is None else float(threshold)
        return vision.match_multi(
            image,
            tpl,
            threshold=th,
            roi=roi,
            min_distance=min_distance,
            max_count=max_count,
            min_brightness_ratio=min_brightness_ratio,
        )

    def check_templates(self, directory: str | Path) -> list[Path]:
        """全テンプレートの存在＋cv2 可読チェック（``preflight``）。空リストなら OK。"""
        return self._templates.preflight(directory)

    # ------------------------------------------------------------- 入力
    def tap(self, x: int, y: int, *, safe: bool | None = None) -> None:
        """座標指定タップ。``safe``（既定 True）は範囲外を端に寄せ、端はスワイプに替える。"""
        adb = self.ensure_connected()
        use_safe = self.safe if safe is None else bool(safe)
        x, y = int(x), int(y)
        if use_safe:
            if time.monotonic() - self._size_checked_at > 0.5:
                self.refresh_screen_size()
            x, y = self._clamp(x, y)
            if self._near_edge(x, y):
                log.debug("端のタップをスワイプに置換: (%d,%d)", x, y)
                adb.drag(x, y, x + 1, y + 1, 40)
                return
        adb.tap(x, y)

    def touch(
        self,
        template: str | Path,
        *,
        offset: tuple[int, int] = (0, 0),
        times: int = 1,
        threshold: float | None = None,
        roi: tuple[int, int, int, int] | None = None,
        safe: bool | None = None,
        min_brightness_ratio: float | None = None,
    ) -> bool:
        """テンプレートを見つけてその中心をタップする。見つからなければ False（例外にしない）。"""
        result = self.match(
            template,
            roi=roi,
            threshold=threshold,
            min_brightness_ratio=min_brightness_ratio,
        )
        if not result.found:
            log.warning("テンプレートが見つかりません: %s (score=%.3f)", template, result.score)
            return False
        cx, cy = result.center()
        for _ in range(max(1, int(times))):
            self.tap(cx + int(offset[0]), cy + int(offset[1]), safe=safe)
        return True

    def wait_img(
        self,
        template: str | Path,
        *,
        timeout: float = 60.0,
        gone: bool = False,
        interval: float = 1.0,
        threshold: float | None = None,
        roi: tuple[int, int, int, int] | None = None,
        dump_dir: str | Path | None = None,
        min_brightness_ratio: float | None = None,
    ) -> MatchResult:
        """出現（``gone=False``）/消失（``gone=True``）まで待つ。``interval`` は撮影間隔。

        タイムアウト時は ``OperationTimeout`` に最終スコアと（``dump_dir`` を渡した場合は）
        その場面のスクショパスを載せる。
        """
        deadline = time.monotonic() + float(timeout)
        last = MatchResult(found=False)
        next_log = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            result = self.match(
                template,
                threshold=threshold,
                roi=roi,
                min_brightness_ratio=min_brightness_ratio,
            )
            last = result
            if result.found != gone:
                return result
            if time.monotonic() >= next_log:
                next_log = time.monotonic() + 10.0
                log.info("待機中: %s (最終スコア %.3f, 残り %.0fs)", template, result.score, deadline - time.monotonic())
            time.sleep(max(0.05, float(interval)))
        shot = None
        if dump_dir is not None:
            try:
                self.screenshot(Path(dump_dir), timestamp=True)
                shot = str(Path(dump_dir))
            except (MuplayError, OSError) as exc:
                log.warning("タイムアウト時のスクショ保存に失敗: %s", exc)
        raise OperationTimeout(
            f"{template} が {timeout}s の間に{'消え' if gone else '現れ'}ませんでした "
            f"(最終スコア {last.score:.3f})",
            waited=float(timeout),
            last_score=last.score,
            screenshot=shot,
        )

    def wait_stable(self, *, timeout: float = 30.0, interval: float = 0.5, stable_count: int = 2) -> Any:
        """画面が完全に止まるまで待つ（攻撃アニメーション・ロードの終わり）。"""
        return vision.wait_stable(lambda: self.screenshot(), timeout=timeout, interval=interval, stable_count=stable_count)

    def _bounds(self) -> tuple[int, int] | None:
        """タップ座標の基準 (w, h)。スクショ実寸を優先する（MuMu の横画面回転対策）。

        ``wm size`` は物理（縦）寸法を返すので、横画面の MuMu ではスクショと
        縦横が入れ替わる。テンプレ座標はスクショから来るので、基準もそれに合わせる。
        """
        frame = self._last_frame
        if frame is not None:
            return int(frame.shape[1]), int(frame.shape[0])
        return self._screen_size

    def _clamp(self, x: int, y: int) -> tuple[int, int]:
        bounds = self._bounds()
        if bounds is None:
            return x, y
        w, h = bounds
        cx = min(max(x, 1), w - 2)
        cy = min(max(y, 1), h - 2)
        if (cx, cy) != (x, y):
            log.warning("タップ座標が画面範囲外なので補正しました: (%d,%d) -> (%d,%d) 画面 %dx%d", x, y, cx, cy, w, h)
        return cx, cy

    def _near_edge(self, x: int, y: int) -> bool:
        bounds = self._bounds()
        if bounds is None:
            return False
        w, h = bounds
        return min(x, y, w - 1 - x, h - 1 - y) <= EDGE_MARGIN

    def swipe(self, x1: int, y1: int, x2: int, y2: int, *, ms: int = 300) -> None:
        adb = self.ensure_connected()
        adb.drag(int(x1), int(y1), int(x2), int(y2), int(ms))

    def pinch(self, cx: int, cy: int, *, out: bool, distance: int = 200, ms: int = 300) -> None:
        """ピンチ（拡大/縮小）の近似。``out=True`` で拡大方向（中心から外へ払う）。

        adb の ``input`` はマルチタッチ非対応なので、左右 2 本の swipe を順に送る。
        ジスチャとしてまとまらないアプリでは、地図拡大くらいにしか使えない。
        """
        adb = self.ensure_connected()
        near, far = (40, int(distance)) if out else (int(distance), 40)
        adb.pinch((int(cx), int(cy)), near, far, int(ms))

    def key(self, key: str | int) -> None:
        """キーイベント（``BACK`` などの名前または KeyCode）。"""
        adb = self.ensure_connected()
        adb.keyevent(key)

    def type_text(self, text: str) -> None:
        """テキスト入力（ADBkeyboard があればそれ、無ければ ``input text``）。"""
        adb = self.ensure_connected()
        adb.input_text(text)

    def app_start(self, package: str, activity: str | None = None) -> None:
        """アプリを起動する。``activity`` が無ければ launcher カテゴリで起こす。"""
        adb = self.ensure_connected()
        if activity:
            adb.start(f"{package}/{activity}")
        else:
            adb.shell(f"monkey -p {shlex.quote(package)} -c android.intent.category.LAUNCHER 1")

    def app_stop(self, package: str) -> None:
        adb = self.ensure_connected()
        adb.stop(package)

    def app_current(self) -> str:
        """最前面にある ``package/activity`` を返す（アプリ落ち・画面遷移の検知）。"""
        adb = self.ensure_connected()
        return adb.current_activity()

    def require_app(self, package: str, *, message: str | None = None) -> str:
        """最前面のアプリが ``package`` と一致することを確認し、違えば ``MuplayError``。"""
        current = self.app_current()
        if current.partition("/")[0] != package:
            raise MuplayError(message or f"対象アプリ ({package}) が最前面にありません（現在: {current or '不明'}）")
        return current

    # ------------------------------------------------------------- ループ
    def run(self, steps: Sequence[Callable[[Device], Any]], *, rounds: int = 1, stop_on_fail: bool | None = None) -> StepReport:
        """与えられたステップを順に実行する（周回処理の最小形）。

        各ステップは ``Device`` を受け取り、真を返せば成功・偽/例外なら失敗。
        ``stop_on_fail`` 省略時は設定の ``[loop] stop_on_fail`` に従う。
        初回はステップ開始前に火力プレビューを出す（編成と敵が揃っていれば。
        ``damage_preview=False`` または ``[damage_preview] enabled = false`` で無効）。
        """
        self.ensure_connected()
        self._auto_preview()
        stop = self.loop.stop_on_fail if stop_on_fail is None else bool(stop_on_fail)
        report = StepReport()
        for _ in range(max(1, int(rounds))):
            for step in steps:
                name = getattr(step, "__name__", "step")
                started = time.monotonic()
                try:
                    done = bool(step(self))
                    note = ""
                except MuplayError as exc:
                    done, note = False, f"{type(exc).__name__}: {exc}"
                    log.warning("ステップ失敗: %s (%s)", name, note)
                report.add(name, done, time.monotonic() - started, note)
                if not done and stop:
                    log.warning("stop_on_fail で中断しました")
                    return report
        return report

    # ------------------------------------------------------- 火力プレビュー
    def preview_due(self) -> bool:
        """今プレビューを出すタイミングか（``first_run_only`` 既定 True では初回だけ）。"""
        if not self.damage_preview:
            return False
        if not self.config.damage_preview.first_run_only:
            return True
        marker = self._marker_path()
        return marker is None or not marker.exists()

    def _auto_preview(self) -> str:
        """``run()`` 開始時の自動プレビュー。編成・敵が揃っていれば計算して出力する。

        編成または敵が未設定なら静かにスキップし、通常自動操作を邪魔しない。
        計算に失敗しても例外は警告ログに変換して周回を止めない。
        """
        if not self.preview_due():
            return ""
        formation = self.config.formation
        if ((formation is None or not formation.slots) and not self.config.damage_preview.state_file) or not self.config.enemies:
            log.debug("火力プレビューをスキップしました: [formation] または [[enemies]] が未設定")
            return ""
        try:
            return self.preview_damage()
        except (MuplayError, OSError, ValueError, TypeError, LookupError, ArithmeticError) as exc:
            log.warning("火力プレビューを出せませんでした: %s（周回は続けます）", exc)
            return ""

    def mark_preview_done(self) -> None:
        marker = self._marker_path()
        if marker is None:
            return
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(
            json.dumps({"completed_at": datetime.now().isoformat(timespec="seconds")}) + "\n",
            encoding="utf-8",
        )

    def _marker_path(self) -> Path | None:
        if self.config is None:
            return None
        marker = self.config.damage_preview.marker
        if marker is None:
            return None
        path = Path(marker)
        return path if path.is_absolute() else self.base_dir / path

    def preview_damage(self, enemies: Iterable[EnemyConfig] | None = None, *, force: bool = False) -> str:
        """敵ごとの予想最低火力を文字列で返す（CLI の ``preview`` と同じ書式）。

        無効化されている場合は空文字（通常利用では無効を尊重する）。``force=True`` は
        初回判定（marker）と無効化の両方を無視して今すぐ計算する — 設定の検証用。
        """
        if not self.damage_preview and not force:
            return ""
        if not (force or self.preview_due()):
            log.debug("火力プレビューは初回のみなのでスキップ")
            return ""
        if self.config is None:
            raise ConfigError("火力プレビューには編成と敵の設定が必要です。Device(config=...) に TOML を渡してください。")
        use = list(enemies) if enemies is not None else self.config.enemies
        if not use:
            raise ConfigError("[[enemies]] が設定されていないため予想最低火力を出せません。TOML に [[enemies]] を追加してください。")

        from .fgo.preview import format_preview, preview_header, preview_min_damage  # 遅延 import（数値計算のみ）

        try:
            rows = preview_min_damage(self.config, tuple(use))
        except (ValueError, TypeError, LookupError, ArithmeticError, OSError) as exc:
            raise ConfigError(f"火力プレビューの入力を確認してください: {exc}") from exc
        text = format_preview(rows, header=preview_header(self.config) or None)
        for line in text.splitlines():
            log.info(line)
        self.mark_preview_done()
        return text

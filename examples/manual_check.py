r"""手動確認用 CLI。MuMuPlayer の実機を 1 ファイルの引数指定だけで試せる。

    python -X utf8 examples/manual_check.py info
    python -X utf8 examples/manual_check.py shot .scratch/live/screen.png
    python -X utf8 examples/manual_check.py crop templates/attack.png 700 900 180 70
    python -X utf8 examples/manual_check.py match templates/attack.png --threshold 0.8
    python -X utf8 examples/manual_check.py match templates/attack.png --all
    python -X utf8 examples/manual_check.py tap 960 540
    python -X utf8 examples/manual_check.py tap 1 5 --no-safe
    python -X utf8 examples/manual_check.py key BACK
    python -X utf8 examples/manual_check.py swipe 960 810 960 486 --ms 300
    python -X utf8 examples/manual_check.py --config examples/fgo_farm.toml preview --force
    python -X utf8 examples/manual_check.py --config examples/fgo_farm.toml run --rounds 2

`--config` / `--serial` はサブコマンドより前に置く（argparse の都合）。省略すると
MuMu を自動検出し、設定は「火力プレビュー ON（初回のみ）」の既定になる。
入力操作（tap / key / swipe）は adb に実際に届いた内容を `send=` で表示するので、
範囲外補正や端のスワイプ置換を目で確認できる。
画像を使う操作（shot / crop / match）は numpy / opencv が必要（`muplay[vision]`）。
"""
from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
_pydeps = ROOT / ".scratch" / "pydeps"  # ソースツリーで cv2 を探す（pip install 済みなら不要）
if _pydeps.is_dir() and str(_pydeps) not in sys.path:
    sys.path.append(str(_pydeps))

from muplay import Device, MuplayError, setup_logging  # noqa: E402
from muplay.logs import get_logger  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="manual_check.py", description="muplay 手動確認 CLI")
    parser.add_argument("--config", help="TOML 設定（[formation] / [[enemies]] を読む）")
    parser.add_argument("--serial", help="接続先（例 127.0.0.1:16448）。省略で MuMu 自動検出")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("info", help="接続・寸法・点灯・回転・プレビュー状態をまとめて出す")

    shot = sub.add_parser("shot", help="スクショ（数値だけ見るなら path 省略）")
    shot.add_argument("path", nargs="?", default=None)

    crop = sub.add_parser("crop", help="スクショからテンプレートを切り出して save + 自己照合")
    crop.add_argument("path")
    crop.add_argument("x", type=int)
    crop.add_argument("y", type=int)
    crop.add_argument("w", type=int)
    crop.add_argument("h", type=int)
    crop.add_argument("--threshold", type=float, default=None)

    match = sub.add_parser("match", help="テンプレート照合（--all で NMS 付き全件）")
    match.add_argument("template")
    match.add_argument("--threshold", type=float, default=None)
    match.add_argument("--all", action="store_true")

    tap = sub.add_parser("tap", help="座標タップ（safe 既定 On。--no-safe で素の tap）")
    tap.add_argument("x", type=int)
    tap.add_argument("y", type=int)
    tap.add_argument("--no-safe", action="store_true")

    key = sub.add_parser("key", help="キーイベント（BACK / KEYCODE_HOME など）")
    key.add_argument("key")

    swipe = sub.add_parser("swipe", help="スワイプ")
    swipe.add_argument("x1", type=int)
    swipe.add_argument("y1", type=int)
    swipe.add_argument("x2", type=int)
    swipe.add_argument("y2", type=int)
    swipe.add_argument("--ms", type=int, default=300)

    preview = sub.add_parser("preview", help="火力プレビュー表（--force は無効化と初回判定を無視）")
    preview.add_argument("--force", action="store_true")

    run = sub.add_parser("run", help="Device.run() の最小動作確認（初回プレビューも走る）")
    run.add_argument("--rounds", type=int, default=1)
    run.add_argument("--template", help="ステップ内容。省略時は noop ステップ")
    return parser


#: 実機接続が不要なコマンド（火力計算だけなら MuMuPlayer を起動していなくてよい）
OFFLINE = frozenset({"preview"})


def instrument(dev: Device) -> list[tuple[object, ...]]:
    """adb の tap / drag を記録する（素の tap が届いたか、置換が起きたかを目で見るため）。"""
    adb = dev.ensure_connected()
    sent: list[tuple[object, ...]] = []
    tap, drag = adb.tap, adb.drag
    adb.tap = lambda x, y, _t=tap: (sent.append(("tap", int(x), int(y))), _t(x, y))[1]  # type: ignore[method-assign]
    adb.drag = lambda x1, y1, x2, y2, ms=400, _d=drag: (  # type: ignore[method-assign]
        sent.append(("drag", int(x1), int(y1), int(x2), int(y2), int(ms))),
        _d(x1, y1, x2, y2, ms),
    )[1]
    return sent


def cmd_info(dev: Device, args: argparse.Namespace) -> int:
    adb = dev.ensure_connected()
    print(f"serial={dev.serial} screen_size={dev.screen_size} adb={adb.path}")
    print(f"power_on={adb.power_state()} rotation={adb.rotation()}")
    print(f"activity={dev.app_current()}")
    img = dev.screenshot()
    print(f"screenshot: shape={img.shape}（幅 {img.shape[1]} × 高さ {img.shape[0]}）")
    print(f"damage_preview={dev.damage_preview} preview_due={dev.preview_due()} base_dir={dev.base_dir}")
    marker = dev.config.damage_preview.marker
    if marker:
        path = Path(marker)
        target = path if path.is_absolute() else dev.base_dir / path
        print(f"marker={target} exists={target.exists()}")
    else:
        print("marker=なし（毎回出す設定）")
    templates = dev.base_dir / "templates"
    print(f"preflight: {dev.check_templates(templates) if templates.is_dir() else 'templates/ が無いので未チェック'}")
    return 0


def cmd_shot(dev: Device, args: argparse.Namespace) -> int:
    img = dev.screenshot(args.path) if args.path else dev.screenshot()
    print(f"shape={img.shape} dtype={img.dtype} mean={float(img.mean()):.1f} std={float(img.std()):.1f}")
    if args.path:
        print(f"saved: {args.path} ({Path(args.path).stat().st_size:,} bytes)")
    return 0


def cmd_crop(dev: Device, args: argparse.Namespace) -> int:
    import cv2
    import numpy as np

    img = dev.screenshot()
    h, w = img.shape[:2]
    if args.x < 0 or args.y < 0 or args.x + args.w > w or args.y + args.h > h:
        print(f"範囲外: 画面は幅 {w} × 高さ {h}（x+w <= {w}, y+h <= {h} の範囲で指定してください）", file=sys.stderr)
        return 2
    patch = img[args.y : args.y + args.h, args.x : args.x + args.w]
    ok, buf = cv2.imencode(".png", patch)
    if not ok:
        print("PNG に変換できません", file=sys.stderr)
        return 2
    path = Path(args.path)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.array(buf).tofile(str(path))  # 日本語パスでも書ける
    print(f"saved: {path} shape={patch.shape} ({path.stat().st_size:,} bytes)")
    result = dev.match(path, threshold=args.threshold)
    print(f"自己照合: found={result.found} xy=({result.x},{result.y}) score={result.score:.3f} 期待=({args.x},{args.y})")
    return 0


def cmd_match(dev: Device, args: argparse.Namespace) -> int:
    if args.all:
        many = dev.find_all(args.template, threshold=args.threshold)
        print(f"find_all: {len(many)} 件")
        for hit in many[:20]:
            print(f"  ({hit.x},{hit.y}) score={hit.score:.3f}")
        return 0 if many else 1
    result = dev.match(args.template, threshold=args.threshold)
    print(f"match: found={result.found} xy=({result.x},{result.y}) score={result.score:.3f}")
    return 0 if result.found else 1


def cmd_tap(dev: Device, args: argparse.Namespace) -> int:
    sent = instrument(dev)
    dev.tap(args.x, args.y, safe=not args.no_safe)
    print(f"tap({args.x},{args.y}) safe={not args.no_safe} screen_size={dev.screen_size} send={sent}")
    return 0


def cmd_key(dev: Device, args: argparse.Namespace) -> int:
    dev.key(args.key)
    print(f"key({args.key}) 送信完了 activity={dev.app_current()}")
    return 0


def cmd_swipe(dev: Device, args: argparse.Namespace) -> int:
    sent = instrument(dev)
    dev.swipe(args.x1, args.y1, args.x2, args.y2, ms=args.ms)
    print(f"swipe({args.x1},{args.y1})->({args.x2},{args.y2}) ms={args.ms} send={sent}")
    return 0


def cmd_preview(dev: Device, args: argparse.Namespace) -> int:
    text = dev.preview_damage(force=args.force)
    print(text or "（出さない: 無効化されているか、初回のみ設定でマーカーが既に存在する）")
    return 0


def cmd_run(dev: Device, args: argparse.Namespace) -> int:
    log = get_logger("manual")

    def step(device: Device) -> bool:
        if args.template:
            return device.touch(args.template)
        log.info("noop ステップ（接続と初回プレビューの動作確認用）")
        return True

    report = dev.run([step], rounds=args.rounds)
    print(report.summary())
    return 0 if report.ok else 1


HANDLERS: dict[str, Callable[[Device, argparse.Namespace], int]] = {
    "info": cmd_info,
    "shot": cmd_shot,
    "crop": cmd_crop,
    "match": cmd_match,
    "tap": cmd_tap,
    "key": cmd_key,
    "swipe": cmd_swipe,
    "preview": cmd_preview,
    "run": cmd_run,
}


def main(argv: list[str] | None = None) -> int:
    setup_logging()
    args = build_parser().parse_args(argv)
    if args.cmd == "preview":
        # 表は stdout に 1 回だけ出す（logger の INFO と二重に出さない）
        logging.getLogger("muplay").setLevel(logging.WARNING)
    try:
        device = Device(args.config, serial=args.serial)
        if args.cmd not in OFFLINE:
            device.connect()
        return HANDLERS[args.cmd](device, args)
    except MuplayError as exc:
        print(f"エラー: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

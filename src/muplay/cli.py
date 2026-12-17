"""環境診断と火力プレビューのコマンドラインツール。"""

from __future__ import annotations

import argparse
import logging
import platform
import sys

from . import __version__
from .emulators import find_adb, mumu_manager, mumu_targets
from .errors import AdbNotFoundError, MuplayError

__all__ = ["main"]


def _optional(module_name: str) -> str:
    try:
        module = __import__(module_name)
    except Exception as exc:  # pragma: no cover - 環境依存
        return f"未導入 ({exc.__class__.__name__})"
    return getattr(module, "__version__", "導入済み")


def doctor() -> int:
    """Python / adb / MuMu / 画像依存 / 同梱データの状態を出す。"""
    print(f"muplay {__version__}")
    print(f"python: {sys.version.split()[0]} ({platform.platform()})")
    print(f"utf8 stdout: {sys.stdout.encoding}")
    try:
        print(f"adb: {find_adb()}")
    except AdbNotFoundError as exc:
        print(f"adb: {exc}")
    manager = mumu_manager()
    print(f"MuMuManager: {manager or '見つかりません'}")
    targets = mumu_targets()
    if not targets:
        print("MuMu インスタンス: 検出されません（起動していますか？）")
    for target in targets:
        print(f"  - {target.serial}  name={target.name} started={target.started} adb={target.adb}")
    print(f"numpy: {_optional('numpy')}")
    print(f"cv2: {_optional('cv2')}")
    try:
        from .fgo.data import DATA_PATH, data_version, load_data

        data = load_data()
        print(f"fgo-data: ver={data_version(data)} svt={len(data['svt'])} mc={len(data['mc'])} cur={len(data['cur'])} @ {DATA_PATH}")
    except Exception as exc:
        print(f"fgo-data: 読み込み失敗 {exc!r}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="muplay", description="Android 自動操作 + FGO 火力計算機")
    parser.add_argument("--version", action="version", version=f"muplay {__version__}")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("doctor", help="環境自己診断（adb / MuMu / 依存 / データ）")
    preview = sub.add_parser("preview", help="編成 × 各敵の予想最低火力表を出す")
    preview.add_argument("--config", required=True)
    preview.add_argument("--force", action="store_true", help="初回判定を無視して必ず出す")

    args = parser.parse_args(argv)
    try:
        if args.command == "doctor" or args.command is None:
            return doctor()
        if args.command == "preview":
            from .config import load_config
            from .device import Device

            device = Device(load_config(args.config), damage_preview=True)
            logging.getLogger("muplay").setLevel(logging.WARNING)
            text = device.preview_damage(force=args.force)
            print(text or "（無効または初回表示済みです。再表示には --force を指定してください）")
            return 0
        parser.error("未対応のコマンドです")
    except MuplayError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

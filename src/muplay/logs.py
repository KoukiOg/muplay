"""ロギングの一元設定。スクリプト側で ``logging.basicConfig`` を書かないで済ませるため。"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

__all__ = ["get_logger", "setup_logging"]

_CONFIGURED = False


def setup_logging(
    *,
    level: str | int = "INFO",
    file: str | Path | None = None,
    max_bytes: int = 5 * 1024 * 1024,
    backups: int = 3,
    console: bool = True,
    force: bool = False,
) -> logging.Logger:
    """コンソール（UTF-8）と任意のローテーションファイルにログを出す。

    既存ハンドラには触らず、muplay の logger だけを設定する。2 回目は no-op（``force=True`` で再設定）。
    """
    global _CONFIGURED
    logger = logging.getLogger("muplay")
    if _CONFIGURED and not force:
        return logger

    if isinstance(level, str):
        level_value = getattr(logging, level.upper(), logging.INFO)
    else:
        level_value = int(level)
    logger.setLevel(level_value)
    logger.propagate = False

    if force:
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()

    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")

    if console:
        stream = sys.stderr if sys.stderr.encoding and "utf" in sys.stderr.encoding.lower() else sys.stdout
        handler = logging.StreamHandler(stream)
        handler.setFormatter(fmt)
        logger.addHandler(handler)

    if file is not None:
        path = Path(file)
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8")
        file_handler.setFormatter(fmt)
        logger.addHandler(file_handler)

    _CONFIGURED = True
    return logger


def get_logger(name: str | None = None) -> logging.Logger:
    """``muplay`` 名前空間の logger（未設定ならコンソール INFO で初期化する）。"""
    if not _CONFIGURED:
        setup_logging()
    return logging.getLogger("muplay" if not name else f"muplay.{name}")

"""FGO の火力計算と編成プレビュー。画像認識ライブラリは不要。"""

from __future__ import annotations

from typing import Any

__all__ = [
    "DATA_PATH",
    "build_state",
    "compute",
    "data_version",
    "default_state",
    "describe_state",
    "find_servant",
    "format_preview",
    "load_data",
    "preview_header",
    "preview_min_damage",
]

_LAZY: dict[str, tuple[str, str]] = {
    "DATA_PATH": ("data", "DATA_PATH"),
    "load_data": ("data", "load_data"),
    "data_version": ("data", "data_version"),
    "find_servant": ("data", "find_servant"),
    "compute": ("calc", "compute"),
    "resolve_formation": ("preview", "build_state"),
    "build_state": ("preview", "build_state"),
    "describe_state": ("preview", "describe_state"),
    "default_state": ("preview", "default_state"),
    "preview_min_damage": ("preview", "preview_min_damage"),
    "preview_header": ("preview", "preview_header"),
    "format_preview": ("preview", "format_preview"),
}


def __getattr__(name: str) -> Any:  # PEP 562
    target = _LAZY.get(name)
    if target is None:
        raise AttributeError(f"module 'muplay.fgo' has no attribute {name!r}")
    import importlib

    return getattr(importlib.import_module(f"muplay.fgo.{target[0]}"), target[1])

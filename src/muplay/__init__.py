"""muplay — Android 自動操作（MuMuPlayer 対応）＋ FGO 火力計算機。

重い依存（numpy / opencv）は ``muplay.vision`` / ``muplay.device`` を使ったときだけ読む。
"""

from __future__ import annotations

from typing import Any

__version__ = "0.2.0"

__all__ = [
    "AdbError",
    "AdbNotFoundError",
    "AdbTimeoutError",
    "Config",
    "ConfigError",
    "Device",
    "DeviceConfig",
    "DeviceNotFoundError",
    "DiscordConfig",
    "EmulatorTarget",
    "EnemyConfig",
    "MatchResult",
    "MuplayError",
    "OperationTimeout",
    "ScreenUnreadableError",
    "TemplateError",
    "TemplateNotFoundError",
    "__version__",
    "default_config",
    "default_target",
    "fgo",
    "find_adb",
    "imwrite_u",
    "load_config",
    "load_discord_config",
    "mumu_targets",
    "send_discord",
    "setup_logging",
]

_LAZY: dict[str, str] = {
    "Device": "muplay.device",
    "DiscordConfig": "muplay.notify",
    "MatchResult": "muplay.vision",
    "default_target": "muplay.emulators",
    "find_adb": "muplay.emulators",
    "imwrite_u": "muplay.vision",
    "mumu_targets": "muplay.emulators",
    "EmulatorTarget": "muplay.emulators",
    "Config": "muplay.config",
    "DeviceConfig": "muplay.config",
    "EnemyConfig": "muplay.config",
    "default_config": "muplay.config",
    "load_config": "muplay.config",
    "load_discord_config": "muplay.notify",
    "send_discord": "muplay.notify",
    "setup_logging": "muplay.logs",
}

_ERRORS: dict[str, str] = {
    "MuplayError": "muplay.errors",
    "ConfigError": "muplay.errors",
    "AdbError": "muplay.errors",
    "AdbNotFoundError": "muplay.errors",
    "AdbTimeoutError": "muplay.errors",
    "DeviceNotFoundError": "muplay.errors",
    "ScreenUnreadableError": "muplay.errors",
    "TemplateError": "muplay.errors",
    "TemplateNotFoundError": "muplay.errors",
    "OperationTimeout": "muplay.errors",
}


def __getattr__(name: str) -> Any:  # PEP 562
    if name in _ERRORS:
        from . import errors

        return getattr(errors, name)
    if name == "fgo":
        from importlib import import_module

        return import_module("muplay.fgo")
    if name in _LAZY:
        import importlib

        return getattr(importlib.import_module(_LAZY[name]), name)
    raise AttributeError(f"module 'muplay' has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(__all__) | {name for name in _LAZY if not name.startswith("_")})

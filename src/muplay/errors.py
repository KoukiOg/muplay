"""muplay が送出する例外。呼び出し側は ``MuplayError`` だけを捕まえればよい。"""

from __future__ import annotations

__all__ = [
    "AdbError",
    "AdbNotFoundError",
    "AdbTimeoutError",
    "ConfigError",
    "DeviceNotFoundError",
    "MuplayError",
    "OperationTimeout",
    "ScreenUnreadableError",
    "TemplateError",
    "TemplateNotFoundError",
    "TemplateTooLargeError",
]


class MuplayError(Exception):
    """すべての muplay 例外の基底。"""


class ConfigError(MuplayError):
    """設定ファイル（TOML）が不正、または必須キーが無い。"""


class AdbError(MuplayError):
    """adb の実行が失敗した、または戻り値が期待と違った。"""

    def __init__(self, message: str, *, argv: list[str] | None = None, code: int | None = None, stderr: str = "") -> None:
        super().__init__(message)
        self.argv = argv or []
        self.code = code
        self.stderr = stderr


class AdbNotFoundError(AdbError):
    """adb 実行ファイルが見つからなかった。"""


class AdbTimeoutError(AdbError):
    """adb がタイムアウトした（adb ハング時の永久停止を防ぐ）。"""


class DeviceNotFoundError(MuplayError):
    """指定したデバイスが ``adb devices`` に居ない、または unauthorized/offline。"""


class ScreenUnreadableError(MuplayError):
    """スクショが読めない、または真っ黒／真っ白（FLAG_SECURE など）。"""


class TemplateError(MuplayError):
    """テンプレート画像の読み込み・検証に失敗した。"""

    def __init__(self, message: str, *, path: str | None = None) -> None:
        super().__init__(message)
        self.path = path


class TemplateNotFoundError(TemplateError):
    """テンプレートファイルが存在しない、または cv2 でデコードできない。"""


class TemplateTooLargeError(TemplateError):
    """テンプレートがベース画像より大きい（OpenCV の英語例外よりマシなエラーにする）。"""


class OperationTimeout(MuplayError):
    """``wait_img`` 等の待ち処理がタイムアウトした。"""

    def __init__(self, message: str, *, waited: float | None = None, last_score: float | None = None, screenshot: str | None = None) -> None:
        super().__init__(message)
        self.waited = waited
        self.last_score = last_score
        self.screenshot = screenshot

"""Discord Webhook 通知。標準ライブラリのみで動作し、送信失敗時も例外を外へ出さない。"""

from __future__ import annotations

import json
import os
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from .logs import get_logger

__all__ = [
    "DiscordConfig",
    "build_discord_payload",
    "load_discord_config",
    "send_discord",
]

log = get_logger("notify")


@dataclass(frozen=True)
class DiscordConfig:
    """Discord Webhook 通知の設定。"""

    webhook_url: str = ""
    mention: str = ""

    @property
    def enabled(self) -> bool:
        return bool(self.webhook_url)


def load_discord_config(
    path: str | Path | None = None,
    *,
    env_url: str = "MUPLAY_DISCORD_WEBHOOK",
    env_mention: str = "MUPLAY_DISCORD_MENTION",
) -> DiscordConfig:
    """設定ファイル（JSON または Webhook URL のみ）と環境変数から ``DiscordConfig`` を読む。"""
    url = ""
    mention = ""
    if path is not None:
        file_path = Path(path)
        if file_path.is_file():
            raw = file_path.read_text(encoding="utf-8-sig").strip()
            if raw.startswith("{"):
                data = json.loads(raw)
                if isinstance(data, dict):
                    url = str(data.get("webhook_url") or "").strip()
                    mention = str(data.get("mention") or "").strip()
            else:
                url = raw
    env_webhook = os.getenv(env_url, "").strip()
    if env_webhook and not url:
        url = env_webhook
    env_mention_val = os.getenv(env_mention)
    if env_mention_val is not None and not mention:
        mention = env_mention_val.strip()
    return DiscordConfig(webhook_url=url, mention=mention)


def build_discord_payload(
    message: str,
    image_bytes: bytes | None = None,
    *,
    filename: str = "screenshot.png",
    user_agent: str = "muplay/0.2",
) -> tuple[bytes, dict[str, str]]:
    """Discord Webhook 送信用の ``(body, headers)`` を組み立てる。"""
    if image_bytes is None:
        body = json.dumps({"content": message}).encode("utf-8")
        headers = {"Content-Type": "application/json", "User-Agent": user_agent}
        return body, headers
    boundary = uuid4().hex
    parts = [
        f"--{boundary}\r\n".encode("ascii"),
        b'Content-Disposition: form-data; name="payload_json"\r\n',
        b"Content-Type: application/json\r\n\r\n",
        json.dumps({"content": message}).encode("utf-8"),
        b"\r\n",
        f"--{boundary}\r\n".encode("ascii"),
        f'Content-Disposition: form-data; name="files[0]"; filename="{filename}"\r\n'.encode(),
        b"Content-Type: image/png\r\n\r\n",
        image_bytes,
        b"\r\n",
        f"--{boundary}--\r\n".encode("ascii"),
    ]
    headers = {
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "User-Agent": user_agent,
    }
    return b"".join(parts), headers


def _encode_image(image: Any) -> bytes:
    if isinstance(image, (bytes, bytearray, memoryview)):
        return bytes(image)
    from .vision import _cv2

    cv2 = _cv2()
    ok, encoded = cv2.imencode(".png", image)
    if not ok:
        raise ValueError("通知画像の PNG 変換に失敗しました")
    return bytes(encoded.tobytes())


def send_discord(
    config: DiscordConfig | str,
    message: str,
    image: Any = None,
    *,
    filename: str = "screenshot.png",
    timeout: float = 15.0,
) -> bool:
    """Discord Webhook へメッセージ（任意で PNG 画像付き）を送る。

    ``image`` は PNG バイト列または OpenCV/NumPy 画像配列を受け取る。
    失敗時は例外を外に出さず警告ログを残して ``False`` を返す。
    """
    cfg = DiscordConfig(webhook_url=config.strip()) if isinstance(config, str) else config
    if not cfg.enabled:
        return False
    content = f"{cfg.mention} {message}".strip() if cfg.mention else message
    try:
        image_bytes = _encode_image(image) if image is not None else None
        body, headers = build_discord_payload(content, image_bytes, filename=filename)
        req = urllib.request.Request(cfg.webhook_url, data=body, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout):
            pass
        log.info("Discord 通知送信: %s", message)
        return True
    except Exception as exc:
        log.warning("Discord 通知に失敗しました（処理は継続）: %s", exc)
        return False

from __future__ import annotations

import json
import urllib.error
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest

import muplay
from muplay.errors import MuplayError, TemplateError
from muplay.notify import (
    DiscordConfig,
    build_discord_payload,
    load_discord_config,
    send_discord,
)
from muplay.vision import imread_u, imwrite_u, match_multi, match_template


def _make_button_template() -> np.ndarray:
    tpl = np.full((30, 60, 3), 220, dtype=np.uint8)
    cv2.rectangle(tpl, (5, 5), (54, 24), (80, 80, 80), 2)
    cv2.line(tpl, (12, 15), (48, 15), (40, 40, 40), 3)
    return tpl


def test_imwrite_u_japanese_path_and_mkdir(tmp_path: Path) -> None:
    tpl = _make_button_template()
    out = tmp_path / "日本語フォルダ" / "確認画像.png"
    saved = imwrite_u(out, tpl)
    assert saved == out
    assert out.is_file()
    loaded = imread_u(out)
    assert loaded.shape == tpl.shape
    assert np.array_equal(loaded, tpl)
    assert muplay.imwrite_u is imwrite_u


def test_imwrite_u_validation(tmp_path: Path) -> None:
    with pytest.raises(TemplateError):
        imwrite_u(tmp_path / "empty.png", np.array([], dtype=np.uint8))
    with pytest.raises(TemplateError):
        imwrite_u(tmp_path / "bad.txt", _make_button_template())


def test_match_template_min_brightness_ratio() -> None:
    tpl = _make_button_template()
    scene = np.zeros((100, 200, 3), dtype=np.uint8)
    # 暗いコピー（輝度を 40% に落とす）。TM_CCOEFF_NORMED は線形な輝度変化で高スコアになる。
    dim = np.clip(tpl.astype(np.float32) * 0.4, 0, 255).astype(np.uint8)
    scene[10:40, 20:80] = dim

    # 既定では一致する
    assert match_template(scene, tpl, threshold=0.9).found is True
    # 輝度比フィルタで暗転ボタンを除外できる
    res = match_template(scene, tpl, threshold=0.9, min_brightness_ratio=0.7)
    assert res.found is False
    assert res.score >= 0.9

    # 明るいコピーは通過する
    scene[50:80, 100:160] = tpl
    bright_hits = match_multi(scene, tpl, threshold=0.9, min_brightness_ratio=0.7)
    assert len(bright_hits) == 1
    assert (bright_hits[0].x, bright_hits[0].y) == (100, 50)


def test_device_require_app(tmp_path: Path) -> None:
    class FakeAdb:
        def __init__(self, activity: str) -> None:
            self.serial = "127.0.0.1:16448"
            self.path = "adb"
            self._activity = activity

        def connect(self, serial: str, *, timeout: float = 10.0) -> str:
            return "connected"

        def wait_for_device(self, *, timeout: float = 10.0) -> None:
            return None

        def screen_size(self) -> tuple[int, int]:
            return (1280, 720)

        def current_activity(self) -> str:
            return self._activity

    dev = muplay.Device(serial="127.0.0.1:16448", adb=FakeAdb("com.example.game/.MainActivity"), base_dir=tmp_path)
    assert dev.require_app("com.example.game") == "com.example.game/.MainActivity"
    with pytest.raises(MuplayError, match="com.other.app"):
        dev.require_app("com.other.app")
    with pytest.raises(MuplayError, match="カスタムエラー"):
        dev.require_app("com.other.app", message="カスタムエラー")


def test_load_discord_config_and_payload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MUPLAY_DISCORD_WEBHOOK", raising=False)
    monkeypatch.delenv("MUPLAY_DISCORD_MENTION", raising=False)

    cfg_json = tmp_path / "discord.json"
    cfg_json.write_text(
        json.dumps({"webhook_url": "https://example.invalid/hook", "mention": "@here"}),
        encoding="utf-8",
    )
    loaded = load_discord_config(cfg_json)
    assert loaded == DiscordConfig(webhook_url="https://example.invalid/hook", mention="@here")
    assert loaded.enabled is True

    cfg_txt = tmp_path / "discord.txt"
    cfg_txt.write_text("https://example.invalid/plain", encoding="utf-8")
    assert load_discord_config(cfg_txt) == DiscordConfig(webhook_url="https://example.invalid/plain", mention="")

    monkeypatch.setenv("MUPLAY_DISCORD_WEBHOOK", "https://example.invalid/env")
    monkeypatch.setenv("MUPLAY_DISCORD_MENTION", "<@1>")
    assert load_discord_config() == DiscordConfig(webhook_url="https://example.invalid/env", mention="<@1>")

    body, headers = build_discord_payload("hello")
    assert headers["Content-Type"] == "application/json"
    assert json.loads(body.decode("utf-8")) == {"content": "hello"}

    mp_body, mp_headers = build_discord_payload("drop", b"\x89PNG\r\n\x1a\n", filename="drop.png")
    assert mp_headers["Content-Type"].startswith("multipart/form-data; boundary=")
    assert b'filename="drop.png"' in mp_body
    assert b"\x89PNG\r\n\x1a\n" in mp_body


def test_send_discord_success_and_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    assert send_discord(DiscordConfig(), "ignored") is False

    seen: dict[str, Any] = {}

    class DummyResponse:
        def __enter__(self) -> DummyResponse:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

    def fake_urlopen(req: Any, timeout: float = 15.0) -> DummyResponse:
        seen["url"] = req.full_url
        seen["data"] = req.data
        seen["timeout"] = timeout
        return DummyResponse()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    tpl = _make_button_template()
    ok = send_discord(
        DiscordConfig(webhook_url="https://example.invalid/hook", mention="@here"),
        "done",
        image=tpl,
        filename="result.png",
        timeout=5.0,
    )
    assert ok is True
    assert seen["url"] == "https://example.invalid/hook"
    assert b"@here done" in seen["data"]
    assert b'filename="result.png"' in seen["data"]
    assert seen["timeout"] == 5.0

    def failing_urlopen(req: Any, timeout: float = 15.0) -> DummyResponse:
        raise urllib.error.URLError("network down")

    monkeypatch.setattr("urllib.request.urlopen", failing_urlopen)
    assert send_discord("https://example.invalid/hook", "done") is False

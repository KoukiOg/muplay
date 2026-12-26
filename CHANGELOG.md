# 更新履歴

## 0.2.0

- 日本語パス対応の画像保存関数 `muplay.vision.imwrite_u`（トップレベルからも参照可能）を追加し、`Device.screenshot()` の保存処理で共用するようにしました。
- `match_template` / `match_multi` および `Device` の `match` / `match_on` / `find_all` / `touch` / `wait_img` に、暗転したダイアログ背後のボタン等を除外できる `min_brightness_ratio` オプションを追加しました。
- 最前面のアプリパッケージを検証する `Device.require_app(package)` を追加しました。
- 標準ライブラリのみで動作する汎用 Discord Webhook 通知モジュール `muplay.notify`（`DiscordConfig`, `load_discord_config`, `build_discord_payload`, `send_discord`）を追加しました。PNG バイト列および OpenCV 画像配列の添付に対応し、送信失敗時も例外を送出せず `False` を返します。

## 0.1.1

- 2026年12月17日に日本版に登場したジャンヌ・ダルク・オルタ・サンタと天草四郎〔サンタ〕の計算データを追加しました。合計477騎です。
- 混沌特攻の有無を比較できる設定例を追加しました。
- 既存88ケースを保持し、2騎の宝具・スキル・アペンドを含む8ケースを数値比較に追加しました。

## 0.1.0

初回公開版。Python 3.11 以上に対応します。

- MuMuPlayer の接続先の検出、ADB 操作、画像照合、画面変化の待機を提供します。
- 横画面の座標、回転後の寸法、点灯判定、端のタップ補正に対応しました。
- FGO の火力と撃破率の計算、編成ごとの初回プレビューを追加しました。
- 対象数型の特攻、効果の上書き、独立した編成状態、設定の検査を修正しました。
- 端末なしで試せる設定例と、移植元 JavaScript による数値比較データを収録しました。

# muplay

Windows で MuMuPlayer などの Android 端末に接続し、スクリーンショットの取得、テンプレート照合、座標タップを Python から行うライブラリです。Fate/Grand Order（FGO）の編成と敵を指定して、端末に接続せずに最低火力と撃破率を試算する機能もあります。

Python 3.11 以上を使います。火力計算と基本の ADB 操作は Python の標準ライブラリで動きます。画像を扱うときは NumPy と OpenCV を追加してください。

## 1. インストール

Windows の PowerShell で実行します。

```
python -m pip install muplay
muplay --version
```

スクリーンショットとテンプレート照合も使う場合は次のコマンドで導入できます。

```
python -m pip install "muplay[vision]"
muplay doctor
```

「doctor」は adb、MuMu の起動状況、画像用ライブラリ、同梱データのバージョンを表示します。端末操作には adb が必要です。MuMuPlayer 付属の adb も検索します。

## 2. 端末なしで火力を試算

次の内容を UTF-8 の `farm.toml` として保存します。[設定例の全体](https://github.com/KoukiOg/muplay/blob/main/examples/fgo_farm.toml) も利用できます。

```toml
[formation]
slots = ["マーリン", "光のコヤンスカヤ", "U-オルガマリー"]
atk_slot = 2

[[enemies]]
name = "地属性の敵"
cls = 3
attr = 2
hp = 120000
count = 1
```

```powershell
muplay preview --config .\farm.toml --force
```

- `atk_slot` は左から 0、1、2。1 騎だけなら 0 を指定します。`attr` は人 0、天 1、地 2、星 3、獣 4、指定なし −1 です。
- 宝具最低は乱数下限 0.9 と固定ダメージによる 1 体分の値です。`count` が 2～6 のときは、同条件の敵に対する宝具最低値の合計も表示します。
- 全体最低は 1 体に対する選択カードと Extra の最低値の合計です。撃破率は各攻撃で 0.900～1.099 の 200 通りの乱数を独立に引くモデルです。実際の戦闘結果を保証するものではありません。
- 編成と敵を設定していると、`Device.run()` は初回ステップの前に試算を表示します。表示後は設定ファイルと同じ場所の `.muplay/preview-done.json` に記録します。`--force` は初回制限と無効化設定を無視して試算し、表示済みの記録も更新します。
- 自動表示を止めるには `Device(..., damage_preview=False)` を使うか、設定に以下を追加します。

```toml
[damage_preview]
enabled = false
```

### 追加したサンタ2騎で試す

[ジャンヌ・ダルク・オルタ・サンタの設定例](https://github.com/KoukiOg/muplay/blob/v0.1.1/examples/fgo_santa.toml) を保存し、同じフォルダで実行します。

```powershell
muplay preview --config .\fgo_santa.toml --force
```

Lv.90、宝具 Lv.1、スキル未使用で人属性のアーチャーに対する宝具最低は 24,842 です。混沌特攻を適用する場合は `[formation.attack]` の `se = false` を `se = true` に変えると 37,263 になります。混沌・秩序・善・サンタといった特性は敵のクラスと天地人から自動判定できません。

天草四郎〔サンタ〕を試すには `slots = ["天草四郎〔サンタ〕"]` と `lv = 80` に変更します。支援宝具のため宝具最低は `-` で、続く通常攻撃の値は全体最低に含まれます。計算対象は攻撃枠の宝具とクラススキルです。別枠の天草のクラススキルをサンタの攻撃役に適用する場合は、`[formation.extra]` に `atk = 10` と `crit = 10` を各1行ずつ設定します。天草自身が攻撃枠なら加算済みです。

## 3. 端末を確認してから画像を探す

複数の端末がある場合は、`muplay doctor` などで対象を確認して `serial` を明示してください。下のポートは例です。自動選択では起動中の MuMu を優先し、候補が複数なら停止します。

```python
from muplay import Device

with Device(serial="127.0.0.1:16448") as device:
    image = device.screenshot("screen.png")
    print("幅と高さ", device.screen_size)
    print("画像の形状", image.shape)
```

自分の画面から切り出した `button.png` を用意して、まず照合結果を確認します。

```python
from muplay import Device

with Device(serial="127.0.0.1:16448") as device:
    match = device.match("button.png", threshold=0.9)
    if match.found:
        print(match.center(), match.score)
        # 自分で操作を許可した画面でのみ、次の行のコメントを外します。
        # device.tap(*match.center())
```

画像配列の次元は高さ・幅・色です。タップは `(x, y)`、検索範囲は `(x, y, 幅, 高さ)`。照合結果は画面左上からの絶対座標です。回転直後は再撮影するか、`device.refresh_screen_size()` で寸法を更新できます。`safe=True` では画面外のタップ位置を補正し、端から 3 px 以内のタップを短いスワイプに変換します。

## 4. よく使う機能

| 目的 | 呼び出し |
|---|---|
| 保存済みの画像で照合する | `device.match_on(image, "button.png")` |
| 一致した場所をすべて探す | `device.find_all("button.png")` |
| 見つけた場所の中央を押す | `device.touch("button.png")` |
| 出現や消失を待つ | `device.wait_img("button.png", timeout=30, gone=False)` |
| 画面の静止を待つ | `device.wait_stable()` |
| テンプレートを事前確認する | `device.check_templates("templates")` |
| ステップを順番に実行する | `device.run([step], rounds=1)` |
| 最前面のアプリを確認する | `device.require_app("com.example.app")` |
| 日本語パスで画像を保存する | `muplay.imwrite_u("画像/screen.png", image)` |
| 暗転したボタンを除外して照合する | `device.match("button.png", min_brightness_ratio=0.7)` |
| Discord Webhook に通知する | `muplay.send_discord(webhook_url, "完了", image=image)` |

各ステップは `Device` を受け取り、成功したら真を返す関数です。偽または `MuplayError` ならステップ失敗です。未検出は `found=False`、画像ファイルが存在しないときは `TemplateNotFoundError` です。相対パスは設定ファイルの親フォルダか指定した `base_dir` が基準です。

## 開発と検証

```powershell
python -m pip install -e ".[dev,vision]"
python -X utf8 -m pytest
python -X utf8 tools/parity_calc.py
python -m ruff check src tests tools examples
python -m mypy
```

`tools/js_out.json` に、移植元の JavaScript で算出した入力と期待値を保存しています。Python だけで再照合できます。元 HTML は配布物に含みません。元 HTML を保有する開発者は `fgo-calc-src/FGO スクショ火力計算.html` に置き、Node.js で `node tools/parity_calc.js` を実行してから再照合できます。未検証の HTML は実行しないでください。

## 出典と利用上の注意

本ソフトウェアは非公式の個人プロジェクトです。端末の操作は自分が許可を得た環境で、利用するサービスの規約に従ってください。

作者によるコードは [MIT License](https://github.com/KoukiOg/muplay/blob/main/LICENSE) です。計算用テーブルは [Chaldea](https://docs.chaldea.center/guide/) と [Atlas Academy](https://api.atlasacademy.io/) の日本版データを使用しています。2026年11月16日時点の475騎に、同年12月17日の [No.488](https://api.atlasacademy.io/nice/JP/servant/488) と [No.489](https://api.atlasacademy.io/nice/JP/servant/489) を追加しました。計477騎、魔術礼装 28 種、クラス相性・天地人相性・成長曲線などを収録しています。敵は設定ファイルで指定します。

Fate/Grand Order に関する名称や第三者の素材の権利は、TYPE-MOON / FGO PROJECT ほか各権利者に帰属します。[公式の利用規約](https://www.fate-go.jp/info/userpolicy/index.html) も確認してください。

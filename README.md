# ウッツス（UTTSUSU）（試作）

AivisSpeechで生成した読み上げ音声を解析し、そのピッチと母音・子音の
区間（脱落・無声化を含む）を、CVVC音源＋UTAU用resampler＋wavtoolで
再演して音声を出力するソフトの最初の切り分け。GUIとCLIがある。
構想の詳細は [CONCEPT.md](CONCEPT.md)。

## 仕組み

```text
テキスト
  → AivisSpeech Engine（教師音声WAV＋audio_query）
  → 期待音素列（モーラの子音・母音、無声化候補つき）
  → MMS強制アライメント＋Praatエンジン（音素区間）／F0推定
  → CVVCノート列（CV=母音区間、VC=子音区間。oto.iniの先行発声が境界）
  → resampler（ノートごと）→ wavtool（継ぎ合わせ）→ WAV
```

CVVCの原音設定では先行発声がC/V・V/C境界にあるため、ノート境界を
解析した音素境界に一致させられる。脱落判定は初期ルール
（区間長＋有声性、閾値はオプションで変更可）。

## 導入方法（Windows）

必要なもの:

| 部品 | 入手先 | 備考 |
| --- | --- | --- |
| Python 3.11+ | [python.org](https://www.python.org/downloads/windows/) | インストーラーで「Add python.exe to PATH」にチェック |
| Git | [git-scm.com](https://git-scm.com/download/win) | clone用。zipダウンロードでも可 |
| AivisSpeech | [公式サイト](https://aivis-project.com/) | エンジン同梱。教師TTS |
| MMS+Praatエンジン | [OTOcetera-engine-mms-praat Releases](https://github.com/mucha0w0/OTOcetera-engine-mms-praat/releases) | 音素区間解析。約1.2GB |
| CVVC音源 | 利用者が用意 | `oto.ini` のあるフォルダ |
| resampler / wavtool | UTAU同梱品など | 利用者が用意 |

### 1. ウッツス本体

```powershell
git clone https://github.com/mucha0w0/uttsusu.git
cd uttsusu
python -m unittest discover -s tests   # 動作確認（19件OKになればよい）
pip install praat-parselmouth          # F0推定（--praat）に必要
```

本体は標準ライブラリのみで、追加依存はparselmouthだけ。

### 2. AivisSpeech（教師）

1. 公式サイトからWindows版インストーラーを入れて起動する。
   エンジンは同梱され、起動と同時に `http://127.0.0.1:10101` で待ち受ける
2. 初回起動時はデフォルトモデル（約250MB）とBERTモデル（約650MB）の
   自動ダウンロードで数分かかることがある
3. 使うモデルはアプリ内「設定」→「音声合成モデルの管理」から追加する。
   教師用にはACMLライセンスのモデルがおすすめ
   （生成音声の商用利用可・クレジット不要）
4. 起動した状態で接続とスタイルIDを確認する:

```powershell
python -m uttsusu speakers
```

エディタなしでエンジンだけ動かす場合は、同梱の
`C:\Program Files\AivisSpeech\AivisSpeech-Engine\run.exe`
（ユーザー権限インストールでは
`%LocalAppData%\Programs\AivisSpeech\AivisSpeech-Engine\run.exe`）を
直接起動する。GPU利用は `--use_gpu` オプション。

### 3. MMS+Praatエンジン（解析）

OTOceteraに導入済みなら、そのフォルダをそのまま流用できる:

```text
%LocalAppData%\OTOcetera\engines\otocetera.mms.praat
```

未導入の場合は Releases から `otocetera.mms.praat.otcex` を
ダウンロードし、zipとして展開して出てくる `otocetera.mms.praat`
フォルダ（中に `manifest.json` がある）を好きな場所に置く。
初回起動時に同梱ランタイムがフォルダ内の `runtime/` へ展開されるため、
初回だけ少し時間がかかる。旧エンジン（id `mms.praat`）とは互換性がなく、
apiVersion 1 の新形式だけ使える。

### 4. 音源・resampler・wavtool

CVVC音源フォルダ（`oto.ini` のある場所）と、resampler.exe /
wavtool.exe のパスを用意する。UTAU同梱品ならUTAUのインストール
フォルダ内にある。

### 5. 事前チェックと実行

GUI（`python -m uttsusu gui`）で各パスを一度指定して保存しておくと、
`doctor` がその設定を読んで、AivisSpeech接続・スタイルID・解析エンジンの
形式・音源のCVVCエイリアス・resampler/wavtool・parselmouthをまとめて
確認する:

```powershell
python -m uttsusu doctor
```

NGが出た項目を直してから実行する。まず `--dry-run` でコマンド列だけ確認し、問題なければ外して実行する:

```powershell
python -m uttsusu run `
  --text "これはテストです" --speaker <スタイルID> `
  --align-engine-dir "$env:LocalAppData\OTOcetera\engines\otocetera.mms.praat" `
  --praat `
  --voicebank "C:\path\to\CVVC音源" `
  --resampler "C:\path\to\resampler.exe" `
  --wavtool "C:\path\to\wavtool.exe" `
  --out out.wav --work-dir work
```

`work/` に中間ファイル（`teacher.wav` / `query.json` / `moras.json` /
`alignment.json` / `notes.json` / `commands.txt` / `cache/`）が残るので、
各段の結果を検査できる。

### トラブルシューティング

- `speakers` で繋がらない: AivisSpeech（またはエンジン単体）が
  起動しているか、ポート10101が他と競合していないか確認する
- apiVersionエラー: 旧形式エンジン（id `mms.praat`）を指定している。
  新しい `.otcex` を導入し直す
- エイリアスが見つからない: 音源のCVVC表記が代表形
  （`- か` / `か` / `a k`・`あ k` / `a い`・`あ い` / `a R`・`あ R` / `R`）と違う。
  警告に出るエイリアス名を確認する
- parselmouthのimportエラー: `pip install praat-parselmouth` を
  ウッツスを実行するPythonと同じ環境に入れる

## 使い方

Python 3.11+、標準ライブラリのみ（Praat経路だけ任意依存）。

GUI（tkinter、追加依存なし）:

```powershell
python -m uttsusu gui
```

テキスト・話者（「一覧取得」でAivisSpeechから取得）・各フォルダ／
実行ファイル・詳細オプションを指定して実行できる。設定は
`~/.uttsusu/settings.json` に保存され、次回起動時に復元される。
MMS+PraatエンジンフォルダはOTOcetera導入済みの場所を自動で初期値にする。

CLI:

```bash
# 話者（スタイルID）一覧。AivisSpeech Engine起動が前提
python3 -m uttsusu speakers

# 一本通す
python3 -m uttsusu run \
  --text "これはテストです" --speaker <スタイルID> \
  --align-engine-dir <MMS+Praatエンジンフォルダ> --praat \
  --voicebank <CVVC音源フォルダ> \
  --resampler <resampler.exe> --wavtool <wavtool.exe> \
  --out out.wav --work-dir work
```

中間ファイル（`work/`）で各段を検査できる:
`teacher.wav` / `query.json` / `moras.json` / `alignment.json` /
`notes.json` / `commands.txt` / `cache/`。

実モデル・実エンジンなしで検証する経路:

- `--teacher-wav` + `--query-json`（または `--kana`）: 教師生成を省略
- `--alignment-json`: 音素区間JSONを直接渡す。形式は
  `{"phones":[{"phone":"k","start":0.0,"end":0.06},...],
    "f0":[[0.0,200.0],...]}`。
  エンジンの `{"spans":[{"start","end","label","token"}]}` 形式も可
- `--f0-json`: F0のJSON/CSV（`[秒, Hz]`、Hz=0は無声）
- `--dry-run`: レンダリングせずresampler/wavtoolのコマンド列を表示

主なオプション: `--tempo` `--transpose`（半音） `--flags`
`--vowel-drop-ms` `--consonant-drop-ms` `--engine-url`
（既定 `http://127.0.0.1:10101`）。

## 構成

| ファイル | 役割 |
| --- | --- |
| `uttsusu/teacher.py` | AivisSpeech Engineクライアント（urllib） |
| `uttsusu/phonemes.py` | audio_query／かな → 期待音素列、無声化候補 |
| `uttsusu/align.py` | 解析エンジン（JSON行プロトコル apiVersion 1）アダプタ、alignment JSON入力 |
| `uttsusu/pitch.py` | F0トラック、補間・平滑化、Praat任意経路 |
| `uttsusu/notes.py` | oto.iniパース、CVVC解決、脱落判定、ピッチベンド符号化 |
| `uttsusu/render.py` | resampler/wavtoolコマンド構築・実行・キャッシュ |
| `uttsusu/cli.py` | CLI |
| `uttsusu/gui.py` | tkinter GUI（設定保存つき） |
| `uttsusu/doctor.py` | 実機確認の事前チェック |

教師・アライナ・レンダラは境界を分けてあるので差し替え可能。

## テスト

```bash
python3 -m unittest discover -s tests -v
```

偽の音源フォルダ（cp932のoto.ini）、偽の解析エンジン、
偽resampler/wavtoolで一本通ることを確認する。

## 制限（試作段階）

- ノート手直し・UST出力はなし（構想通り）
- 脱落判定は単純ルール。任意音素つきアライメントは未実装
- 境界の精密化（スペクトル変化等）は未実装。アライナの区間をそのまま使う
- CVVCエイリアス体系の揺れは、代表的な表記
  （`- か` / `か` / `a k`・`あ k` / `a い`・`あ い` / `a R`・`あ R` / `R`）のみ対応。
  見つからないエイリアスは警告してエラーにする
- resampler/wavtoolへの引数はUTAU本体・OpenUtauの計算
  （velocityによる先行発声・オーバーラップ伸縮、食い込み補正とSTP、
  durCorrection、length_requireの50ms丸め、エンベロープ）に合わせてある。
  ピッチは全ノート共通の基準音＋ピッチベンドで、F0は強めに平滑化する
- 多音階（prefix.map）未対応

## ライセンス注意

- MMSモデル重みは **CC-BY-NC 4.0（非営利限定）**。
  本ソフトには同梱せず、利用者が用意したエンジンを呼ぶだけ
- 解析エンジン自体のコードはGPL-3.0-or-later、PraatもGPL。
  別プロセス実行とし、コードはコピーしていない
- UTAU音源・resampler・wavtoolは利用者が用意する。同梱・再配布しない
- AivisSpeechの音声モデルはライセンスを確認すること
  （ACMLモデルは生成音声の商用利用可・クレジット不要）

## 次の一手

1. 実機確認：Windows環境でAivisSpeech＋CVVC音源＋実resampler/wavtoolを通す
2. 脱落の実例観察：AivisSpeech音声で区間・有声性がどう出るか見て閾値を調整
3. 境界精密化と、Velocity/STP/エンベロープの補正計算
4. GUIの本格化（OTOcetera構成に寄せるかはその時点で判断）

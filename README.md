# ウッツス（UTTSUSU）（試作）

AivisSpeechで生成した読み上げ音声を解析し、そのピッチと母音・子音の
区間（脱落・無声化を含む）を、CVVC音源＋UTAU用resampler＋wavtoolで
再演して音声を出力するソフトの最初の切り分け。GUIなしCLI。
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

## 使い方

Python 3.11+、標準ライブラリのみ（Praat経路だけ任意依存）。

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
  （`- か` / `か` / `a k` / `a い` / `a R` / `R`）のみ対応。
  見つからないエイリアスは警告してエラーにする
- resamplerの `length` やwavtoolのエンベロープは初期値。
  実機（実resampler/wavtool）での音出し確認がまだ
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
4. GUI（OTOcetera構成に寄せるかはその時点で判断）

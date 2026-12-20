"""Preflight checks for the first real-machine run.

`python -m uttsusu doctor` checks every external piece the pipeline
needs (AivisSpeech, analysis engine, voicebank, resampler/wavtool,
parselmouth) and reports OK / 警告 / NG per item instead of failing
halfway through a render. Paths default to the GUI's saved settings
(~/.uttsusu/settings.json), so filling the GUI once is enough.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

from .notes import Voicebank
from .teacher import DEFAULT_ENGINE_URL, AivisSpeechClient

# (status, label, detail); status is "ok" / "warn" / "ng"
Check = tuple[str, str, str]

_VC = re.compile(r"^[aiueoN] \S+$")
_END = re.compile(r"^[aiueoN] R$")


def _check_aivis(engine_url: str, speaker_id: str, speakers=None) -> Check:
    try:
        if speakers is None:
            speakers = AivisSpeechClient(engine_url, timeout=5).speakers()
    except Exception as exc:
        return ("ng", "AivisSpeech",
                f"接続できません ({engine_url}): {exc}")
    style_ids = [style["id"] for speaker in speakers
                 for style in speaker.get("styles", [])]
    if speaker_id and speaker_id.isdigit() \
            and int(speaker_id) not in style_ids:
        return ("ng", "AivisSpeech",
                f"接続OK（スタイル{len(style_ids)}件）だが、指定の"
                f"スタイルID {speaker_id} が一覧にありません")
    detail = f"接続OK（スタイル{len(style_ids)}件）"
    if speaker_id:
        detail += f"、スタイルID {speaker_id} あり"
    return ("ok", "AivisSpeech", detail)


def _check_engine(engine_dir: str) -> Check:
    if not engine_dir:
        return ("ng", "MMS+Praatエンジン",
                "フォルダ未指定（--align-engine-dir か GUI設定）")
    manifest_path = Path(engine_dir) / "manifest.json"
    if not manifest_path.exists():
        return ("ng", "MMS+Praatエンジン",
                f"manifest.json がありません: {engine_dir}。"
                ".otcex を展開したフォルダを指定してください")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        return ("ng", "MMS+Praatエンジン", f"manifest.json が読めません: {exc}")
    if manifest.get("apiVersion") != 1:
        return ("ng", "MMS+Praatエンジン",
                f"apiVersion {manifest.get('apiVersion')} は未対応"
                "（旧エンジン id=mms.praat は使えません）。"
                "新しい .otcex を導入してください")
    if not manifest.get("command"):
        return ("ng", "MMS+Praatエンジン", "manifestに command がありません")
    return ("ok", "MMS+Praatエンジン",
            f"id={manifest.get('id', '?')} apiVersion=1")


def _check_voicebank(voicebank: str) -> Check:
    if not voicebank:
        return ("ng", "CVVC音源", "フォルダ未指定（--voicebank か GUI設定）")
    try:
        vb = Voicebank.load(voicebank)
    except Exception as exc:
        return ("ng", "CVVC音源", f"読み込めません: {exc}")
    aliases = list(vb.entries)
    vc = sum(1 for a in aliases if _VC.match(a) and not _END.match(a))
    end = sum(1 for a in aliases if _END.match(a))
    head = sum(1 for a in aliases if a.startswith("- "))
    detail = (f"{vb.name}: エイリアス{len(aliases)}件"
              f"（VC {vc} / 語尾 {end} / 句頭 {head}）")
    if vc == 0:
        return ("warn", "CVVC音源",
                detail + "。VC形式（例: a k）が見つかりません。"
                "CVVC音源か、エイリアス表記を確認してください")
    if end == 0:
        return ("warn", "CVVC音源",
                detail + "。語尾形式（例: a R）が見つかりません")
    return ("ok", "CVVC音源", detail)


def _check_exe(label: str, path: str) -> Check:
    if not path:
        return ("ng", label, "未指定（GUI設定かオプションで指定）")
    if not Path(path).is_file():
        return ("ng", label, f"ファイルがありません: {path}")
    return ("ok", label, path)


def run_checks(settings: dict, speakers=None) -> list[Check]:
    """settings uses the GUI settings keys (see gui.DEFAULTS)."""
    checks: list[Check] = []
    version = ".".join(str(n) for n in sys.version_info[:3])
    checks.append(("ok" if sys.version_info >= (3, 11) else "ng",
                   "Python", f"{version}（3.11+ が必要）"))

    if importlib.util.find_spec("parselmouth"):
        checks.append(("ok", "parselmouth（F0推定）", "導入済み"))
    elif settings.get("praat", True):
        checks.append(("ng", "parselmouth（F0推定）",
                       "未導入。pip install praat-parselmouth"
                       "（--praat を使わないなら無視可）"))
    else:
        checks.append(("warn", "parselmouth（F0推定）",
                       "未導入（Praat F0推定は使えません）"))

    speaker = str(settings.get("speaker", "")).split(":", 1)[0].strip()
    checks.append(_check_aivis(
        settings.get("engine_url") or DEFAULT_ENGINE_URL,
        speaker, speakers))
    checks.append(_check_engine(settings.get("align_engine_dir", "")))
    checks.append(_check_voicebank(settings.get("voicebank", "")))
    checks.append(_check_exe("resampler", settings.get("resampler", "")))
    checks.append(_check_exe("wavtool", settings.get("wavtool", "")))
    return checks


_MARKS = {"ok": "OK  ", "warn": "警告", "ng": "NG  "}


def format_checks(checks: list[Check]) -> str:
    lines = [f"[{_MARKS[status]}] {label}: {detail}"
             for status, label, detail in checks]
    ng = sum(1 for status, _, _ in checks if status == "ng")
    lines.append("すべて問題ありません。GUIか run で実行できます。"
                 if ng == 0 else
                 f"NGが{ng}件あります。上の項目を直してから実行してください。")
    return "\n".join(lines)

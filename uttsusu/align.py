"""Aligner boundary.

Two routes producing the same shape:
  {"phones": [{"phone","role","start","end"}, ...], "f0": [[t,hz],...]}

1. External engine process speaking the OTOcetera engine JSON-line
   protocol (apiVersion 1): hello -> ready, analyze -> result(spans),
   shutdown. The engine itself (GPL code + CC-BY-NC MMS weights) is
   user-supplied and never bundled here.
2. An alignment JSON file, so the pipeline is testable without models.
"""
from __future__ import annotations

import json
import subprocess
import sys
import wave
from pathlib import Path

from .phonemes import Mora
from .pitch import F0Track

SILENCE_LABELS = {"無音", "息", "sil", "sp", "pause", "rest", ""}


class AlignError(RuntimeError):
    pass


def wav_duration(path: str | Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()


def _role_of(label: str) -> str:
    if label in SILENCE_LABELS:
        return "rest"
    if label in ("a", "i", "u", "e", "o", "N", "M"):
        return "V"
    return "C"


def normalize_spans(spans: list[dict]) -> list[dict]:
    """Engine spans / our phone dicts -> unified phone intervals."""
    phones = []
    for span in spans:
        label = str(span.get("label", span.get("phone", "")))
        phones.append({
            "phone": label,
            "role": span.get("role") or _role_of(label),
            "start": float(span["start"]),
            "end": float(span["end"]),
            "token": span.get("token", ""),
        })
    return sorted(phones, key=lambda p: p["start"])


def load_alignment_json(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, list):
        data = {"phones": data}
    raw = data.get("phones") or data.get("spans") or []
    return {"phones": normalize_spans(raw),
            "f0": F0Track.from_list(data.get("f0"))}


class EngineAligner:
    """Calls an OTOcetera-style engine folder (manifest.json) or command."""

    def __init__(self, engine_dir: str | Path | None = None,
                 command: list[str] | None = None, timeout: float = 600.0):
        if command:
            self.command = command
            self.cwd = str(engine_dir) if engine_dir else None
        elif engine_dir:
            engine_dir = Path(engine_dir)
            manifest = json.loads(
                (engine_dir / "manifest.json").read_text(encoding="utf-8"))
            if manifest.get("apiVersion") != 1:
                raise AlignError(
                    f"未対応のエンジンapiVersion: {manifest.get('apiVersion')}")
            self.command = [sys.executable if c == "{python}" else c
                            for c in manifest["command"]]
            self.cwd = str(engine_dir)
        else:
            raise AlignError("engine_dirかcommandのどちらかが必要です")
        self.timeout = timeout

    def align(self, wav_path: str | Path, moras: list[Mora]) -> dict:
        tokens = [{"kind": m.kind, "text": m.text,
                   "consonant": m.consonant, "vowel": m.vowel}
                  for m in moras if m.kind != "rest"]
        proc = subprocess.Popen(
            self.command, cwd=self.cwd, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8")
        try:
            self._send(proc, {"type": "hello", "apiVersion": 1})
            self._wait_for(proc, "ready")
            self._send(proc, {"type": "analyze", "id": 1,
                              "path": str(Path(wav_path).resolve()),
                              "duration": wav_duration(wav_path),
                              "tokens": tokens})
            result = self._wait_for(proc, "result")
            self._send(proc, {"type": "shutdown"})
            return {"phones": normalize_spans(result["spans"]),
                    "f0": F0Track([])}
        finally:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()

    @staticmethod
    def _send(proc, payload: dict) -> None:
        proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    def _wait_for(self, proc, want: str) -> dict:
        while True:
            line = proc.stdout.readline()
            if not line:
                stderr = proc.stderr.read() if proc.stderr else ""
                raise AlignError(f"エンジンが終了しました: {stderr[-2000:]}")
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("type") == "error":
                raise AlignError(
                    f"エンジンエラー({msg.get('kind')}): {msg.get('message')}")
            if msg.get("type") == want:
                return msg
            # progress etc. are ignored

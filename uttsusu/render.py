"""resampler / wavtool command construction and execution.

Argument order follows the classic UTAU protocol:
  resampler in.wav cache.wav PITCH velocity flags offset length
            consonant cutoff intensity modulation !tempo pitchbend
  wavtool   out.wav cache.wav stp ticks@tempo+preutterance
            p1 p2 p3 v1 v2 v3 v4 overlap p4 p5 v5
"""
from __future__ import annotations

import hashlib
import shlex
import subprocess
import wave
from pathlib import Path

from .notes import Note, NoteConfig, Voicebank

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def note_name(note_num: int) -> str:
    return f"{NOTE_NAMES[note_num % 12]}{note_num // 12 - 1}"


class RenderError(RuntimeError):
    pass


def _fmt(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".") or "0"


def build_commands(notes: list[Note], vb: Voicebank, resampler: str,
                   wavtool: str, out_wav: str | Path,
                   cache_dir: str | Path,
                   config: NoteConfig | None = None) -> list[list[str]]:
    cfg = config or NoteConfig()
    cache_dir = Path(cache_dir)
    commands: list[list[str]] = []
    for note in notes:
        ticks = note.duration_ms * cfg.tempo * 480 / 60000
        if note.kind == "rest":
            silence = vb.root / "R.wav"
            if not silence.exists():
                silence = cache_dir / "silence.wav"
            commands.append([wavtool, str(out_wav), str(silence), "0",
                             f"{ticks:.0f}@{cfg.tempo:g}",
                             "0", "0", "0", "0", "0", "0", "0", "0", "0",
                             "0", "0"])
            continue
        if note.oto is None:
            raise RenderError(
                f"エイリアス「{note.alias}」が音源にありません。"
                "notes.jsonのwarningsを確認してください")
        oto = note.oto
        length_req = int(note.duration_ms + oto.preutterance + 50)
        key = hashlib.sha1("|".join([
            str(oto.wav_path), note.alias, str(note.note_num),
            _fmt(note.velocity), cfg.flags, _fmt(oto.offset),
            str(length_req), _fmt(oto.consonant), _fmt(oto.cutoff),
            _fmt(note.intensity), _fmt(cfg.modulation), note.pitchbend,
        ]).encode()).hexdigest()[:16]
        cache = cache_dir / f"{key}_{note.alias}.wav"
        commands.append([
            resampler, str(oto.wav_path), str(cache),
            note_name(note.note_num), _fmt(note.velocity),
            cfg.flags or " ", _fmt(oto.offset), str(length_req),
            _fmt(oto.consonant), _fmt(oto.cutoff), _fmt(note.intensity),
            _fmt(cfg.modulation), f"!{cfg.tempo:g}", note.pitchbend,
        ])
        commands.append([
            wavtool, str(out_wav), str(cache), "0",
            f"{ticks:.0f}@{cfg.tempo:g}+{_fmt(oto.preutterance)}",
            "0", "5", "35", "0", "100", "100", "0",
            _fmt(oto.overlap), "0", "0", "100",
        ])
    return commands


def format_commands(commands: list[list[str]]) -> str:
    return "\n".join(shlex.join(cmd) for cmd in commands)


def _ensure_silence(cache_dir: Path) -> None:
    path = cache_dir / "silence.wav"
    if path.exists():
        return
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"\x00\x00" * 44100)


def execute(commands: list[list[str]], cache_dir: str | Path,
            out_wav: str | Path, use_cache: bool = True) -> None:
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    Path(out_wav).parent.mkdir(parents=True, exist_ok=True)
    _ensure_silence(cache_dir)
    if Path(out_wav).exists():
        Path(out_wav).unlink()  # wavtool appends; start clean
    for cmd in commands:
        # Resampler calls write a cache file as argv[2]; skip if present.
        is_resampler = len(cmd) == 13 and cmd[2].startswith(str(cache_dir))
        if use_cache and is_resampler and Path(cmd[2]).exists():
            continue
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace")
        except OSError as e:
            raise RenderError(f"実行できません: {cmd[0]} ({e})") from e
        if proc.returncode != 0:
            raise RenderError(
                f"コマンド失敗 ({proc.returncode}): {shlex.join(cmd)}\n"
                f"{(proc.stderr or proc.stdout)[-1000:]}")

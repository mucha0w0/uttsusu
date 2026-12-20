"""resampler / wavtool command construction and execution.

Argument order follows the classic UTAU protocol:
  resampler in.wav cache.wav PITCH velocity flags offset length
            consonant cutoff intensity modulation !tempo pitchbend
  wavtool   out.wav cache.wav stp ticks@tempo+preutterance
            p1 p2 p3 v1 v2 v3 v4 overlap p4 p5 v5
"""
from __future__ import annotations

import hashlib
import math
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


def _layout(notes: list[Note]) -> list[dict]:
    """UTAU host timing math (velocity scaling + 食い込み補正), following
    OpenUtau's UPhoneme.ValidateOverlap / ResamplerItem / ExeWavtool.

    Per note: scaled/corrected preutterance & overlap, STP (skipOver),
    durCorrection for the wavtool length string, envelope points.
    """
    layout = []
    for i, note in enumerate(notes):
        if note.kind == "rest" or note.oto is None:
            layout.append({"pre": 0.0, "overlap": 0.0, "stp": 0.0,
                           "dur_correction": 0.0, "envelope": None})
            continue
        stretch = 2 ** (1 - note.velocity / 100)
        auto_pre = note.oto.preutterance * stretch
        auto_ovl = note.oto.overlap * stretch
        pre, ovl = auto_pre, auto_ovl
        # Exact-boundary correction: velocity is capped at 200, so the
        # scaled preutterance can still exceed the teacher's consonant
        # (or previous vowel) length. Force the effective preutterance
        # to the target and skip the excess sample head via STP, so the
        # boundary phoneme onset lands on the teacher timeline.
        if note.target_pre_ms > 0 and auto_pre > note.target_pre_ms:
            ratio = note.target_pre_ms / auto_pre
            pre = note.target_pre_ms
            ovl = auto_ovl * ratio
        prev = notes[i - 1] if i > 0 else None
        if prev is not None and prev.kind != "rest":
            prev_dur = prev.duration_ms
            max_pre = auto_pre
            if auto_ovl > 0 and auto_pre - auto_ovl > prev_dur * 0.5:
                max_pre = prev_dur * 0.5 / (auto_pre - auto_ovl) * auto_pre
            max_pre = min(max_pre, prev_dur)
            prev_pre = layout[i - 1]["pre"]
            if prev_pre < 5:
                max_pre = min(max_pre, prev_dur + prev_pre - 5)
            if pre > max_pre:
                ratio = max_pre / auto_pre if auto_pre > 0 else 0.0
                pre = max_pre
                ovl = auto_ovl * ratio
            if prev_dur - pre < 5:
                ovl = max(ovl, 5 - (prev_dur - pre))
        layout.append({"pre": max(0.0, pre), "overlap": ovl,
                       "stp": auto_pre - max(0.0, pre),
                       "dur_correction": 0.0, "envelope": None})
    for i, note in enumerate(notes):
        if note.kind == "rest" or note.oto is None:
            continue
        nxt = notes[i + 1] if i + 1 < len(notes) else None
        adjacent = nxt is not None and nxt.kind != "rest"
        tail_intrude = (max(layout[i + 1]["pre"],
                            layout[i + 1]["pre"] - layout[i + 1]["overlap"])
                        if adjacent else 0.0)
        tail_overlap = max(layout[i + 1]["overlap"], 0.0) if adjacent else 0.0
        layout[i]["dur_correction"] = (layout[i]["pre"] - tail_intrude
                                       + tail_overlap)
        # Envelope (OpenUtau ValidateEnvelope + ExeWavtool.GetEnvelope):
        # fade-in = overlap when crossfading, fade-out = next overlap,
        # both capped at 30ms for speech-rate notes.
        pre, ovl = layout[i]["pre"], layout[i]["overlap"]
        fade_in = min(ovl, 30.0) if (i > 0 and notes[i - 1].kind != "rest"
                          and ovl > 0) else 5.0
        fade_out = min(tail_overlap, 30.0) if tail_overlap > 0 else 10.0
        p0 = -pre
        p1 = max(p0 + 5, p0 + fade_in)
        p2 = max(0.0, p1)
        p4 = note.duration_ms - tail_intrude + tail_overlap
        p3 = max(p2, p4 - fade_out)
        # wavtool envelope args: p1 p2 p3 v1 v2 v3 v4 overlap p4 p5 v5
        # Points: start ->p1-> p2 ->p5-> ... ->p3-> p4 -> end, where
        # p1/p2/p5 are distances from the left and p3/p4 from the right.
        # Our env0 is the sample start (p1=0, v1=0), env1 is fade-in
        # end (p2=fade-in), env2 the boundary (p5), env3 fade-out start
        # (p3=fade-out), env4 the envelope end, which sits `pre` before
        # the sample end (p4=pre, v4=0).
        layout[i]["envelope"] = [
            "0", _fmt(p1 - p0), _fmt(p4 - p3), "0", "100", "100", "0",
            _fmt(ovl), _fmt(pre), _fmt(p2 - p1), "100"]
    return layout


def build_commands(notes: list[Note], vb: Voicebank, resampler: str,
                   wavtool: str, out_wav: str | Path,
                   cache_dir: str | Path,
                   config: NoteConfig | None = None) -> list[list[str]]:
    cfg = config or NoteConfig()
    cache_dir = Path(cache_dir)
    layout = _layout(notes)
    commands: list[list[str]] = []
    cum_ms = 0.0
    prev_ticks = 0
    for note, lay in zip(notes, layout):
        # Error-diffused tick rounding: cumulative position stays exact
        # instead of drifting up to half a tick per note.
        cum_ms += note.duration_ms
        total_ticks = round(cum_ms * cfg.tempo * 480 / 60000)
        ticks = total_ticks - prev_ticks
        prev_ticks = total_ticks
        if note.kind == "rest":
            silence = vb.root / "R.wav"
            if not silence.exists():
                silence = cache_dir / "silence.wav"
            commands.append([wavtool, str(out_wav), str(silence), "0",
                             f"{ticks}@{cfg.tempo:g}",
                             "0", "0", "0", "0", "0", "0", "0", "0", "0",
                             "0", "0"])
            continue
        if note.oto is None:
            raise RenderError(
                f"エイリアス「{note.alias}」が音源にありません。"
                "notes.jsonのwarningsを確認してください")
        oto = note.oto
        # length_require: duration + durCorrection + STP, at least the
        # fixed (consonant) length, rounded up to a 50ms grid.
        length_req = note.duration_ms + lay["dur_correction"] + lay["stp"]
        length_req = max(length_req, oto.consonant)
        length_req = int(math.ceil(length_req / 50 + 0.5) * 50)
        key = hashlib.sha1("|".join([
            "v3",
            str(oto.wav_path), note.alias, str(note.note_num),
            _fmt(note.velocity), cfg.flags, _fmt(oto.offset),
            str(length_req), _fmt(oto.consonant), _fmt(oto.cutoff),
            _fmt(note.intensity), _fmt(cfg.modulation), note.pitchbend,
        ]).encode()).hexdigest()[:16]
        cache = cache_dir / f"{key}_{note.alias}.wav"
        commands.append([
            resampler, str(oto.wav_path), str(cache),
            note_name(note.note_num), str(int(round(note.velocity))),
            cfg.flags, _fmt(oto.offset), str(length_req),
            _fmt(oto.consonant), _fmt(oto.cutoff),
            str(int(round(note.intensity))),
            str(int(round(cfg.modulation))), f"!{cfg.tempo:g}",
            note.pitchbend,
        ])
        dur = (f"{ticks}@{cfg.tempo:g}"
               f"{lay['dur_correction']:+.1f}".rstrip("0").rstrip("."))
        commands.append([
            wavtool, str(out_wav), str(cache), _fmt(lay["stp"]),
            dur, *lay["envelope"],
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
    for suffix in (".whd", ".dat"):
        stale = Path(str(out_wav) + suffix)
        if stale.exists():
            stale.unlink()  # stale parts would be concatenated in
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
    whd = Path(str(out_wav) + ".whd")
    dat = Path(str(out_wav) + ".dat")
    if whd.exists() and dat.exists():
        Path(out_wav).write_bytes(whd.read_bytes() + dat.read_bytes())
        whd.unlink()
        dat.unlink()

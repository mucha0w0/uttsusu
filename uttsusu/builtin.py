"""Built-in renderer: oto-boundary-exact concatenation without resampler.

Each note's sample segment is cut at the oto boundaries, pitch-shifted
and time-stretched (WSOLA) so the preutterance point lands exactly on
the teacher timeline boundary, then overlap-added with equal-power
crossfades centred on boundaries. Requires numpy (bundled with
praat-parselmouth).
"""
from __future__ import annotations

import math
import wave
from pathlib import Path

from .notes import Note

SR = 44100
_B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


def decode_pitchbend(bend: str) -> list[int]:
    points: list[int] = []
    i = 0
    while i + 1 < len(bend):
        v = (_B64.index(bend[i]) << 6) | _B64.index(bend[i + 1])
        if v >= 2048:
            v -= 4096
        i += 2
        count = 1
        if i < len(bend) and bend[i] == "#":
            j = bend.index("#", i + 1)
            count = int(bend[i + 1:j])
            i = j + 1
        points.extend([v] * count)
    return points


def _read_wav(path: Path):
    import numpy as np
    with wave.open(str(path), "rb") as w:
        n, ch, width, rate = (w.getnframes(), w.getnchannels(),
                              w.getsampwidth(), w.getframerate())
        raw = w.readframes(n)
    dtype = {1: np.uint8, 2: np.int16, 4: np.int32}[width]
    x = np.frombuffer(raw, dtype=dtype).astype(np.float64)
    if width == 1:
        x = (x - 128) / 128
    else:
        x /= 2 ** (8 * width - 1)
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    if rate != SR:
        t = np.arange(int(len(x) * SR / rate)) * rate / SR
        x = np.interp(t, np.arange(len(x)), x)
    return x


def _wsola(x, target_len: int):
    """Time-stretch x to target_len samples (WSOLA)."""
    import numpy as np
    if len(x) == 0 or target_len <= 0:
        return np.zeros(max(0, target_len))
    if abs(len(x) - target_len) < 64:
        y = np.zeros(target_len)
        y[:min(len(x), target_len)] = x[:min(len(x), target_len)]
        return y
    win, hop, tol = 1024, 256, 256
    window = np.hanning(win)
    y = np.zeros(target_len + win)
    norm = np.zeros(target_len + win)
    ratio = len(x) / target_len
    pos = 0
    while pos < target_len:
        src = int(pos * ratio)
        if pos > 0 and src + win + tol < len(x):
            # align to previous output tail
            ref = y[pos:pos + tol]
            best, best_val = src, -1e18
            for cand in range(max(0, src - tol), src + tol, 8):
                seg = x[cand:cand + tol]
                if len(seg) < tol:
                    break
                val = float(np.dot(ref, seg))
                if val > best_val:
                    best, best_val = cand, val
            src = best
        seg = x[src:src + win]
        if len(seg) < win:
            seg = np.pad(seg, (0, win - len(seg)))
        y[pos:pos + win] += seg * window
        norm[pos:pos + win] += window
        pos += hop
    norm[norm < 1e-6] = 1.0
    return (y / norm)[:target_len]


def _pitch_shift(x, ratio: float):
    import numpy as np
    if abs(ratio - 1.0) < 0.01 or len(x) == 0:
        return x
    t = np.arange(int(len(x) / ratio)) * ratio
    shifted = np.interp(t, np.arange(len(x)), x)
    return _wsola(shifted, len(x))


def _sample_f0(path: Path) -> float:
    try:
        import parselmouth
        snd = parselmouth.Sound(str(path))
        pitch = snd.to_pitch_ac(time_step=0.005, pitch_floor=60,
                                pitch_ceiling=600)
        vals = [pitch.get_value_in_frame(i)
                for i in range(pitch.get_number_of_frames())]
        vals = sorted(v for v in vals if v and v == v and v > 0)
        if vals:
            return vals[len(vals) // 2]
    except Exception:
        pass
    return 220.0


def render_builtin(notes: list[Note], out_path: Path,
                   tempo: float = 240.0) -> list[str]:
    import numpy as np
    log: list[str] = []
    total_ms = max((n.start_ms + n.duration_ms for n in notes),
                   default=0) + 100
    out = np.zeros(int(total_ms * SR / 1000))
    fade = int(0.015 * SR)
    f0_cache: dict[Path, float] = {}
    for idx, note in enumerate(notes):
        if note.kind == "rest" or note.oto is None:
            continue
        oto = note.oto
        x = _read_wav(oto.wav_path)
        sample_ms = len(x) * 1000 / SR
        start = int(oto.offset * SR / 1000)
        end_ms = (sample_ms + oto.cutoff if oto.cutoff < 0
                  else oto.offset + oto.cutoff)
        end = min(len(x), int(end_ms * SR / 1000))
        seg = x[start:end]
        pre_src = int(oto.preutterance * SR / 1000)
        target_pre = note.target_pre_ms or oto.preutterance
        # pitch: median bend of this note over its base note
        cents = decode_pitchbend(note.pitchbend)
        med = sorted(cents)[len(cents) // 2] if cents else 0
        target_f0 = 440 * 2 ** ((note.note_num - 69) / 12 + med / 1200)
        if oto.wav_path not in f0_cache:
            f0_cache[oto.wav_path] = _sample_f0(oto.wav_path)
        ratio = target_f0 / f0_cache[oto.wav_path]
        ratio = max(0.5, min(2.0, ratio))
        # piecewise stretch: [0,pre]->target_pre, rest->duration+tail
        tail_ms = 15.0
        head = _pitch_shift(seg[:pre_src], ratio)
        body = _pitch_shift(seg[pre_src:], ratio)
        head = _wsola(head, int(target_pre * SR / 1000))
        body = _wsola(body, int((note.duration_ms + tail_ms)
                                * SR / 1000))
        piece = np.concatenate([head, body])
        gain = np.ones(len(piece)) * note.intensity / 100
        boundary = len(head)
        prev_adj = idx > 0 and notes[idx - 1].kind != "rest"
        next_adj = (idx + 1 < len(notes)
                    and notes[idx + 1].kind != "rest")
        if prev_adj:
            lo = max(0, boundary - fade)
            hi = min(len(piece), boundary + fade)
            t = np.linspace(0, 1, hi - lo)
            gain[lo:hi] *= np.sin(t * math.pi / 2)
            gain[:lo] = 0
        if next_adj:
            end_b = boundary + int(note.duration_ms * SR / 1000)
            lo = max(0, end_b - fade)
            hi = min(len(piece), end_b + fade)
            t = np.linspace(0, 1, hi - lo)
            gain[lo:hi] *= np.cos(t * math.pi / 2)
            gain[hi:] = 0
        pos = int((note.start_ms - target_pre) * SR / 1000)
        lo = max(0, pos)
        hi = min(len(out), pos + len(piece))
        if hi > lo:
            out[lo:hi] += piece[lo - pos:hi - pos] * gain[lo - pos:hi - pos]
        log.append(f"builtin {note.alias} ratio={ratio:.3f}")
    peak = float(np.max(np.abs(out))) if len(out) else 0
    if peak > 0.98:
        out *= 0.98 / peak
    pcm = (out * 32767).astype("<i2")
    with wave.open(str(out_path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return log

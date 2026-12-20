"""F0 track handling: JSON/CSV input, optional Praat, interpolation.

Points are (time_sec, hz); hz <= 0 or None means unvoiced.
"""
from __future__ import annotations

import csv
import json
import math
import statistics
from pathlib import Path


class PitchError(RuntimeError):
    pass


class F0Track:
    def __init__(self, points: list[tuple[float, float]]):
        self.points = sorted((float(t), float(hz or 0.0)) for t, hz in points)

    def __bool__(self) -> bool:
        return any(hz > 0 for _, hz in self.points)

    def to_list(self) -> list[list[float]]:
        return [[round(t, 4), round(hz, 2)] for t, hz in self.points]

    @classmethod
    def from_list(cls, rows) -> "F0Track":
        pts = []
        for row in rows or []:
            if isinstance(row, dict):
                pts.append((row.get("time", row.get("t", 0.0)),
                            row.get("hz", row.get("f0", 0.0)) or 0.0))
            else:
                pts.append((row[0], row[1] or 0.0))
        return cls(pts)

    def voiced_ratio(self, start: float, end: float) -> float:
        inside = [hz for t, hz in self.points if start <= t < end]
        if not inside:
            return 0.0
        return sum(1 for hz in inside if hz > 0) / len(inside)

    def median_hz(self, start: float, end: float) -> float | None:
        vals = [hz for t, hz in self.points if start <= t < end and hz > 0]
        return statistics.median(vals) if vals else None

    def interpolated(self) -> list[tuple[float, float]]:
        """Log-domain interpolation over unvoiced gaps; edges held."""
        voiced = [(t, math.log2(hz)) for t, hz in self.points if hz > 0]
        if not voiced:
            return []
        out = []
        for t, hz in self.points:
            if hz > 0:
                out.append((t, hz))
                continue
            before = [v for v in voiced if v[0] < t]
            after = [v for v in voiced if v[0] > t]
            if before and after:
                (t0, l0), (t1, l1) = before[-1], after[0]
                log_hz = l0 + (l1 - l0) * (t - t0) / (t1 - t0)
            elif before:
                log_hz = before[-1][1]
            else:
                log_hz = after[0][1]
            out.append((t, 2 ** log_hz))
        return out

    def hz_at(self, t: float, interp: list[tuple[float, float]] | None = None):
        pts = interp if interp is not None else self.interpolated()
        if not pts:
            return None
        if t <= pts[0][0]:
            return pts[0][1]
        if t >= pts[-1][0]:
            return pts[-1][1]
        for (t0, h0), (t1, h1) in zip(pts, pts[1:]):
            if t0 <= t <= t1:
                if t1 == t0:
                    return h0
                return 2 ** (math.log2(h0) + (math.log2(h1) - math.log2(h0))
                             * (t - t0) / (t1 - t0))
        return pts[-1][1]

    def smoothed(self, window: int = 5) -> "F0Track":
        """Median smoothing over voiced points (octave-error guard)."""
        if window < 3 or len(self.points) < window:
            return self
        half = window // 2
        out = []
        for i, (t, hz) in enumerate(self.points):
            if hz <= 0:
                out.append((t, hz))
                continue
            vals = [h for _, h in self.points[max(0, i - half):i + half + 1]
                    if h > 0]
            out.append((t, statistics.median(vals)))
        return F0Track(out)


def load_f0(path: str | Path) -> F0Track:
    path = Path(path)
    if path.suffix.lower() == ".csv":
        with path.open(newline="") as f:
            rows = [(r[0], r[1]) for r in csv.reader(f)
                    if len(r) >= 2 and r[0].replace(".", "", 1).isdigit()]
        return F0Track([(float(t), float(hz)) for t, hz in rows])
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("f0") or data.get("points") or []
    return F0Track.from_list(data)


def f0_with_praat(wav_path: str | Path, time_step: float = 0.005,
                  floor: float = 60.0, ceiling: float = 600.0) -> F0Track:
    """Optional path; requires praat-parselmouth (GPL, user-installed)."""
    try:
        import parselmouth
    except ImportError as e:
        raise PitchError(
            "parselmouthがありません。pip install praat-parselmouth "
            "するか、--f0-jsonでF0を渡してください") from e
    sound = parselmouth.Sound(str(wav_path))
    pitch = sound.to_pitch_ac(
        time_step=time_step, pitch_floor=floor, pitch_ceiling=ceiling,
        very_accurate=True, voicing_threshold=0.45,
        octave_jump_cost=0.35)
    times = pitch.xs()
    freqs = pitch.selected_array["frequency"]
    return F0Track([(float(t), float(hz)) for t, hz in zip(times, freqs)])


def hz_to_midi(hz: float) -> float:
    return 69 + 12 * math.log2(hz / 440.0)


def midi_to_hz(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


def cents_between(hz: float, ref_hz: float) -> float:
    return 1200 * math.log2(hz / ref_hz)


def correct_octave_outliers(track: F0Track) -> F0Track:
    """Fix isolated octave errors only; keep the raw contour otherwise.

    Median smoothing flattens real speech pitch movement, so instead a
    point is octave-shifted toward its neighbours only when it deviates
    by more than 600 cents from their median.
    """
    pts = track.points
    out = []
    for i, (t, hz) in enumerate(pts):
        if hz <= 0:
            out.append((t, hz))
            continue
        neigh = [h for j, (_, h) in enumerate(pts)
                 if h > 0 and j != i and abs(j - i) <= 2]
        if neigh:
            med = statistics.median(neigh)
            while hz > med * 2 ** 0.5:
                hz /= 2
            while hz < med / 2 ** 0.5:
                hz *= 2
        out.append((t, hz))
    return F0Track(out)

"""oto.ini parsing, CVVC alias resolution, note building, pitchbend codec.

Core idea: in CVVC oto.ini, preutterance sits on the C/V boundary (CV
entries) and the V/C boundary (VC entries). Aligning preutterance to the
note start makes the note grid equal to the measured phoneme-boundary
grid: CV note length = vowel span, VC note length = consonant span.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .phonemes import Mora, expected_phones
from .pitch import (F0Track, cents_between, correct_octave_outliers,
                    hz_to_midi, midi_to_hz)

B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


# --- pitchbend codec (UTAU: 12-bit cents, Base64 pairs, #runlen# RLE) ---

def encode_pitchbend(cents: list[int]) -> str:
    out: list[str] = []
    last: int | None = None
    run = 0
    for value in cents:
        value = max(-2048, min(2047, int(value)))
        if value == last:
            run += 1
            continue
        if run:
            out.append(f"#{run}#")
            run = 0
        v = value + 4096 if value < 0 else value
        out.append(B64[v >> 6] + B64[v & 0x3F])
        last = value
    if run:
        out.append(f"#{run}#")
    return "".join(out) or "AA"


def decode_pitchbend(text: str) -> list[int]:
    out: list[int] = []
    i = 0
    while i < len(text):
        if text[i] == "#":
            j = text.index("#", i + 1)
            out.extend([out[-1]] * int(text[i + 1:j]))
            i = j + 1
        else:
            v = (B64.index(text[i]) << 6) | B64.index(text[i + 1])
            out.append(v - 4096 if v >= 2048 else v)
            i += 2
    return out


# --- oto.ini -------------------------------------------------------------

@dataclass
class OtoEntry:
    wav_path: Path
    alias: str
    offset: float = 0.0
    consonant: float = 0.0     # fixed region
    cutoff: float = 0.0
    preutterance: float = 0.0
    overlap: float = 0.0


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp932"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("cp932", errors="replace")


def parse_oto_ini(path: Path) -> list[OtoEntry]:
    entries = []
    for line in _decode(path.read_bytes()).splitlines():
        line = line.strip()
        if not line or "=" not in line:
            continue
        filename, rest = line.split("=", 1)
        parts = rest.split(",")
        alias = parts[0].strip() or Path(filename.strip()).stem
        nums = []
        for p in parts[1:6]:
            try:
                nums.append(float(p))
            except ValueError:
                nums.append(0.0)
        nums += [0.0] * (5 - len(nums))
        entries.append(OtoEntry(path.parent / filename.strip(), alias, *nums))
    return entries


@dataclass
class Voicebank:
    root: Path
    entries: dict[str, OtoEntry] = field(default_factory=dict)
    name: str = ""

    @classmethod
    def load(cls, root: str | Path) -> "Voicebank":
        root = Path(root)
        if not root.is_dir():
            raise NotADirectoryError(root)
        vb = cls(root=root, name=root.name)
        char = root / "character.txt"
        if char.exists():
            for line in _decode(char.read_bytes()).splitlines():
                if line.startswith("name="):
                    vb.name = line[5:].strip() or vb.name
        oto_files = sorted(root.rglob("oto.ini"),
                           key=lambda p: len(p.relative_to(root).parts))
        if not oto_files:
            raise FileNotFoundError(f"oto.iniが見つかりません: {root}")
        for oto in oto_files:
            for entry in parse_oto_ini(oto):
                vb.entries.setdefault(entry.alias, entry)
        return vb

    def find(self, candidates: list[str]) -> OtoEntry | None:
        return next((self.entries[c] for c in candidates
                     if c in self.entries), None)


# --- note building --------------------------------------------------------

@dataclass
class NoteConfig:
    tempo: float = 120.0
    transpose: int = 0                 # semitones
    default_note: int = 60             # when no F0 is available
    min_note_ms: float = 5.0
    vowel_drop_ms: float = 30.0        # shorter + unvoiced -> devoiced
    consonant_drop_ms: float = 10.0    # shorter VC -> omitted
    voiced_ratio_min: float = 0.3
    end_note_ms: float = 80.0
    pause_ms: float = 300.0            # when alignment has no silence span
    modulation: float = 0.0
    flags: str = ""


@dataclass
class Note:
    alias: str
    kind: str                # CV / VC / VV / end / rest
    start_ms: float          # boundary time on the teacher timeline
    duration_ms: float
    note_num: int = 60
    velocity: float = 100.0
    intensity: float = 100.0
    pitchbend: str = "AA"
    oto: OtoEntry | None = None
    mora_text: str = ""
    devoiced: bool = False
    dropped: bool = False
    target_pre_ms: float = 0.0  # desired scaled preutterance (teacher)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["oto"] = ({"alias": self.oto.alias,
                     "wav": str(self.oto.wav_path),
                     "offset": self.oto.offset,
                     "consonant": self.oto.consonant,
                     "cutoff": self.oto.cutoff,
                     "preutterance": self.oto.preutterance,
                     "overlap": self.oto.overlap} if self.oto else None)
        return d


def _match_intervals(moras: list[Mora], phones: list[dict]):
    """Assign aligned intervals to expected phones, in order.

    Returns (per-mora {"C": interval|None, "V": interval|None},
             pause durations between phrases, warnings).
    Silence spans are collected as pauses; label mismatches are accepted
    by position but reported.
    """
    expected = expected_phones(moras)

    def role(p):
        if p.get("role"):
            return p["role"]
        label = p.get("phone", p.get("label", ""))
        if label in ("無音", "息", "sil", "sp", ""):
            return "rest"
        return "V" if label in ("a", "i", "u", "e", "o", "N", "M") else "C"

    aligned = [p for p in phones if role(p) != "rest"]
    pauses = [(p["end"] - p["start"]) * 1000
              for p in phones if role(p) == "rest"
              and p["end"] - p["start"] > 0.03]
    warnings = []
    if len(aligned) != len(expected):
        warnings.append(
            f"音素数が一致しません: 期待{len(expected)} / 解析{len(aligned)}。"
            "順序対応で割り当てます")
    per_mora: dict[int, dict] = {}
    for exp, got in zip(expected, aligned):
        got_phone = got.get("phone", got.get("label", ""))
        if exp["phone"] != got_phone and not (
                exp["phone"] == "N" and got_phone in ("N", "M")):
            warnings.append(
                f"音素ラベル不一致: 期待{exp['phone']} / 解析{got_phone}"
                f" ({exp['text']})")
        per_mora.setdefault(exp["mora"], {})[exp["role"]] = got
    return per_mora, pauses, warnings


VOWEL_KANA = {"a": "あ", "i": "い", "u": "う", "e": "え", "o": "お",
              "N": "ん"}


def _vowel_prefixes(vowel: str) -> list[str]:
    """VC/VV/ending prefix spellings: romaji (a k) and kana (あ k).

    The standard CVVC form writes the previous vowel in romaji
    (a k / a い / a R) and standalone vowels in kana (あ), but some
    banks write the prefix vowel in kana too, so try both.
    """
    if vowel == "N":
        return ["n", "N", "ん"]
    kana = VOWEL_KANA.get(vowel)
    return [vowel, kana] if kana and kana != vowel else [vowel]


def _velocity_for(oto: OtoEntry | None, target_cons_ms: float) -> float:
    """Scale the oto consonant (preutterance) to the measured length.

    UTAU: consonant length multiplier = 2 ** ((100 - velocity) / 100).
    """
    if not oto or oto.preutterance <= 0 or target_cons_ms <= 0:
        return 100.0
    velocity = 100 - 100 * math.log2(target_cons_ms / oto.preutterance)
    return max(0.0, min(200.0, velocity))


def build_notes(moras: list[Mora], phones: list[dict], f0: F0Track,
                vb: Voicebank, config: NoteConfig | None = None,
                total_duration_s: float | None = None,
                energy: list[tuple[float, float]] | None = None
                ) -> tuple[list[Note], list[str]]:
    cfg = config or NoteConfig()
    per_mora, pauses, warnings = _match_intervals(moras, phones)
    f0 = correct_octave_outliers(f0)
    interp = f0.interpolated()
    notes: list[Note] = []
    pause_idx = 0
    # One base note for the whole utterance: per-note quantization of a
    # speech F0 contour makes every CV/VC segment jump pitch (ケロケロ).
    all_hz = [hz for _, hz in f0.points if hz > 0]
    base_note = (max(24, min(96, int(round(hz_to_midi(
        sorted(all_hz)[len(all_hz) // 2])))))
        if all_hz else cfg.default_note)

    def pitch_for(start_s: float, end_s: float, duration_ms: float,
                  oto: OtoEntry | None = None, velocity: float = 100.0):
        if not interp:
            return cfg.default_note + cfg.transpose, "AA"
        note_num = base_note + cfg.transpose
        # Pitchbend points: 96 per quarter note at the render tempo.
        # The resampler applies the curve from the sample start, so cover
        # the preutterance portion before the note boundary too, plus the
        # render tail (render.py requests duration + preutterance + 50ms).
        step_ms = 60000 / cfg.tempo / 96
        # Bend timeline starts at note start - preutterance - STP; the
        # preutterance here is velocity-scaled (before 食い込み補正).
        pre_ms = (oto.preutterance * 2 ** (1 - velocity / 100)
                  if oto else 0.0)
        count = max(1, int((duration_ms + pre_ms + 50) / step_ms))
        ref = midi_to_hz(base_note)
        cents = []
        for i in range(count):
            hz = f0.hz_at(start_s - pre_ms / 1000 + i * step_ms / 1000,
                          interp)
            cents.append(max(-1900, min(1900, int(round(
                cents_between(hz, ref))))) if hz else 0)
        return note_num, encode_pitchbend(cents)

    # Split into phrases at rest moras.
    phrases: list[list[int]] = [[]]
    for i, mora in enumerate(moras):
        if mora.kind == "rest":
            phrases.append([])
        else:
            phrases[-1].append(i)
    phrases = [p for p in phrases if p]

    def interval_db(start_s: float, end_s: float) -> float | None:
        if not energy:
            return None
        vals = [db for t, db in energy if start_s <= t < end_s]
        return max(vals) if vals else None

    vowel_dbs = [interval_db(sp["V"]["start"], sp["V"]["end"])
                 for sp in per_mora.values() if sp.get("V")]
    vowel_dbs = sorted(d for d in vowel_dbs if d is not None)
    ref_db = vowel_dbs[len(vowel_dbs) // 2] if vowel_dbs else None

    def phrase_first_vowel_ms(phrase):
        for idx in phrase:
            spans = per_mora.get(idx, {})
            if spans.get("V"):
                return spans["V"]["start"] * 1000
            if spans.get("C"):
                return spans["C"]["end"] * 1000
        return 0.0

    def phrase_last_end_ms(phrase):
        for idx in reversed(phrase):
            spans = per_mora.get(idx, {})
            span = spans.get("V") or spans.get("C")
            if span:
                return span["end"] * 1000
        return 0.0

    for phrase_no, phrase in enumerate(phrases):
        if phrase_no == 0:
            # Leading silence: rest up to the first vowel onset so the
            # output timeline matches the teacher's absolute timing.
            lead = phrase_first_vowel_ms(phrase)
            if lead > 30:
                notes.append(Note("R", "rest", 0.0, lead,
                                  note_num=cfg.default_note))
        else:
            # Rest spans prev vowel end -> next vowel onset (silence plus
            # the next consonant, which overlaps the rest's tail). Using
            # the silence span alone makes the next vowel early.
            gap = (phrase_first_vowel_ms(phrase)
                   - phrase_last_end_ms(phrases[phrase_no - 1]))
            if gap <= 0:
                gap = pauses[pause_idx] if pause_idx < len(pauses) \
                    else cfg.pause_ms
            pause_idx += 1
            notes.append(Note("R", "rest", notes[-1].start_ms
                              + notes[-1].duration_ms if notes else 0,
                              max(gap, cfg.min_note_ms),
                              note_num=cfg.default_note))
        prev: Mora | None = None
        pending_closure_ms = 0.0
        for pos, mora_idx in enumerate(phrase):
            mora = moras[mora_idx]
            spans = per_mora.get(mora_idx, {})
            c_span, v_span = spans.get("C"), spans.get("V")
            c_ms = (c_span["end"] - c_span["start"]) * 1000 if c_span else 0.0
            v_ms = (v_span["end"] - v_span["start"]) * 1000 if v_span else 0.0
            v_start = v_span["start"] if v_span else (
                c_span["end"] if c_span else 0.0)
            c_start = c_span["start"] if c_span else v_start

            if mora.kind == "Q":
                # っ is not an alias: it lengthens the following consonant
                # (the VC note), or becomes silence when nothing follows.
                # ("cl" is only the OpenJTalk closure symbol used for
                # alignment, not a UTAU alias.)
                nxt = (moras[phrase[pos + 1]]
                       if pos + 1 < len(phrase) else None)
                if nxt is not None and nxt.kind == "CV":
                    pending_closure_ms += c_ms
                else:
                    notes.append(Note(
                        "R", "rest", c_start * 1000,
                        max(c_ms, cfg.min_note_ms),
                        note_num=cfg.default_note, mora_text=mora.text))
                continue

            if pos == 0:
                candidates = [f"- {mora.text}", mora.text]
                oto = vb.find(candidates)
                duration = max(v_ms, cfg.min_note_ms)
                note_num, bend = pitch_for(v_start, v_start + v_ms / 1000,
                                           duration, oto, _velocity_for(oto, c_ms))
                notes.append(Note(
                    oto.alias if oto else candidates[0], "CV",
                    v_start * 1000, duration, note_num,
                    velocity=_velocity_for(oto, c_ms), pitchbend=bend,
                    oto=oto, mora_text=mora.text, target_pre_ms=c_ms,
                    warnings=[] if oto else
                    [f"エイリアスがありません: {candidates}"]))
            elif (mora.kind == "V" and prev is not None
                    and prev.vowel == mora.vowel and notes
                    and notes[-1].kind in ("CV", "VV")):
                # Same vowel continuing (おお/ー): one long vowel note,
                # not a VV transition.
                notes[-1].duration_ms += v_ms
                _, bend = pitch_for(
                    notes[-1].start_ms / 1000,
                    notes[-1].start_ms / 1000
                    + notes[-1].duration_ms / 1000,
                    notes[-1].duration_ms, notes[-1].oto,
                    notes[-1].velocity)
                notes[-1].pitchbend = bend
            elif mora.kind in ("V", "N"):
                # Continuous-style VV aliases: 「a あ」「i あ」 (previous
                # vowel + this kana). Long-vowel ー uses its vowel kana.
                kana = (VOWEL_KANA.get(mora.vowel, mora.text)
                        if mora.text == "ー" else mora.text)
                candidates = ([f"{p} {kana}"
                               for p in _vowel_prefixes(prev.vowel)]
                              if prev and prev.vowel else [])
                candidates += [f"a {kana}", f"* {kana}", kana]
                candidates = list(dict.fromkeys(candidates))
                oto = vb.find(candidates)
                duration = max(v_ms, cfg.min_note_ms)
                vv_velocity = _velocity_for(
                    oto, notes[-1].duration_ms if notes else 0)
                note_num, bend = pitch_for(v_start, v_start + v_ms / 1000,
                                           duration, oto, vv_velocity)
                notes.append(Note(
                    oto.alias if oto else candidates[0], "VV",
                    v_start * 1000, duration, note_num,
                    velocity=vv_velocity, pitchbend=bend,
                    target_pre_ms=notes[-1].duration_ms if notes else 0,
                    oto=oto, mora_text=mora.text,
                    warnings=[] if oto else
                    [f"エイリアスがありません: {candidates}"]))
            else:  # CV after the phrase head: VC transition + CV
                if pending_closure_ms and not (prev and prev.vowel):
                    notes.append(Note(
                        "R", "rest",
                        (c_start * 1000) - pending_closure_ms,
                        pending_closure_ms,
                        note_num=cfg.default_note, mora_text="っ"))
                    pending_closure_ms = 0.0
                if prev is not None and prev.vowel:
                    vc_ms = c_ms + pending_closure_ms
                    pending_closure_ms = 0.0
                    if True:
                        candidates = [f"{p} {mora.consonant}"
                                      for p in _vowel_prefixes(prev.vowel)]
                        oto = vb.find(candidates)
                        vc_velocity = _velocity_for(
                            oto, notes[-1].duration_ms if notes else 0)
                        note_num, bend = pitch_for(
                            c_start - (vc_ms - c_ms) / 1000,
                            c_start + c_ms / 1000, vc_ms, oto, vc_velocity)
                        notes.append(Note(
                            oto.alias if oto else candidates[0], "VC",
                            c_start * 1000 - (vc_ms - c_ms), vc_ms,
                            note_num, velocity=vc_velocity,
                            pitchbend=bend,
                            target_pre_ms=notes[-1].duration_ms
                            if notes else 0,
                            oto=oto, mora_text=mora.text,
                            warnings=[] if oto else
                            [f"エイリアスがありません: {candidates}"]))
                candidates = [mora.text]
                oto = vb.find(candidates)
                # Measure the centre of the interval: alignment
                # boundaries are +-20ms, edges belong to neighbours.
                c0 = v_start + v_ms * 0.0002
                c1 = v_start + v_ms * 0.0008
                voiced = f0.voiced_ratio(c0, c1) if c1 > c0 else \
                    f0.voiced_ratio(v_start, v_start + v_ms / 1000)
                v_db = interval_db(c0, c1)
                rel_db = (v_db - ref_db) if (v_db is not None
                                             and ref_db is not None) else None
                # Forced alignment assigns an interval even to a dropped
                # vowel (borrowing time from the consonants), so duration
                # alone under-detects. Combine the devoicing environment
                # with actual voicing: candidate + mostly unvoiced means
                # the vowel is not really there, whatever its interval.
                score = mora.devoicing_score
                candidate = score >= 0.4
                # Rule prior x acoustic evidence. A high prior drops
                # unless the vowel is clearly voiced and loud; a mid
                # prior needs acoustic support; a low prior never drops
                # (analysis alone was producing false positives).
                loud_voiced = voiced > 0.6 and (rel_db is None
                                                or rel_db > -6)
                if score >= 0.75:
                    dropped = not loud_voiced
                elif score >= 0.5:
                    dropped = voiced < 0.5 and (rel_db is None
                                                or rel_db < -4)
                else:
                    dropped = False
                devoiced = candidate and (dropped or v_ms < 60
                                          or voiced < 0.5)
                if candidate:
                    warnings.append(
                        f"無声化候補 {mora.text}: 予測{score:.2f} 区間{v_ms:.0f}ms "
                        f"有声率{voiced:.2f} "
                        f"相対音量{rel_db if rel_db is None else round(rel_db, 1)}dB "
                        f"-> {'脱落' if dropped else '無声化' if devoiced else '通常'}")
                if dropped and notes and notes[-1].kind == "VC" \
                        and notes[-1].mora_text == mora.text:
                    # Omit the CV note; its interval is really consonant
                    # time, so give it to the VC note. Clearing the vowel
                    # also stops the next VC from re-adding a vowel tail.
                    notes[-1].duration_ms += v_ms
                    notes[-1].dropped = True
                    warnings.append(
                        f"母音脱落と判定しCVを省略: {mora.text} "
                        f"(区間{v_ms:.0f}ms, 有声率{voiced:.2f})")
                    mora.vowel = None
                    prev = mora
                    continue
                duration = max(v_ms, cfg.min_note_ms)
                intensity = 100.0
                if dropped:
                    intensity = 30.0
                elif devoiced:
                    intensity = 40.0
                note_num, bend = pitch_for(v_start, v_start + v_ms / 1000,
                                           duration, oto, _velocity_for(oto, c_ms))
                notes.append(Note(
                    oto.alias if oto else candidates[0], "CV",
                    v_start * 1000, duration, note_num,
                    velocity=_velocity_for(oto, c_ms),
                    intensity=intensity,
                    pitchbend=bend, oto=oto, mora_text=mora.text,
                    devoiced=devoiced, dropped=dropped,
                    target_pre_ms=c_ms,
                    warnings=[] if oto else
                    [f"エイリアスがありません: {candidates}"]))
            prev = mora

        # Ending sample only at the very end, sized to the teacher's
        # actual tail; a fixed addition stretches the total length.
        last = moras[phrase[-1]]
        tail_ms = (total_duration_s * 1000 - phrase_last_end_ms(phrase)
                   if total_duration_s else 0.0)
        if phrase_no == len(phrases) - 1 and last.vowel \
                and tail_ms >= 30:
            oto = vb.find([f"{p} R"
                           for p in _vowel_prefixes(last.vowel)])
            if oto:
                end_ms = notes[-1].start_ms + notes[-1].duration_ms
                end_dur = min(tail_ms, 300.0)
                note_num, bend = pitch_for(end_ms / 1000,
                                           end_ms / 1000 + end_dur / 1000,
                                           end_dur, oto)
                notes.append(Note(oto.alias, "end", end_ms, end_dur,
                                  note_num, pitchbend=bend, oto=oto,
                                  mora_text=last.text))
    return notes, warnings

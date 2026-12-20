import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from uttsusu.notes import Note, OtoEntry, Voicebank  # noqa: E402
from uttsusu.render import _layout, build_commands  # noqa: E402


def note(alias, duration, pre, ovl, velocity=100.0):
    oto = OtoEntry(Path(f"{alias}.wav"), alias, consonant=50,
                   preutterance=pre, overlap=ovl)
    return Note(alias, "CV", 0, duration, velocity=velocity, oto=oto)


class LayoutTest(unittest.TestCase):
    def test_velocity_scales_preutterance(self):
        # velocity 200 -> stretch 0.5 -> preutterance halves
        lay = _layout([note("か", 100, 80, 20, velocity=200)])
        self.assertAlmostEqual(lay[0]["pre"], 40)
        self.assertAlmostEqual(lay[0]["overlap"], 10)
        self.assertAlmostEqual(lay[0]["stp"], 0)

    def test_intrusion_correction(self):
        # prev 40ms, next pre-overlap = 60 > 20 -> scaled to fit half
        notes = [note("a k", 40, 50, 10), note("か", 100, 80, 20)]
        lay = _layout(notes)
        self.assertAlmostEqual(lay[1]["pre"], 80 * (20 / 60))
        self.assertAlmostEqual(lay[1]["overlap"], 20 * (20 / 60))
        self.assertAlmostEqual(lay[1]["stp"], 80 - 80 * (20 / 60))

    def test_dur_correction_and_length(self):
        notes = [note("か", 100, 80, 20), note("き", 100, 80, 20)]
        lay = _layout(notes)
        # next note is intrusion-corrected: pre 80->66.7, ovl 20->16.7
        # durCorrection = pre - max(next_pre, next_pre-next_ovl) + next_ovl
        self.assertAlmostEqual(lay[0]["dur_correction"], 30)
        vb = Voicebank(Path("."))
        cmds = build_commands(notes, vb, "resampler.exe", "wavtool.exe",
                              "out.wav", "cache")
        # length_req = ceil((100+30+0)/50+0.5)*50 = 200
        self.assertEqual(cmds[0][7], "200")
        self.assertTrue(cmds[1][4].endswith("@240+30"))


if __name__ == "__main__":
    unittest.main()


class ClosureTest(unittest.TestCase):
    def test_small_tsu_lengthens_next_consonant(self):
        from uttsusu.notes import NoteConfig, build_notes
        from uttsusu.phonemes import moras_from_kana
        from uttsusu.pitch import F0Track
        vb = Voicebank(Path("."))
        for alias in ("- ず", "u t", "と", "o R"):
            vb.entries[alias] = OtoEntry(Path("x.wav"), alias,
                                         consonant=50, preutterance=50,
                                         overlap=20)
        moras = moras_from_kana("ずっと")
        phones = [
            {"phone": "z", "start": 0.0, "end": 0.05},
            {"phone": "u", "start": 0.05, "end": 0.15},
            {"phone": "cl", "start": 0.15, "end": 0.25},
            {"phone": "t", "start": 0.25, "end": 0.30},
            {"phone": "o", "start": 0.30, "end": 0.45},
        ]
        f0 = F0Track([(t / 100, 200.0) for t in range(50)])
        notes, _ = build_notes(moras, phones, f0, vb, NoteConfig(),
                               total_duration_s=0.53)
        self.assertEqual([n.alias for n in notes],
                         ["R", "- ず", "u t", "と", "o R"])
        # VC = closure 100ms + t 50ms; no っ/cl alias note
        self.assertAlmostEqual(notes[2].duration_ms, 150)
        # Total = teacher length exactly (leading rest + tail ending)
        self.assertAlmostEqual(
            sum(n.duration_ms for n in notes), 530)


class KanaPrefixAliasTest(unittest.TestCase):
    def test_kana_vowel_prefix_bank(self):
        from uttsusu.notes import NoteConfig, build_notes
        from uttsusu.phonemes import moras_from_kana
        from uttsusu.pitch import F0Track
        vb = Voicebank(Path("."))
        for alias in ("- か", "あ s", "さ", "あ R"):
            vb.entries[alias] = OtoEntry(Path("x.wav"), alias,
                                         consonant=50, preutterance=50,
                                         overlap=20)
        moras = moras_from_kana("かさ")
        phones = [
            {"phone": "k", "start": 0.0, "end": 0.05},
            {"phone": "a", "start": 0.05, "end": 0.20},
            {"phone": "s", "start": 0.20, "end": 0.30},
            {"phone": "a", "start": 0.30, "end": 0.45},
        ]
        f0 = F0Track([(t / 100, 200.0) for t in range(50)])
        notes, warnings = build_notes(moras, phones, f0, vb, NoteConfig(),
                                      total_duration_s=0.53)
        self.assertEqual([n.alias for n in notes],
                         ["R", "- か", "あ s", "さ", "あ R"])


class PauseMoraTest(unittest.TestCase):
    def test_punctuation_mora_is_rest(self):
        from uttsusu.phonemes import moras_from_query
        q = {"accent_phrases": [
            {"moras": [{"text": "ワ", "consonant": "w", "vowel": "a"},
                       {"text": ",", "consonant": None, "vowel": "a"}],
             "pause_mora": None},
            {"moras": [{"text": "ン", "consonant": None, "vowel": "N"}],
             "pause_mora": None},
        ]}
        moras = moras_from_query(q)
        self.assertEqual([(m.text, m.kind) for m in moras],
                         [("わ", "CV"), ("", "rest"), ("ん", "N")])
        self.assertEqual(moras[2].vowel, "N")


class SilenceRefineTest(unittest.TestCase):
    def test_pause_not_absorbed_into_vowel(self):
        import math
        import struct
        import tempfile
        import wave
        from uttsusu.align import refine_silence
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "teacher.wav"
            rate = 44100
            frames = []
            for i in range(rate):  # 0.4s tone, 0.3s silence, 0.3s tone
                t = i / rate
                v = 8000 * math.sin(2 * math.pi * 200 * t) \
                    if t < 0.4 or t >= 0.7 else 0
                frames.append(struct.pack("<h", int(v)))
            with wave.open(str(path), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(b"".join(frames))
            # Aligner absorbed the pause into the vowel interval.
            phones = [{"phone": "a", "role": "V", "start": 0.1, "end": 0.7},
                      {"phone": "k", "role": "C", "start": 0.7, "end": 0.75},
                      {"phone": "a", "role": "V", "start": 0.75, "end": 1.0}]
            out = refine_silence(path, phones)
            vowel = [p for p in out if p["role"] == "V"][0]
            self.assertAlmostEqual(vowel["end"], 0.4, delta=0.02)
            rests = [p for p in out if p["role"] == "rest"]
            self.assertTrue(any(abs(r["start"] - 0.4) < 0.02
                                and abs(r["end"] - 0.7) < 0.02
                                for r in rests))


class DevoicingScoreTest(unittest.TestCase):
    def test_rule_prior(self):
        from uttsusu.phonemes import moras_from_query
        def q(moras, accent=0):
            return {"accent_phrases": [{"moras": moras, "accent": accent,
                                        "pause_mora": None}]}
        # です: final su after voiceless, phrase end -> high
        m = moras_from_query(q([
            {"text": "デ", "consonant": "d", "vowel": "e"},
            {"text": "ス", "consonant": "s", "vowel": "u"}], accent=1))
        self.assertGreaterEqual(m[1].devoicing_score, 0.65)
        # きく with accent on く: き devoices, く does not
        m = moras_from_query(q([
            {"text": "キ", "consonant": "k", "vowel": "i"},
            {"text": "ク", "consonant": "k", "vowel": "u"}], accent=2))
        self.assertGreaterEqual(m[0].devoicing_score, 0.65)
        self.assertLess(m[1].devoicing_score, 0.4)
        # すぎ: u before voiced g -> low
        m = moras_from_query(q([
            {"text": "ス", "consonant": "s", "vowel": "u"},
            {"text": "ギ", "consonant": "g", "vowel": "i"}], accent=1))
        self.assertLess(m[0].devoicing_score, 0.4)


class ExactBoundaryTest(unittest.TestCase):
    def test_target_pre_forces_stp_and_centered_envelope(self):
        from uttsusu.render import _layout
        oto = OtoEntry(Path("x.wav"), "か", consonant=200,
                       preutterance=120, overlap=60)
        prev = Note("あ", "CV", 0, 100, oto=oto)
        # velocity capped: scaled pre = 60, teacher consonant = 30
        note = Note("か", "CV", 100, 100, velocity=200, oto=oto,
                    target_pre_ms=30)
        layout = _layout([prev, note])
        self.assertAlmostEqual(layout[1]["pre"], 30)
        self.assertAlmostEqual(layout[1]["stp"], 30)
        env = layout[1]["envelope"]
        self.assertEqual(env[4], "100")


class BuiltinEngineTest(unittest.TestCase):
    def test_render_exact_length(self):
        import math as _math
        import wave as _wave
        from uttsusu.builtin import render_builtin, decode_pitchbend
        self.assertEqual(decode_pitchbend("AA#3#"), [0, 0, 0])
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            wav = td / "a.wav"
            frames = b"".join(
                int(12000 * _math.sin(2 * _math.pi * 220 * i / 44100))
                .to_bytes(2, "little", signed=True)
                for i in range(44100))
            with _wave.open(str(wav), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2)
                w.setframerate(44100); w.writeframes(frames)
            oto = OtoEntry(wav, "か", offset=100, consonant=200,
                           cutoff=-100, preutterance=120, overlap=60)
            notes = [Note("R", "rest", 0, 50),
                     Note("か", "CV", 50, 150, oto=oto,
                          target_pre_ms=40),
                     Note("a R", "end", 200, 50, oto=oto,
                          target_pre_ms=150)]
            out = td / "out.wav"
            render_builtin(notes, out)
            with _wave.open(str(out), "rb") as w:
                dur_ms = w.getnframes() * 1000 / w.getframerate()
            self.assertAlmostEqual(dur_ms, 350, delta=5)

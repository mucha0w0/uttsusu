import io
import json
import math
import os
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from uttsusu.align import EngineAligner, load_alignment_json  # noqa: E402
from uttsusu.cli import main  # noqa: E402
from uttsusu.notes import (NoteConfig, Voicebank, build_notes,  # noqa: E402
                           decode_pitchbend, encode_pitchbend)
from uttsusu.phonemes import moras_from_kana, moras_from_query  # noqa: E402
from uttsusu.pitch import F0Track  # noqa: E402
from uttsusu.teacher import AivisSpeechClient  # noqa: E402


def write_wav(path: Path, sec: float = 0.5, rate: int = 44100):
    frames = b"".join(
        struct.pack("<h", int(8000 * math.sin(2 * math.pi * 220 * i / rate)))
        for i in range(int(rate * sec)))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)


QUERY = {"accent_phrases": [{
    "moras": [
        {"text": "デ", "consonant": "d", "vowel": "e"},
        {"text": "ス", "consonant": "s", "vowel": "u"},
    ],
    "pause_mora": None,
}]}

# です: d 0-60ms, e 60-180ms, s 180-260ms, u 260-280ms (devoiced, short)
ALIGNMENT = {
    "phones": [
        {"phone": "d", "start": 0.00, "end": 0.06},
        {"phone": "e", "start": 0.06, "end": 0.18},
        {"phone": "s", "start": 0.18, "end": 0.26},
        {"phone": "u", "start": 0.26, "end": 0.28},
    ],
    "f0": [[t / 100, 200.0 if t < 26 else 0.0] for t in range(0, 30)],
}


def make_voicebank(root: Path) -> Path:
    vb = root / "vb"
    vb.mkdir()
    for name in ("de.wav", "e_s.wav", "su.wav", "u_R.wav"):
        write_wav(vb / name)
    (vb / "oto.ini").write_bytes(
        "de.wav=- で,0,100,0,60,30\n"
        "e_s.wav=e s,0,80,0,50,40\n"
        "su.wav=す,0,100,0,70,30\n"
        "u_R.wav=u R,0,50,0,40,20\n".encode("cp932"))
    (vb / "character.txt").write_bytes("name=テストCVVC\n".encode("cp932"))
    return vb


class PhonemeTest(unittest.TestCase):
    def test_query_and_devoicing_candidate(self):
        moras = moras_from_query(QUERY)
        self.assertEqual([(m.text, m.consonant, m.vowel) for m in moras],
                         [("で", "d", "e"), ("す", "s", "u")])
        self.assertTrue(moras[1].devoicing_candidate)

    def test_kana_fallback(self):
        moras = moras_from_kana("きゃく。ずっと")
        self.assertEqual([m.text for m in moras],
                         ["きゃ", "く", "", "ず", "っ", "と"])
        self.assertEqual(moras[0].consonant, "ky")
        self.assertEqual(moras[4].kind, "Q")


class PitchbendTest(unittest.TestCase):
    def test_roundtrip_with_rle(self):
        cents = [0, 0, 0, 100, -100, -100, 2047, -2048, 5]
        encoded = encode_pitchbend(cents)
        self.assertIn("#", encoded)
        self.assertEqual(decode_pitchbend(encoded), cents)


class TeacherTest(unittest.TestCase):
    def test_client_urls(self):
        seen = []

        def opener(req, timeout=None):
            seen.append((req.method, req.full_url))
            body = (b'[{"name":"x","styles":[{"id":1,"name":"n"}]}]'
                    if req.full_url.endswith("/speakers")
                    else b'{"accent_phrases":[]}'
                    if "/audio_query" in req.full_url else b"RIFFfake")
            return io.BytesIO(body)

        client = AivisSpeechClient("http://127.0.0.1:10101", opener=opener)
        self.assertEqual(client.speakers()[0]["name"], "x")
        wav, _ = client.synthesize("です", 1)
        self.assertEqual(wav, b"RIFFfake")
        self.assertIn("/audio_query?text=", seen[1][1])
        self.assertIn("speaker=1", seen[1][1])


class NotesTest(unittest.TestCase):
    def test_cvvc_notes_and_devoicing(self):
        with tempfile.TemporaryDirectory() as tmp:
            vb = Voicebank.load(make_voicebank(Path(tmp)))
            self.assertEqual(vb.name, "テストCVVC")
            moras = moras_from_query(QUERY)
            notes, warnings = build_notes(
                moras, ALIGNMENT["phones"],
                F0Track.from_list(ALIGNMENT["f0"]), vb, NoteConfig())
            # Final u is devoicing-candidate, 20ms, unvoiced -> dropped:
            # CV omitted, its interval goes to the VC note, no ending.
            # Leading rest up to first vowel onset (60ms), then notes.
            self.assertEqual([n.alias for n in notes],
                             ["R", "- で", "e s"])
            self.assertEqual([n.kind for n in notes],
                             ["rest", "CV", "VC"])
            self.assertAlmostEqual(notes[0].duration_ms, 60)
            self.assertAlmostEqual(notes[1].duration_ms, 120)  # vowel span
            self.assertAlmostEqual(notes[2].duration_ms, 100)  # 80 + 20
            self.assertTrue(notes[2].dropped)
            self.assertTrue(all(n.oto for n in notes[1:]))
            # 200Hz -> MIDI 55 (G3) approx
            self.assertEqual(notes[1].note_num, 55)


FAKE_ENGINE = """#!/usr/bin/env python3
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if msg["type"] == "hello":
        print(json.dumps({"type": "ready", "apiVersion": 1}), flush=True)
    elif msg["type"] == "analyze":
        spans = [
            {"start": 0.0, "end": 0.06, "label": "d", "token": "デ"},
            {"start": 0.06, "end": 0.18, "label": "e", "token": "デ"},
            {"start": 0.18, "end": 0.26, "label": "s", "token": "ス"},
            {"start": 0.26, "end": 0.28, "label": "u", "token": "ス"},
        ]
        print(json.dumps({"type": "progress", "fraction": 0.5}), flush=True)
        print(json.dumps({"type": "result", "id": msg["id"],
                          "spans": spans}), flush=True)
    elif msg["type"] == "shutdown":
        break
"""

FAKE_RESAMPLER = """#!/usr/bin/env python3
import shutil, sys
shutil.copyfile(sys.argv[1], sys.argv[2])
"""

FAKE_WAVTOOL = """#!/usr/bin/env python3
import sys
data = open(sys.argv[2], "rb").read()
with open(sys.argv[1], "ab") as f:
    f.write(data)
"""


def make_exe(path: Path, source: str) -> str:
    path.write_text(source, encoding="utf-8")
    os.chmod(path, 0o755)
    if os.name == "nt":
        # Windows cannot exec a .py directly; wrap it in a .bat
        bat = Path(str(path) + ".bat")
        bat.write_text(f'@"{sys.executable}" "%~dp0{path.name}" %*\r\n',
                       encoding="utf-8")
        return str(bat)
    return str(path)


class EndToEndTest(unittest.TestCase):
    def test_engine_aligner(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_exe(root / "engine.py", FAKE_ENGINE)
            wav = root / "teacher.wav"
            write_wav(wav, sec=0.3)
            aligner = EngineAligner(
                command=[sys.executable, str(root / "engine.py")])
            result = aligner.align(wav, moras_from_query(QUERY))
            self.assertEqual([p["phone"] for p in result["phones"]],
                             ["d", "e", "s", "u"])

    def test_cli_run_with_fake_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vb = make_voicebank(root)
            teacher = root / "teacher.wav"
            write_wav(teacher, sec=0.3)
            query = root / "query.json"
            query.write_text(json.dumps(QUERY, ensure_ascii=False),
                             encoding="utf-8")
            alignment = root / "alignment.json"
            alignment.write_text(json.dumps(ALIGNMENT), encoding="utf-8")
            resampler = make_exe(root / "resampler.py", FAKE_RESAMPLER)
            wavtool = make_exe(root / "wavtool.py", FAKE_WAVTOOL)
            out = root / "out.wav"
            work = root / "work"
            rc = main(["run", "--teacher-wav", str(teacher),
                       "--query-json", str(query),
                       "--alignment-json", str(alignment),
                       "--voicebank", str(vb),
                       "--resampler", resampler, "--wavtool", wavtool,
                       "--out", str(out), "--work-dir", str(work)])
            self.assertEqual(rc, 0)
            self.assertTrue(out.exists() and out.stat().st_size > 0)
            notes = json.loads((work / "notes.json").read_text(
                encoding="utf-8"))
            # Teacher fixture is a constant sine (loud), so the final
            # vowel is judged present despite no F0 there.
            self.assertEqual([n["alias"] for n in notes["notes"]],
                             ["R", "- で", "e s", "す"])
            commands = (work / "commands.txt").read_text(encoding="utf-8")
            self.assertIn("resampler.py", commands)
            self.assertIn("wavtool.py", commands)
            # dry-run also works without executing
            rc = main(["run", "--teacher-wav", str(teacher),
                       "--query-json", str(query),
                       "--alignment-json", str(alignment),
                       "--voicebank", str(vb),
                       "--resampler", resampler, "--wavtool", wavtool,
                       "--out", str(root / "out2.wav"),
                       "--work-dir", str(work), "--dry-run"])
            self.assertEqual(rc, 0)

    def test_alignment_json_engine_spans_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.json"
            path.write_text(json.dumps({"spans": [
                {"start": 0, "end": 0.1, "label": "無音", "token": ""},
                {"start": 0.1, "end": 0.2, "label": "k", "token": "か"},
                {"start": 0.2, "end": 0.4, "label": "a", "token": "か"},
            ]}, ensure_ascii=False), encoding="utf-8")
            result = load_alignment_json(path)
            self.assertEqual([p["role"] for p in result["phones"]],
                             ["rest", "C", "V"])


if __name__ == "__main__":
    unittest.main()

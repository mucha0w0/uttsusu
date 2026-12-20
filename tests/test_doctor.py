import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from uttsusu.doctor import format_checks, run_checks  # noqa: E402
from uttsusu.gui import DEFAULTS  # noqa: E402

SPEAKERS = [{"name": "話者", "styles": [{"id": 123, "name": "ノーマル"}]}]


def make_fixture(tmp: str, manifest=None, oto="a.wav=- か,0,100,300,60,20\n"
                                             "a.wav=か,0,100,300,60,20\n"
                                             "a.wav=a k,0,50,200,40,10\n"
                                             "a.wav=a R,0,50,200,40,10\n"):
    root = Path(tmp)
    engine = root / "engine"
    engine.mkdir()
    (engine / "manifest.json").write_text(json.dumps(
        manifest or {"id": "otocetera.mms.praat", "apiVersion": 1,
                     "command": ["{python}", "engine.py"]}),
        encoding="utf-8")
    vb = root / "vb"
    vb.mkdir()
    (vb / "oto.ini").write_bytes(oto.encode("cp932"))
    for name in ("resampler.exe", "wavtool.exe"):
        (root / name).write_bytes(b"MZ")
    settings = dict(DEFAULTS, speaker="123: 話者 / ノーマル",
                    align_engine_dir=str(engine), voicebank=str(vb),
                    resampler=str(root / "resampler.exe"),
                    wavtool=str(root / "wavtool.exe"), praat=False)
    return settings


def by_label(checks):
    return {label: status for status, label, _ in checks}


class DoctorTest(unittest.TestCase):
    def test_all_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            checks = run_checks(make_fixture(tmp), speakers=SPEAKERS)
            statuses = by_label(checks)
            self.assertEqual(statuses["AivisSpeech"], "ok")
            self.assertEqual(statuses["MMS+Praatエンジン"], "ok")
            self.assertEqual(statuses["CVVC音源"], "ok")
            self.assertEqual(statuses["resampler"], "ok")
            self.assertNotIn("ng", statuses.values())
            self.assertIn("すべて問題ありません", format_checks(checks))

    def test_old_engine_and_missing_speaker(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = make_fixture(
                tmp, manifest={"id": "mms.praat", "apiVersion": 0,
                               "command": ["x"]})
            settings["speaker"] = "999"
            statuses = by_label(run_checks(settings, speakers=SPEAKERS))
            self.assertEqual(statuses["MMS+Praatエンジン"], "ng")
            self.assertEqual(statuses["AivisSpeech"], "ng")

    def test_non_cvvc_voicebank_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = make_fixture(tmp, oto="a.wav=か,0,100,300,60,20\n")
            statuses = by_label(run_checks(settings, speakers=SPEAKERS))
            self.assertEqual(statuses["CVVC音源"], "warn")

    def test_missing_paths_are_ng_not_crash(self):
        checks = run_checks(dict(DEFAULTS, praat=False), speakers=[])
        self.assertIn("ng", by_label(checks).values())


if __name__ == "__main__":
    unittest.main()

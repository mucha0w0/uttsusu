import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from uttsusu.gui import (DEFAULTS, build_argv, load_settings,  # noqa: E402
                         parse_speaker_id, save_settings, validate)


def filled(**overrides):
    settings = dict(DEFAULTS)
    settings.update(speaker="123: 名前 / ノーマル",
                    align_engine_dir="engine", voicebank="vb",
                    resampler="resampler.exe", wavtool="wavtool.exe")
    settings.update(overrides)
    return settings


class GuiHelpersTest(unittest.TestCase):
    def test_parse_speaker_id(self):
        self.assertEqual(parse_speaker_id("123: 名前 / ノーマル"), "123")
        self.assertEqual(parse_speaker_id("456"), "456")
        self.assertEqual(parse_speaker_id("名前だけ"), "")

    def test_build_argv(self):
        argv = build_argv(filled(flags="g-5", dry_run=True))
        self.assertEqual(argv[:5], ["run", "--text", DEFAULTS["text"],
                                    "--speaker", "123"])
        self.assertIn("--praat", argv)
        self.assertIn("--dry-run", argv)
        self.assertEqual(argv[argv.index("--flags") + 1], "g-5")

    def test_validate(self):
        self.assertEqual(validate(filled()), [])
        self.assertIn("CVVC音源フォルダ", validate(filled(voicebank="")))

    def test_tempo_default_is_240_and_old_default_migrates(self):
        self.assertEqual(DEFAULTS["tempo"], "240")
        argv = build_argv(filled())
        self.assertEqual(argv[argv.index("--tempo") + 1], "240")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            save_settings(filled(tempo="120"), path)
            self.assertEqual(load_settings(path)["tempo"], "240")

    def test_settings_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            save_settings(filled(text="こんにちは"), path)
            self.assertEqual(load_settings(path)["text"], "こんにちは")


if __name__ == "__main__":
    unittest.main()

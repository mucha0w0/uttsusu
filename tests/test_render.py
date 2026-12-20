import sys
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
        self.assertTrue(cmds[1][4].endswith("@120+30"))


if __name__ == "__main__":
    unittest.main()

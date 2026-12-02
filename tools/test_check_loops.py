"""Synthetic-signal tests for tools/check_loops.py."""

import io
import os
import tempfile
import unittest
import wave
from contextlib import redirect_stdout

import numpy as np

from tools.check_loops import (
    LEVEL_DIFF_MAX_DB,
    LEVEL_WINDOW_S,
    SEAM_RATIO_MAX,
    Spec,
    check_tree,
    emit,
    format_markdown,
    format_table,
    loop_specs,
    measure,
    repo_root,
)


SR = 44100


def periodic_sine(frames, freq, amp=0.5, sr=SR):
    """Integer-cycle sine: sample ``frames`` lands on the same phase as sample 0."""

    cycles = max(1, int(round(freq * frames / sr)))
    phase = 2 * np.pi * cycles * np.arange(frames) / frames
    return amp * np.sin(phase)


def write_i16(path, samples, sr=SR):
    codes = np.round(np.asarray(samples, dtype=np.float64) * 32767).astype("<i2")
    with wave.open(path, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sr)
        handle.writeframes(codes.tobytes())


class MeasureTests(unittest.TestCase):
    def test_periodic_sine_passes(self):
        tone = periodic_sine(SR, 440, amp=0.5)
        result = measure(tone, SR, path="periodic.wav")
        self.assertTrue(result.ok, result.failures)
        # A sine's steepest step is sqrt(2) times the RMS step. The wrap is that step.
        self.assertGreater(result.seam_ratio, 1.2)
        self.assertLess(result.seam_ratio, 1.5)
        self.assertLess(result.level_db, 0.05)
        self.assertLessEqual(result.seam_ratio, SEAM_RATIO_MAX)

    def test_sine_cut_mid_cycle_fails(self):
        # 40.25 cycles over one second ends on the peak, so the wrap snaps back to 0.
        frames = SR
        phase = 2 * np.pi * 40.25 * np.arange(frames) / frames
        tone = 0.5 * np.sin(phase)
        result = measure(tone, SR, path="cut.wav")
        self.assertFalse(result.ok)
        self.assertGreater(result.seam_ratio, SEAM_RATIO_MAX)
        self.assertTrue(any("seam jump" in failure for failure in result.failures))
        # Same amplitude on both sides of the cut, so this is a click, not a level jump.
        self.assertLess(result.level_db, 1.0)
        self.assertFalse(any("level" in failure for failure in result.failures))

    def test_level_jump_fails(self):
        # Each half is an integer number of cycles, so the samples meet near zero.
        # The tail is much quieter than the head.
        frames = int(0.08 * SR)
        loud = periodic_sine(frames, 440, amp=0.8)
        quiet = periodic_sine(frames, 440, amp=0.1)
        self.assertGreater(frames / SR, LEVEL_WINDOW_S)
        tone = np.concatenate([loud, quiet])
        result = measure(tone, SR, path="level.wav")
        self.assertFalse(result.ok)
        self.assertLess(result.seam_ratio, SEAM_RATIO_MAX)
        self.assertGreater(result.level_db, LEVEL_DIFF_MAX_DB)
        self.assertTrue(any("level" in failure for failure in result.failures))
        self.assertFalse(any("seam jump" in failure for failure in result.failures))

    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            results = check_tree(directory, [Spec("gone.wav", "game/title_loop.py", "title loop")])
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0].ok)
        self.assertIsNone(results[0].seam_ratio)
        self.assertTrue(any("missing" in failure for failure in results[0].failures))
        self.assertEqual(results[0].path, "gone.wav")

    def test_unreadable_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "nope.wav")
            with open(path, "wb") as handle:
                handle.write(b"this is not a wav")
            results = check_tree(directory, [Spec("nope.wav", "game/title_loop.py", "title loop")])
        self.assertFalse(results[0].ok)
        self.assertTrue(any("unreadable" in failure for failure in results[0].failures))

    def test_wav_roundtrip_of_a_periodic_sine(self):
        tone = periodic_sine(SR, 440, amp=0.4)
        with tempfile.TemporaryDirectory() as directory:
            write_i16(os.path.join(directory, "loop.wav"), tone)
            results = check_tree(directory, [Spec("loop.wav", "test.py", "periodic")])
        self.assertTrue(results[0].ok, results[0].failures)
        self.assertLess(results[0].seam_ratio, 2.0)

    def test_bionic_paths_are_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            results = check_tree(
                directory,
                [Spec("bionic/body.wav", "bionic/compose.py", "not part of CI")],
            )
        self.assertEqual(results, [])


class ReportTests(unittest.TestCase):
    def test_table_columns(self):
        good = measure(periodic_sine(SR, 440), SR, path="good.wav")
        bad = measure(np.concatenate([
            periodic_sine(int(0.08 * SR), 440, amp=0.8),
            periodic_sine(int(0.08 * SR), 440, amp=0.1),
        ]), SR, path="bad.wav")
        text = format_table([good, bad])
        for column in ("file", "seam jump", "RMS tail/head dB diff", "PASS/FAIL"):
            self.assertIn(column, text)
        self.assertIn("PASS", text)
        self.assertIn("FAIL", text)
        self.assertIn("good.wav", text)
        markdown = format_markdown([good, bad])
        self.assertIn("| file | seam jump | RMS tail/head dB diff | PASS/FAIL |", markdown)
        self.assertIn("Seamless loops", markdown)

    def test_step_summary_is_appended_when_set(self):
        good = measure(periodic_sine(SR, 440), SR, path="good.wav")
        with tempfile.TemporaryDirectory() as directory:
            summary = os.path.join(directory, "summary.md")
            previous = os.environ.get("GITHUB_STEP_SUMMARY")
            os.environ["GITHUB_STEP_SUMMARY"] = summary
            try:
                with redirect_stdout(io.StringIO()):
                    code = emit([good])
            finally:
                if previous is None:
                    os.environ.pop("GITHUB_STEP_SUMMARY", None)
                else:
                    os.environ["GITHUB_STEP_SUMMARY"] = previous
            self.assertEqual(code, 0)
            with open(summary, encoding="utf-8") as handle:
                body = handle.read()
        self.assertIn("Seamless loops", body)
        self.assertIn("PASS", body)

    def test_emit_is_nonzero_when_a_loop_fails(self):
        bad = measure(np.zeros(SR), SR, path="silent-gap.wav")
        # A digital-zero buffer is continuous and level-matched, so build a real failure.
        cut = measure(
            0.5 * np.sin(2 * np.pi * 40.25 * np.arange(SR) / SR),
            SR,
            path="cut.wav",
        )
        self.assertFalse(cut.ok)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(emit([cut]), 1)
        self.assertTrue(bad.ok)


class LoopListTests(unittest.TestCase):
    def test_explicit_loop_list_matches_the_generators(self):
        specs = loop_specs()
        self.assertEqual(
            [spec.path for spec in specs],
            [
                "game/title_loop.wav",
                "game/neon-snake/level1_loop.wav",
                "game/neon-snake/level2_loop.wav",
                "game/neon-snake/montage_loop.wav",
                "game/premiere/cabin_loop.wav",
                "ambient/space_drift.wav",
                "ambient/machine_sleep.wav",
            ],
        )
        for spec in specs:
            self.assertFalse(spec.path.startswith("bionic/"), spec.path)
            self.assertTrue(spec.generator.endswith(".py"), spec.generator)
            self.assertTrue(spec.note, spec.path)
            source = os.path.join(repo_root(), spec.generator)
            self.assertTrue(os.path.isfile(source), source)
        listed = {spec.path for spec in specs}
        for one_shot in (
            "sounds/servo_whir.wav",
            "sketches/01-circuit-wake.wav",
            "game/neon-snake/death.wav",
            "game/neon-snake/pickup.wav",
            "game/premiere/wake.wav",
            "game/premiere/theme_full.wav",
            "game/premiere/zero_g_layer.wav",
            "game/premiere/window_look.wav",
        ):
            self.assertNotIn(one_shot, listed)


if __name__ == "__main__":
    unittest.main()

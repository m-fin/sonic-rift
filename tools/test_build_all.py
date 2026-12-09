"""Selection and ordering tests for tools/build_all.py.

These cover the pure step logic. They do not render audio.
"""

import io
import os
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout

from tools.build_all import (
    STEPS,
    SelectionError,
    Step,
    StepResult,
    execute,
    format_summary,
    main,
    repo_root,
    select_steps,
)


CATALOG = (
    "make_sounds",
    "sketches",
    "servo_pulse_v2",
    "title_loop",
    "neon_snake",
    "neon_snake_2",
    "premiere",
    "ambient",
    "check_audio",
    "check_loops",
    "check_sketches",
    "unit_tests",
)


def _names(steps):
    return [step.name for step in steps]


class CatalogTests(unittest.TestCase):
    def test_default_order_is_generators_then_checks_then_tests(self):
        selected, warnings = select_steps()
        self.assertEqual(_names(selected), list(CATALOG))
        self.assertEqual(warnings, ())
        kinds = [step.kind for step in selected]
        self.assertEqual(kinds, ["generator"] * 8 + ["check"] * 3 + ["test"])

    def test_scripts_exist_and_bionic_is_excluded(self):
        root = repo_root()
        self.assertEqual(len(STEPS), len(CATALOG))
        for step in STEPS:
            self.assertNotIn("bionic", step.name)
            self.assertNotIn("bionic", " ".join(step.args))
            for arg in step.args:
                if "/" in arg and arg.endswith(".py"):
                    path = os.path.join(root, arg)
                    self.assertTrue(os.path.isfile(path), path)
        commands = {step.name: step.args for step in STEPS}
        self.assertEqual(commands["make_sounds"], ("sounds/make_sounds.py",))
        self.assertEqual(commands["servo_pulse_v2"], ("sketches/servo_pulse_v2.py",))
        self.assertEqual(
            commands["unit_tests"],
            ("-m", "unittest", "discover", "-s", "tools", "-t", ".", "-p", "test_*.py"),
        )
        self.assertEqual(STEPS[2].needs, ("make_sounds",))

    def test_only_make_sounds_is_required_by_servo_pulse(self):
        # The palette WAVs are read by sketches/servo_pulse_v2.py. The other
        # generators synthesize their own buffers, and the checks run against
        # whatever is already on disk.
        for step in STEPS:
            if step.name == "servo_pulse_v2":
                self.assertEqual(step.needs, ("make_sounds",))
            else:
                self.assertEqual(step.needs, ())


class SelectionTests(unittest.TestCase):
    def test_only_preserves_catalog_order(self):
        selected, warnings = select_steps(only=("unit_tests", "make_sounds", "check_audio"))
        self.assertEqual(_names(selected), ["make_sounds", "check_audio", "unit_tests"])
        self.assertEqual(warnings, ())

    def test_only_drops_duplicate_names(self):
        selected, warnings = select_steps(only=("ambient", "ambient", "premiere"))
        self.assertEqual(_names(selected), ["premiere", "ambient"])
        self.assertEqual(warnings, ())

    def test_dependency_is_included_ahead_of_the_step_that_needs_it(self):
        selected, warnings = select_steps(only=("servo_pulse_v2",))
        self.assertEqual(_names(selected), ["make_sounds", "servo_pulse_v2"])
        self.assertEqual(warnings, ("including make_sounds (needed by servo_pulse_v2)",))

    def test_dependency_already_selected_is_not_warned(self):
        selected, warnings = select_steps(only=("servo_pulse_v2", "make_sounds"))
        self.assertEqual(_names(selected), ["make_sounds", "servo_pulse_v2"])
        self.assertEqual(warnings, ())

    def test_no_deps_leaves_the_dependency_out(self):
        selected, warnings = select_steps(only=("servo_pulse_v2",), no_deps=True)
        self.assertEqual(_names(selected), ["servo_pulse_v2"])
        self.assertEqual(warnings, ("servo_pulse_v2 needs make_sounds (--no-deps)",))

    def test_explicit_skip_wins_over_the_dependency(self):
        selected, warnings = select_steps(only=("servo_pulse_v2",), skip=("make_sounds",))
        self.assertEqual(_names(selected), ["servo_pulse_v2"])
        self.assertEqual(
            warnings,
            ("servo_pulse_v2 needs make_sounds, which was skipped",),
        )

    def test_skip_on_the_full_list_keeps_the_other_steps_in_order(self):
        selected, warnings = select_steps(skip=("title_loop", "ambient", "make_sounds"))
        expected = [name for name in CATALOG if name not in {"title_loop", "ambient", "make_sounds"}]
        self.assertEqual(_names(selected), expected)
        self.assertEqual(warnings, ("servo_pulse_v2 needs make_sounds, which was skipped",))

    def test_skipping_a_step_and_its_dependent_does_not_warn(self):
        selected, warnings = select_steps(skip=("make_sounds", "servo_pulse_v2"))
        self.assertNotIn("make_sounds", _names(selected))
        self.assertNotIn("servo_pulse_v2", _names(selected))
        self.assertEqual(warnings, ())

    def test_transitive_dependencies_are_included_in_catalog_order(self):
        steps = (
            Step("c", ("c.py",), "generator"),
            Step("b", ("b.py",), "generator", ("c",)),
            Step("a", ("a.py",), "generator", ("b",)),
        )
        selected, warnings = select_steps(steps, only=("a",))
        self.assertEqual(_names(selected), ["c", "b", "a"])
        self.assertEqual(
            warnings,
            (
                "including b (needed by a)",
                "including c (needed by b)",
            ),
        )

    def test_unknown_only_name_errors(self):
        with self.assertRaises(SelectionError) as caught:
            select_steps(only=("make_sounds", "nope"))
        message = str(caught.exception)
        self.assertIn("nope", message)
        self.assertNotIn("make_sounds", message)

    def test_unknown_skip_name_errors(self):
        with self.assertRaises(SelectionError) as caught:
            select_steps(skip=("not-a-step",))
        self.assertIn("not-a-step", str(caught.exception))

    def test_unknown_dependency_in_the_catalog_errors(self):
        steps = (Step("a", ("a.py",), "generator", ("missing",)),)
        with self.assertRaises(SelectionError) as caught:
            select_steps(steps, only=("a",))
        self.assertIn("missing", str(caught.exception))

    def test_checks_only_is_the_checks_and_unit_tests(self):
        selected, warnings = select_steps(checks_only=True)
        self.assertEqual(
            _names(selected),
            ["check_audio", "check_loops", "check_sketches", "unit_tests"],
        )
        self.assertEqual(warnings, ())

    def test_checks_only_can_skip_a_check(self):
        selected, warnings = select_steps(checks_only=True, skip=("check_loops",))
        self.assertEqual(_names(selected), ["check_audio", "check_sketches", "unit_tests"])
        self.assertEqual(warnings, ())

    def test_checks_only_and_only_conflict(self):
        with self.assertRaises(SelectionError):
            select_steps(only=("check_audio",), checks_only=True)

    def test_empty_only_errors(self):
        with self.assertRaises(SelectionError):
            select_steps(only=())


class SummaryTests(unittest.TestCase):
    def test_summary_table_counts_pass_fail_and_not_run(self):
        text = format_summary(
            (
                StepResult("make_sounds", "PASS", 1.25, 0),
                StepResult("sketches", "FAIL", 0.5, 1),
                StepResult("ambient", "not run"),
            )
        )
        self.assertIn("name", text)
        self.assertIn("result", text)
        self.assertIn("seconds", text)
        self.assertIn("make_sounds", text)
        self.assertIn("PASS", text)
        self.assertIn("FAIL", text)
        self.assertIn("1.25", text)
        self.assertIn("not run", text)
        self.assertIn("1 passed, 1 failed, 1 not run", text)


class ExecuteTests(unittest.TestCase):
    def test_stops_on_the_first_failure(self):
        ran = []

        def run(argv, cwd):
            ran.append(argv)
            code = 0 if len(ran) == 1 else 3
            return subprocess.CompletedProcess(argv, code)

        steps = (
            Step("one", ("one.py",), "generator"),
            Step("two", ("two.py",), "generator"),
            Step("three", ("three.py",), "generator"),
        )
        with redirect_stdout(io.StringIO()):
            results, code = execute(steps, python="python3", cwd="/repo", keep_going=False, run=run)
        self.assertEqual(code, 1)
        self.assertEqual([step[1] for step in ran], ["one.py", "two.py"])
        self.assertEqual([result.status for result in results], ["PASS", "FAIL", "not run"])
        self.assertEqual(results[1].returncode, 3)

    def test_keep_going_runs_every_step(self):
        ran = []

        def run(argv, cwd):
            ran.append((tuple(argv), cwd))
            code = 1 if argv[-1] == "two.py" else 0
            return subprocess.CompletedProcess(argv, code)

        steps = (
            Step("one", ("one.py",), "generator"),
            Step("two", ("two.py",), "generator"),
        )
        with redirect_stdout(io.StringIO()) as stdout:
            results, code = execute(steps, python="python3", cwd="/repo", keep_going=True, run=run)
        self.assertEqual(code, 1)
        self.assertEqual([call[0][-1] for call in ran], ["one.py", "two.py"])
        self.assertTrue(all(call[1] == "/repo" for call in ran))
        self.assertEqual([result.status for result in results], ["PASS", "FAIL"])
        self.assertIn("1 passed, 1 failed", stdout.getvalue())
        self.assertIn("two  FAIL", stdout.getvalue())


class MainTests(unittest.TestCase):
    def test_list_only_includes_the_dependency_and_runs_nothing(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(["--list", "--only", "servo_pulse_v2"])
        self.assertEqual(code, 0)
        text = stdout.getvalue()
        self.assertLess(text.index("make_sounds"), text.index("servo_pulse_v2"))
        self.assertIn("sounds/make_sounds.py", text)
        self.assertNotIn("PASS", text)
        self.assertIn("including make_sounds (needed by servo_pulse_v2)", stderr.getvalue())

    def test_dry_run_prints_commands_in_catalog_order(self):
        stdout = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(io.StringIO()):
            code = main(["--dry-run"])
        self.assertEqual(code, 0)
        text = stdout.getvalue()
        self.assertLess(text.index("make_sounds"), text.index("sketches"))
        self.assertLess(text.index("check_audio"), text.index("unit_tests"))
        self.assertIn("sounds/make_sounds.py", text)
        self.assertIn("unittest discover", text)
        self.assertNotIn("bionic", text)
        self.assertNotIn("PASS", text)

    def test_unknown_step_exits_nonzero(self):
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            code = main(["--only", "not_a_step"])
        self.assertEqual(code, 2)
        self.assertIn("not_a_step", stderr.getvalue())

    def test_checks_only_dry_run_skips_generators(self):
        stdout = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(io.StringIO()):
            code = main(["--checks-only", "--dry-run"])
        self.assertEqual(code, 0)
        text = stdout.getvalue()
        self.assertNotIn("make_sounds", text)
        self.assertIn("check_audio", text)
        self.assertIn("unit_tests", text)


if __name__ == "__main__":
    unittest.main()

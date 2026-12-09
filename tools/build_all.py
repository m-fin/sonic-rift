#!/usr/bin/env python3
"""Run the sonicrift generators, then the checks, then the unit tests.

Generators run in the order CI used, then the checks, then the unit tests.
``sounds/make_sounds.py`` comes first because ``sketches/servo_pulse_v2.py``
reads the palette WAVs it writes. The other generators synthesize their own
buffers. The checks and unit tests do not rebuild those WAVs; ``--checks-only``
runs them against files already on disk.

``bionic/`` is not a step. It needs the Kokoro voice model, same as CI.

Each step is a subprocess of the current Python, with the repo root as the
working directory. The runner stops at the first failure unless ``--keep-going``
is set.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Callable, Sequence


GENERATOR = "generator"
CHECK = "check"
TEST = "test"


class SelectionError(ValueError):
    """A step name is unknown, or the flags cannot be combined."""


@dataclass(frozen=True)
class Step:
    """One command, in catalog order."""

    name: str
    args: tuple[str, ...]
    kind: str
    needs: tuple[str, ...] = ()

    def command(self, python: str) -> tuple[str, ...]:
        return (python, *self.args)

    def display(self) -> str:
        return " ".join(self.args)


@dataclass(frozen=True)
class StepResult:
    name: str
    status: str
    seconds: float | None = None
    returncode: int | None = None


# Generators, then checks, then unit tests. servo_pulse_v2 is the only
# generator here that opens sounds/*.wav; see sketches/servo_pulse_v2.py.
STEPS: tuple[Step, ...] = (
    Step("make_sounds", ("sounds/make_sounds.py",), GENERATOR),
    Step("sketches", ("sketches/build.py",), GENERATOR),
    Step("servo_pulse_v2", ("sketches/servo_pulse_v2.py",), GENERATOR, ("make_sounds",)),
    Step("title_loop", ("game/title_loop.py",), GENERATOR),
    Step("neon_snake", ("game/neon-snake/make.py",), GENERATOR),
    Step("neon_snake_2", ("game/neon-snake/make2.py",), GENERATOR),
    Step("premiere", ("game/premiere/make.py",), GENERATOR),
    Step("ambient", ("ambient/make.py",), GENERATOR),
    Step("check_audio", ("tools/check_audio.py",), CHECK),
    Step("check_loops", ("tools/check_loops.py",), CHECK),
    Step("check_sketches", ("tools/check_sketches.py",), CHECK),
    Step(
        "unit_tests",
        ("-m", "unittest", "discover", "-s", "tools", "-t", ".", "-p", "test_*.py"),
        TEST,
    ),
)


def repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def select_steps(
    steps: Sequence[Step] | None = None,
    *,
    only: Sequence[str] | None = None,
    skip: Sequence[str] | None = None,
    checks_only: bool = False,
    no_deps: bool = False,
) -> tuple[tuple[Step, ...], tuple[str, ...]]:
    """Return the steps to run, in catalog order, and any dependency warnings.

    ``only`` selects those names. A step that needs another step pulls it in,
    unless ``no_deps`` is set or that dependency was named in ``skip``.
    ``checks_only`` selects the check and test steps and leaves the generators
    out. Unknown names raise ``SelectionError``.
    """

    catalog = tuple(STEPS if steps is None else steps)
    by_name: dict[str, Step] = {}
    for step in catalog:
        if step.name in by_name:
            raise SelectionError(f"duplicate step: {step.name}")
        by_name[step.name] = step
    for step in catalog:
        for dep in step.needs:
            if dep not in by_name:
                raise SelectionError(f"{step.name} needs unknown step {dep}")

    if checks_only and only is not None:
        raise SelectionError("--checks-only and --only cannot be used together")

    skip_names = tuple(skip or ())
    _require_known(skip_names, by_name, "--skip")
    if only is not None:
        if len(tuple(only)) == 0:
            raise SelectionError("--only needs at least one step")
        _require_known(tuple(only), by_name, "--only")

    if checks_only:
        requested = [step.name for step in catalog if step.kind in {CHECK, TEST}]
    elif only is not None:
        requested = list(dict.fromkeys(only))
    else:
        requested = [step.name for step in catalog]

    skipped = set(skip_names)
    chosen = {name for name in requested if name not in skipped}
    warnings: list[str] = []

    if no_deps:
        for step in catalog:
            if step.name not in chosen:
                continue
            for dep in step.needs:
                if dep in chosen:
                    continue
                if dep in skipped:
                    warnings.append(f"{step.name} needs {dep}, which was skipped")
                else:
                    warnings.append(f"{step.name} needs {dep} (--no-deps)")
    else:
        added: list[tuple[str, str]] = []
        changed = True
        while changed:
            changed = False
            for step in catalog:
                if step.name not in chosen:
                    continue
                for dep in step.needs:
                    if dep in chosen or dep in skipped:
                        continue
                    chosen.add(dep)
                    added.append((dep, step.name))
                    changed = True
        for dep, dependent in added:
            warnings.append(f"including {dep} (needed by {dependent})")
        for step in catalog:
            if step.name not in chosen:
                continue
            for dep in step.needs:
                if dep in skipped and dep not in chosen:
                    warnings.append(f"{step.name} needs {dep}, which was skipped")

    ordered = tuple(step for step in catalog if step.name in chosen)
    return ordered, tuple(warnings)


def _require_known(names: Sequence[str], by_name: dict[str, Step], flag: str) -> None:
    unknown = [name for name in names if name not in by_name]
    if unknown:
        raise SelectionError(f"unknown step for {flag}: {', '.join(unknown)}")


def format_step_line(result: StepResult) -> str:
    shown = "-" if result.seconds is None else f"{result.seconds:.2f}s"
    return f"{result.name}  {result.status}  {shown}"


def format_summary(results: Sequence[StepResult]) -> str:
    rows = tuple(
        (
            result.name,
            result.status,
            "-" if result.seconds is None else f"{result.seconds:.2f}s",
        )
        for result in results
    )
    table = _format_table(("name", "result", "seconds"), rows)
    passed = sum(result.status == "PASS" for result in results)
    failed = sum(result.status == "FAIL" for result in results)
    not_run = sum(result.status == "not run" for result in results)
    total = sum(result.seconds or 0.0 for result in results)
    bits = [f"{passed} passed", f"{failed} failed"]
    if not_run:
        bits.append(f"{not_run} not run")
    bits.append(f"{total:.2f}s")
    return table + "\n" + ", ".join(bits)


def format_list(steps: Sequence[Step]) -> str:
    rows = tuple(
        (
            step.name,
            step.kind,
            step.display(),
            ", ".join(step.needs) if step.needs else "-",
        )
        for step in steps
    )
    return _format_table(("name", "kind", "command", "needs"), rows)


def _format_table(headers: tuple[str, ...], rows: Sequence[tuple[str, ...]]) -> str:
    widths = [len(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))

    def line(columns: tuple[str, ...]) -> str:
        parts = []
        for index, (cell, width) in enumerate(zip(columns, widths)):
            parts.append(cell.ljust(width))
        return "  ".join(parts)

    lines = [line(headers), line(tuple("-" * width for width in widths))]
    lines.extend(line(row) for row in rows)
    return "\n".join(item.rstrip() for item in lines)


def execute(
    steps: Sequence[Step],
    *,
    python: str,
    cwd: str,
    keep_going: bool,
    run: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run,
) -> tuple[tuple[StepResult, ...], int]:
    """Run ``steps``. Stop at the first non-zero exit unless ``keep_going``."""

    results: list[StepResult] = []
    failed = False
    for step in steps:
        if failed and not keep_going:
            results.append(StepResult(step.name, "not run"))
            continue
        argv = step.command(python)
        print(f"==> {step.name}: {' '.join(argv)}", flush=True)
        start = time.perf_counter()
        completed = run(argv, cwd=cwd)
        elapsed = time.perf_counter() - start
        status = "PASS" if completed.returncode == 0 else "FAIL"
        result = StepResult(step.name, status, elapsed, completed.returncode)
        print(format_step_line(result), flush=True)
        print(flush=True)
        results.append(result)
        if completed.returncode != 0:
            failed = True
    summary = format_summary(results)
    print(summary, flush=True)
    return tuple(results), (1 if failed else 0)


def parse_csv_names(value: str) -> tuple[str, ...]:
    names = tuple(part.strip() for part in value.split(",") if part.strip())
    if not names:
        raise SelectionError("--only needs at least one step")
    return names


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    parser = argparse.ArgumentParser(
        prog="build_all",
        description="Render the sonicrift generators, then run the checks and unit tests.",
    )
    parser.add_argument("--list", action="store_true", help="print the steps and run nothing")
    parser.add_argument(
        "--only",
        metavar="NAME[,NAME]",
        help="run these steps; a step that needs make_sounds includes it unless --no-deps",
    )
    parser.add_argument(
        "--skip",
        action="append",
        default=None,
        metavar="NAME",
        help="do not run this step (repeat to skip more than one)",
    )
    parser.add_argument(
        "--checks-only",
        action="store_true",
        help="run the checks and unit tests against WAVs already on disk",
    )
    parser.add_argument("--dry-run", action="store_true", help="print the commands and run nothing")
    parser.add_argument(
        "--keep-going",
        action="store_true",
        help="run every selected step and report every failure",
    )
    parser.add_argument(
        "--no-deps",
        action="store_true",
        help="do not add a step just because another selected step needs it",
    )
    args = parser.parse_args(argv)

    try:
        only = parse_csv_names(args.only) if args.only is not None else None
        selected, warnings = select_steps(
            only=only,
            skip=tuple(args.skip or ()),
            checks_only=args.checks_only,
            no_deps=args.no_deps,
        )
    except SelectionError as exc:
        print(f"build_all: {exc}", file=sys.stderr)
        return 2

    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    if not selected:
        print("no steps selected")
        return 0
    if args.list:
        print(format_list(selected))
        return 0
    if args.dry_run:
        for step in selected:
            print(f"{step.name}  {' '.join(step.command(sys.executable))}")
        return 0
    _, code = execute(selected, python=sys.executable, cwd=repo_root(), keep_going=args.keep_going)
    return code


if __name__ == "__main__":
    sys.exit(main())

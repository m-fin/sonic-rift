#!/usr/bin/env python3
"""Check that the looping WAVs join seamlessly.

The list is the files the generators write as loops, taken from the source
the same way ``tools/check_audio.py`` lists every WAV:

- ``game/title_loop.py`` wraps note tails and writes ``title_loop.wav``.
- ``game/neon-snake/make.py`` and ``make2.py`` wrap note tails and write
  ``level1_loop``, ``level2_loop``, and ``montage_loop``.
- ``game/premiere/make.py`` writes ``cabin_loop.wav`` (the DRIFTHOME cabin
  bed) with ``place()`` wrapping. The other premiere files are one-shots.
- ``ambient/make.py`` writes the Space Drift and Machine Sleep loops.

One-shots (sound effects, theme stingers, sketches, the ``sounds/`` palette)
are not loops. ``bionic/`` is skipped, same as CI: that piece needs the
Kokoro model and is not rendered here.

Two measurements, both on the wrap from the last sample back to the first:

- **Seam jump** is ``|first - last| / RMS(sample-to-sample change)``. A
  periodic sine is at most sqrt(2) ≈ 1.41, because the biggest step in a
  sine is the zero crossing and the RMS step is that peak over sqrt(2).
  The check fails above 6. That is several times a normal step, which is a
  click, and it still passes a band-limited tone whose boundary is an
  ordinary sample.
- **RMS tail/head dB diff** is the absolute difference in RMS level between
  the last 50 ms and the first 50 ms. The check fails above 6 dB, about
  twice the amplitude. A short window hears a gain step at the join and
  ignores a slow swell across the piece.

Missing, unreadable, or non-finite files fail. A file shorter than two
windows fails, because the tail and the head would be the same samples.
"""

from __future__ import annotations

import math
import os
import sys
from dataclasses import dataclass, field

import numpy as np

# `python tools/check_loops.py` puts tools/ on sys.path, not the repo root.
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from tools.check_audio import read_wav

SEAM_RATIO_MAX = 6.0
LEVEL_WINDOW_S = 0.050
LEVEL_DIFF_MAX_DB = 6.0
_SILENCE = 1e-12


@dataclass(frozen=True)
class Spec:
    """One loop a generator is supposed to leave on disk."""

    path: str
    generator: str
    note: str


@dataclass
class Result:
    path: str
    seam_ratio: float | None = None
    level_db: float | None = None
    failures: list[str] = field(default_factory=list)
    generator: str = ""

    @property
    def ok(self) -> bool:
        return not self.failures


def repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def loop_specs() -> list[Spec]:
    """Loops named by the generators. Not one-shots, sketches, or ``bionic/``."""

    return [
        Spec(
            "game/title_loop.wav",
            "game/title_loop.py",
            "put() wraps note tails so the 16-bar title repeats",
        ),
        Spec(
            "game/neon-snake/level1_loop.wav",
            "game/neon-snake/make.py",
            "level 1 loop; put() wraps note tails, then a short loop crossfade",
        ),
        Spec(
            "game/neon-snake/level2_loop.wav",
            "game/neon-snake/make2.py",
            "build() wraps note tails; 150 ms crossfade covers the quiet last bar",
        ),
        Spec(
            "game/neon-snake/montage_loop.wav",
            "game/neon-snake/make2.py",
            "build() wraps note tails, then a short loop crossfade",
        ),
        Spec(
            "game/premiere/cabin_loop.wav",
            "game/premiere/make.py",
            "cabin loop; place() wraps, hum runs whole cycles, echo wraps, 100 ms crossfade",
        ),
        Spec(
            "ambient/space_drift.wav",
            "ambient/make.py",
            "Space Drift loop; sub and filtered noise run whole cycles",
        ),
        Spec(
            "ambient/machine_sleep.wav",
            "ambient/make.py",
            "Machine Sleep loop; sub and filtered noise run whole cycles",
        ),
    ]


def _is_bionic(path: str) -> bool:
    return "bionic" in path.replace("\\", "/").split("/")


def _db(level: float) -> float:
    if level > _SILENCE:
        return float(20.0 * math.log10(level))
    return -160.0


def _channel_metrics(channel: np.ndarray, sample_rate: int) -> tuple[float | None, float | None, list[str]]:
    """Return ``(seam_ratio, level_db, failures)`` for one mono channel."""

    failures: list[str] = []
    if channel.size < 2 or sample_rate <= 0:
        return None, None, ["too short to measure a loop seam"]
    if not np.isfinite(channel).all():
        bad = int(channel.size - np.isfinite(channel).sum())
        return None, None, [f"non-finite samples: {bad} NaN/inf"]

    window = int(round(LEVEL_WINDOW_S * sample_rate))
    if window < 1 or channel.size < 2 * window:
        return None, None, [
            f"too short to compare {LEVEL_WINDOW_S * 1000:.0f} ms at both ends"
        ]

    jump = float(abs(channel[0] - channel[-1]))
    steps = np.diff(channel)
    typical = float(np.sqrt(np.mean(np.square(steps))))
    if jump == 0.0:
        ratio = 0.0
    elif typical <= 0.0:
        ratio = float("inf")
    else:
        ratio = jump / typical
    if ratio > SEAM_RATIO_MAX:
        shown = "inf" if math.isinf(ratio) else f"{ratio:.2f}"
        failures.append(
            f"seam jump {shown}x is above {SEAM_RATIO_MAX:.1f}x "
            "the typical sample-to-sample change"
        )

    head = float(np.sqrt(np.mean(np.square(channel[:window]))))
    tail = float(np.sqrt(np.mean(np.square(channel[-window:]))))
    level = abs(_db(tail) - _db(head))
    if level > LEVEL_DIFF_MAX_DB:
        shown = "inf" if math.isinf(level) else f"{level:.2f}"
        failures.append(
            f"level mismatch {shown} dB between the tail and the head "
            f"({LEVEL_WINDOW_S * 1000:.0f} ms RMS, limit {LEVEL_DIFF_MAX_DB:.1f} dB)"
        )
    return ratio, level, failures


def measure(samples, sample_rate: int, path: str = "?", generator: str = "") -> Result:
    """Judge an in-memory loop. ``samples`` is float, shape ``(frames,)`` or ``(frames, channels)``."""

    try:
        audio = np.asarray(samples, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        return Result(path, failures=[f"unreadable: {exc}"], generator=generator)
    if audio.ndim == 1:
        audio = audio.reshape(-1, 1)
    if audio.ndim != 2 or audio.shape[1] < 1 or audio.shape[0] < 1:
        return Result(path, failures=[f"unreadable: bad shape {getattr(audio, 'shape', None)}"], generator=generator)
    try:
        rate = int(sample_rate)
    except (TypeError, ValueError):
        return Result(path, failures=[f"sample rate {sample_rate} is not usable"], generator=generator)

    ratios: list[float] = []
    levels: list[float] = []
    failures: list[str] = []
    for index in range(audio.shape[1]):
        ratio, level, problems = _channel_metrics(audio[:, index], rate)
        if ratio is not None:
            ratios.append(ratio)
        if level is not None:
            levels.append(level)
        if audio.shape[1] > 1:
            failures.extend(f"ch {index}: {problem}" for problem in problems)
        else:
            failures.extend(problems)
    seam = max(ratios) if ratios else None
    level_db = max(levels) if levels else None
    return Result(path, seam, level_db, failures, generator)


def check_tree(root: str, specs: list[Spec] | None = None) -> list[Result]:
    """Measure each loop WAV under ``root``. ``bionic/`` paths are ignored."""

    root = os.path.abspath(root)
    if specs is None:
        specs = loop_specs()
    results: list[Result] = []
    for spec in specs:
        if _is_bionic(spec.path):
            continue
        full = os.path.join(root, spec.path)
        if not os.path.isfile(full):
            results.append(
                Result(
                    spec.path,
                    failures=[f"missing loop WAV from {spec.generator}"],
                    generator=spec.generator,
                )
            )
            continue
        try:
            samples, sample_rate, _full_scale = read_wav(full)
        except Exception as exc:
            results.append(Result(spec.path, failures=[f"unreadable: {exc}"], generator=spec.generator))
            continue
        results.append(measure(samples, sample_rate, path=spec.path, generator=spec.generator))
    return results


def _fmt_number(value: float | None, suffix: str = "") -> str:
    if value is None:
        return "-"
    if math.isinf(value):
        return "inf"
    return f"{value:.2f}{suffix}"


def format_table(results: list[Result]) -> str:
    headers = ("file", "seam jump", "RMS tail/head dB diff", "PASS/FAIL")
    rows = []
    for result in results:
        rows.append(
            (
                result.path,
                _fmt_number(result.seam_ratio, "x"),
                _fmt_number(result.level_db),
                "PASS" if result.ok else "FAIL",
            )
        )
    widths = [len(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))

    def line(columns: tuple[str, ...]) -> str:
        parts = []
        for index, (cell, width) in enumerate(zip(columns, widths)):
            parts.append(cell.ljust(width) if index == 0 else cell.rjust(width))
        return "  ".join(parts)

    passed = sum(result.ok for result in results)
    failed = len(results) - passed
    lines = [line(headers), line(tuple("-" * width for width in widths))]
    lines.extend(line(row) for row in rows)
    lines.append(f"{passed} passed, {failed} failed")
    if failed:
        lines.append("")
        for result in results:
            if result.ok:
                continue
            for failure in result.failures:
                lines.append(f"FAIL {result.path}: {failure}")
    return "\n".join(lines)


def format_markdown(results: list[Result]) -> str:
    passed = sum(result.ok for result in results)
    failed = len(results) - passed
    lines = [
        "### Seamless loops",
        "",
        f"{passed} passed, {failed} failed. "
        f"Seam jump is the wrap step divided by the RMS sample-to-sample change "
        f"(fail above {SEAM_RATIO_MAX:.0f}; a periodic sine is at most about 1.41). "
        f"RMS tail/head is the level difference between the last and first "
        f"{LEVEL_WINDOW_S * 1000:.0f} ms (fail above {LEVEL_DIFF_MAX_DB:.0f} dB).",
        "",
        "| file | seam jump | RMS tail/head dB diff | PASS/FAIL |",
        "|---|---:|---:|:---:|",
    ]
    for result in results:
        status = "PASS" if result.ok else "FAIL"
        cells = (
            f"`{result.path}`",
            _fmt_number(result.seam_ratio, "x"),
            _fmt_number(result.level_db),
            status,
        )
        lines.append("| " + " | ".join(cells) + " |")
    if failed:
        lines.extend(["", "### Loop failures", ""])
        for result in results:
            if result.ok:
                continue
            for failure in result.failures:
                lines.append(f"- `{result.path}`: {failure}")
    lines.append("")
    return "\n".join(lines)


def emit(results: list[Result]) -> int:
    print(format_table(results))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(format_markdown(results))
    return 0 if all(result.ok for result in results) else 1


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if len(argv) > 1 or (argv and argv[0] in {"-h", "--help"}):
        print("usage: python tools/check_loops.py [root]", file=sys.stderr)
        return 2
    root = argv[0] if argv else repo_root()
    return emit(check_tree(root))


if __name__ == "__main__":
    sys.exit(main())

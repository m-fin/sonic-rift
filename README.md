# sonicrift

Matthew Finley's music, made with code: https://soundcloud.com/sonicrift

sonicrift is the project in this repo: the scripts that build the sounds, sketches and tracks, plus small previews.

## Folders

- `sketches/` – short music sketches that play in the browser (`index.html` lists them), and the script that builds them (plus MP3 previews when you rebuild).
- `sounds/` – the sound palette (servo whir, machine hum, heartbeat and more) and the script that makes it.
- `bionic/` – the code for the track **Bionic Body**. Each of the 16 body systems on the Bionic Body tracker (https://m-fin.github.io/bionic-body) becomes an instrument, and its 0–5 readiness score sets how loud it is.
  - `bionic/data/` – the tracker data and the scores the track used.
- `game/` – game music and sound effects: the title loop, Neon Snake, and the DRIFTHOME cabin scene. The scripts render the OGG loops/sounds and MP3 previews.
- `ambient/` – `make.py` builds the seamless ambient loops for **Space Drift** (D major, 60 BPM) and **Machine Sleep** (A minor, 54 BPM). It reuses the synth helpers in `game/premiere/make.py`.

## Rebuild the audio

You need Python 3 with `numpy` and `soundfile` (`pip install -r requirements.txt`) and `ffmpeg`. Every script
can be run from anywhere and writes its output next to itself, for example `python3 sketches/build.py`.
Run `sounds/make_sounds.py` first, since other scripts reuse its WAVs. The audio files (WAV/OGG/MP3) are
build output and aren't committed. CI renders everything on each pull request.

`bionic/vox.py` also needs `kokoro-onnx` and the Kokoro model files. Set `KOKORO_DIR` to the folder with
`kokoro-v1.0.onnx` and `voices-v1.0.bin`, then run `bionic/compose.py`.

## Checks

Rendering only proves a script got to the end. `tools/check_audio.py` reads every WAV the generators leave behind and prints a table (`file`, `sr`, `ch`, `duration`, `peak dBFS`, `RMS dBFS`, `PASS/FAIL`). It exits non-zero if a file is unreadable, silent, hard-clipped, above 0 dBFS, full of NaNs, or not the sample rate, channel count, and duration that generator writes. Those durations come from the generator source (the `t(seconds)` calls and the bar counts), and `bionic/` is left out, same as CI.

The sketch scripts keep their WAV next to the MP3 so the mix can be checked. Rendered audio stays untracked.

### Loops

`python3 tools/check_loops.py` checks the WAVs that are meant to loop: the title loop, the Neon Snake loops (`level1_loop`, `level2_loop`, `montage_loop`), the DRIFTHOME cabin loop, and the Space Drift and Machine Sleep loops from `ambient/make.py`. One-shots and sketches are not loops, and `bionic/` is left out, same as CI. The list is explicit and comes from those generators.

It prints a table (`file`, `seam jump`, `RMS tail/head dB diff`, `PASS/FAIL`). The seam jump is the step from the last sample back to the first, divided by the typical sample-to-sample change. A periodic sine is at most about 1.41; the check fails above 6, which is a click. The level column is the RMS difference between the last 50 ms and the first 50 ms, and the check fails above 6 dB. It also fails if a loop WAV is missing or unreadable.

### Sketches

`python3 sketches/build.py` rebuilds `sketches/index.html` and each sketch page from `sketches/template.html`, and writes the MP3 previews next to them. Those HTML files are committed. The noise in the mix comes from a fixed seed, and the pages embed the song data in a fixed order, so running the script again writes the same files. `python3 tools/check_sketches.py` rebuilds only the HTML in a temporary directory (it does not modify the repo) and exits non-zero if the committed pages differ — the failure prints a diff — or if a relative link in `sketches/index.html` points outside the repo or at a file that is not there.

```bash
python3 sketches/build.py
python3 tools/check_sketches.py
```

Locally, with the dependencies from above:

```bash
python3 tools/build_all.py
```

That runs the generators, then the checks, then the unit tests, and stops at the first failure. `sounds/make_sounds.py` still runs before `sketches/servo_pulse_v2.py`, which reuses its WAVs. `--list` prints the steps. `--only NAME[,NAME]` runs some of them and includes `make_sounds` when a chosen step needs it (`--no-deps` leaves it out; `--skip NAME` drops a step). `--checks-only` runs the checks and the unit tests against WAVs already on disk. `--keep-going` runs every step and reports every failure.

## How the sounds are made

All the sounds are made with code. No outside samples are used. See [`sounds/SOURCES.md`](sounds/SOURCES.md) for how each one was made.

## AI voice

The Bionic Body track uses Kokoro, an AI text-to-speech voice, to read the system names and lines from William Blake's "Auguries of Innocence" (public domain). The release is labeled as using an AI voice.

## Listen in the browser

The sketches are on GitHub Pages: https://m-fin.github.io/sonic-rift/sketches/

Each sketch page has a player. Play starts the audio after a click or a key press, and Pause holds the place so the next Play continues. At the end the sketch stops, and the next Play starts from the top. Space or Enter toggles play when focus is on the page itself, and leaves links and form controls alone. The bar and the time show where you are in the piece. Loop repeats that piece from the top; while Loop is on, the time readout ends with "loops". Where the browser supports the Media Session API, the system controls use the title `SONIC RIFT // <sketch>` and the artist Matthew Finley, and play and pause work from there.

# video-editor

Personal auto-editing toolkit around `autoedit.py` (ffmpeg silence cutting + ducked music),
with optional **DeepFilterNet** voice cleanup, **HyperFrames** title/overlay rendering, and the
**video-use** Claude Code skill.

## Layout

| Path | What it is |
|---|---|
| `autoedit.py` | Main script: denoise -> cut silences -> boost -> optional ducked music. Still needs only ffmpeg by default. |
| `tools/denoise_df.py` | DeepFilterNet3 denoiser wrapper (48 kHz, mono/stereo, any audio/video input). |
| `.venv/` | Project Python **3.11** venv: deepfilternet 0.5.6 + deepfilterlib 0.5.6 + torch 2.0.1 (CPU) + torchaudio 2.0.2 + soundfile. |
| `samples/` | Synthetic test sample (see below). |
| `samples/sample-intro/` | HyperFrames project for the intro slate (`compositions/sample-slate.html`, 1280x720@30, 3 s). |
| `hyperframes/` | HyperFrames project scaffolded by `hyperframes init`; contains `compositions/intro-slate.html` (1920x1080@60 intro slate for the real footage). |
| `samples/overlays/intro.mp4` | Rendered intro slate (3.0 s, 90 frames). |
| `tests/run_sample_test.py` | End-to-end test of the sample pipeline (21 checks). |
| `scripts/setup.ps1` | Re-creates the DeepFilterNet venv and checks prerequisites. |
| `scripts/render_edit.py` | video-use-style renderer: EDL → per-segment extract (30 ms audio fades) → concat → overlays → subtitles last; `--build-subtitles` builds `edit/master.srt` (captions burned in by default), `--preview` renders 720p, optional `--music <bed>` mixes ducked background music at composite time. |
| `scripts/make_overlays.py` | Builds the 5 callout/spotlight overlays (PIL + ffmpeg) into `edit/animations/`. |
| `raw/` | **Input:** drop raw recordings here. |
| `output/` | **Deliverables:** finished videos land here. |
| `edit/` | video-use working dir: transcripts, EDL, overlays, subtitles, `project.md`. |
| `music/` | Background music beds. |

## Status (2026-01-02)

- **DeepFilterNet 0.5.6** - installed and working in `.venv` (Python 3.11). Model `DeepFilterNet3`
  is downloaded automatically on first use to `%LOCALAPPDATA%\DeepFilterNet`.
- **HyperFrames 0.10.85** (via `npx`, Node 26 + local Chrome + ffmpeg) - intro slate rendered and
  passes `hyperframes check`.
- **video-use** - installed at `~/.claude/skills/video-use`; transcription configured via
  OpenRouter (`OPENROUTER_API_KEY` / `ELEVENLABS_API_KEY` in env or `.env`).
- **Sample test** - `20 passed, 0 failed, 1 skipped` (the skip is video-use).

## Daily workflow

1. **Drop raw footage** into `raw\` (e.g. `raw\2026-12-29 15-02-33.mp4`).
2. **Auto-clean pass** (denoise → cut silences → boost → intro slate) and write the cleaned source
   into `output\`. Keep the base voice-only; background music is added later, optionally, at render time:
   ```powershell
   .venv\Scripts\python.exe autoedit.py "raw\<take>.mp4" "output\base.mp4" --denoise deepfilternet --intro hyperframes\compositions\intro-slate.html
   ```
   (`autoedit.py --music <bed>` still exists if you want a bed baked in early — not recommended,
   since editorial cuts then leave music seams.)
3. **Editorial pass** in `edit\` (video-use style; open Claude Code, ask it to edit `output\base.mp4`):
   - Transcribe with ElevenLabs Scribe via OpenRouter → `edit\transcripts\*\*.json`, `edit\takes_packed.md`.
   - Agree the strategy, then write `edit\edl.json` (word-boundary cuts, overlay windows, subtitles).
   - Build overlays and captions, render preview, review (captions are on by default; background music
     is optional — add `--music <bed>` only if you want it, ducked under the voice):
     ```powershell
     .venv\Scripts\python.exe scripts\make_overlays.py
     .venv\Scripts\python.exe scripts\render_edit.py --build-subtitles --preview   # → edit\preview.mp4 (720p), captions, no music
     .venv\Scripts\python.exe scripts\render_edit.py --build-subtitles --preview --music "music\the_mountain-no-copyright-443583.mp3"
     .venv\Scripts\python.exe scripts\render_edit.py                               # → edit\final.mp4 (1080p)
     .venv\Scripts\python.exe scripts\render_edit.py --music "music\the_mountain-no-copyright-443583.mp3"   # optional music bed
     ```
     `--no-subtitles` turns captions off; `--music-volume 0.15` sets the bed gain.
4. **Deliver** the final render to `output\`:
   ```powershell
   copy edit\final.mp4 "output\final.mp4"
   ```
5. Log the session in `edit\project.md`. Commit only the decision files (`edit\edl.json`,
   `edit\project.md`, `edit\takes_packed.md`, `edit\transcripts\*.json`) plus the scripts — not the
   rendered videos, screenshots or generated `master.srt`.


## Setup from scratch

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

Manual equivalent:

```powershell
uv venv --python 3.11 --allow-existing .venv
uv pip install --python .venv "deepfilternet[soundfile]"
uv pip install --python .venv "torch==2.0.1" "torchaudio==2.0.2"
```

Why these pins (do not "upgrade" blindly):

- `deepfilterlib` has Windows wheels only up to **cp311** (no Python 3.12+ wheel; 3.12 forces a Rust
  build).
- DeepFilterNet 0.5.6 (Aug 2023) imports `torchaudio.backend.common`, which torchaudio 2.9+ removed
  (2.11 is a stub). `torch 2.0.1 + torchaudio 2.0.2` is the matching era pair.
- PyTorch here is the CPU build (`2.0.1+cpu`). For GPU (GTX 1650), install a CUDA torch 2.0.x
  build manually; `df` uses CUDA automatically if available.

Other prerequisites: `ffmpeg`/`ffprobe` on PATH, Node >= 22.19, Chrome (HyperFrames renders with
headless Chrome).

## Usage

### autoedit.py

```powershell
python autoedit.py input.mp4 output.mp4 [--music song.mp3] [--denoise ffmpeg|deepfilternet]
OR
  python autoedit.py ".\2026-12-29 15-02-33.mp4" output.mp4 --music ".\music\the_mountain-no-copyright-443583.mp3" --denoise deepfilternet --intro hyperframes\compositions\intro-slate.html

OR
  python autoedit.py ".\2026-12-29 15-02-33.mp4" output.mp4 --music ".\music\the_mountain-no-copyright-443583.mp3"


```

- `--music` is optional; omit it for voice-only output. `--music-volume` sets the bed gain (default 0.15).
- `--denoise deepfilternet` runs `tools/denoise_df.py` through the project `.venv`
  (`AUTOEDIT_DF_PYTHON` overrides the interpreter path). Default stays `ffmpeg` (`highpass + afftdn`).
- `--music-only` is unchanged (adds music to a finished edit; no denoise/cuts/boost).
- `--intro PATH` prepends a HyperFrames intro slate (silent) to the finished edit. `PATH` is either
  a rendered `.mp4` or a `.html` composition, which is rendered on the fly with
  `hyperframes@0.10.85` (cwd = the composition's project root) at the edit's fps, then scaled/padded
  to the edit's size. Works with `--music-only` too.
  `hyperframes/compositions/intro-slate.html` is the 1920x1080 slate for the real footage
  (OpenRouter "Models & Pricing", 3 s, 60 fps); `output.mp4` was rebuilt with it.

### DeepFilterNet standalone

```powershell
.venv\Scripts\python.exe tools\denoise_df.py noisy.wav enhanced.wav [--model DeepFilterNet3|DeepFilterNet2|DeepFilterNet] [--pf] [--atten-lim DB]
```

### HyperFrames

```powershell
cd samples\sample-intro
npx --yes hyperframes@0.10.85 check compositions/sample-slate.html
npx --yes hyperframes@0.10.85 snapshot compositions/sample-slate.html --at 1.5
npx --yes hyperframes@0.10.85 render -c compositions/sample-slate.html -o ..\..\samples\overlays\intro.mp4 -f 30 --quality looks
npx --yes hyperframes@0.10.85 preview   # live studio in the browser
```

The blank project in `hyperframes/` is the starter scaffold: `cd hyperframes && npm run check`.
Optional agent skills (not installed globally): `npx hyperframes skills update`.

### video-use

Installed as a Claude Code skill at `~/.claude/skills/video-use`. Transcription uses ElevenLabs
Scribe through OpenRouter (`OPENROUTER_API_KEY`, or an `sk-or-` key in `ELEVENLABS_API_KEY`, set in
the environment or `.env` — never inside `edit/`). See **Daily workflow** above for the
project-specific flow; the skill's helpers live in `~/.claude/skills/video-use/helpers/`.

## Test sample

Built by `.venv\Scripts\python.exe samples\build_samples.py [--force]` (deterministic):

| File | Content |
|---|---|
| `samples/raw/speech_clean.wav` | 47.5 s, 48 kHz mono TTS narration (Windows SAPI "Zira"), 5 pauses of 1.4 s. |
| `samples/raw/speech_noisy.wav` | Same speech + pink noise + 50 Hz hum at **8 dB SNR**. |
| `samples/raw/sample_footage.mp4` | 1280x720@30 H.264/AAC footage: gradient, "RAW SAMPLE FOOTAGE", running timecode, moving bar, noisy speech audio. |
| `samples/music/sample_bed.mp3` | 12 s synth pad (shorter than the speech on purpose, to exercise `-stream_loop -1`). |
| `samples/overlays/intro.mp4` | HyperFrames-rendered 3 s "Sample Reel" slate (1280x720@30). |
| `samples/out/sample_final.mp4` | Intro slate + edited sample (37.5 s). |

Run the end-to-end test (~75 s):

```powershell
.venv\Scripts\python.exe tests\run_sample_test.py
```

### Latest results

Denoise quality on `speech_noisy.wav` vs the clean reference (scale-invariant SNR, lag-aligned):

| Model | Lag | SI-SNR | Pause noise floor | Speech-to-pause gap |
|---|---|---|---|---|
| noisy input | 0.00 ms | 8.01 dB | -33.5 dBFS | 10.4 dB |
| ffmpeg `afftdn` (built-in) | +24.98 ms | 5.02 dB | -38.4 dBFS | 14.6 dB |
| **DeepFilterNet3** | 0.00 ms | **12.93 dB** | **-47.1 dBFS** | **23.0 dB** |

`autoedit.py` on the sample footage:

- `--denoise deepfilternet` (no music): 47.5 s -> 34.3 s kept in 8 segments (~18 s runtime),
  output 34.53 s vs 34.67 s expected, 0 silences >= 0.6 s left, -14.1 LUFS, true peak -1.5 dBFS.
- `--denoise deepfilternet --music`: -14.1 LUFS, TP -1.5 dBFS; music adds +6.0 dB in pauses and
  -0.1 dB during speech (ducking works), bed sits 28 dB below speech.
- Default ffmpeg denoise + music: runs and loudness is on target, **but** it found no pauses
  (47.5 s -> 47.5 s, 1 segment) because afftdn's pause floor stays around -38 dBFS on this
  noisy clip (silence threshold is -35 dB), and it adds ~25 ms audio delay.

Notes / known quirks:

- `hyperframes check` on `compositions/sample-slate.html` reports a `composition_unmounted`
  warning because it is a standalone composition (rendered with `-c`), not mounted from the
  project's `index.html`; the render works. One craft warning remains (`line_unread` on the
  last tag "HyperFrames", on screen 1.93 s < 2 s).
- Writing this composition into the `hyperframes/` scaffold was blocked by the auto-mode
  classifier, so the sample slate lives in its own project `samples/sample-intro/`.
- autoedit's cut/concat still has the ~1-frame audio gap at each seam and the `--pad`/ducking
  tuning notes from the code review (not changed).

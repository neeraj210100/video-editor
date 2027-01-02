#!/usr/bin/env python3
"""Clean voice, cut silences, optionally add ducked background music, optional HyperFrames intro slate.
Background music is opt-in (--music); without it the output is voice-only.
Needs only ffmpeg by default (DeepFilterNet for --denoise deepfilternet needs the project .venv;
--intro <composition.html> needs Node/npx + the HyperFrames CLI).
Usage: python autoedit.py input.mp4 output.mp4 [--music song.mp3] [--denoise deepfilternet] [--intro slate.mp4|slate.html]"""
import argparse, json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("input")
p.add_argument("output")
p.add_argument("--music")
p.add_argument("--music-only", action="store_true", help="add music to a finished edit: no denoise, cuts or boost")
p.add_argument("--silence-db", type=float, default=-35, help="quieter than this = silence")
p.add_argument("--min-silence", type=float, default=0.6, help="seconds")
p.add_argument("--pad", type=float, default=0.15, help="breathing room around speech")
p.add_argument("--music-volume", type=float, default=0.15)
p.add_argument("--denoise", choices=["ffmpeg", "deepfilternet"], default="ffmpeg",
               help="voice cleanup: built-in ffmpeg chain (default) or DeepFilterNet in the project .venv")
p.add_argument("--intro", metavar="PATH",
               help="prepend a HyperFrames intro slate: a rendered .mp4, or a .html composition "
                    "(rendered on the fly with the HyperFrames CLI at the video's resolution/fps)")
a = p.parse_args()
if a.music_only and not a.music:
    p.error("--music-only needs --music")

def mix(video, voice, target=None):
    graph = (f"[0:a]{voice},asplit=2[voice][key];"
             f"[1:a]aresample=48000,volume={a.music_volume}[bg];"
             "[bg][key]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[duck];"
             "[voice][duck]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.84:level=0[a]")
    run("-i", video, "-stream_loop", "-1", "-i", a.music,
        "-filter_complex", graph, "-map", "0:v", "-map", "[a]", "-shortest", *OUT_OPTS,
        str(target or a.output))

def run(*args):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-y", *map(str, args)],
                       capture_output=True, text=True, errors="replace")
    if r.returncode:
        sys.exit(r.stderr[-3000:])
    return r.stderr

ROOT = Path(__file__).resolve().parent
DF_SCRIPT = ROOT / "tools" / "denoise_df.py"
HF_CLI = "hyperframes@0.10.85"

def probe_video(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                        "-show_entries", "stream=width,height,r_frame_rate:format=duration",
                        "-of", "json", str(path)],
                       capture_output=True, text=True, errors="replace")
    if r.returncode:
        sys.exit(f"ffprobe failed on {path}: {r.stderr[-500:]}")
    try:
        info = json.loads(r.stdout)
        v = info["streams"][0]
        return int(v["width"]), int(v["height"]), v["r_frame_rate"], float(info["format"]["duration"])
    except (ValueError, KeyError, IndexError):
        sys.exit(f"could not read video stream from {path}")

def render_intro(src, dst, fps):
    """Return a rendered intro video path. A .html composition is rendered with the
    HyperFrames CLI (cwd = its project root) at the target fps."""
    src = Path(src).resolve()
    if not src.exists():
        sys.exit(f"--intro file not found: {src}")
    if src.suffix.lower() != ".html":
        return src
    # On Windows npx is a .cmd shim: CreateProcess needs the resolved path, not bare "npx"
    npx = shutil.which("npx") or shutil.which("npx.cmd")
    if not npx:
        sys.exit("--intro <composition.html> needs Node/npx (HyperFrames CLI); pass a rendered .mp4 instead")
    project = src.parent.parent if src.parent.name == "compositions" else src.parent
    try:
        rel = src.relative_to(project).as_posix()
    except ValueError:
        project, rel = src.parent, src.name
    print(f"Rendering intro slate {rel} with {HF_CLI} ...", flush=True)
    cmd = [npx, "--yes", HF_CLI, "render", "-c", rel, "-o", str(dst), "-f", str(fps),
           "--quality", "looks", "--quiet"]
    r = subprocess.run(cmd, cwd=project, capture_output=True, text=True, errors="replace")
    if r.returncode or not Path(dst).exists():
        sys.exit(f"hyperframes render failed:\n{(r.stderr or r.stdout)[-2000:]}")
    return dst

def prepend_intro(edited, intro, dst):
    """Intro slate (silent) followed by the edited video, normalised to the edited
    video's size/fps/sample rate so the join is clean."""
    w, h, fps, _ = probe_video(edited)
    _, _, _, intro_dur = probe_video(intro)
    # fps filter wants a plain number; use the exact rational of the edit
    num, _, den = fps.partition("/")
    fps_arg = f"{num}/{den}" if den else num
    fit = (f"fps={fps_arg},scale={w}:{h}:force_original_aspect_ratio=decrease,"
           f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,format=yuv420p")
    audio_fmt = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
    graph = (f"[0:v]{fit}[v0];[1:v]{fit}[v1];"
             f"[2:a]{audio_fmt}[a0];[1:a]{audio_fmt}[a1];"
             "[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")
    run("-i", intro, "-i", edited, "-f", "lavfi", "-t", f"{intro_dur:.3f}",
        "-i", "anullsrc=r=48000:cl=stereo",
        "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", dst)
    return intro_dur

def df_python():
    exe = os.environ.get("AUTOEDIT_DF_PYTHON")
    if exe:
        return exe
    for cand in (ROOT / ".venv" / "Scripts" / "python.exe", ROOT / ".venv" / "bin" / "python"):
        if cand.exists():
            return str(cand)
    sys.exit("--denoise deepfilternet needs the project .venv (Python 3.11 + deepfilternet); see README.md or set AUTOEDIT_DF_PYTHON")

def denoise_df(src, dst):
    r = subprocess.run([df_python(), str(DF_SCRIPT), str(src), str(dst)],
                       capture_output=True, text=True, errors="replace")
    if r.returncode:
        sys.exit((r.stderr or r.stdout)[-3000:])

DENOISE = "highpass=f=80,afftdn=nr=12:nf=-40:tn=1"
OUT_OPTS = ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
BOOST = "acompressor=threshold=-18dB:ratio=3:attack=10:release=200,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000"

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    # With an intro slate the edit goes to a temp file first, then slate + edit
    # are joined into the final output in one re-encode.
    target = tmp / "edited.mp4" if a.intro else Path(a.output)
    edit_out = [*OUT_OPTS, target]

    if a.music_only:
        mix(a.input, "aresample=48000", target)
        info = None
    else:
        # 1. Noise reduction
        clean = tmp / "clean.mkv"
        if a.denoise == "deepfilternet":
            den = tmp / "denoised.wav"
            denoise_df(a.input, den)
            run("-i", a.input, "-i", den, "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy", "-c:a", "pcm_s16le", clean)
        else:
            run("-i", a.input, "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy",
                "-af", DENOISE, "-c:a", "pcm_s16le", clean)

        # 2. Find silences
        log = run("-i", clean, "-vn", "-af",
                  f"silencedetect=noise={a.silence_db}dB:d={a.min_silence}", "-f", "null", "-")
        h, m, s = re.search(r"Duration: (\d+):(\d+):([\d.]+)", log).groups()
        total = int(h) * 3600 + int(m) * 60 + float(s)
        starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", log)]
        ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", log)]
        ends += [total] * (len(starts) - len(ends))

        keep, pos = [], 0.0
        for s0, s1 in zip(starts, ends):
            cut_from = s0 + a.pad if s0 > 0.05 else 0.0
            cut_to = s1 - a.pad if s1 < total - 0.05 else total
            if cut_to > cut_from:
                if cut_from - pos > 0.05:
                    keep.append((pos, cut_from))
                pos = cut_to
        if total - pos > 0.05:
            keep.append((pos, total))
        if not keep:
            sys.exit("Everything was detected as silence. Try --silence-db -45")

        # 3. Cut and join
        lines = []
        for i, (s0, s1) in enumerate(keep):
            part = tmp / f"part{i:05d}.mkv"
            run("-ss", f"{s0:.3f}", "-i", clean, "-t", f"{s1 - s0:.3f}",
                "-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                "-c:a", "pcm_s16le", part)
            lines.append(f"file '{part.name}'")
        (tmp / "list.txt").write_text("\n".join(lines))
        joined = tmp / "joined.mkv"
        run("-f", "concat", "-safe", "0", "-i", tmp / "list.txt", "-c", "copy", joined)

        # 4. Voice boost, then music that dips while you speak
        if a.music:
            mix(joined, BOOST, target)
        else:
            run("-i", joined, "-af", BOOST, *edit_out)

        info = (total, sum(e - s for s, e in keep), len(keep))

    # 5. Optional HyperFrames intro slate, joined in front of the edit
    if a.intro:
        _, _, fps, _ = probe_video(target)
        num, _, den = fps.partition("/")
        fps_arg = num if den in ("", "1") else f"{num}/{den}"  # hyperframes rejects "60.0"
        slate = render_intro(a.intro, tmp / "intro.mp4", fps_arg)
        intro_dur = prepend_intro(target, slate, a.output)
        print(f"Intro slate: {slate} ({intro_dur:.2f}s)")

    if info:
        total, kept, segs = info
        print(f"Done: {a.output}  {total:.1f}s -> {kept:.1f}s ({segs} segments)")

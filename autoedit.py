#!/usr/bin/env python3
"""Clean voice, cut silences, add ducked background music. Needs only ffmpeg
(optionally DeepFilterNet for voice cleanup: --denoise deepfilternet, needs the project .venv).
Usage: python autoedit.py input.mp4 output.mp4 [--music song.mp3] [--denoise deepfilternet]"""
import argparse, os, re, subprocess, sys, tempfile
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
a = p.parse_args()
if a.music_only and not a.music:
    p.error("--music-only needs --music")

def mix(video, voice):
    graph = (f"[0:a]{voice},asplit=2[voice][key];"
             f"[1:a]aresample=48000,volume={a.music_volume}[bg];"
             "[bg][key]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[duck];"
             "[voice][duck]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.84:level=0[a]")
    run("-i", video, "-stream_loop", "-1", "-i", a.music,
        "-filter_complex", graph, "-map", "0:v", "-map", "[a]", "-shortest", *out)

def run(*args):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-y", *map(str, args)],
                       capture_output=True, text=True, errors="replace")
    if r.returncode:
        sys.exit(r.stderr[-3000:])
    return r.stderr

ROOT = Path(__file__).resolve().parent
DF_SCRIPT = ROOT / "tools" / "denoise_df.py"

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
out = [*OUT_OPTS, a.output]

if a.music_only:
    mix(a.input, "aresample=48000")
    sys.exit()

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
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
        mix(joined, BOOST)
    else:
        run("-i", joined, "-af", BOOST, *out)

    kept = sum(e - s for s, e in keep)
    print(f"Done: {a.output}  {total:.1f}s -> {kept:.1f}s ({len(keep)} segments)")

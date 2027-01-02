"""Render edit/edl.json: per-segment extract -> lossless concat -> overlays -> subtitles LAST.

Captions are generated with --build-subtitles and burned in by default; background music is
optional (--music), mixed and ducked under the voice at composite time.

Usage:
    python scripts/render_edit.py                # 1080p final + self-check info
    python scripts/render_edit.py --preview      # 720p fast preview
    python scripts/render_edit.py --build-subtitles   # regenerate edit/master.srt first
    python scripts/render_edit.py --music music/bed.mp3   # optional ducked background music
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EDIT = ROOT / "edit"
TRANS = EDIT / "transcripts" / "output.json"
SEG_DIR = EDIT / "clips_graded"

SUB_STYLE = (
    "FontName=Nirmala UI,FontSize=17,Bold=1,"
    "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BackColour=&H70000000,"
    "BorderStyle=1,Outline=2.2,Shadow=0,"
    "Alignment=2,MarginV=42"
)
SUB_STYLE_PREVIEW = SUB_STYLE.replace("FontSize=17", "FontSize=11").replace("Outline=2.2", "Outline=1.6").replace("MarginV=42", "MarginV=28")
FONTS_DIR = "C:/Windows/Fonts"


def run(cmd: list[str], desc: str = ""):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-y", *cmd], capture_output=True, text=True, errors="replace")
    if r.returncode:
        sys.exit(f"ffmpeg failed ({desc}):\n{r.stderr[-2500:]}")
    return r.stderr


def probe_duration(path: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    return float(r.stdout.strip())


# ---------------------------------------------------------------- subtitles
def srt_ts(t: float) -> str:
    if t < 0:
        t = 0
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def load_words() -> list[dict]:
    data = json.loads(TRANS.read_text(encoding="utf-8"))
    return [w for w in data["words"] if w.get("type") == "word"]


def chunk_words(words: list[dict], max_words: int = 6, max_chars: int = 46) -> list[list[dict]]:
    chunks: list[list[dict]] = []
    cur: list[dict] = []
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        text = " ".join(x["text"] for x in cur)
        end_punct = w["text"][-1] in ".?!,;:।" if w["text"] else False
        pause = (nxt["start"] - w["end"]) >= 0.35 if nxt else True
        if (len(cur) >= max_words or len(text) >= max_chars
                or (end_punct and len(cur) >= 2)
                or (pause and len(cur) >= 2)
                or nxt is None):
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    return chunks


def build_master_srt(edl: dict) -> Path:
    words = load_words()
    cues: list[tuple[float, float, str]] = []
    offset = 0.0
    for r in edl["ranges"]:
        seg = [w for w in words if w["start"] >= r["start"] - 0.005 and w["end"] <= r["end"] + 0.05]
        chunks = chunk_words(seg)
        raw = []
        for c in chunks:
            st = c[0]["start"] - r["start"] + offset
            en = c[-1]["end"] - r["start"] + offset + 0.10
            txt = " ".join(x["text"] for x in c).replace("।", ".").strip()
            raw.append([st, en, txt])
        # clamp against neighbours
        for i, item in enumerate(raw):
            nxt_start = raw[i + 1][0] if i + 1 < len(raw) else offset + (r["end"] - r["start"])
            item[1] = max(item[0] + 0.25, min(item[1], nxt_start - 0.03))
            # keep within output bounds
            item[1] = min(item[1], offset + (r["end"] - r["start"]))
        cues.extend((a, b, c) for a, b, c in raw)
        offset += r["end"] - r["start"]
    out = []
    for i, (a, b, txt) in enumerate(cues, start=1):
        out.append(f"{i}\n{srt_ts(a)} --> {srt_ts(b)}\n{txt}\n")
    srt = EDIT / "master.srt"
    srt.write_text("\n".join(out), encoding="utf-8")
    print(f"master.srt: {len(cues)} cues, output duration {offset:.2f}s")
    return srt


# ---------------------------------------------------------------- video
def extract_segments(edl: dict, preview: bool) -> list[Path]:
    if SEG_DIR.exists():
        shutil.rmtree(SEG_DIR)
    SEG_DIR.mkdir(parents=True)
    segs: list[Path] = []
    crf = "23" if preview else "16"
    preset = "veryfast" if preview else "fast"
    vscale = ("scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1"
              if preview else
              "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1")
    for i, r in enumerate(edl["ranges"], start=1):
        src = edl["sources"][r["source"]]
        dur = r["end"] - r["start"]
        out = SEG_DIR / f"seg_{i:02d}.mp4"
        af = f"afade=t=in:st=0:d=0.03,afade=t=out:st={max(dur - 0.03, 0):.3f}:d=0.03"
        # trim exactly to duration after decoding so concat offsets match the EDL
        run(["-ss", f"{r['start']:.3f}", "-i", src, "-t", f"{dur:.3f}",
             "-vf", vscale, "-af", af,
             "-c:v", "libx264", "-preset", preset, "-crf", crf, "-pix_fmt", "yuv420p", "-r", "60",
             "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(out)],
            f"segment {i}")
        segs.append(out)
        print(f"  seg {i:02d}  src {r['start']:7.2f}-{r['end']:7.2f}  ({dur:.2f}s) -> {out.name}")
    return segs


def concat_segments(segs: list[Path], out: Path) -> None:
    lst = SEG_DIR / "concat.txt"
    lst.write_text("".join(f"file '{s.as_posix()}'\n" for s in segs), encoding="utf-8")
    run(["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(out)], "concat")


def composite(edl: dict, base: Path, out: Path, srt_path: Path | None, preview: bool,
              music: Path | None = None, music_volume: float = 0.15) -> None:
    overlays = sorted(edl.get("overlays") or [], key=lambda o: o["start_in_output"])
    inputs = ["-i", str(base)]
    for ov in overlays:
        p = Path(ov["file"])
        if not p.is_absolute():
            p = ROOT / p
        if not p.exists():
            sys.exit(f"overlay file not found: {p}")
        inputs += ["-i", str(p)]
    music_idx = len(overlays) + 1
    sc = "1280:720" if preview else "1920:1080"
    style = SUB_STYLE_PREVIEW if preview else SUB_STYLE
    parts = []
    if preview:
        parts.append(f"[0:v]scale={sc}:flags=lanczos,setsar=1[b0]")
    else:
        parts.append("[0:v]setsar=1[b0]")
    cur = "b0"
    for idx, ov in enumerate(overlays, start=1):
        st = ov["start_in_output"]
        en = st + ov["duration"]
        parts.append(f"[{idx}:v]fps=30,scale={sc}:flags=lanczos,format=rgba,setpts=PTS-STARTPTS+{st:.3f}/TB[ov{idx}]")
        parts.append(f"[{cur}][ov{idx}]overlay=enable='between(t,{st:.3f},{en:.3f})':eof_action=pass:format=auto[v{idx}]")
        cur = f"v{idx}"
    if srt_path is not None and srt_path.exists():
        subs = srt_path.resolve().as_posix().replace(":", "\\:")
        fonts = FONTS_DIR.replace(":", "\\:")
        parts.append(
            f"[{cur}]subtitles=filename='{subs}':force_style='{style}':fontsdir='{fonts}'[vout]"
        )
    else:
        parts.append(f"[{cur}]null[vout]")
    if music is not None:
        # Optional background bed, ducked under the voice (same mix as autoedit.py)
        inputs += ["-stream_loop", "-1", "-i", str(music)]
        parts.append(
            f"[0:a]aresample=48000,asplit=2[voice][key];"
            f"[{music_idx}:a]aresample=48000,volume={music_volume}[bg];"
            "[bg][key]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[duck];"
            "[voice][duck]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.84:level=0[aout]"
        )
        audio_map = ["-map", "[aout]"]
        audio_opts = ["-c:a", "aac", "-b:a", "192k", "-shortest"]
    else:
        audio_map = ["-map", "0:a"]
        audio_opts = ["-c:a", "copy"]
    graph = ";".join(parts)
    (EDIT / "verify").mkdir(parents=True, exist_ok=True)
    (EDIT / "verify" / ("composite_preview.txt" if preview else "composite_final.txt")).write_text(graph, encoding="utf-8")
    crf = "23" if preview else "18"
    preset = "veryfast" if preview else "medium"
    run(inputs + ["-filter_complex", graph, "-map", "[vout]", *audio_map,
                  "-c:v", "libx264", "-preset", preset, "-crf", crf, "-pix_fmt", "yuv420p",
                  *audio_opts, "-movflags", "+faststart", str(out)], "composite")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--build-subtitles", action="store_true", help="generate edit/master.srt from the transcript")
    ap.add_argument("--no-subtitles", action="store_true", help="disable the default burned-in captions")
    ap.add_argument("--music", metavar="PATH", help="optional background music bed (ducked under the voice)")
    ap.add_argument("--music-volume", type=float, default=0.15, help="background music gain (default 0.15)")
    a = ap.parse_args()

    edl = json.loads((EDIT / "edl.json").read_text(encoding="utf-8"))
    if a.build_subtitles:
        build_master_srt(edl)
    srt = None if a.no_subtitles else (EDIT / "master.srt")
    if srt is not None and not srt.exists():
        sys.exit("master.srt missing; run with --build-subtitles")
    music = None
    if a.music:
        music = Path(a.music)
        if not music.is_absolute():
            music = ROOT / music
        if not music.exists():
            sys.exit(f"music file not found: {music}")

    print("extracting segments...")
    segs = extract_segments(edl, a.preview)
    base = EDIT / ("base_preview.mp4" if a.preview else "base.mp4")
    concat_segments(segs, base)
    print(f"  base duration: {probe_duration(base):.3f}s")

    out = EDIT / ("preview.mp4" if a.preview else "final.mp4")
    caption_info = "captions on" if srt is not None else "captions off"
    music_info = f"music: {music.name} @ {a.music_volume}" if music is not None else "no music"
    print(f"compositing -> {out.name} ({caption_info}, {music_info}) ...")
    composite(edl, base, out, srt, a.preview, music=music, music_volume=a.music_volume)
    print(f"done: {out}  duration {probe_duration(out):.3f}s")


if __name__ == "__main__":
    main()

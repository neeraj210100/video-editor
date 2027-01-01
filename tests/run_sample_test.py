#!/usr/bin/env python3
"""End-to-end test of the sample pipeline.

Run with the project venv (Python 3.11, has numpy + soundfile):
  .venv\\Scripts\\python.exe tests\\run_sample_test.py [--rebuild]

What it checks:
  1. Sample assets exist and have the expected format (builds them if missing).
  2. DeepFilterNet (tools/denoise_df.py) cleans samples/raw/speech_noisy.wav:
     scale-invariant SNR vs the clean reference and noise floor in pauses,
     compared with autoedit's built-in ffmpeg denoise (afftdn).
  3. autoedit.py:
       a. --denoise deepfilternet, no music  -> pauses cut, duration matches expectation
       b. --denoise deepfilternet + --music  -> loudness/peak targets, music fills pauses
       c. default ffmpeg denoise + --music   -> default path still works
  4. HyperFrames intro slate renders to samples/overlays/intro.mp4 (1280x720, 30 fps, 3 s)
     and passes `hyperframes check`.
  5. Intro + edited sample compose to samples/out/sample_final.mp4.
  6. video-use skill sanity check (skipped if not installed).

Exit code 0 only if every executed check passes.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"
RAW, MUSIC = SAMPLES / "raw", SAMPLES / "music"
OUT, OVERLAYS = SAMPLES / "out", SAMPLES / "overlays"
FOOTAGE = RAW / "sample_footage.mp4"
CLEAN_WAV = RAW / "speech_clean.wav"
NOISY_WAV = RAW / "speech_noisy.wav"
BED_MP3 = MUSIC / "sample_bed.mp3"
HF_PROJECT = SAMPLES / "sample-intro"
HF_COMPOSITION = "compositions/sample-slate.html"
HF_CLI = "hyperframes@0.10.85"
INTRO = OVERLAYS / "intro.mp4"
DENOISE_FFMPEG = "highpass=f=80,afftdn=nr=12:nf=-40:tn=1"

RESULTS = []


def record(name, ok, detail):
    RESULTS.append((name, "PASS" if ok else "FAIL", detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    return ok


def skip(name, detail):
    RESULTS.append((name, "SKIP", detail))
    print(f"  [SKIP] {name}: {detail}")


def run(cmd, cwd=None, timeout=900):
    exe = shutil.which(str(cmd[0])) or str(cmd[0])  # resolves npx -> npx.cmd on Windows
    return subprocess.run(
        [exe, *[str(c) for c in cmd[1:]]], cwd=str(cwd) if cwd else None,
        capture_output=True, text=True, errors="replace", timeout=timeout,
    )


def ffprobe(path):
    r = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path])
    if r.returncode:
        return None
    return json.loads(r.stdout)


def streams(probe, kind):
    return [s for s in probe["streams"] if s["codec_type"] == kind]


def dur(path):
    p = ffprobe(path)
    return float(p["format"]["duration"]) if p and p["format"].get("duration") else float("nan")


def loudness(path):
    """Integrated LUFS and true peak dBFS via ffmpeg ebur128."""
    r = run(["ffmpeg", "-hide_banner", "-nostdin", "-i", path, "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"])
    txt = r.stderr
    s = txt[txt.rfind("Summary:"):]
    i = float(re.search(r"I:\s+(-?[\d.]+)\s+LUFS", s).group(1))
    tp = float(re.search(r"Peak:\s+(-?[\d.]+)\s+dBFS", s).group(1))
    return i, tp


def silencedetect(path, noise_db=-35, d=0.6):
    """Return [(start, end)] of silence regions ffmpeg's silencedetect reports."""
    r = run(["ffmpeg", "-hide_banner", "-nostdin", "-i", path, "-vn", "-af",
             f"silencedetect=noise={noise_db}dB:d={d}", "-f", "null", "-"])
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    ends += [dur(path)] * (len(starts) - len(ends))
    return list(zip(starts, ends))


# ---------------------------------------------------------------- audio metrics

def load_mono(path):
    import numpy as np
    import soundfile as sf
    x, sr = sf.read(str(path), dtype="float32", always_2d=True)
    return x.mean(axis=1).astype("float64"), sr


def best_lag(ref, est, sr, window=(3.0, 20.0), max_lag=0.1):
    """Lag (samples) that best aligns est to ref; +k means est is k samples late."""
    import numpy as np
    a0, b0 = int(window[0] * sr), min(int(window[1] * sr), len(ref), len(est))
    a = ref[a0:b0] - ref[a0:b0].mean()
    b = est[a0:b0] - est[a0:b0].mean()
    ml = int(max_lag * sr)
    n = 1 << int(np.ceil(np.log2(len(a) + ml + 1)))
    c = np.fft.irfft(np.fft.rfft(b, n) * np.conj(np.fft.rfft(a, n)), n)
    lags = np.concatenate([np.arange(0, ml + 1), np.arange(-ml, 0)])
    vals = np.concatenate([c[: ml + 1], c[-ml:]])
    return int(lags[int(np.argmax(vals))])


def aligned_pair(ref, est, lag):
    if lag > 0:
        n = len(est) - lag
        return ref[:n], est[lag:lag + n]
    if lag < 0:
        n = len(est) + lag
        return ref[-lag:-lag + n], est[:n]
    n = min(len(ref), len(est))
    return ref[:n], est[:n]


def si_snr_db(ref, est):
    """Scale-invariant SNR (dB)."""
    import numpy as np
    a = float(np.dot(est, ref) / np.dot(ref, ref))
    return float(10 * np.log10(np.sum(ref ** 2) / np.sum((ref - a * est) ** 2)))


def pause_metrics(ref, est, sr):
    """RMS (dBFS) of est in speech frames and pause frames (pauses defined on ref)."""
    import numpy as np
    hop = int(0.02 * sr)
    n = min(len(ref), len(est)) // hop
    fr = ref[: n * hop].reshape(n, hop)
    rms = np.sqrt((fr ** 2).mean(axis=1))
    speech_rms = np.sqrt(np.mean(fr[rms > np.percentile(rms, 60)] ** 2))
    pause = rms < speech_rms * 0.01
    ef = est[: n * hop].reshape(n, hop)
    floor = 20 * np.log10(np.sqrt(np.mean(ef[pause] ** 2)) + 1e-12)
    speech = 20 * np.log10(np.sqrt(np.mean(ef[~pause] ** 2)) + 1e-12)
    return float(floor), float(speech), float(speech - floor), float(pause.mean())


def denoise_metrics(clean_wav, est_wav):
    clean, sr = load_mono(clean_wav)
    est, sr2 = load_mono(est_wav)
    assert sr == sr2
    lag = best_lag(clean, est, sr)
    r, e = aligned_pair(clean, est, lag)
    snr = si_snr_db(r, e)
    floor, speech, gap, pause_frac = pause_metrics(r, e, sr)
    return {"lag_ms": lag * 1000.0 / sr, "si_snr": snr, "floor": floor,
            "speech": speech, "gap": gap, "pause_frac": pause_frac}


def _decode_16k(path):
    import numpy as np
    import soundfile as sf
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "a.wav"
        r = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", path,
                 "-vn", "-ac", "1", "-ar", "16000", wav])
        if r.returncode:
            raise RuntimeError(r.stderr[-300:])
        x, sr = sf.read(str(wav), dtype="float32")
    return x.astype("float64"), sr


def mix_metrics(nomusic_path, music_path):
    """Compare with-music vs no-music output: how much the bed adds in pauses vs under speech."""
    import numpy as np
    xn, sr = _decode_16k(nomusic_path)
    xm, _ = _decode_16k(music_path)
    n = min(len(xn), len(xm))
    hop = int(0.02 * sr)
    nf = n // hop

    def frame_db(x):
        fr = x[: nf * hop].reshape(nf, hop)
        return 20 * np.log10(np.sqrt((fr ** 2).mean(axis=1)) + 1e-9)

    dn, dm = frame_db(xn), frame_db(xm)
    speech_med = float(np.median(dn[dn > np.percentile(dn, 60)]))
    pause = dn < speech_med - 30.0
    speech = dn > speech_med - 6.0
    if not pause.any():
        return {"pause_add": 0.0, "speech_add": 0.0, "bed_below_speech": 0.0, "pause_frames": 0}
    return {
        "pause_add": float(dm[pause].mean() - dn[pause].mean()),
        "speech_add": float(dm[speech].mean() - dn[speech].mean()),
        "bed_below_speech": float(dm[speech].mean() - dm[pause].mean()),
        "pause_frames": int(pause.sum()),
    }


# ---------------------------------------------------------------- steps

def step_samples(rebuild):
    print("\n== 1. Sample assets")
    ok = all(p.exists() and p.stat().st_size > 0 for p in (FOOTAGE, CLEAN_WAV, NOISY_WAV, BED_MP3))
    if rebuild or not ok:
        r = run([sys.executable, SAMPLES / "build_samples.py"] + (["--force"] if rebuild else []))
        if r.returncode:
            record("build samples", False, r.stderr[-500:])
            return False
        ok = True
    probe = ffprobe(FOOTAGE)
    v = streams(probe, "video")[0] if probe and streams(probe, "video") else {}
    a = streams(probe, "audio")[0] if probe and streams(probe, "audio") else {}
    good = (v.get("codec_name") == "h264" and v.get("width") == 1280 and v.get("height") == 720
            and v.get("r_frame_rate") == "30/1" and a.get("codec_name") == "aac")
    record("sample_footage.mp4 format", good,
           f"{v.get('width')}x{v.get('height')}@{v.get('r_frame_rate')} {v.get('codec_name')}/{a.get('codec_name')}, "
           f"{dur(FOOTAGE):.1f}s")
    record("sample assets present", ok, f"clean/noisy wav, footage, bed ({dur(BED_MP3):.1f}s)")
    return good and ok


def expected_keep_duration(clean_wav, pad=0.15, noise_db=-35, min_silence=0.6):
    """Same keep-range math as autoedit.py, applied to the clean reference."""
    total = dur(clean_wav)
    sil = silencedetect(clean_wav, noise_db=noise_db, d=min_silence)
    keep, pos = [], 0.0
    for s0, s1 in sil:
        cut_from = s0 + pad if s0 > 0.05 else 0.0
        cut_to = s1 - pad if s1 < total - 0.05 else total
        if cut_to > cut_from:
            if cut_from - pos > 0.05:
                keep.append((pos, cut_from))
            pos = cut_to
    if total - pos > 0.05:
        keep.append((pos, total))
    return sum(e - s for s, e in keep), len(keep)


def step_denoise():
    print("\n== 2. DeepFilterNet vs ffmpeg denoise (samples/raw/speech_noisy.wav)")
    OUT.mkdir(parents=True, exist_ok=True)
    df_out = OUT / "speech_denoised.wav"
    ff_out = OUT / "speech_denoised_ffmpeg.wav"

    t0 = time.time()
    r = run([sys.executable, ROOT / "tools" / "denoise_df.py", NOISY_WAV, df_out])
    dt = time.time() - t0
    if not record("tools/denoise_df.py runs", r.returncode == 0 and df_out.exists(),
                  f"{dt:.1f}s for {dur(NOISY_WAV):.1f}s audio" if r.returncode == 0 else r.stderr[-400:]):
        return False

    r = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", NOISY_WAV,
             "-af", DENOISE_FFMPEG, "-ar", "48000", ff_out])
    if r.returncode:
        record("ffmpeg afftdn baseline", False, r.stderr[-300:])
        return False

    m = {"noisy": denoise_metrics(CLEAN_WAV, NOISY_WAV),
         "afftdn": denoise_metrics(CLEAN_WAV, ff_out),
         "DeepFilterNet3": denoise_metrics(CLEAN_WAV, df_out)}
    print("    model            lag(ms)  SI-SNR(dB)  pause floor(dBFS)  speech(dBFS)  gap(dB)")
    for k, v in m.items():
        print(f"    {k:15s} {v['lag_ms']:+7.2f}  {v['si_snr']:10.2f}  {v['floor']:17.1f}"
              f"  {v['speech']:12.1f}  {v['gap']:7.1f}")

    df, noisy, ff = m["DeepFilterNet3"], m["noisy"], m["afftdn"]
    record("DeepFilterNet improves SI-SNR by >= 4 dB", df["si_snr"] >= noisy["si_snr"] + 4.0,
           f"{noisy['si_snr']:.1f} -> {df['si_snr']:.1f} dB (+{df['si_snr'] - noisy['si_snr']:.1f})")
    record("DeepFilterNet beats ffmpeg afftdn by >= 5 dB SI-SNR", df["si_snr"] >= ff["si_snr"] + 5.0,
           f"afftdn {ff['si_snr']:.1f} dB vs DeepFilterNet {df['si_snr']:.1f} dB")
    record("DeepFilterNet drops pause floor by >= 10 dB", df["floor"] <= noisy["floor"] - 10.0,
           f"{noisy['floor']:.1f} -> {df['floor']:.1f} dBFS ({df['floor'] - noisy['floor']:+.1f} dB)")
    record("DeepFilterNet stays time-aligned (|lag| <= 1 ms)", abs(df["lag_ms"]) <= 1.0,
           f"lag {df['lag_ms']:+.2f} ms (afftdn lag {ff['lag_ms']:+.2f} ms)")
    return True


def step_autoedit():
    print("\n== 3. autoedit.py on sample_footage.mp4")
    OUT.mkdir(parents=True, exist_ok=True)
    src_dur = dur(FOOTAGE)
    keep_expected, n_segments = expected_keep_duration(CLEAN_WAV)
    print(f"    source {src_dur:.1f}s; expected kept ~{keep_expected:.1f}s in {n_segments} segments")
    ok_all = True

    # 3a. DeepFilterNet, no music: verifies cuts + duration
    nomusic = OUT / "sample_edited_nomusic.mp4"
    t0 = time.time()
    r = run([sys.executable, ROOT / "autoedit.py", FOOTAGE, nomusic, "--denoise", "deepfilternet"])
    dt = time.time() - t0
    if not record("autoedit --denoise deepfilternet (no music)", r.returncode == 0 and nomusic.exists(),
                  r.stdout.strip().splitlines()[-1] if r.returncode == 0 else (r.stderr or r.stdout)[-400:]):
        return False
    print(f"    runtime {dt:.1f}s")
    d = dur(nomusic)
    probe = ffprobe(nomusic)
    v = streams(probe, "video")[0]
    a = streams(probe, "audio")[0]
    record("deepfilternet run: format preserved",
           v["codec_name"] == "h264" and v["width"] == 1280 and v["height"] == 720
           and a["codec_name"] == "aac" and int(a["sample_rate"]) == 48000,
           f"{v['codec_name']} {v['width']}x{v['height']} + {a['codec_name']} {a['sample_rate']}Hz ({a.get('channels')}ch)")
    ok_all &= record("cuts removed dead air (within 0.5s of expected)", abs(d - keep_expected) <= 0.5,
                     f"output {d:.2f}s vs expected {keep_expected:.2f}s (source {src_dur:.1f}s)")
    left = silencedetect(nomusic, noise_db=-35, d=0.6)
    ok_all &= record("no silence >= 0.6s remains", len(left) == 0, f"{len(left)} silence(s) >= 0.6s")
    i, tp = loudness(nomusic)
    ok_all &= record("loudness on target (-16..-12 LUFS, TP <= -1.0 dBFS)", -16.0 <= i <= -12.0 and tp <= -1.0,
                     f"I={i:.1f} LUFS, TP={tp:.1f} dBFS")

    # 3b. DeepFilterNet + music
    music = OUT / "sample_edited.mp4"
    t0 = time.time()
    r = run([sys.executable, ROOT / "autoedit.py", FOOTAGE, music, "--music", BED_MP3, "--denoise", "deepfilternet"])
    dt = time.time() - t0
    if not record("autoedit --denoise deepfilternet --music", r.returncode == 0 and music.exists(),
                  f"{dt:.1f}s; {r.stdout.strip().splitlines()[-1]}" if r.returncode == 0 else (r.stderr or r.stdout)[-400:]):
        return False
    d_m = dur(music)
    i, tp = loudness(music)
    ok_all &= record("music mix loudness (-16..-12 LUFS, TP <= -1.0 dBFS)", -16.0 <= i <= -12.0 and tp <= -1.0,
                     f"I={i:.1f} LUFS, TP={tp:.1f} dBFS, {d_m:.2f}s")
    # music bed: compare with-music vs no-music frame RMS; pauses defined from the no-music output
    mm = mix_metrics(nomusic, music)
    ok_all &= record("ducked music audible in pauses, silent under speech",
                     mm["pause_add"] >= 3.0 and mm["speech_add"] <= 1.5 and mm["bed_below_speech"] >= 15.0,
                     f"music adds {mm['pause_add']:+.1f} dB in pauses ({mm['pause_frames']} frames), "
                     f"{mm['speech_add']:+.1f} dB during speech; bed sits {mm['bed_below_speech']:.1f} dB below speech")

    # 3c. default ffmpeg denoise path still works
    ff_edit = OUT / "sample_edited_ffmpeg.mp4"
    r = run([sys.executable, ROOT / "autoedit.py", FOOTAGE, ff_edit, "--music", BED_MP3])
    if record("autoedit default (ffmpeg denoise) + music", r.returncode == 0 and ff_edit.exists(),
              r.stdout.strip().splitlines()[-1] if r.returncode == 0 else (r.stderr or r.stdout)[-400:]):
        i2, tp2 = loudness(ff_edit)
        ok_all &= record("ffmpeg-denoise run loudness/peak", -16.0 <= i2 <= -12.0 and tp2 <= -1.0,
                         f"I={i2:.1f} LUFS, TP={tp2:.1f} dBFS, {dur(ff_edit):.2f}s")
    else:
        ok_all = False
    return ok_all


def step_hyperframes():
    print("\n== 4. HyperFrames intro slate")
    OVERLAYS.mkdir(parents=True, exist_ok=True)
    if not INTRO.exists():
        r = run(["npx", "--yes", HF_CLI, "render", "-c", HF_COMPOSITION, "-o", INTRO,
                 "-f", "30", "--quality", "looks", "--quiet"], cwd=HF_PROJECT, timeout=900)
        if r.returncode or not INTRO.exists():
            record("hyperframes render", False, (r.stderr or r.stdout)[-500:])
            return False
    probe = ffprobe(INTRO)
    v = streams(probe, "video")[0]
    ok = (v["codec_name"] == "h264" and v["width"] == 1280 and v["height"] == 720
          and v["r_frame_rate"] == "30/1" and abs(dur(INTRO) - 3.0) <= 0.1)
    record("intro.mp4 rendered (1280x720@30, 3.0s)", ok,
           f"{v['codec_name']} {v['width']}x{v['height']}@{v['r_frame_rate']}, {dur(INTRO):.2f}s, {int(v.get('nb_frames', 0))} frames")
    r = run(["npx", "--yes", HF_CLI, "check", HF_COMPOSITION], cwd=HF_PROJECT, timeout=240)
    record("hyperframes check passes", r.returncode == 0, f"exit {r.returncode}")
    return ok and r.returncode == 0


def step_compose():
    print("\n== 5. Compose intro + edited sample")
    edited = OUT / "sample_edited.mp4"
    final = OUT / "sample_final.mp4"
    if not edited.exists():
        skip("compose", "edited sample missing (step 3 failed)")
        return False
    r = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             "-i", INTRO, "-i", edited, "-f", "lavfi", "-t", "3",
             "-i", "anullsrc=r=48000:cl=stereo",
             "-filter_complex",
             "[0:v]fps=30,format=yuv420p,setsar=1[v0];[1:v]fps=30,format=yuv420p,setsar=1[v1];"
             "[v0][2:a][v1][1:a]concat=n=2:v=1:a=1[v][a]",
             "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
             "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", final])
    if r.returncode:
        record("compose", False, r.stderr[-400:])
        return False
    probe = ffprobe(final)
    v = streams(probe, "video")[0]
    a = streams(probe, "audio")[0]
    want = dur(INTRO) + dur(edited)
    ok = (abs(dur(final) - want) <= 0.25 and v["codec_name"] == "h264" and a["codec_name"] == "aac"
          and v["width"] == 1280 and v["height"] == 720 and v["r_frame_rate"] == "30/1")
    record("sample_final.mp4 (intro + edited, h264/aac 1280x720@30)", ok,
           f"{dur(final):.2f}s (want {want:.2f}s), {v['codec_name']}/{a['codec_name']}")
    return ok


def step_video_use():
    print("\n== 6. video-use skill")
    vu = Path.home() / "Developer" / "video-use"
    if not (vu / "SKILL.md").exists():
        skip("video-use", "not installed at ~/Developer/video-use (clone was blocked by auto mode; see README)")
        return True
    py = vu / ".venv" / "Scripts" / "python.exe"
    if not py.exists():
        py = Path(sys.executable)
    helper = vu / "helpers" / "timeline_view.py"
    if not helper.exists():
        record("video-use helpers", False, "helpers/timeline_view.py missing")
        return False
    r = run([py, helper, "--help"])
    record("video-use helpers run", r.returncode == 0,
           "timeline_view.py --help OK" if r.returncode == 0 else (r.stderr or r.stdout)[-300:])
    key = (vu / ".env").exists() and re.search(r"^ELEVENLABS_API_KEY=.+", (vu / ".env").read_text(errors="replace"), re.M)
    if key or __import__("os").environ.get("ELEVENLABS_API_KEY"):
        print("    ELEVENLABS_API_KEY: set")
    else:
        print("    ELEVENLABS_API_KEY: NOT set (transcription will not work until you add it to ~/Developer/video-use/.env)")
    return r.returncode == 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rebuild", action="store_true", help="force rebuild of the raw sample assets first")
    a = ap.parse_args()
    print(f"project: {ROOT}")
    if not step_samples(a.rebuild):
        summary()
        sys.exit(1)
    step_denoise()
    step_autoedit()
    step_hyperframes()
    step_compose()
    step_video_use()
    sys.exit(summary())


def summary():
    print("\n== Summary")
    fails = 0
    for name, status, detail in RESULTS:
        print(f"  {status:4s}  {name}")
        fails += status == "FAIL"
    print(f"\n{len(RESULTS)} checks: {sum(1 for r in RESULTS if r[1] == 'PASS')} passed, "
          f"{fails} failed, {sum(1 for r in RESULTS if r[1] == 'SKIP')} skipped")
    return 1 if fails else 0


if __name__ == "__main__":
    main()

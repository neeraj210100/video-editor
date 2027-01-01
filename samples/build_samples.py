#!/usr/bin/env python3
"""Build the synthetic test sample for autoedit / DeepFilterNet / HyperFrames.

Run with the project venv:
  .venv\\Scripts\\python.exe samples\\build_samples.py [--force]

Creates (skips existing files unless --force):
  samples/raw/speech_clean.wav      48 kHz mono TTS narration (Windows SAPI "Zira"), pauses >= 1.2 s
  samples/raw/speech_noisy.wav      narration + pink noise + 50 Hz hum (SNR 8 dB against clean)
  samples/raw/sample_footage.mp4    1280x720@30 H.264 footage carrying the noisy narration
  samples/music/sample_bed.mp3      12 s synth pad (shorter than the speech, to exercise looping)

Everything is deterministic: fixed TTS text, fixed noise seed.
"""
import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SAMPLES = Path(__file__).resolve().parent
RAW = SAMPLES / "raw"
MUSIC = SAMPLES / "music"
SR = 48000
SNR_DB = 8.0

SENTENCES = [
    "Welcome to the auto edit sample clip.",
    "This recording is used to test noise reduction, silence removal, and background music mixing.",
    "The first step cleans up the voice track. DeepFilterNet removes the steady background hum and the pink noise.",
    "Next, the script finds long pauses and cuts them out, leaving a short breath of silence between phrases.",
    "Finally, background music is added, and it ducks down automatically whenever someone is speaking.",
    "If you can hear this clearly over the music, then the sample pipeline is working correctly.",
]
BREAK_MS = 1400


def run(*args, **kw):
    r = subprocess.run(list(args), capture_output=True, text=True, errors="replace", **kw)
    if r.returncode:
        sys.exit(f"command failed: {' '.join(map(str, args[:4]))}...\n{r.stderr[-2000:]}")
    return r


def make_speech(out_wav: Path):
    """Synthesize narration with Windows SAPI (System.Speech)."""
    if not shutil.which("powershell"):
        sys.exit("Windows PowerShell is required to synthesize the sample speech")
    ssml = (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US">'
        '<voice name="Microsoft Zira Desktop">'
        + f'<break time="{BREAK_MS}ms"/>'.join(
            f'<s>{s}</s>' for s in SENTENCES
        )
        + "</voice></speak>"
    )
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        ssml_file = tmp / "speech.ssml"
        ssml_file.write_text(ssml, encoding="utf-8")
        ps1 = tmp / "tts.ps1"
        ps1.write_text(
            "Add-Type -AssemblyName System.Speech\n"
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer\n"
            "try { $s.SelectVoice('Microsoft Zira Desktop') } catch {}\n"
            "$s.Rate = -1\n"
            f"$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo({SR},\n"
            "  [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,\n"
            "  [System.Speech.AudioFormat.AudioChannel]::Mono)\n"
            f"$s.SetOutputToWaveFile('{out_wav}', $fmt)\n"
            f"$s.SpeakSsml([System.IO.File]::ReadAllText('{ssml_file}'))\n"
            "$s.Dispose()\n",
            encoding="utf-8",
        )
        run("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1))


def make_noisy(clean_wav: Path, noisy_wav: Path):
    """Scale the TTS narration and add pink noise + 50 Hz hum at SNR_DB."""
    import numpy as np
    import soundfile as sf

    speech, sr = sf.read(str(clean_wav), dtype="float32", always_2d=True)
    if sr != SR:
        sys.exit(f"SAPI produced {sr} Hz, expected {SR}")
    speech = speech[:, 0] * 0.6  # leave headroom for the noise mix
    n = len(speech)
    dur = n / SR

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        pink_wav = tmp / "pink.wav"
        run("ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
            "-i", f"anoisesrc=color=pink:seed=42:amplitude=1.0:sample_rate={SR}:duration={dur}",
            "-ac", "1", str(pink_wav))
        pink, _ = sf.read(str(pink_wav), dtype="float32")
        pink = pink[:n] if len(pink) >= n else np.pad(pink, (0, n - len(pink)))
        hum = np.sin(2 * np.pi * 50 * np.arange(n) / SR).astype("float32")

    speech_rms = float(np.sqrt(np.mean(speech ** 2)))
    noise_rms = speech_rms * 10 ** (-SNR_DB / 20)
    # 85 % pink noise, 15 % hum (power shares), scaled to target RMS
    mix_noise = 0.85 * pink / np.sqrt(np.mean(pink ** 2)) + 0.15 * hum / np.sqrt(np.mean(hum ** 2))
    mix_noise *= noise_rms / np.sqrt(np.mean(mix_noise ** 2))
    noisy = speech + mix_noise
    peak = float(np.max(np.abs(noisy)))
    if peak > 0.98:  # keep the reference and noisy clip on the same scale
        gain = 0.98 / peak
        speech, noisy = speech * gain, noisy * gain

    sf.write(str(clean_wav), speech, SR, subtype="PCM_16")
    sf.write(str(noisy_wav), noisy, SR, subtype="PCM_16")
    print(f"speech {dur:.1f}s  clean rms {20*np.log10(speech_rms):.1f} dBFS  SNR {SNR_DB:.1f} dB")


def make_footage(noisy_wav: Path, out_mp4: Path):
    """1280x720@30 footage with a moving bar + timecode so cuts and A/V sync are visible."""
    import soundfile as sf
    dur = sf.info(str(noisy_wav)).duration + 0.5
    font = "C\\:/Windows/Fonts/segoeui.ttf"
    mono = "C\\:/Windows/Fonts/consola.ttf"
    vf = (
        f"drawtext=fontfile='{font}':text='RAW SAMPLE FOOTAGE':fontcolor=white:"
        "fontsize=54:x=(w-text_w)/2:y=240:shadowcolor=black:shadowx=3:shadowy=3,"
        f"drawtext=fontfile='{mono}':text='t=%{{pts\\:hms}}':fontcolor=0xfde68a:"
        "fontsize=38:x=(w-text_w)/2:y=330:shadowcolor=black:shadowx=2:shadowy=2"
    )
    run("ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"gradients=size=1280x720:rate=30:c0=0x0f172a:c1=0x1e3a8a:c2=0x0b4f6c:c3=0x111827:duration={dur:.2f}:speed=0.01",
        "-i", str(noisy_wav),
        "-f", "lavfi", "-i", "color=c=0xf97316:s=90x24:r=30",
        "-filter_complex",
        f"[0:v][2:v]overlay=x='mod(t*180,W-w)':y=H-110:shortest=1,{vf},format=yuv420p[v]",
        "-map", "[v]", "-map", "1:a", "-shortest",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-r", "30", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-ac", "2", "-movflags", "+faststart", str(out_mp4))


def make_music(out_mp3: Path):
    """12 s, 220 Hz A-major-ish pad with slow swell (shorter than the speech on purpose)."""
    expr = ("0.22*(sin(2*PI*220*t)+0.5*sin(2*PI*277.18*t)+0.4*sin(2*PI*329.63*t)+0.25*sin(2*PI*440*t))"
            "*(0.65+0.35*sin(2*PI*0.2*t))")
    run("ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"aevalsrc={expr}:s={SR}:d=12",
        "-af", "lowpass=f=1800,volume=0.8", "-ac", "2",
        "-c:a", "libmp3lame", "-b:a", "192k", str(out_mp3))


def ok(f: Path) -> bool:
    return f.exists() and f.stat().st_size > 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--force", action="store_true", help="rebuild even if files exist")
    a = p.parse_args()
    RAW.mkdir(parents=True, exist_ok=True)
    MUSIC.mkdir(parents=True, exist_ok=True)

    clean, noisy = RAW / "speech_clean.wav", RAW / "speech_noisy.wav"
    footage, bed = RAW / "sample_footage.mp4", MUSIC / "sample_bed.mp3"

    if a.force or not (ok(clean) and ok(noisy)):
        print("1/4 synthesizing speech (Windows SAPI Zira)...")
        make_speech(clean)
        print("    adding pink noise + 50 Hz hum...")
        make_noisy(clean, noisy)
    else:
        print("1/4 speech samples exist (use --force to rebuild)")

    if a.force or not ok(footage):
        print("2/4 building sample_footage.mp4...")
        make_footage(noisy, footage)
    else:
        print("2/4 sample_footage.mp4 exists")

    if a.force or not ok(bed):
        print("3/4 building sample_bed.mp3...")
        make_music(bed)
    else:
        print("3/4 sample_bed.mp3 exists")

    print("4/4 done:")
    for f in (clean, noisy, footage, bed):
        print(f"    {f.relative_to(SAMPLES.parent)}  {f.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()

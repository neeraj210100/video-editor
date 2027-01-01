#!/usr/bin/env python3
"""DeepFilterNet speech denoiser (full-band, 48 kHz).

Usage (project venv, Python 3.11):
  .venv\\Scripts\\python.exe tools\\denoise_df.py INPUT OUTPUT.wav [--model DeepFilterNet3] [--pf] [--atten-lim DB]

INPUT   any audio or video file ffmpeg can read (extracted and resampled to 48 kHz)
OUTPUT  48 kHz PCM16 WAV with the same channel count as the input

The pretrained model is downloaded on first run to the DeepFilterNet cache
(%LOCALAPPDATA%\\DeepFilterNet on Windows). Supported models: DeepFilterNet3
(default), DeepFilterNet2, DeepFilterNet, or a path to a local model directory.
"""
import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("input")
    p.add_argument("output")
    p.add_argument("--model", default="DeepFilterNet3")
    p.add_argument("--pf", action="store_true", help="post-filter: extra suppression in noisy sections")
    p.add_argument("--atten-lim", type=float, default=None, help="max attenuation in dB")
    a = p.parse_args()

    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg not found on PATH")

    with tempfile.TemporaryDirectory() as tmp:
        in48 = Path(tmp) / "in48.wav"
        r = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-i", str(a.input),
             "-vn", "-ar", "48000", "-c:a", "pcm_f32le", str(in48)],
            capture_output=True, text=True, errors="replace")
        if r.returncode:
            sys.exit(r.stderr[-3000:])

        # Imported here so --help works without torch/venv on a broken install.
        import numpy as np
        import soundfile as sf
        import torch
        from df import enhance, init_df

        data, sr = sf.read(str(in48), dtype="float32", always_2d=True)  # [T, C]
        if sr != 48000:
            sys.exit(f"expected 48 kHz audio, got {sr} Hz")
        channels = data.shape[1]
        audio = torch.from_numpy(np.ascontiguousarray(data.T))  # [C, T]

        model, df_state, _ = init_df(
            model_base_dir=a.model, post_filter=a.pf, log_level="ERROR", log_file=None
        )
        with torch.no_grad():
            out = enhance(model, df_state, audio, pad=True, atten_lim_db=a.atten_lim)

        out = np.clip(out.cpu().numpy().T, -1.0, 1.0)  # [T, C]
        Path(a.output).parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(a.output), out, 48000, subtype="PCM_16")
        print(f"denoised {a.input} -> {a.output} ({len(out) / 48000:.1f}s, {channels}ch, {a.model})")


if __name__ == "__main__":
    main()

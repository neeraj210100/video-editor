# Re-creates the DeepFilterNet venv and checks prerequisites for the video-editor toolkit.
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Require-Tool($name, $hint) {
    if (-not (Get-Command $name -ErrorAction SilentlyContinue)) {
        throw "$name not found on PATH. $hint"
    }
}

Require-Tool ffmpeg "Install with: winget install --id Gyan.FFmpeg -e"
Require-Tool node   "Install Node.js >= 22.19 (https://nodejs.org)"
Require-Tool uv     "Install with: winget install --id astral-sh.uv -e"

Write-Host "[1/4] DeepFilterNet venv (Python 3.11) ..."
# Python 3.11: deepfilterlib has Windows wheels only up to cp311.
# torch 2.0.1 + torchaudio 2.0.2: DeepFilterNet 0.5.6 needs torchaudio.backend.common (removed in 2.9+).
uv venv --python 3.11 --allow-existing .venv
uv pip install --python .venv "deepfilternet[soundfile]"
uv pip install --python .venv "torch==2.0.1" "torchaudio==2.0.2"
.venv\Scripts\python.exe -c "import torch, torchaudio, df, libdf; print('DeepFilterNet ready: torch', torch.__version__, '/ torchaudio', torchaudio.__version__)"

Write-Host "[2/4] Building the test sample (skips files that already exist) ..."
.venv\Scripts\python.exe samples\build_samples.py

Write-Host "[3/4] HyperFrames: Node $(node --version). Render the intro slate with:"
Write-Host "      cd samples\sample-intro"
Write-Host "      npx --yes hyperframes@0.10.85 render -c compositions/sample-slate.html -o ..\..\samples\overlays\intro.mp4 -f 30 --quality looks"

Write-Host "[4/4] video-use skill:"
$vu = Join-Path $HOME "Developer\video-use"
if (Test-Path (Join-Path $vu "SKILL.md")) {
    Write-Host "      installed at $vu"
    if (-not (Test-Path (Join-Path $vu ".env"))) {
        Write-Host "      NOTE: no .env yet - copy .env.example to .env and set ELEVENLABS_API_KEY"
    }
} else {
    Write-Host "      not installed. Manual steps (needs network + an ElevenLabs API key for transcription):"
    Write-Host '        git clone https://github.com/browser-use/video-use "$HOME\Developer\video-use"'
    Write-Host '        cd "$HOME\Developer\video-use"; uv sync'
    Write-Host '        cmd /c mklink /J "%USERPROFILE%\.claude\skills\video-use" "%USERPROFILE%\Developer\video-use"'
    Write-Host '        copy .env.example .env   # then set ELEVENLABS_API_KEY=...'
}

Write-Host ""
Write-Host "Run the end-to-end test:  .venv\Scripts\python.exe tests\run_sample_test.py"

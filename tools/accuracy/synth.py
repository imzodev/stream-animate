"""Make a synthetic test set with the Windows text-to-speech voices.

Robot voices are easier than a real person, so treat the score as a
floor-check and a way to compare changes, not as your real accuracy:
record your own set with ``record.py`` for that.

    python tools/accuracy/synth.py --out build/accuracy/synth [--noise 18]

Every phrase in ``phrases.json`` is spoken by each installed voice at two
speeds. ``--noise`` mixes in background noise at that signal-to-noise
ratio (dB) for half of the clips.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from saidcue.voice_commands.evaluation import (  # noqa: E402
    MANIFEST,
    SAMPLE_RATE,
    Sample,
    append_sample,
    read_wav,
    write_wav,
)

PHRASES = Path(__file__).with_name("phrases.json")

_PS = r"""
Add-Type -AssemblyName System.Speech
$jobs = Get-Content -Raw -Encoding UTF8 $args[0] | ConvertFrom-Json
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
foreach ($j in $jobs) {
  $s.SelectVoice($j.voice)
  $s.Rate = [int]$j.rate
  $s.SetOutputToWaveFile($j.path, $fmt)
  $s.Speak($j.text)
}
$s.SetOutputToNull()
"""


def voices() -> list:
    out = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "Add-Type -AssemblyName System.Speech; "
            "(New-Object System.Speech.Synthesis.SpeechSynthesizer)"
            ".GetInstalledVoices() | % { $_.VoiceInfo.Name }",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [v.strip() for v in out.splitlines() if v.strip()]


def noise(n: int, rng: np.random.Generator) -> np.ndarray:
    """Pink-ish room noise: white noise through a gentle low-pass."""

    white = rng.standard_normal(n).astype(np.float32)
    kernel = np.ones(8, dtype=np.float32) / 8
    return np.convolve(white, kernel, mode="same")


def mix(clean: np.ndarray, snr_db: float, rng: np.random.Generator) -> np.ndarray:
    n = noise(clean.size, rng)
    p_sig = float(np.mean(clean**2)) or 1e-9
    p_noise = float(np.mean(n**2)) or 1e-9
    n *= np.sqrt(p_sig / (p_noise * 10 ** (snr_db / 10)))
    return clean + n


def main() -> None:
    # Results include → and “quotes”; the Windows console default can't print them.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=ROOT / "build/accuracy/synth")
    ap.add_argument("--noise", type=float, default=18.0, help="SNR in dB; 0 = off")
    args = ap.parse_args()
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    (out / MANIFEST).unlink(missing_ok=True)
    phrases = json.loads(PHRASES.read_text(encoding="utf-8"))
    rng = np.random.default_rng(7)

    jobs, rows = [], []
    for voice in voices():
        for rate in (0, 2):
            for p in phrases:
                if not p["say"]:
                    continue
                name = f"{len(rows):03d}.wav"
                jobs.append(
                    {
                        "voice": voice,
                        "rate": rate,
                        "text": p["say"],
                        "path": str(out / name),
                    }
                )
                rows.append((name, p))
    with tempfile.TemporaryDirectory() as tmp:
        job_file = Path(tmp) / "jobs.json"
        job_file.write_text(json.dumps(jobs), encoding="utf-8")
        script = Path(tmp) / "speak.ps1"
        script.write_text(_PS, encoding="utf-8")
        print(f"Speaking {len(jobs)} clips…")
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script),
                str(job_file),
            ],
            check=True,
        )

    for k, (name, p) in enumerate(rows):
        path = out / name
        if args.noise and k % 2:
            write_wav(path, mix(read_wav(path), args.noise, rng))
        append_sample(
            out,
            Sample(name, p["say"], p["expect"], dict(p.get("slots") or {})),
        )
    # Noise-only clips: nothing should run.
    for k in range(4):
        name = f"noise{k}.wav"
        write_wav(out / name, 0.01 * noise(int(1.5 * SAMPLE_RATE), rng))
        append_sample(out, Sample(name, "", "none"))
    print(f"Wrote {len(rows) + 4} clips to {out}")


if __name__ == "__main__":
    main()

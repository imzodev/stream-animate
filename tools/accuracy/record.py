"""Record a test set with your own voice and microphone.

    python tools/accuracy/record.py build/accuracy/mine

For each phrase in ``phrases.json`` it shows what to say, waits for
Enter, then records until you stop talking (the same pause detection the
app uses). Say it the way you normally would, wake word included. Then
score the set with ``evaluate.py``.

Keys after each clip: Enter = keep and go on, r = redo, s = skip,
q = save and quit. Run it again later to continue where you stopped.
The clips stay on this computer.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from saidcue.voice_commands.evaluation import (  # noqa: E402
    MANIFEST,
    SAMPLE_RATE,
    Sample,
    append_sample,
    load_set,
    write_wav,
)

PHRASES = Path(__file__).with_name("phrases.json")
MAX_SECONDS = 8.0


def record_one(device, threshold: float, end_silence_ms: int) -> np.ndarray:
    from saidcue.stt.audio import AudioCapture
    from saidcue.stt.segmenter import UtteranceSegmenter

    cap = AudioCapture(sample_rate=SAMPLE_RATE, chunk_seconds=0.1, device=device)
    seg = UtteranceSegmenter(
        SAMPLE_RATE, silence_threshold=threshold, end_silence_ms=end_silence_ms
    )
    raw = []
    cap.start()
    try:
        start = time.time()
        while time.time() - start < MAX_SECONDS:
            block = cap.get_chunk(timeout=0.5)
            if block is None:
                continue
            raw.append(block)
            if seg.feed(block):
                # Keep a little after the pause, like the app's pre-roll.
                end = time.time() + 0.3
                while time.time() < end:
                    more = cap.get_chunk(timeout=0.3)
                    if more is not None:
                        raw.append(more)
                break
    finally:
        cap.stop()
    return np.concatenate(raw) if raw else np.zeros(0, dtype=np.float32)


def main() -> None:
    # Results include → and “quotes”; the Windows console default can't print them.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--phrases", type=Path, default=PHRASES)
    ap.add_argument("--repeat", type=int, default=1, help="takes per phrase")
    args = ap.parse_args()

    from saidcue.config_loader import load_full_config
    from saidcue.models import STTConfig

    try:
        stt = load_full_config()[2] or STTConfig()
    except Exception:  # noqa: BLE001
        stt = STTConfig()
    phrases = json.loads(args.phrases.read_text(encoding="utf-8"))
    folder: Path = args.folder
    done = {}
    if (folder / MANIFEST).exists():
        for s in load_set(folder):
            done[s.say] = done.get(s.say, 0) + 1
    count = sum(done.values())
    print(
        f"Mic: {stt.device if stt.device is not None else 'default'}. "
        f"{count} clips already recorded.\n"
    )

    for p in phrases:
        for _take in range(args.repeat - done.get(p["say"], 0)):
            say = p["say"] or "(stay quiet: room noise)"
            while True:
                cmd = input(f"Say: {say}   [Enter to record, s skip, q quit] ")
                if cmd.strip().lower() == "q":
                    print(f"Saved {count} clips in {folder}")
                    return
                if cmd.strip().lower() == "s":
                    break
                if p["say"]:
                    print("  listening…")
                    audio = record_one(
                        stt.device, stt.silence_rms_threshold, stt.end_silence_ms
                    )
                else:
                    from saidcue.stt.audio import AudioCapture

                    cap = AudioCapture(sample_rate=SAMPLE_RATE, device=stt.device)
                    cap.start()
                    blocks, end = [], time.time() + 2.0
                    while time.time() < end:
                        b = cap.get_chunk(timeout=0.5)
                        if b is not None:
                            blocks.append(b)
                    cap.stop()
                    audio = np.concatenate(blocks) if blocks else np.zeros(0)
                secs = audio.size / SAMPLE_RATE
                keep = input(f"  got {secs:.1f}s. [Enter keep, r redo] ").strip()
                if keep.lower() == "r":
                    continue
                folder.mkdir(parents=True, exist_ok=True)
                name = f"{count:04d}.wav"
                write_wav(folder / name, audio)
                append_sample(
                    folder,
                    Sample(name, p["say"], p["expect"], dict(p.get("slots") or {})),
                )
                count += 1
                break
    print(f"Done: {count} clips in {folder}")


if __name__ == "__main__":
    main()

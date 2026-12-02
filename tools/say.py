"""Hear the assistant's voice: speak text through the local TTS.

    python tools/say.py "Hola, ya abrí Spotify. ¿Algo más?"
    python tools/say.py --lang en --voice am_michael "Sure, done."
    python tools/say.py --stream "Claro, puse una lista tranquila, y bajé el volumen."
    python tools/say.py --devices

``--stream`` feeds the text a few characters at a time through the same
sentence splitter the assistant uses, and prints when each piece starts,
to show how soon the first sound comes. The voice model is downloaded on
first use (~120 MB).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from saidcue.tts import (  # noqa: E402
    KokoroEngine,
    SentenceSplitter,
    Speaker,
    output_devices,
)
from saidcue.tts import kokoro  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "text", nargs="?", default="Hola, soy tu asistente. ¿En qué te ayudo?"
    )
    parser.add_argument("--lang", default="es", choices=sorted(kokoro.LANGUAGES))
    parser.add_argument("--voice", help="e.g. ef_dora, em_alex, af_heart")
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument(
        "--device", type=int, help="output device index (see --devices)"
    )
    parser.add_argument("--stream", action="store_true")
    parser.add_argument("--devices", action="store_true")
    args = parser.parse_args()

    if args.devices:
        for index, name in output_devices():
            print(f"{index:3}  {name}")
        return 0

    if not kokoro.is_downloaded():
        print("Downloading the voice model…")

        def show(done, total):
            print(f"\r  {done * 100 // total:3d}%", end="", flush=True)

        kokoro.download(progress=show)
        print()

    voices = {args.lang: args.voice} if args.voice else None
    engine = KokoroEngine(voices=voices, speed=args.speed)
    t = time.perf_counter()
    engine.load()
    print(f"Voice loaded in {time.perf_counter() - t:.2f}s")
    speaker = Speaker(engine, device=args.device)
    speaker.start()

    t0 = time.perf_counter()
    if args.stream:
        splitter = SentenceSplitter()
        text = args.text
        for i in range(0, len(text), 4):  # ~a token at a time
            for piece in splitter.feed(text[i : i + 4]):
                print(f"{(time.perf_counter() - t0) * 1000:6.0f} ms  queue: {piece}")
                speaker.say(piece, args.lang)
            time.sleep(0.02)
        for piece in splitter.flush():
            print(f"{(time.perf_counter() - t0) * 1000:6.0f} ms  queue: {piece}")
            speaker.say(piece, args.lang)
    else:
        speaker.say(args.text, args.lang)
    speaker.wait_idle(120)
    print(f"Done after {time.perf_counter() - t0:.1f}s")
    if speaker.last_error:
        print("Error:", speaker.last_error)
    speaker.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

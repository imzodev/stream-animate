"""Score a test set: how many spoken commands does Saidcue get right?

    python tools/accuracy/evaluate.py build/accuracy/mine
    python tools/accuracy/evaluate.py build/accuracy/mine --language es
    python tools/accuracy/evaluate.py build/accuracy/mine --compare

The model and language come from your Saidcue settings unless given.
``--compare`` runs the set once with each improvement switched off in
turn, to see what each one is worth. ``--json`` saves every clip's result.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from saidcue.voice_commands.evaluation import (  # noqa: E402
    Options,
    evaluate,
    load_set,
)


def stt_settings():
    """The user's STT settings (model, language, thresholds)."""

    from saidcue.config_loader import load_full_config

    return load_full_config()[2]


def main() -> None:
    # Results include → and “quotes”; the Windows console default can't print them.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--model", help="Whisper model (default: your setting)")
    ap.add_argument("--language", help="en, es, auto… (default: your setting)")
    ap.add_argument("--wake-word", default="computer")
    ap.add_argument("--typing", action="store_true", help="as if dictation is on")
    ap.add_argument("--no-hints", action="store_true")
    ap.add_argument("--no-listen-again", action="store_true")
    ap.add_argument("--no-near-misses", action="store_true")
    ap.add_argument(
        "--speech",
        choices=("silero", "energy"),
        default="silero",
        help="how speech is told from silence",
    )
    ap.add_argument("--compare", action="store_true")
    ap.add_argument("--json", type=Path, help="write per-clip results here")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING)

    from saidcue.models import STTConfig
    from saidcue.stt.transcriber import WhisperTranscriber

    try:
        base = stt_settings() or STTConfig()
    except Exception:  # noqa: BLE001 - no settings file: defaults
        base = STTConfig()
    config = dataclasses.replace(
        base,
        model=args.model or base.model,
        language=args.language or base.language,
    )
    samples = load_set(args.folder)
    if args.limit:
        samples = samples[: args.limit]
    print(
        f"{len(samples)} clips, model={config.model}, language={config.language}, "
        f"wake word={args.wake_word!r}"
    )
    transcriber = WhisperTranscriber(model_name=config.model)
    transcriber.load()

    def run(opts: Options, label: str):
        def progress(i, n, outcome):
            mark = "." if outcome.ok else "x"
            print(mark, end="" if i % 60 else "\n", flush=True)

        report = evaluate(
            samples,
            args.folder,
            stt_config=config,
            transcriber=transcriber,
            wake_word=args.wake_word,
            options=opts,
            progress=progress,
        )
        print(f"\n== {label}\n{report.summary()}")
        return report

    chosen = Options(
        hints=not args.no_hints,
        listen_again=not args.no_listen_again,
        near_misses=not args.no_near_misses,
        typing=args.typing,
        speech=args.speech,
    )
    if args.compare:
        t = args.typing
        variants = [
            ("before (loudness, no hints)", Options(False, False, False, t, "energy")),
            ("+ hints", Options(True, False, False, t, "energy")),
            ("+ listen again", Options(True, True, False, t, "energy")),
            ("+ near misses", Options(True, True, True, t, "energy")),
            ("+ Silero (all)", Options(True, True, True, t, "silero")),
        ]
        for label, opts in variants:
            report = run(opts, label)
    else:
        report = run(chosen, "result")
    failures = report.failures()
    if failures:
        print("\nMisses:\n" + failures)
    if args.json:
        args.json.write_text(json.dumps(report.to_json(), indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()

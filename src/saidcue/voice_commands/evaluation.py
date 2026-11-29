"""Measure how well spoken commands are understood.

A *test set* is a folder of short WAV clips plus ``manifest.jsonl``: one
line per clip with what was said and which command should run::

    {"file": "001.wav", "say": "computer, scroll down", "expect": "scroll_down"}
    {"file": "002.wav", "say": "computer, open spotify",
     "expect": "launch_app", "slots": {"name": "spotify"}}
    {"file": "003.wav", "say": "nice weather today", "expect": "none"}

:func:`evaluate` plays every clip through the same path the app uses:
speech detection (the segmenter), Whisper with the command hint, the
voice-command service with its second listen and near-miss matching. Only
the actions are fake: nothing is clicked or pressed. It then checks which
command ran.

Use ``tools/accuracy/record.py`` to record a set with your own voice and
``tools/accuracy/evaluate.py`` to score it.
"""

from __future__ import annotations

import json
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import numpy as np

from .parser import normalize

SAMPLE_RATE = 16000
MANIFEST = "manifest.jsonl"


@dataclass(frozen=True)
class Sample:
    file: str
    say: str
    expect: str  # command id, or "none" when nothing should run
    slots: Dict[str, str] = field(default_factory=dict)


@dataclass
class Outcome:
    sample: Sample
    verdict: str  # ok, wrong_command, wrong_slot, missed, not_understood, false_trigger
    ran: str = ""  # command id that ran ("" if none)
    actions: List[dict] = field(default_factory=list)
    heard: List[str] = field(default_factory=list)  # every transcription
    reheard: str = ""
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.verdict == "ok"


@dataclass
class Report:
    outcomes: List[Outcome]

    @property
    def accuracy(self) -> float:
        return sum(o.ok for o in self.outcomes) / max(1, len(self.outcomes))

    def counts(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for o in self.outcomes:
            out[o.verdict] = out.get(o.verdict, 0) + 1
        return out

    def summary(self) -> str:
        n = len(self.outcomes)
        good = sum(o.ok for o in self.outcomes)
        commands = [o for o in self.outcomes if o.sample.expect != "none"]
        quiet = [o for o in self.outcomes if o.sample.expect == "none"]
        secs = [o.seconds for o in self.outcomes]
        lines = [
            f"{good}/{n} right ({100 * self.accuracy:.1f}%)",
            f"  commands understood: {sum(o.ok for o in commands)}/{len(commands)}",
            f"  non-commands left alone: {sum(o.ok for o in quiet)}/{len(quiet)}",
            "  " + ", ".join(f"{k}={v}" for k, v in sorted(self.counts().items())),
            f"  time per clip: median {1000 * float(np.median(secs or [0])):.0f} ms, "
            f"max {1000 * max(secs or [0]):.0f} ms",
        ]
        return "\n".join(lines)

    def failures(self) -> str:
        rows = []
        for o in self.outcomes:
            if o.ok:
                continue
            heard = " | ".join(o.heard) or "(nothing)"
            again = f"  again: {o.reheard!r}" if o.reheard else ""
            rows.append(
                f"[{o.verdict}] said {o.sample.say!r} → heard {heard!r}{again}"
                f" → ran {o.ran or '-'} (expected {o.sample.expect})"
            )
        return "\n".join(rows)

    def to_json(self) -> list:
        return [
            {
                "file": o.sample.file,
                "say": o.sample.say,
                "expect": o.sample.expect,
                "verdict": o.verdict,
                "ran": o.ran,
                "heard": o.heard,
                "reheard": o.reheard,
                "ms": round(1000 * o.seconds),
            }
            for o in self.outcomes
        ]


# -- test sets ----------------------------------------------------------------


def load_set(folder: Path) -> List[Sample]:
    samples = []
    for line in (folder / MANIFEST).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        raw = json.loads(line)
        samples.append(
            Sample(
                file=raw["file"],
                say=raw.get("say", ""),
                expect=raw.get("expect", "none"),
                slots=dict(raw.get("slots") or {}),
            )
        )
    return samples


def append_sample(folder: Path, sample: Sample) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    row = {"file": sample.file, "say": sample.say, "expect": sample.expect}
    if sample.slots:
        row["slots"] = sample.slots
    with (folder / MANIFEST).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def read_wav(path: Path) -> np.ndarray:
    """A 16 kHz mono WAV as float32 in [-1, 1]."""

    with wave.open(str(path), "rb") as w:
        if w.getframerate() != SAMPLE_RATE or w.getsampwidth() != 2:
            raise ValueError(f"{path.name}: need 16 kHz 16-bit audio")
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        if w.getnchannels() > 1:
            data = data.reshape(-1, w.getnchannels()).mean(axis=1)
    return (data.astype(np.float32) / 32768.0).reshape(-1)


def write_wav(path: Path, audio: np.ndarray) -> None:
    pcm = np.clip(np.asarray(audio, dtype=np.float32), -1.0, 1.0)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes((pcm * 32767).astype(np.int16).tobytes())


# -- judging --------------------------------------------------------------------


def canonical(value: Any) -> Any:
    """Compare slot values loosely: case, punctuation, "three" vs "3"."""

    from .spoken_keys import parse_number

    if isinstance(value, dict):
        return {k: canonical(v) for k, v in value.items()}
    if isinstance(value, list):
        return [canonical(v) for v in value]
    if not isinstance(value, str):
        return value
    words = []
    for word in normalize(value).split():
        n = parse_number(word)
        words.append(str(n) if n is not None else word)
    return " ".join(words)


def _resolved(actions: List[dict]) -> Any:
    """Actions as they would run: "250" and "fifty" are both volume 50."""

    from .audio import parse_percent

    out = []
    for a in canonical(actions):
        if isinstance(a, dict) and a.get("type") == "volume":
            a = {**a, "level": parse_percent(str(a.get("level", "")))}
        out.append(a)
    return out


def judge(sample: Sample, ran: Optional[str], actions: List[dict], commands) -> str:
    from .parser import command_actions

    if sample.expect == "none":
        return "ok" if ran is None else "false_trigger"
    if ran is None:
        return "missed"
    if ran == "unknown":
        return "not_understood"
    command = next((c for c in commands if c.id == sample.expect), None)
    want = command_actions(command, sample.slots) if command is not None else None
    if ran != sample.expect:
        # Another command that does exactly the same thing is still right
        # ("volume 50" for "volume to fifty").
        if want is not None and _resolved(want) == _resolved(actions):
            return "ok"
        return "wrong_command"
    if sample.slots and want is not None and _resolved(want) != _resolved(actions):
        return "wrong_slot"
    return "ok"


# -- running ----------------------------------------------------------------------


class _Result:
    def __init__(self, ok=True, message="done", unmatched=False):
        self.ok, self.message, self.unmatched = ok, message, unmatched


class RecordingRunner:
    """Stands in for :class:`ActionRunner`: records actions, does nothing."""

    def __init__(self) -> None:
        self.ran: List[List[dict]] = []

    def run(self, actions):
        self.ran.append([dict(a) for a in actions])
        return _Result()

    def use_targets(self, *_a, **_k) -> None:
        pass

    def __getattr__(self, name):  # set_*_handler and friends
        if name.startswith("set_"):
            return lambda *_a, **_k: None
        raise AttributeError(name)


class _NullAudio:
    sample_rate = SAMPLE_RATE
    chunk_seconds = 0.1

    def start(self):
        pass

    def stop(self):
        pass

    def get_chunk(self, timeout=None):
        return None


class _NullTyper:
    def type_text(self, text, *, append_space=False):
        return text

    def reset(self):
        pass


@dataclass
class Options:
    """What to switch on, so improvements can be compared one by one."""

    hints: bool = True  # prime Whisper with the command words
    listen_again: bool = True  # second listen in English when nothing matched
    near_misses: bool = True  # "scroll dawn" → scroll down
    typing: bool = False  # pretend dictation is on (no hint, phrases typed)
    speech: str = "silero"  # speech detection: "silero" or "energy"


def evaluate(
    samples: List[Sample],
    folder: Path,
    *,
    stt_config,
    transcriber,
    wake_word: str = "computer",
    options: Optional[Options] = None,
    progress: Optional[Callable[[int, int, Outcome], None]] = None,
) -> Report:
    """Score ``samples`` (clips in ``folder``) through the app's pipeline."""

    from ..stt.engine import STTEngine
    from .catalog import COMMANDS
    from .config import VoiceCommandsConfig
    from .history import CommandLog
    from .service import VoiceCommandService

    opts = options or Options()
    config = VoiceCommandsConfig(
        enabled=True, wake_word=wake_word, dictation_editing=False, ai_fallback=False
    )
    outcomes: List[Outcome] = []
    pad = np.zeros(int(0.6 * SAMPLE_RATE), dtype=np.float32)
    block = int(0.1 * SAMPLE_RATE)

    for i, sample in enumerate(samples, 1):
        runner = RecordingRunner()
        log = CommandLog(None)
        service = VoiceCommandService(
            config, runner=runner, engine_getter=lambda: None, history=log
        )
        if not opts.near_misses:
            service._matcher.match_close = lambda _t: None  # type: ignore[method-assign]
        engine = STTEngine(
            stt_config,
            audio_capture=_NullAudio(),
            transcriber=transcriber,
            typer=_NullTyper(),
            command_handler=service.handle,
            speech_detection=opts.speech,
        )
        if opts.hints:
            engine.set_hint_provider(service.whisper_hint)
        if opts.listen_again:
            service.set_redecoder(engine.redecode)
        heard: List[str] = []
        original = transcriber.transcribe

        def spy(audio, language="auto", **kw):
            text = original(audio, language, **kw)
            heard.append(text)
            return text

        transcriber.transcribe = spy  # type: ignore[method-assign]
        audio = np.concatenate([pad, read_wav(folder / sample.file), pad])
        t0 = time.perf_counter()
        try:
            segmenter = engine._segmenter  # the app's own speech detection
            utterances = []
            for start in range(0, audio.size, block):
                utterances.extend(segmenter.feed(audio[start : start + block]))
            utterances.extend(segmenter.flush())
            for utt in utterances:
                engine._process_chunk(utt, type_into_window=opts.typing)
        finally:
            transcriber.transcribe = original  # type: ignore[method-assign]
        seconds = time.perf_counter() - t0
        entries = log.recent(10)[::-1]
        commands = [e for e in entries if e.command not in ("choice", "edit")]
        ran = commands[0].command if commands else None
        actions = runner.ran[0] if runner.ran else []
        outcome = Outcome(
            sample=sample,
            verdict=judge(sample, ran, actions, COMMANDS),
            ran=ran or "",
            actions=actions,
            heard=[h for h in heard if h],
            reheard=commands[0].reheard if commands else "",
            seconds=seconds,
        )
        outcomes.append(outcome)
        if progress is not None:
            progress(i, len(samples), outcome)
    return Report(outcomes)

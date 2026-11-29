"""Accuracy features: command log, Whisper hints, second listen, near misses,
Silero speech detection and the evaluation harness."""

from __future__ import annotations

import json
from pathlib import Path
from typing import List

import numpy as np
import pytest

from saidcue.models import STTConfig
from saidcue.stt import STTEngine, WhisperTranscriber
from saidcue.stt.segmenter import UtteranceSegmenter
from saidcue.stt.transcriber import _is_phantom
from saidcue.voice_commands.catalog import COMMANDS
from saidcue.voice_commands.config import VoiceCommandsConfig
from saidcue.voice_commands.evaluation import (
    RecordingRunner,
    Sample,
    canonical,
    judge,
    load_set,
    append_sample,
    read_wav,
    write_wav,
)
from saidcue.voice_commands.hints import command_hint
from saidcue.voice_commands.history import CommandLog, read_log
from saidcue.voice_commands.parser import CommandMatcher, near_wake_word
from saidcue.voice_commands.service import VoiceCommandService

# ---------------------------------------------------------------------------
# Command log
# ---------------------------------------------------------------------------


def test_command_log_keeps_recent_entries_and_survives_restart(tmp_path):
    path = tmp_path / "log.jsonl"
    log = CommandLog(path, keep=3)
    for i in range(5):
        log.add(f"computer, cmd {i}", f"c{i}", True, "done")
    assert [e.command for e in log.recent()] == ["c4", "c3", "c2"]
    again = CommandLog(path, keep=3)
    assert [e.command for e in again.recent()] == ["c4", "c3", "c2"]


def test_command_log_trims_the_file(tmp_path):
    path = tmp_path / "log.jsonl"
    log = CommandLog(path, keep=2)
    for i in range(10):
        log.add("x", f"c{i}", True, "")
    assert len(path.read_text(encoding="utf-8").splitlines()) <= 4
    assert [e.command for e in read_log(path)][-1] == "c9"


def test_read_log_skips_bad_lines(tmp_path):
    path = tmp_path / "log.jsonl"
    good = {"time": 1, "heard": "h", "command": "c", "ok": True, "result": "r"}
    path.write_text("not json\n" + json.dumps(good) + "\n", encoding="utf-8")
    assert [e.heard for e in read_log(path)] == ["h"]


# ---------------------------------------------------------------------------
# Near misses
# ---------------------------------------------------------------------------

MATCHER = CommandMatcher(COMMANDS)


@pytest.mark.parametrize(
    "heard, expected",
    [
        ("scroll dawn", "scroll_down"),
        ("escrol down", "scroll_down"),
        ("escroll daun", "scroll_down"),
        ("snap lift", "snap_left"),
        ("skip the add", "skip_ad"),
        ("minimise window", "minimize_window"),
        ("maximise window", "maximize_window"),
        ("new tap", "new_tab"),
        ("mouse greed", "mouse_grid"),
        ("show number", "show_labels"),
    ],
)
def test_near_misses_are_understood(heard, expected):
    assert MATCHER.match(heard) is None  # not an exact match...
    command, _slots = MATCHER.match_close(heard)  # ...but close enough
    assert command.id == expected


def test_near_miss_keeps_slot_words_as_heard():
    command, slots = MATCHER.match_close("lunch spotify")
    assert command.id == "launch_app" and slots == {"name": "spotify"}


@pytest.mark.parametrize(
    "heard",
    [
        "send the message",  # not "send message": would press Enter
        "please close the window",
        "paste this",
        "the weather is nice today",
        "taste",
    ],
)
def test_near_misses_do_not_invent_commands(heard):
    assert MATCHER.match_close(heard) is None


def test_near_wake_word():
    assert near_wake_word("Compiuter, scroll down", "computer") == "scroll down"
    assert near_wake_word("comput her scroll down", "computer") == "scroll down"
    assert near_wake_word("computadora abre spotify", "computer") is None
    assert near_wake_word("we compute it later", "computer") is None
    assert near_wake_word("hey compiuter next song", "hey computer") == "next song"


# ---------------------------------------------------------------------------
# Service: second listen, wake word rescue, log, hint
# ---------------------------------------------------------------------------


def _svc(redecoded=None, **cfg):
    config = VoiceCommandsConfig.from_dict({"enabled": True, **cfg})
    runner = RecordingRunner()
    log = CommandLog(None)
    svc = VoiceCommandService(
        config, runner=runner, engine_getter=lambda: None, history=log
    )
    calls: List[int] = []
    if redecoded is not None:

        def redecode():
            calls.append(1)
            return redecoded

        svc.set_redecoder(redecode)
    return svc, runner, log, calls


def test_second_listen_rescues_a_mishearing():
    svc, runner, log, calls = _svc(redecoded="Computer, next song.")
    assert svc.handle("Computadora, nex son.", typing_active=False) is False
    # No wake word and not near it: no second listen, nothing ran.
    assert calls == [] and runner.ran == []
    assert svc.handle("Computer, nex son.", typing_active=False) is True
    assert calls == [1]
    entry = log.recent(1)[0]
    assert entry.command == "next_track" and entry.reheard == "Computer, next song."


def test_exact_match_needs_no_second_listen():
    svc, runner, log, calls = _svc(redecoded="whatever")
    assert svc.handle("computer, next song", typing_active=False)
    assert calls == [] and log.recent(1)[0].command == "next_track"


def test_misspelled_wake_word_still_runs_the_command():
    svc, runner, log, calls = _svc()
    assert svc.handle("Compiuter, scroll down.", typing_active=False) is True
    assert log.recent(1)[0].command == "scroll_down"


def test_misspelled_wake_word_with_bad_command_listens_again():
    svc, runner, log, calls = _svc(redecoded="Computer, mute.")
    assert svc.handle("Compiuter, mud.", typing_active=False) is True
    assert calls == [1] and log.recent(1)[0].command == "mute"


def test_dictation_is_not_logged_or_relistened():
    svc, runner, log, calls = _svc(redecoded="Computer, mute.")
    assert svc.handle("I bought a new laptop today", typing_active=True) is False
    assert calls == [] and log.recent() == []


def test_unknown_commands_are_logged():
    svc, runner, log, _ = _svc()
    svc.handle("computer, fly to the moon", typing_active=False)
    entry = log.recent(1)[0]
    assert entry.command == "unknown" and not entry.ok
    assert entry.heard == "computer, fly to the moon"


def test_whisper_hint_only_for_commands():
    svc, *_ = _svc(wake_word="hey computer")
    assert svc.whisper_hint(commands_only=False) is None
    hint = svc.whisper_hint(commands_only=True)
    assert hint.startswith("Hey computer, scroll down")


def test_command_hint_stays_short():
    hint = command_hint("computer", [f"app{i}" for i in range(50)])
    assert len(hint) < 600 and "app11" in hint and "app12" not in hint


# ---------------------------------------------------------------------------
# Transcriber and engine
# ---------------------------------------------------------------------------


class _Seg:
    def __init__(self, text, no_speech=0.0, logprob=-0.1):
        self.text, self.no_speech_prob, self.avg_logprob = text, no_speech, logprob


class _Faster:
    __module__ = "faster_whisper.fake"

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls: List[dict] = []

    def transcribe(self, audio, **kw):
        self.calls.append(kw)
        return iter(self.responses.pop(0)), object()


_Faster.__module__ = "faster_whisper.fake"


def test_hint_is_passed_as_hotwords():
    model = _Faster([_Seg(" Computer, scroll down.")])
    t = WhisperTranscriber(model_loader=lambda _n: model)
    out = t.transcribe(np.zeros(16000, np.float32), "es", hint="Computer, scroll down")
    assert out == "Computer, scroll down."
    assert model.calls[0]["hotwords"] == "Computer, scroll down"
    assert model.calls[0]["condition_on_previous_text"] is False


def test_phantom_phrases_are_dropped_only_when_unsure():
    model = _Faster([_Seg(" Thank you.", no_speech=0.5)], [_Seg(" Thank you.")])
    t = WhisperTranscriber(model_loader=lambda _n: model)
    assert t.transcribe(np.zeros(16000, np.float32)) == ""
    assert t.transcribe(np.zeros(16000, np.float32)) == "Thank you."
    assert _is_phantom("Gracias.", 0.0, -0.9)
    assert not _is_phantom("Thank you for the help", 0.9, -2.0)


class _Transcriber:
    def __init__(self, *texts):
        self.texts = list(texts)
        self.calls: List[dict] = []

    def transcribe(self, audio, language="auto", **kw):
        self.calls.append({"language": language, **kw})
        return self.texts.pop(0)

    def is_loaded(self):
        return True


class _Audio:
    sample_rate = 16000
    chunk_seconds = 0.1


def _engine(transcriber, handler):
    return STTEngine(
        STTConfig(language="es"),
        audio_capture=_Audio(),
        transcriber=transcriber,
        command_handler=handler,
        speech_detection="energy",
    )


def test_engine_hints_commands_and_listens_again_in_english():
    transcriber = _Transcriber("Computer, eskip.", "Computer, skip.")
    seen = []

    def handler(text, typing):
        seen.append((text, engine.redecode()))
        return True

    engine = _engine(transcriber, handler)
    engine.set_hint_provider(lambda commands_only: "HINT" if commands_only else None)
    engine._process_chunk(np.full(8000, 0.3, np.float32), type_into_window=False)
    assert seen == [("Computer, eskip.", "Computer, skip.")]
    assert transcriber.calls[0] == {"language": "es", "hint": "HINT"}
    assert transcriber.calls[1] == {"language": "en", "hint": "HINT"}
    assert engine.redecode() is None  # only while a phrase is being handled


def test_engine_does_not_hint_dictation():
    transcriber = _Transcriber("hola")
    engine = _engine(transcriber, lambda text, typing: True)
    engine.set_hint_provider(lambda commands_only: "HINT" if commands_only else None)
    engine._process_chunk(np.full(8000, 0.3, np.float32), type_into_window=True)
    assert transcriber.calls == [{"language": "es"}]


# ---------------------------------------------------------------------------
# Silero speech detection
# ---------------------------------------------------------------------------


class _FakeVad:
    """Speech wherever the frame is loud, with Silero's frame size."""

    frame_samples = 512

    def __init__(self):
        self.resets = 0

    def is_speech(self, frame, in_speech):
        return float(np.abs(frame).mean()) > 0.1

    def reset(self):
        self.resets += 1


def test_segmenter_uses_the_speech_detector():
    vad = _FakeVad()
    seg = UtteranceSegmenter(16000, silence_threshold=10.0, vad=vad)
    speech = np.full(16000, 0.3, np.float32)  # "speech" despite a huge threshold
    out = []
    for chunk in np.split(np.concatenate([speech, np.zeros(16000, np.float32)]), 20):
        out.extend(seg.feed(chunk))
    assert len(out) == 1 and seg.detector == "silero"
    seg.reset()
    assert vad.resets == 1


def test_silero_tells_speech_from_noise():
    pytest.importorskip("onnxruntime")
    from saidcue.stt.vad import load_silero

    vad = load_silero(16000)
    if vad is None:
        pytest.skip("Silero model not available")
    rng = np.random.default_rng(0)
    noise = (0.05 * rng.standard_normal(16000)).astype(np.float32)
    probs = [vad.probability(noise[i : i + 512]) for i in range(0, 15872, 512)]
    assert max(probs) < 0.5  # loud hiss is not speech
    assert load_silero(44100) is None


# ---------------------------------------------------------------------------
# Evaluation harness
# ---------------------------------------------------------------------------


def test_judge_verdicts():
    s = Sample("a.wav", "computer, volume to fifty", "set_volume", {"level": "50"})
    from saidcue.voice_commands.parser import fill_slots

    cmd = next(c for c in COMMANDS if c.id == "set_volume")
    good = [fill_slots(a, {"level": "fifty"}) for a in cmd.actions]
    bad = [fill_slots(a, {"level": "fifteen"}) for a in cmd.actions]
    assert judge(s, "set_volume", good, COMMANDS) == "ok"
    assert judge(s, "set_volume", bad, COMMANDS) == "wrong_slot"
    assert judge(s, "mute", [], COMMANDS) == "wrong_command"
    assert judge(s, None, [], COMMANDS) == "missed"
    assert judge(s, "unknown", [], COMMANDS) == "not_understood"
    quiet = Sample("b.wav", "", "none")
    assert judge(quiet, None, [], COMMANDS) == "ok"
    assert judge(quiet, "mute", [], COMMANDS) == "false_trigger"
    assert canonical("Three Words") == "3 words"


def test_test_set_round_trip(tmp_path: Path):
    audio = np.sin(np.linspace(0, 100, 16000)).astype(np.float32) * 0.5
    write_wav(tmp_path / "a.wav", audio)
    append_sample(tmp_path, Sample("a.wav", "computer, mute", "mute"))
    [sample] = load_set(tmp_path)
    assert sample.expect == "mute"
    back = read_wav(tmp_path / "a.wav")
    assert back.shape == audio.shape and np.abs(back - audio).max() < 1e-3


def test_phrase_list_matches_the_catalog():
    """Every phrase in the accuracy set means what it says it means."""

    from saidcue.voice_commands.parser import split_wake_word

    path = Path(__file__).resolve().parents[1] / "tools" / "accuracy" / "phrases.json"
    for p in json.loads(path.read_text(encoding="utf-8")):
        rest = split_wake_word(p["say"], ["computer"])
        got = MATCHER.match(rest) if rest else None
        if p["expect"] == "none":
            assert got is None, p
            continue
        assert got is not None and got[0].id == p["expect"], p
        if p.get("slots"):
            assert canonical(got[1]) == canonical(p["slots"]), p


def test_broken_vad_filter_does_not_stop_transcription(monkeypatch):
    class Broken(_Faster):
        def transcribe(self, audio, **kw):
            self.calls.append(kw)
            if kw.get("vad_filter"):
                raise RuntimeError("silero_encoder_v5.onnx not found")
            return iter([_Seg(" hola")]), object()

    Broken.__module__ = "faster_whisper.fake"
    import saidcue.stt.transcriber as tr

    monkeypatch.setattr(tr, "_vad_files_missing", lambda: True)
    model = Broken()
    t = WhisperTranscriber(model_loader=lambda _n: model)
    assert t.transcribe(np.zeros(16000, np.float32)) == "hola"
    assert t.transcribe(np.zeros(16000, np.float32)) == "hola"
    assert [c["vad_filter"] for c in model.calls] == [True, False, False]


@pytest.mark.parametrize(
    "heard, expected, slots",
    [
        ("tap", "bare_key", {"key": "tab"}),
        ("dictate a notepad", "dictate_in", {"name": "notepad"}),
        ("volume 250", "volume_level", {"level": "250"}),
    ],
)
def test_mishearings_found_by_the_accuracy_set(heard, expected, slots):
    command, got = MATCHER.match(heard) or MATCHER.match_close(heard)
    assert command.id == expected and got == slots


def test_volume_to_heard_as_two():
    from saidcue.voice_commands.audio import parse_percent

    assert parse_percent("250") == 50 and parse_percent("2100") == 100
    assert parse_percent("300") is None
    assert MATCHER.match("volume loud") is None  # not a level: not this command


def test_a_short_word_swap_needs_an_exact_long_word():
    assert MATCHER.match_close("go a discord") is None


def test_other_errors_are_not_blamed_on_the_vad_filter(monkeypatch):
    class Cuda(_Faster):
        def transcribe(self, audio, **kw):
            raise RuntimeError("Library cublas64_12.dll is not found")

    Cuda.__module__ = "faster_whisper.fake"
    import saidcue.stt.transcriber as tr

    monkeypatch.setattr(tr, "_vad_files_missing", lambda: False)
    t = WhisperTranscriber(model_loader=lambda _n: Cuda())
    with pytest.raises(RuntimeError, match="cublas"):
        t.transcribe(np.zeros(16000, np.float32))


def test_loader_falls_back_to_cpu_when_cuda_cannot_run(monkeypatch):
    import sys
    import types

    import saidcue.stt.transcriber as tr

    made = []

    class FakeModel:
        def __init__(self, name, device, compute_type):
            self.device = device
            made.append((device, compute_type))

        def transcribe(self, audio, **kw):
            if self.device == "cuda":
                raise RuntimeError("Library cublas64_12.dll is not found")
            return iter([]), object()

    monkeypatch.setitem(
        sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=FakeModel)
    )
    monkeypatch.setitem(
        sys.modules,
        "ctranslate2",
        types.SimpleNamespace(get_cuda_device_count=lambda: 1),
    )
    monkeypatch.setattr(tr, "_ensure_cuda_dll_path", lambda: None)
    t = WhisperTranscriber(model_name="tiny")
    model = t._default_loader("tiny")
    assert made == [("cuda", "float16"), ("cpu", "int8")]
    assert model.device == "cpu"

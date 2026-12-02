"""Tests for the local voice: sentence splitting, the speaker, Kokoro setup."""

from __future__ import annotations

import hashlib
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from saidcue.tts import SentenceSplitter, Speaker, TTSError, clean_for_speech
from saidcue.tts import kokoro as kk

# ---------------------------------------------------------------------------
# Sentence splitting
# ---------------------------------------------------------------------------


def _stream(text: str, step: int = 3, **kw):
    splitter = SentenceSplitter(**kw)
    pieces = []
    for i in range(0, len(text), step):
        pieces += splitter.feed(text[i : i + step])
    return pieces + splitter.flush()


def test_splits_sentences_as_they_complete() -> None:
    splitter = SentenceSplitter(early_first_piece=False)
    assert splitter.feed("Hola. ") == ["Hola."]
    assert splitter.feed("¿Qué tal") == []
    assert splitter.feed("? Bien") == ["¿Qué tal?"]
    assert splitter.flush() == ["Bien"]


def test_streamed_reply_in_spanish() -> None:
    text = "Listo, ya abrí Spotify. ¿Quieres que baje el volumen? ¡Claro que sí!"
    assert _stream(text, early_first_piece=False) == [
        "Listo, ya abrí Spotify.",
        "¿Quieres que baje el volumen?",
        "¡Claro que sí!",
    ]


def test_first_piece_cut_early_at_a_comma() -> None:
    text = "Claro, puse una lista tranquila en Spotify, y bajé el volumen. Algo más."
    pieces = _stream(text)
    # "Claro," alone is too short (< 4 words) to be cut early.
    assert pieces[0] == "Claro, puse una lista tranquila en Spotify,"
    assert pieces[1:] == ["y bajé el volumen.", "Algo más."]


def test_only_the_first_piece_is_cut_early() -> None:
    text = "Primera frase completa aquí. Luego una larga, con comas, que no se corta."
    assert _stream(text)[1] == "Luego una larga, con comas, que no se corta."


def test_decimals_and_abbreviations_do_not_end_sentences() -> None:
    text = "El Sr. Pérez pagó 3.5 dólares, etc. y se fue. Mr. Smith too."
    assert _stream(text, early_first_piece=False) == [
        "El Sr. Pérez pagó 3.5 dólares, etc. y se fue.",
        "Mr. Smith too.",
    ]


def test_line_breaks_end_pieces() -> None:
    assert _stream("Primero esto\nLuego aquello", early_first_piece=False) == [
        "Primero esto",
        "Luego aquello",
    ]


def test_ellipsis_and_closing_quotes() -> None:
    text = 'Bueno… déjame ver. Dijo "ya voy." Y se fue.'
    assert _stream(text, early_first_piece=False) == [
        "Bueno…",
        "déjame ver.",
        'Dijo "ya voy."',
        "Y se fue.",
    ]


def test_very_long_sentence_is_cut() -> None:
    long = "palabra " * 60 + "fin."
    pieces = _stream(long, early_first_piece=False)
    assert len(pieces) >= 2
    assert all(len(p) <= 230 for p in pieces)


def test_markdown_is_not_spoken() -> None:
    text = "**Claro.** Aquí tienes:\n- `uno`\n- [dos](https://x.com) 🎉\n### Fin"
    assert _stream(text, early_first_piece=False) == [
        "Claro.",
        "Aquí tienes:",
        "uno",
        "dos",
        "Fin",
    ]


@pytest.mark.parametrize(
    "raw, spoken",
    [
        ("Ve a https://example.com/a?b=1 ahora", "Ve a ahora"),
        ("Usa ```python\nprint(1)\n``` así", "Usa así"),
        ("snake_case_name y 2*3", "snake_case_name y 23"),
        ("...", ""),
        ("  ", ""),
    ],
)
def test_clean_for_speech(raw: str, spoken: str) -> None:
    assert clean_for_speech(raw) == spoken


# ---------------------------------------------------------------------------
# Speaker
# ---------------------------------------------------------------------------


class FakeEngine:
    sample_rate = 100

    def __init__(self, delay: float = 0.0, fail_on: str = "") -> None:
        self.delay = delay
        self.fail_on = fail_on
        self.spoken = []
        self.started = threading.Event()

    def load(self) -> None:
        pass

    def synthesize(self, text: str, lang: str) -> np.ndarray:
        self.started.set()
        if self.delay:
            time.sleep(self.delay)
        if text == self.fail_on:
            raise TTSError("boom")
        self.spoken.append((text, lang))
        # 10 samples per character, value = 1-based piece number.
        return np.full(len(text) * 10, float(len(self.spoken)), dtype=np.float32)


class FakeStream:
    def __init__(self, sd, **kw) -> None:
        self.kw = kw
        self.callback = kw["callback"]
        self.started = self.closed = False
        sd.streams.append(self)

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


class FakeSD:
    def __init__(self, reject_rate: int = 0, device_rate: int = 200) -> None:
        self.streams = []
        self.reject_rate = reject_rate
        self.device_rate = device_rate

    def OutputStream(self, **kw):  # noqa: N802 - sounddevice's name
        if kw["samplerate"] == self.reject_rate:
            raise RuntimeError("Invalid sample rate")
        return FakeStream(self, **kw)

    def query_devices(self, device=None, kind=None):
        if kind:
            return {"default_samplerate": float(self.device_rate)}
        return [
            {"name": "Mic", "max_output_channels": 0},
            {"name": "Headphones", "max_output_channels": 2},
        ]


def _pull(stream: FakeStream, frames: int) -> np.ndarray:
    out = np.full((frames, 1), -9.0, dtype=np.float32)
    stream.callback(out, frames, None, None)
    return out.reshape(-1)


def _speaker(engine=None, sd=None):
    sd = sd or FakeSD()
    speaker = Speaker(engine or FakeEngine(), sounddevice_module=sd, device=3)
    speaker.start()
    return speaker, sd


def test_plays_queued_pieces_in_order_without_gaps() -> None:
    speaker, sd = _speaker()
    stream = sd.streams[0]
    assert (
        stream.started and stream.kw["samplerate"] == 100 and stream.kw["device"] == 3
    )

    speaker.say("ab", "es")  # 20 samples of 1.0
    speaker.say("cde", "en")  # 30 samples of 2.0
    assert speaker.is_speaking
    deadline = time.time() + 2
    while time.time() < deadline and len(speaker._audio) < 2:
        time.sleep(0.01)

    out = _pull(stream, 60)
    assert list(out[:20]) == [1.0] * 20
    assert list(out[20:50]) == [2.0] * 30
    assert list(out[50:]) == [0.0] * 10  # silence, not stale data
    assert speaker.wait_idle(1)
    assert not speaker.is_speaking
    speaker.close()
    assert stream.closed


def test_audio_spans_callback_blocks() -> None:
    speaker, sd = _speaker()
    speaker.say("abcd")  # 40 samples
    deadline = time.time() + 2
    while time.time() < deadline and not speaker._audio:
        time.sleep(0.01)
    first = _pull(sd.streams[0], 25)
    assert speaker.is_speaking
    second = _pull(sd.streams[0], 25)
    assert list(first) == [1.0] * 25
    assert list(second[:15]) == [1.0] * 15 and list(second[15:]) == [0.0] * 10
    assert not speaker.is_speaking
    speaker.close()


def test_stop_drops_queue_buffer_and_piece_in_synthesis() -> None:
    engine = FakeEngine(delay=0.2)
    speaker, sd = _speaker(engine)
    speaker.say("primera")
    speaker.say("segunda")
    assert engine.started.wait(1)
    speaker.stop()  # while "primera" is being synthesized

    assert not speaker.is_speaking
    time.sleep(0.5)
    assert list(_pull(sd.streams[0], 10)) == [0.0] * 10
    assert engine.spoken == [("primera", "es")]  # "segunda" was never synthesized
    assert not speaker._audio

    # The speaker still works after a stop.
    speaker.say("otra")
    assert speaker.is_speaking
    deadline = time.time() + 2
    while time.time() < deadline and not speaker._audio:
        time.sleep(0.01)
    assert _pull(sd.streams[0], 5)[0] != 0.0
    speaker.close()


def test_synthesis_error_is_skipped_and_reported() -> None:
    speaker, sd = _speaker(FakeEngine(fail_on="mala"))
    speaker.say("mala")
    speaker.say("buena")
    deadline = time.time() + 2
    while time.time() < deadline and not speaker._audio:
        time.sleep(0.01)
    assert _pull(sd.streams[0], 5)[0] == 1.0
    assert speaker.last_error == "boom"
    _pull(sd.streams[0], 100)
    assert speaker.wait_idle(1)
    speaker.close()


def test_blank_text_is_ignored() -> None:
    speaker, _ = _speaker()
    speaker.say("   ")
    assert not speaker.is_speaking
    speaker.close()


def test_say_starts_the_speaker_lazily() -> None:
    sd = FakeSD()
    speaker = Speaker(FakeEngine(), sounddevice_module=sd)
    assert not sd.streams
    speaker.say("hola")
    assert len(sd.streams) == 1
    speaker.close()


def test_device_that_rejects_the_rate_gets_resampled_audio() -> None:
    sd = FakeSD(reject_rate=100, device_rate=200)
    speaker, _ = _speaker(sd=sd)
    assert sd.streams[0].kw["samplerate"] == 200
    speaker.say("ab")  # 20 samples at 100 Hz -> 40 at 200 Hz
    deadline = time.time() + 2
    while time.time() < deadline and not speaker._audio:
        time.sleep(0.01)
    assert speaker._audio[0].size == 40
    speaker.close()


def test_output_devices_lists_only_outputs() -> None:
    from saidcue.tts import output_devices

    assert output_devices(FakeSD()) == ((1, "Headphones"),)


# ---------------------------------------------------------------------------
# Kokoro: download and loading (no real model)
# ---------------------------------------------------------------------------


def _fake_files(monkeypatch, contents):
    files = tuple(
        kk.ModelFile(name, hashlib.sha256(data).hexdigest(), len(data))
        for name, data in contents.items()
    )
    monkeypatch.setattr(kk, "FILES", files)
    monkeypatch.setattr(kk, "MODEL", files[0])
    monkeypatch.setattr(kk, "VOICES", files[1])
    return files


def test_download_verifies_and_skips_existing(tmp_path: Path, monkeypatch) -> None:
    data = {"model.onnx": b"m" * 1000, "voices.bin": b"v" * 300}
    _fake_files(monkeypatch, data)
    fetched = []

    def http_get(url):
        name = url.rsplit("/", 1)[1]
        fetched.append(name)
        blob = data[name]
        yield blob[:100]
        yield blob[100:]

    progress = []
    assert not kk.is_downloaded(tmp_path)
    kk.download(
        tmp_path, http_get=http_get, progress=lambda d, t: progress.append((d, t))
    )
    assert kk.is_downloaded(tmp_path)
    assert fetched == ["model.onnx", "voices.bin"]
    assert progress[-1] == (1300, 1300)
    assert not list(tmp_path.glob("*.part"))

    kk.download(tmp_path, http_get=http_get)
    assert fetched == ["model.onnx", "voices.bin"]  # nothing fetched again


def test_corrupted_download_is_removed(tmp_path: Path, monkeypatch) -> None:
    _fake_files(monkeypatch, {"model.onnx": b"m" * 10, "voices.bin": b"v" * 10})

    with pytest.raises(TTSError, match="checksum"):
        kk.download(tmp_path, http_get=lambda url: iter([b"x" * 10]))
    assert not list(tmp_path.iterdir())


def test_failed_download_leaves_no_partial_file(tmp_path: Path, monkeypatch) -> None:
    _fake_files(monkeypatch, {"model.onnx": b"m" * 10, "voices.bin": b"v" * 10})

    def broken(url):
        yield b"m" * 4
        raise OSError("connection reset")

    with pytest.raises(TTSError, match="connection reset"):
        kk.download(tmp_path, http_get=broken)
    assert not list(tmp_path.iterdir())


class FakeKokoro:
    def __init__(self) -> None:
        self.calls = []

    def create(self, text, voice, speed=1.0, lang="en-us"):
        self.calls.append((text, voice, speed, lang))
        return np.zeros(240, dtype=np.float64), 24000


def _ready_dir(tmp_path, monkeypatch):
    _fake_files(monkeypatch, {"model.onnx": b"m", "voices.bin": b"v"})
    (tmp_path / "model.onnx").write_bytes(b"m")
    (tmp_path / "voices.bin").write_bytes(b"v")
    return tmp_path


def test_engine_maps_languages_and_voices(tmp_path, monkeypatch) -> None:
    fake = FakeKokoro()
    made = []

    def factory(directory, threads):
        made.append((directory, threads))
        return fake

    engine = kk.KokoroEngine(
        voices={"es": "em_alex"},
        speed=1.1,
        threads=4,
        directory=_ready_dir(tmp_path, monkeypatch),
        kokoro_factory=factory,
    )
    audio = engine.synthesize("Hola", "es")
    engine.synthesize("Hi", "en")
    engine.synthesize("Bonjour", "fr")  # unknown -> English voice
    engine.synthesize("Qué tal", "es-MX")

    assert made == [(tmp_path, 4)]  # loaded once
    assert audio.dtype == np.float32
    assert fake.calls[0][:2] == ("Hola.", "em_alex")  # warm-up
    assert fake.calls[1:] == [
        ("Hola", "em_alex", 1.1, "es"),
        ("Hi", "af_heart", 1.1, "en-us"),
        ("Bonjour", "af_heart", 1.1, "en-us"),
        ("Qué tal", "em_alex", 1.1, "es"),
    ]
    assert engine.sample_rate == 24000


def test_engine_without_model_and_no_auto_download(tmp_path, monkeypatch) -> None:
    _fake_files(monkeypatch, {"model.onnx": b"m", "voices.bin": b"v"})
    engine = kk.KokoroEngine(directory=tmp_path, auto_download=False)
    with pytest.raises(TTSError, match="not downloaded"):
        engine.load()


def test_engine_wraps_load_and_synth_errors(tmp_path, monkeypatch) -> None:
    directory = _ready_dir(tmp_path, monkeypatch)

    def bad_factory(directory, threads):
        raise RuntimeError("espeak missing")

    with pytest.raises(TTSError, match="espeak missing"):
        kk.KokoroEngine(directory=directory, kokoro_factory=bad_factory).load()

    class Broken(FakeKokoro):
        def create(self, text, **kw):
            if text != "Hola.":
                raise ValueError("bad phoneme")
            return super().create(text, **kw)

    engine = kk.KokoroEngine(directory=directory, kokoro_factory=lambda d, t: Broken())
    with pytest.raises(TTSError, match="bad phoneme"):
        engine.synthesize("x", "es")


def test_default_threads_is_capped(monkeypatch) -> None:
    monkeypatch.setattr(kk.os, "cpu_count", lambda: 28)
    assert kk.default_threads() == 8
    monkeypatch.setattr(kk.os, "cpu_count", lambda: 4)
    assert kk.default_threads() == 2
    monkeypatch.setattr(kk.os, "cpu_count", lambda: None)
    assert kk.default_threads() == 1

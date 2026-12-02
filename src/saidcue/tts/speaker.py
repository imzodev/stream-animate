"""Play synthesized speech, sentence after sentence, and stop instantly.

:meth:`Speaker.say` queues a piece of text and returns at once. A worker
thread synthesizes queued pieces in order; their audio goes into a buffer
that the sound card's callback drains. Because the next sentence is
synthesized while the current one plays, there are no gaps between them.

:meth:`Speaker.stop` (the user started talking) drops the queue, the audio
already buffered and the sentence being synthesized, so the voice goes
quiet within one audio block (~20 ms).

One ``sounddevice.OutputStream`` stays open while the speaker runs. If the
device rejects the engine's sample rate, the stream opens at the device's
own rate and audio is resampled.
"""

from __future__ import annotations

import collections
import logging
import queue
import threading
from typing import Deque, Optional, Tuple

import numpy as np

from .engine import TTSEngine, TTSError

_LOGGER = logging.getLogger(__name__)

_STOP_WORKER = object()


class Speaker:
    """Speaks text through one output device. Thread-safe."""

    def __init__(
        self,
        engine: TTSEngine,
        *,
        device=None,
        sounddevice_module=None,
    ) -> None:
        self._engine = engine
        self._device = device
        self._sd = sounddevice_module
        self._texts: "queue.Queue" = queue.Queue()
        self._lock = threading.Lock()
        self._audio: Deque[np.ndarray] = collections.deque()
        self._offset = 0  # samples already played from self._audio[0]
        self._generation = 0
        self._live = 0  # pieces of the current generation not yet buffered
        self._idle = threading.Event()
        self._idle.set()
        self._stream = None
        self._worker: Optional[threading.Thread] = None
        self._out_rate = engine.sample_rate
        self.last_error: Optional[str] = None

    # -- lifecycle -----------------------------------------------------------

    def start(self) -> None:
        """Open the output device and start the synthesis worker."""

        if self._worker is not None:
            return
        self._open_stream()
        self._worker = threading.Thread(
            target=self._work, name="tts-synth", daemon=True
        )
        self._worker.start()

    def close(self) -> None:
        self.stop()
        if self._worker is not None:
            self._texts.put(_STOP_WORKER)
            self._worker.join(timeout=5)
            self._worker = None
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:  # pragma: no cover - device already gone
                _LOGGER.debug("Closing the output stream failed", exc_info=True)
            self._stream = None

    # -- speaking ----------------------------------------------------------------

    def say(self, text: str, lang: str = "es") -> None:
        """Queue ``text`` to be spoken after what is already queued."""

        text = text.strip()
        if not text:
            return
        if self._worker is None:
            self.start()
        with self._lock:
            self._live += 1
            self._idle.clear()
            generation = self._generation
        self._texts.put((generation, text, lang))

    def stop(self) -> None:
        """Go quiet now: drop queued, synthesizing and buffered speech."""

        with self._lock:
            # Queued pieces of the old generation are skipped by the worker;
            # the one being synthesized now is thrown away when it's done.
            self._generation += 1
            self._live = 0
            self._audio.clear()
            self._offset = 0
            self._update_idle()

    @property
    def is_speaking(self) -> bool:
        """True while anything is queued, synthesizing or playing."""

        return not self._idle.is_set()

    def wait_idle(self, timeout: Optional[float] = None) -> bool:
        """Block until everything queued has been played (or stopped)."""

        return self._idle.wait(timeout)

    # -- worker ------------------------------------------------------------------

    def _work(self) -> None:
        while True:
            item = self._texts.get()
            if item is _STOP_WORKER:
                return
            generation, text, lang = item
            audio = None
            if generation == self._generation:
                try:
                    audio = self._engine.synthesize(text, lang)
                except TTSError as exc:
                    self.last_error = str(exc)
                    _LOGGER.error("Speech synthesis failed: %s", exc)
                except Exception as exc:  # noqa: BLE001 - never kill the worker
                    self.last_error = str(exc)
                    _LOGGER.exception("Speech synthesis crashed")
            if audio is not None and audio.size:
                audio = self._resample(audio)
            with self._lock:
                if generation == self._generation:
                    self._live -= 1
                    if audio is not None and audio.size:
                        self._audio.append(audio)
                self._update_idle()

    def _update_idle(self) -> None:
        # Caller holds the lock.
        if self._live <= 0 and not self._audio:
            self._idle.set()
        else:
            self._idle.clear()

    # -- audio device --------------------------------------------------------------

    def _callback(self, outdata, frames, _time, status) -> None:
        if status:
            _LOGGER.debug("Output stream status: %s", status)
        out = outdata.reshape(-1) if outdata.ndim > 1 else outdata
        filled = 0
        with self._lock:
            while filled < frames and self._audio:
                head = self._audio[0]
                take = min(frames - filled, head.size - self._offset)
                out[filled : filled + take] = head[self._offset : self._offset + take]
                filled += take
                self._offset += take
                if self._offset >= head.size:
                    self._audio.popleft()
                    self._offset = 0
            if filled and not self._audio:
                self._update_idle()
        if filled < frames:
            out[filled:] = 0.0

    def _open_stream(self) -> None:
        sd = self._sd
        if sd is None:
            import sounddevice as sd  # type: ignore[import-not-found]

            self._sd = sd
        rate = self._engine.sample_rate
        try:
            self._stream = self._make_stream(rate)
        except Exception as exc:  # noqa: BLE001 - device rejected the rate
            info = sd.query_devices(self._device, "output")
            rate = int(info["default_samplerate"])
            _LOGGER.info(
                "Output device rejected %d Hz (%s); using %d Hz",
                self._engine.sample_rate,
                exc,
                rate,
            )
            self._stream = self._make_stream(rate)
        self._out_rate = rate
        self._stream.start()

    def _make_stream(self, rate: int):
        return self._sd.OutputStream(
            samplerate=rate,
            channels=1,
            dtype="float32",
            device=self._device,
            callback=self._callback,
            latency="low",
        )

    def _resample(self, audio: np.ndarray) -> np.ndarray:
        audio = np.asarray(audio, dtype=np.float32).reshape(-1)
        src = self._engine.sample_rate
        if self._out_rate == src:
            return audio
        n = int(round(audio.size * self._out_rate / src))
        positions = np.linspace(0, audio.size - 1, num=max(n, 1))
        return np.interp(positions, np.arange(audio.size), audio).astype(np.float32)


def output_devices(sounddevice_module=None) -> Tuple[Tuple[int, str], ...]:
    """``(index, name)`` of every device that can play sound."""

    sd = sounddevice_module
    if sd is None:
        import sounddevice as sd  # type: ignore[import-not-found]
    devices = sd.query_devices()
    return tuple(
        (i, d["name"])
        for i, d in enumerate(devices)
        if d.get("max_output_channels", 0) > 0
    )


__all__ = ["Speaker", "output_devices"]

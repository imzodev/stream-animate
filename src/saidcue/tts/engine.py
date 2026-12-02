"""The interface every text-to-speech engine implements.

An engine turns one piece of text (a sentence, usually) into mono float32
audio. :class:`~saidcue.tts.speaker.Speaker` decides what to say when and
plays it; the engine only synthesizes. Keeping this small lets a GPU engine
(Qwen3-TTS, Chatterbox) be added later beside Kokoro without touching the
conversation code.
"""

from __future__ import annotations

from typing import Protocol

import numpy as np


class TTSError(RuntimeError):
    """The engine could not load or could not synthesize."""


class TTSEngine(Protocol):
    """Synthesizes speech. Implementations must be safe to call from one
    worker thread at a time (the speaker never calls them concurrently)."""

    @property
    def sample_rate(self) -> int:
        """Samples per second of the audio :meth:`synthesize` returns."""

    def load(self) -> None:
        """Load models now (otherwise the first :meth:`synthesize` does).
        Raises :class:`TTSError`."""

    def synthesize(self, text: str, lang: str) -> np.ndarray:
        """Mono float32 audio in [-1, 1] for ``text``.

        ``lang`` is a short code such as ``"es"`` or ``"en"``; engines map
        it to their own voices. Raises :class:`TTSError`.
        """


__all__ = ["TTSEngine", "TTSError"]

"""Tell speech from noise with Silero VAD, one 32 ms frame at a time.

The segmenter used to decide "speech or silence" by loudness alone, so a
fan, a keyboard or music counted as talking (utterances ran together and
never ended) and a soft voice counted as silence (commands were cut off).
Silero is a small neural network trained for exactly this. faster-whisper
already ships it (and onnxruntime), so it adds no download.

:class:`SileroStream` keeps the model's memory between frames, which is
what makes it usable live: faster-whisper's own helper only works on a
whole recording.
"""

from __future__ import annotations

import logging
from typing import Optional

import numpy as np

_LOGGER = logging.getLogger(__name__)

FRAME = 512  # samples per frame at 16 kHz (32 ms); fixed by the model
_CONTEXT = 64


class SileroStream:
    """Speech probability for consecutive 512-sample frames of 16 kHz audio.

    ``is_speech`` adds hysteresis: speech starts above ``start`` and only
    ends below ``keep``, so a word's soft ending doesn't end the utterance.
    """

    frame_samples = FRAME

    def __init__(self, model=None, *, start: float = 0.5, keep: float = 0.35) -> None:
        if model is None:
            from faster_whisper.vad import get_vad_model

            model = get_vad_model()
        self._encoder = model.encoder_session
        self._decoder = model.decoder_session
        self._start = start
        self._keep = keep
        self.reset()

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros(_CONTEXT, dtype=np.float32)

    def probability(self, frame: np.ndarray) -> float:
        frame = np.asarray(frame, dtype=np.float32).reshape(-1)
        if frame.size != FRAME:
            raise ValueError(f"Silero needs {FRAME}-sample frames, got {frame.size}")
        x = np.concatenate([self._context, frame])[None, :]
        enc = self._encoder.run(None, {"input": x})[0]
        out, self._state = self._decoder.run(
            None, {"input": enc.reshape(1, -1), "state": self._state}
        )
        self._context = frame[-_CONTEXT:].copy()
        return float(np.asarray(out).reshape(-1)[0])

    def is_speech(self, frame: np.ndarray, in_speech: bool) -> bool:
        return self.probability(frame) >= (self._keep if in_speech else self._start)


def load_silero(sample_rate: int) -> Optional[SileroStream]:
    """A :class:`SileroStream`, or ``None`` if it can't run here.

    Silero only understands 16 kHz audio (the app's default). If the model
    or onnxruntime is missing, the caller falls back to loudness.
    """

    if sample_rate != 16000:
        _LOGGER.info("Speech detection: loudness (Silero needs 16 kHz audio)")
        return None
    try:
        return SileroStream()
    except Exception as exc:  # noqa: BLE001 - optional component
        _LOGGER.warning("Silero VAD unavailable, using loudness: %s", exc)
        return None

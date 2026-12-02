"""Local text-to-speech for the voice assistant.

* :class:`~saidcue.tts.engine.TTSEngine` — what an engine must do.
* :class:`~saidcue.tts.kokoro.KokoroEngine` — Kokoro-82M on the CPU (default).
* :class:`~saidcue.tts.speaker.Speaker` — queue, play, and stop instantly.
* :class:`~saidcue.tts.sentences.SentenceSplitter` — streamed text to
  speakable pieces; :func:`~saidcue.tts.sentences.clean_for_speech`.

Heavy imports (onnxruntime, kokoro-onnx, sounddevice) happen only when a
voice is actually loaded or played.
"""

from .engine import TTSEngine, TTSError
from .kokoro import KokoroEngine
from .sentences import SentenceSplitter, clean_for_speech
from .speaker import Speaker, output_devices

__all__ = [
    "KokoroEngine",
    "SentenceSplitter",
    "Speaker",
    "TTSEngine",
    "TTSError",
    "clean_for_speech",
    "output_devices",
]

"""Whisper transcription wrapper.

Lazy-loads the model on first use, then exposes a synchronous ``transcribe``
method. Tests can inject a fake ``model_loader`` callable.

Backends
--------
By default this prefers `faster-whisper <https://github.com/SYSTRAN/faster-whisper>`_
(CTranslate2), which is several times faster than ``openai-whisper`` on both
CPU (int8) and GPU (float16) and ships a built-in voice-activity-detection
(VAD) filter that trims silence before inference. If ``faster-whisper`` is not
installed — or fails to initialize (e.g. missing CUDA/cuDNN runtime) — the
loader transparently falls back to ``openai-whisper``.

The active backend is detected from the loaded model object's module, so an
injected ``model_loader`` (used by tests) keeps the original ``openai-whisper``
dict-shaped contract without any special-casing.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
from typing import Callable, Optional

import numpy as np

_LOGGER = logging.getLogger(__name__)

_FASTER = "faster"
_OPENAI = "openai"

# What Whisper "hears" in breaths, clicks and room noise: phrases from
# the subtitled videos it was trained on. Dropped when the model wasn't
# sure there was speech at all (see ``_is_phantom``).
PHANTOM_PHRASES = frozenset(
    {
        "you",
        "thank you",
        "thank you very much",
        "thanks for watching",
        "thank you for watching",
        "thanks for watching and see you next time",
        "please subscribe",
        "bye",
        "bye bye",
        "so",
        "okay",
        "oh",
        "hmm",
        "gracias",
        "muchas gracias",
        "gracias por ver",
        "gracias por ver el video",
        "subtitulos realizados por la comunidad de amara org",
        "subtitulos por la comunidad de amara org",
        "amara org",
        "suscribete",
        "adios",
    }
)


def _norm(text: str) -> str:
    import unicodedata

    decomposed = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join("".join(c if c.isalnum() else " " for c in plain).split())


def _gpu_works(model) -> bool:
    """Run one second of silence through ``model``: does CUDA really work?"""

    try:
        segments, _info = model.transcribe(
            np.zeros(16000, dtype=np.float32), language="en", vad_filter=False
        )
        list(segments)
        return True
    except Exception as exc:  # noqa: BLE001 - any failure means "use the CPU"
        _LOGGER.warning("GPU check failed: %s", exc)
        return False


def _vad_files_missing() -> bool:
    """Are faster-whisper's Silero VAD model files absent from this install?"""

    try:
        from faster_whisper.utils import get_assets_path
    except Exception:  # noqa: BLE001
        return False
    folder = get_assets_path()
    return not all(
        os.path.isfile(os.path.join(folder, f))
        for f in ("silero_encoder_v5.onnx", "silero_decoder_v5.onnx")
    )


def _is_phantom(text: str, no_speech: float, logprob: float) -> bool:
    """A stock phrase Whisper wasn't confident about: probably not speech."""

    if _norm(text) not in PHANTOM_PHRASES:
        return False
    return no_speech > 0.15 or logprob < -0.5


def _ensure_cuda_dll_path() -> None:
    """Make the pip-installed NVIDIA CUDA DLLs loadable on Windows.

    The ``nvidia-*-cu12`` wheels drop ``cublas64_12.dll`` / ``cudnn64_9.dll``
    under ``site-packages/nvidia/*/bin``. Windows does **not** search those
    directories by default, so CTranslate2 fails with "Library cublas64_12.dll
    is not found" even though the file is installed. ``os.add_dll_directory``
    registers them with the loader. No-op on non-Windows (Linux/macOS resolve
    these via RPATH / ``LD_LIBRARY_PATH``) and harmless if the dirs are absent.
    """

    if sys.platform != "win32":
        return
    try:
        import importlib.util

        spec = importlib.util.find_spec("nvidia")
        roots = list(spec.submodule_search_locations) if spec is not None else []
    except Exception as exc:  # noqa: BLE001 - best effort
        _LOGGER.debug("Could not locate the 'nvidia' package for CUDA DLLs: %s", exc)
        return

    import glob

    for nvidia_root in roots:
        for bin_dir in glob.glob(os.path.join(nvidia_root, "*", "bin")):
            if not os.path.isdir(bin_dir):
                continue
            # add_dll_directory helps DLLs that Python itself loads, but
            # CTranslate2 loads cublas/cudnn by *name* from its own C++ code,
            # which uses the standard Windows search order — that consults
            # PATH, not the add_dll_directory list. Do both so the libraries
            # are found regardless of which loader path is taken.
            try:
                os.add_dll_directory(bin_dir)
            except OSError as exc:
                _LOGGER.debug("Could not add DLL directory %s: %s", bin_dir, exc)
            if bin_dir not in os.environ.get("PATH", "").split(os.pathsep):
                os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")
            _LOGGER.debug("Registered CUDA DLL directory: %s", bin_dir)


class WhisperTranscriber:
    """Lazy-loading wrapper around a Whisper backend.

    The public surface is backend-agnostic: ``transcribe(audio, language)``
    returns a plain string regardless of whether faster-whisper or
    openai-whisper is in use.
    """

    def __init__(
        self,
        model_name: str = "turbo",
        *,
        model_loader: Optional[Callable[[str], object]] = None,
        device: str = "auto",
        compute_type: str = "auto",
        vad_filter: bool = True,
    ) -> None:
        self._model_name = model_name
        self._model_loader = model_loader
        self._device = device
        self._compute_type = compute_type
        self._vad_filter = vad_filter
        self._model = None
        self._backend: Optional[str] = None
        self._lock = threading.Lock()

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def backend(self) -> Optional[str]:
        """The active backend tag (``"faster"`` / ``"openai"``) once loaded."""

        return self._backend

    def load(self) -> None:
        """Load the model if it isn't already in memory."""

        with self._lock:
            if self._model is not None:
                return
            loader = self._model_loader or self._default_loader
            _LOGGER.info(
                "Loading Whisper model '%s' (first use may download weights)…",
                self._model_name,
            )
            self._model = loader(self._model_name)
            self._backend = self._detect_backend(self._model)
            _LOGGER.info(
                "Whisper model '%s' loaded (backend=%s)",
                self._model_name,
                self._backend,
            )

    def _default_loader(self, name: str) -> object:
        """Load faster-whisper when available, else fall back to openai-whisper."""

        try:
            _ensure_cuda_dll_path()
            from faster_whisper import WhisperModel  # type: ignore[import-not-found]

            device, compute_type = self._resolve_device_compute()
            _LOGGER.info(
                "Initializing faster-whisper model %r (device=%s, compute_type=%s)",
                name,
                device,
                compute_type,
            )
            model = WhisperModel(name, device=device, compute_type=compute_type)
            if device != "cuda" or _gpu_works(model):
                return model
            # A GPU is present but CUDA can't run (e.g. cuBLAS/cuDNN DLLs
            # missing from the install): it only fails on the first real
            # transcription, so test now and use the CPU instead.
            del model
            self._device = "cpu"
            device, compute_type = self._resolve_device_compute()
            _LOGGER.warning(
                "GPU transcription failed; using the CPU (compute_type=%s)",
                compute_type,
            )
            return WhisperModel(name, device=device, compute_type=compute_type)
        except Exception as exc:  # noqa: BLE001 - fall back on any init failure
            _LOGGER.warning(
                "faster-whisper unavailable (%s); falling back to openai-whisper. "
                "Install faster-whisper (and CUDA/cuDNN for GPU) for lower latency.",
                exc,
            )
            import whisper  # type: ignore[import-not-found]

            return whisper.load_model(name)

    def _resolve_device_compute(self) -> tuple[str, str]:
        """Pick a CTranslate2 device + compute_type.

        ``device="auto"`` selects CUDA when CTranslate2 reports a GPU, else
        CPU. ``compute_type="auto"`` then maps to ``float16`` on GPU and
        ``int8`` on CPU — the fast defaults for each. Explicit values passed
        to the constructor are honored verbatim.
        """

        device = self._device
        if device == "auto":
            device = "cpu"
            try:
                import ctranslate2  # type: ignore[import-not-found]

                if ctranslate2.get_cuda_device_count() > 0:
                    device = "cuda"
            except Exception as exc:  # noqa: BLE001 - default to CPU on probe failure
                _LOGGER.debug("CUDA probe failed (%s); using CPU", exc)

        compute_type = self._compute_type
        if compute_type == "auto":
            compute_type = "float16" if device == "cuda" else "int8"
        return device, compute_type

    @staticmethod
    def _detect_backend(model: object) -> str:
        """Classify the loaded model as the faster-whisper or openai backend."""

        module = (type(model).__module__ or "").lower()
        if module.startswith("faster_whisper"):
            return _FASTER
        return _OPENAI

    def transcribe(
        self,
        audio: np.ndarray,
        language: str = "auto",
        *,
        hint: Optional[str] = None,
    ) -> str:
        """Transcribe a single audio chunk. Loads the model lazily.

        ``hint`` is text the model treats as what was said just before
        (faster-whisper ``hotwords``, openai-whisper ``initial_prompt``).
        It steers spelling towards the words in it, e.g. the voice
        commands, without forcing them.
        """

        self.load()
        if self._backend == _FASTER:
            return self._transcribe_faster(audio, language, hint)
        return self._transcribe_openai(audio, language, hint)

    def _transcribe_faster(
        self, audio: np.ndarray, language: str, hint: Optional[str] = None
    ) -> str:
        """faster-whisper path: iterate the segment generator into text."""

        kwargs: dict = {
            "vad_filter": self._vad_filter,
            # Each utterance is independent; carrying text across 30 s
            # windows only feeds repetition loops.
            "condition_on_previous_text": False,
        }
        if language and language != "auto":
            kwargs["language"] = language
        if hint:
            kwargs["hotwords"] = hint
        with self._lock:
            try:
                segments, _info = self._model.transcribe(audio, **kwargs)  # type: ignore[union-attr]
            except TypeError:
                # Older faster-whisper: retry with only the basics.
                kwargs = {k: v for k, v in kwargs.items() if k == "language"}
                segments, _info = self._model.transcribe(audio, **kwargs)  # type: ignore[union-attr]
            except Exception as exc:  # noqa: BLE001
                if not kwargs.get("vad_filter") or not _vad_files_missing():
                    raise
                # The VAD filter needs model files that a broken install may
                # lack. Transcribing without it beats not transcribing.
                _LOGGER.warning("Whisper VAD filter failed, turning it off: %s", exc)
                self._vad_filter = False
                kwargs["vad_filter"] = False
                segments, _info = self._model.transcribe(audio, **kwargs)  # type: ignore[union-attr]
            # The segment generator is lazy; materialize it inside the lock
            # so the (single, shared) model isn't re-entered concurrently.
            segments = list(segments)
        text = "".join(segment.text for segment in segments).strip()
        if segments and text:
            no_speech = max(getattr(s, "no_speech_prob", 0.0) for s in segments)
            logprob = min(getattr(s, "avg_logprob", 0.0) for s in segments)
            if _is_phantom(text, no_speech, logprob):
                _LOGGER.info(
                    "Dropped %r: no speech likely (no_speech=%.2f, logprob=%.2f)",
                    text,
                    no_speech,
                    logprob,
                )
                return ""
        return text

    def _transcribe_openai(
        self, audio: np.ndarray, language: str, hint: Optional[str] = None
    ) -> str:
        """openai-whisper path: a single dict/object result."""

        kwargs: dict = {}
        if language and language != "auto":
            kwargs["language"] = language
        if hint:
            kwargs["initial_prompt"] = hint
        with self._lock:
            result = self._model.transcribe(audio, **kwargs)  # type: ignore[union-attr]
        if isinstance(result, dict):
            return str(result.get("text", "")).strip()
        # Some implementations return an object exposing ``.text``.
        return str(getattr(result, "text", "")).strip()

    def is_loaded(self) -> bool:
        return self._model is not None

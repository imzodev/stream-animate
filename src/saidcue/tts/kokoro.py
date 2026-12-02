"""Kokoro-82M on the CPU (onnxruntime): the default local voice.

Measured on an i7-14700K (2026-12-02): the int8 model with **8 threads**
speaks a short sentence in ~450 ms and runs ~3.7x faster than real time.
Using every logical core is twice as slow (work spills onto the efficiency
cores), and the fp32 model is no faster, so int8 + a capped thread count
is the default. DirectML (GPU) fails on one of the model's layers.

The model (~92 MB) and the voice pack (~28 MB) are downloaded on first use
from the kokoro-onnx releases and checked against pinned SHA-256 sums.
Text is turned into phonemes by espeak-ng (bundled by ``espeakng-loader``).
"""

from __future__ import annotations

import hashlib
import logging
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Mapping, Optional

import numpy as np

from .engine import TTSError

_LOGGER = logging.getLogger(__name__)

_RELEASE = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
)


@dataclass(frozen=True)
class ModelFile:
    name: str
    sha256: str
    size: int

    @property
    def url(self) -> str:
        return f"{_RELEASE}/{self.name}"


MODEL = ModelFile(
    "kokoro-v1.0.int8.onnx",
    "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb",
    92_361_271,
)
VOICES = ModelFile(
    "voices-v1.0.bin",
    "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
    28_214_398,
)
FILES = (MODEL, VOICES)

SAMPLE_RATE = 24_000

# Our short language code -> (kokoro/espeak language, default voice).
LANGUAGES: Dict[str, tuple] = {
    "es": ("es", "ef_dora"),
    "en": ("en-us", "af_heart"),
}
VOICE_CHOICES: Dict[str, tuple] = {
    "es": ("ef_dora", "em_alex", "em_santa"),
    "en": ("af_heart", "af_bella", "af_nicole", "am_michael", "am_fenrir", "bm_george"),
}


def default_threads() -> int:
    """Half the logical cores, at most 8 (the measured sweet spot)."""

    return max(1, min(8, (os.cpu_count() or 2) // 2))


def models_dir() -> Path:
    """Where downloaded voice models live (a cache, not roaming data)."""

    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "Saidcue" / "models" / "kokoro"
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "saidcue" / "models" / "kokoro"


def is_downloaded(directory: Optional[Path] = None) -> bool:
    directory = directory or models_dir()
    return all(
        (directory / f.name).is_file() and (directory / f.name).stat().st_size == f.size
        for f in FILES
    )


Progress = Callable[[int, int], None]


def download(
    directory: Optional[Path] = None,
    *,
    progress: Optional[Progress] = None,
    http_get=None,
) -> Path:
    """Download any missing model file, verify it, and return the folder.

    ``progress(done_bytes, total_bytes)`` is called as data arrives.
    A file is written to ``<name>.part`` and renamed only after its
    checksum matches, so an interrupted download never looks complete.
    """

    directory = directory or models_dir()
    directory.mkdir(parents=True, exist_ok=True)
    total = sum(f.size for f in FILES)
    done = sum(
        f.size
        for f in FILES
        if (directory / f.name).is_file()
        and (directory / f.name).stat().st_size == f.size
    )
    for f in FILES:
        target = directory / f.name
        if target.is_file() and target.stat().st_size == f.size:
            continue
        _LOGGER.info("Downloading voice model %s (%d MB)", f.name, f.size // 1_000_000)
        part = target.with_name(target.name + ".part")
        digest = hashlib.sha256()
        try:
            with open(part, "wb") as out:
                for chunk in (http_get or _http_chunks)(f.url):
                    out.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)
        except Exception as exc:
            part.unlink(missing_ok=True)
            raise TTSError(f"Could not download {f.name}: {exc}") from exc
        if digest.hexdigest() != f.sha256:
            part.unlink(missing_ok=True)
            raise TTSError(f"{f.name} is corrupted (checksum mismatch); try again.")
        os.replace(part, target)
    return directory


def _http_chunks(url: str):
    import httpx

    with httpx.stream("GET", url, follow_redirects=True, timeout=60) as response:
        response.raise_for_status()
        yield from response.iter_bytes(1 << 16)


class KokoroEngine:
    """:class:`~saidcue.tts.engine.TTSEngine` backed by kokoro-onnx."""

    def __init__(
        self,
        *,
        voices: Optional[Mapping[str, str]] = None,
        speed: float = 1.0,
        threads: Optional[int] = None,
        directory: Optional[Path] = None,
        auto_download: bool = True,
        kokoro_factory=None,
    ) -> None:
        self._voices = {lang: voice for lang, (_, voice) in LANGUAGES.items()}
        self._voices.update(voices or {})
        self._speed = speed
        self._threads = threads or default_threads()
        self._directory = directory
        self._auto_download = auto_download
        self._factory = kokoro_factory or _make_kokoro
        self._kokoro = None
        self._lock = threading.Lock()

    @property
    def sample_rate(self) -> int:
        return SAMPLE_RATE

    def load(self) -> None:
        with self._lock:
            if self._kokoro is not None:
                return
            directory = self._directory or models_dir()
            if not is_downloaded(directory):
                if not self._auto_download:
                    raise TTSError("The voice model is not downloaded yet.")
                download(directory)
            try:
                kokoro = self._factory(directory, self._threads)
                # The first run is ~3x slower (onnxruntime warms up); do it
                # now so the first real sentence isn't the slow one.
                kokoro.create("Hola.", voice=self._voices["es"], lang="es")
            except Exception as exc:  # noqa: BLE001 - onnxruntime/espeak errors
                raise TTSError(f"Could not load the voice model: {exc}") from exc
            self._kokoro = kokoro
            _LOGGER.info("Kokoro voice loaded (%d threads)", self._threads)

    def synthesize(self, text: str, lang: str) -> np.ndarray:
        self.load()
        short = (lang or "es").split("-")[0].lower()
        kokoro_lang, default_voice = LANGUAGES.get(short, LANGUAGES["en"])
        voice = self._voices.get(short, default_voice)
        try:
            samples, _rate = self._kokoro.create(
                text, voice=voice, speed=self._speed, lang=kokoro_lang
            )
        except Exception as exc:  # noqa: BLE001
            raise TTSError(f"Could not speak {text[:40]!r}: {exc}") from exc
        return np.asarray(samples, dtype=np.float32).reshape(-1)


def _make_kokoro(directory: Path, threads: int):
    import onnxruntime as ort
    from kokoro_onnx import Kokoro

    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    session = ort.InferenceSession(
        str(directory / MODEL.name), options, providers=["CPUExecutionProvider"]
    )
    return Kokoro.from_session(session, str(directory / VOICES.name))


__all__ = [
    "FILES",
    "KokoroEngine",
    "LANGUAGES",
    "SAMPLE_RATE",
    "VOICE_CHOICES",
    "default_threads",
    "download",
    "is_downloaded",
    "models_dir",
]

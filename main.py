"""Command-line entry point for Saidcue."""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import warnings
from pathlib import Path
from typing import Optional
import os

ROOT_DIR = Path(__file__).resolve().parent
SRC_DIR = ROOT_DIR / "src"

if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

# Default to disabling XCB GLX integration to avoid GLX requirements for video rendering
os.environ.setdefault("QT_XCB_GL_INTEGRATION", "none")

# pygame 2.6.x imports the deprecated ``pkg_resources`` API at import
# time, which emits a ``UserWarning`` on every Python launch starting
# with setuptools 81. We don't use that API path — silence the noise
# before any third-party imports happen below.
warnings.filterwarnings(
    "ignore",
    message=r"pkg_resources is deprecated as an API.*",
    category=UserWarning,
)


def _load_dotenv(path: Path) -> None:
    """Tiny .env loader: KEY=VALUE per line, no quoting/escape support.

    Loads into ``os.environ`` only when the variable is not already
    set, so an explicit shell export always wins. Lines starting with
    ``#`` and blank lines are ignored.
    """

    if not path.is_file():
        return
    pattern = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = pattern.match(line)
        if match is None:
            continue
        key, value = match.group(1), match.group(2).strip()
        # Strip surrounding single or double quotes if present.
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        os.environ.setdefault(key, value)


# Auto-load a .env file from the project root (git-ignored). The
# .env.example file in the repo shows the format.
_load_dotenv(ROOT_DIR / ".env")

from saidcue import application, model_downloader, registry  # noqa: E402

_LOGGER = logging.getLogger(__name__)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--log-level",
        default="INFO",
        help="Python logging level (default: INFO)",
    )
    parser.add_argument(
        "--config",
        action="store_true",
        help="Launch the desktop configurator UI instead of the runtime listener",
    )
    parser.add_argument(
        "--stt-status",
        action="store_true",
        help="Print the current STT configuration and exit (no GUI, no listener)",
    )
    parser.add_argument(
        "--preload-stt",
        action="store_true",
        help=(
            "Download the Whisper model used by the STT config and exit. "
            "Use --model NAME to download a specific model without "
            "reading the config."
        ),
    )
    parser.add_argument(
        "--transcribe",
        metavar="WAV",
        default=None,
        help=(
            "Transcribe a 16 kHz WAV file with the configured model, print "
            "the text and the voice command it would run, and exit. Checks "
            "that a build can actually hear."
        ),
    )
    parser.add_argument(
        "--model",
        default=None,
        help=(
            "Whisper model name to use with --preload-stt "
            "(e.g. tiny, base, small, medium, large, turbo). "
            "Defaults to the model declared in the STT config."
        ),
    )
    return parser.parse_args()


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def ensure_assets_exist() -> None:
    for shortcut in registry.iter_shortcuts():
        if shortcut.sound_path and not Path(shortcut.sound_path).is_file():
            _LOGGER.warning("Sound asset missing: %s", shortcut.sound_path)
        if shortcut.overlay and not Path(shortcut.overlay.file).is_file():
            _LOGGER.warning("Overlay asset missing: %s", shortcut.overlay.file)


def _format_cache_status(model_name: str) -> str:
    """Return a human-readable cache status for a model name."""

    if model_name not in model_downloader.available_models():
        return f"unknown model: {model_name!r}"
    if model_downloader.is_model_cached(model_name):
        path = model_downloader.model_path(model_name)
        size = model_downloader.cache_size_bytes(path)
        return f"cached at {path} ({_human_bytes(size)})"
    return "not cached"


def _human_bytes(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024 or unit == "GiB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GiB"


def print_stt_status() -> None:
    """Print the parsed STT configuration and exit."""

    stt_config = registry.get_stt_config()
    payload = {
        "config_file": str(ROOT_DIR / "config" / "shortcuts.json"),
        "stt_config": stt_config.__dict__ if stt_config is not None else None,
    }
    if stt_config is None:
        print("STT: no 'stt' block found in config/shortcuts.json")
    else:
        cache_status = _format_cache_status(stt_config.model)
        print(
            f"STT: enabled={stt_config.enabled} "
            f"always_on={stt_config.always_on} "
            f"hotkey={stt_config.hotkey!r} "
            f"model={stt_config.model!r} "
            f"language={stt_config.language!r} "
            f"activation_mode={stt_config.activation_mode()!r} "
            f"device={stt_config.device!r} "
            f"chunk_seconds={stt_config.chunk_seconds} "
            f"sample_rate={stt_config.sample_rate}"
        )
        print(f"Whisper model {stt_config.model!r}: {cache_status}")
    print(json.dumps(payload, indent=2, default=str))


def preload_stt_model(model_name: str) -> int:
    """Download the requested model and return a process exit code."""

    if model_name not in model_downloader.available_models():
        print(
            f"error: unknown model {model_name!r}. "
            f"Available: {', '.join(model_downloader.available_models())}",
            file=sys.stderr,
        )
        return 2
    if model_downloader.is_model_cached(model_name):
        path = model_downloader.model_path(model_name)
        _LOGGER.info("Whisper model '%s' is already cached at %s", model_name, path)
        return 0
    _LOGGER.info("Preloading Whisper model '%s'…", model_name)
    try:
        model_downloader.download_model(model_name)
    except Exception as exc:  # noqa: BLE001
        _LOGGER.error("Failed to preload Whisper model '%s': %s", model_name, exc)
        return 1
    return 0


def transcribe_file(path: str, model_name: Optional[str]) -> int:
    """Run one WAV file through speech detection, Whisper and the matcher."""

    import dataclasses

    from saidcue.models import STTConfig
    from saidcue.stt.transcriber import WhisperTranscriber
    from saidcue.stt.vad import load_silero
    from saidcue.voice_commands import COMMANDS
    from saidcue.voice_commands.evaluation import read_wav
    from saidcue.voice_commands.hints import command_hint
    from saidcue.voice_commands.parser import CommandMatcher, split_wake_word

    stt = registry.get_stt_config() or STTConfig()
    if model_name:
        stt = dataclasses.replace(stt, model=model_name)
    try:
        audio = read_wav(Path(path))
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    vad = load_silero(16000)
    print(f"speech detection: {'silero' if vad else 'loudness (Silero missing)'}")
    transcriber = WhisperTranscriber(model_name=stt.model)
    text = transcriber.transcribe(
        audio, language=stt.language, hint=command_hint("computer")
    )
    print(f"model: {stt.model} ({transcriber.backend}), language: {stt.language}")
    print(f"heard: {text!r}")
    rest = split_wake_word(text, ["computer"])
    match = CommandMatcher(COMMANDS).match(rest) if rest else None
    print(f"command: {match[0].id if match else '-'}")
    return 0 if text else 1


def main() -> None:
    args = parse_args()
    configure_logging(args.log_level)

    if args.transcribe:
        sys.exit(transcribe_file(args.transcribe, args.model))

    if args.stt_status:
        print_stt_status()
        return

    if args.preload_stt:
        model_name = args.model
        if model_name is None:
            stt_config = registry.get_stt_config()
            if stt_config is None or not stt_config.enabled:
                print(
                    "error: --preload-stt requires an STT config or --model NAME",
                    file=sys.stderr,
                )
                sys.exit(2)
            model_name = stt_config.model
        sys.exit(preload_stt_model(model_name))

    if args.config:
        from saidcue import configurator

        configurator.run_configurator()
    else:
        ensure_assets_exist()
        stt_config = registry.get_stt_config()
        if stt_config is not None:
            _LOGGER.info(
                "Loaded STT config: enabled=%s always_on=%s hotkey=%r model=%r language=%r",
                stt_config.enabled,
                stt_config.always_on,
                stt_config.hotkey,
                stt_config.model,
                stt_config.language,
            )
        else:
            _LOGGER.info("No STT config in shortcuts.json (STT disabled)")
        llm_config = registry.get_llm_config()
        if llm_config is not None:
            api_key = llm_config.api_key()
            _LOGGER.info(
                "Loaded LLM config: model=%r persona=%r api_key_env=%r key_loaded=%s",
                llm_config.model,
                llm_config.persona,
                llm_config.api_key_env,
                "yes" if api_key else "no",
            )
            if not api_key:
                _LOGGER.warning(
                    "LLM fact-checker disabled: env var %r is not set. "
                    "Export it (e.g. `export %s=sk-...`) before launching, "
                    "or use a launcher that sources your .env file.",
                    llm_config.api_key_env,
                    llm_config.api_key_env,
                )
        else:
            _LOGGER.info("No LLM config in shortcuts.json (fact-checker disabled)")
        voice_config = registry.get_voice_commands_config()
        if voice_config is None or not voice_config.enabled:
            _LOGGER.info("Voice commands disabled (no enabled 'voice_commands' block)")
        application.run_application(
            registry.iter_shortcuts(),
            stt_config=stt_config,
            llm_config=llm_config,
            voice_commands_config=voice_config,
        )


if __name__ == "__main__":
    main()

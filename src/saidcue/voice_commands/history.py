"""A short log of recent voice commands: what was heard and what ran.

Mishearings are invisible otherwise: the capsule shows the result for a
moment and is gone. The log keeps the last few hundred commands in a local
JSON-lines file so the settings window can list them and the user can see
"I said *scroll down*, it heard *escrol dawn*".

Only phrases that reached the command system are logged (they started
with the wake word, or answered an open list). Ordinary dictation is never
written here. The file stays on this computer.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Deque, List, Optional

_LOGGER = logging.getLogger(__name__)

# How many entries the file keeps. It is trimmed when it grows past twice
# this, so writing stays an append almost every time.
KEEP = 300


@dataclass(frozen=True)
class LogEntry:
    time: float
    heard: str  # the raw transcription, wake word included
    command: str  # catalog id, or "ai", "unknown", "choice", "edit"
    ok: bool
    result: str
    # Set when a second listen (in English, with the command words as a
    # hint) understood what the first one didn't.
    reheard: str = ""


def default_path() -> Path:
    from ..paths import user_data_dir

    return user_data_dir() / "command_history.jsonl"


class CommandLog:
    """Thread-safe recent-command log, mirrored to a JSON-lines file."""

    def __init__(self, path: Optional[Path] = None, *, keep: int = KEEP) -> None:
        self._path = path
        self._keep = keep
        self._lock = threading.Lock()
        self._entries: Deque[LogEntry] = deque(maxlen=keep)
        self._lines_in_file = 0
        if path is not None:
            for entry in read_log(path, keep):
                self._entries.append(entry)
            self._lines_in_file = _count_lines(path)

    @property
    def path(self) -> Optional[Path]:
        return self._path

    def add(
        self,
        heard: str,
        command: str,
        ok: bool,
        result: str,
        *,
        reheard: str = "",
    ) -> LogEntry:
        entry = LogEntry(time.time(), heard, command, ok, result, reheard)
        with self._lock:
            self._entries.append(entry)
            if self._path is not None:
                self._write(entry)
        return entry

    def recent(self, n: int = 50) -> List[LogEntry]:
        """Newest first."""

        with self._lock:
            items = list(self._entries)
        return items[::-1][:n]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            if self._path is not None:
                try:
                    self._path.unlink(missing_ok=True)
                except OSError as exc:
                    _LOGGER.warning("Could not clear the command log: %s", exc)
            self._lines_in_file = 0

    def _write(self, entry: LogEntry) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            if self._lines_in_file >= 2 * self._keep:
                # Rewrite with just the entries we keep in memory.
                lines = [
                    json.dumps(asdict(e), ensure_ascii=False) for e in self._entries
                ]
                self._path.write_text("\n".join(lines) + "\n", encoding="utf-8")
                self._lines_in_file = len(lines)
                return
            with self._path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(asdict(entry), ensure_ascii=False) + "\n")
            self._lines_in_file += 1
        except OSError as exc:  # a full disk must not break commands
            _LOGGER.warning("Could not write the command log: %s", exc)


def read_log(path: Path, n: int = KEEP) -> List[LogEntry]:
    """The last ``n`` entries of a log file, oldest first. Bad lines are skipped."""

    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out: List[LogEntry] = []
    for line in lines[-n:]:
        try:
            raw = json.loads(line)
            out.append(
                LogEntry(
                    time=float(raw["time"]),
                    heard=str(raw["heard"]),
                    command=str(raw["command"]),
                    ok=bool(raw["ok"]),
                    result=str(raw.get("result", "")),
                    reheard=str(raw.get("reheard", "")),
                )
            )
        except (ValueError, KeyError, TypeError):
            continue
    return out


def _count_lines(path: Path) -> int:
    try:
        with path.open("rb") as fh:
            return sum(1 for _ in fh)
    except OSError:
        return 0

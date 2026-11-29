"""A dialog listing recent voice commands: what was heard and what ran.

Reads the command log (``command_history.jsonl`` in the user data
folder), so it shows what the running app heard even when it was opened
from the tray. Useful to spot mishearings: "said *next tab*, heard
*next tap*".
"""

from __future__ import annotations

import datetime as _dt
from pathlib import Path
from typing import Optional

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..voice_commands.history import default_path, read_log

_LABELS = {
    "ai": "Asked the AI",
    "unknown": "Not understood",
    "choice": "Answered a list",
    "edit": "Dictation edit",
}


class RecentCommandsDialog(QDialog):
    def __init__(
        self, parent: Optional[QWidget] = None, *, path: Optional[Path] = None
    ) -> None:
        super().__init__(parent)
        self._path = path or default_path()
        self.setWindowTitle("Recent voice commands")
        self.resize(820, 460)

        layout = QVBoxLayout(self)
        intro = QLabel(
            "What Saidcue heard after the wake word, newest first, and what it "
            "did. When a command didn't work, the <b>Heard</b> column shows how "
            "it was understood. <b>Heard again</b> is a second listen in English, "
            "made when the first didn't match a command. Only commands are kept "
            "here, never dictation, and the list stays on this computer."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self._tree = QTreeWidget()
        self._tree.setColumnCount(5)
        self._tree.setHeaderLabels(["Time", "Heard", "Heard again", "Ran", "Result"])
        self._tree.setRootIsDecorated(False)
        self._tree.setAlternatingRowColors(True)
        layout.addWidget(self._tree, 1)

        self._empty = QLabel("<i>No commands yet. Say “computer, scroll down”.</i>")
        layout.addWidget(self._empty)

        row = QHBoxLayout()
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.reload)
        clear = QPushButton("Clear history")
        clear.clicked.connect(self._clear)
        row.addWidget(refresh)
        row.addWidget(clear)
        row.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        row.addWidget(buttons)
        layout.addLayout(row)

        self.reload()

    def reload(self) -> None:
        self._tree.clear()
        entries = read_log(self._path, 200)[::-1]
        for e in entries:
            when = _dt.datetime.fromtimestamp(e.time).strftime("%b %d %H:%M:%S")
            item = QTreeWidgetItem(
                [when, e.heard, e.reheard, _LABELS.get(e.command, e.command), e.result]
            )
            if not e.ok:
                item.setForeground(4, QColor("#c0392b"))
            item.setToolTip(1, e.heard)
            item.setToolTip(4, e.result)
            self._tree.addTopLevelItem(item)
        for col in range(4):
            self._tree.resizeColumnToContents(col)
        self._tree.header().setStretchLastSection(True)
        self._empty.setVisible(not entries)
        self._tree.setVisible(bool(entries))

    def _clear(self) -> None:
        try:
            self._path.unlink(missing_ok=True)
        except OSError:
            pass
        self.reload()

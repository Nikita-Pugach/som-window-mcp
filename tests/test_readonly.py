"""Guard the core promise: the package never sends input or changes window state."""

from __future__ import annotations

import re
from pathlib import Path

import som_window_mcp

FORBIDDEN = (
    "SendInput",
    "mouse_event",
    "keybd_event",
    "SetCursorPos",
    "PostMessage",
    "SendMessage",
    "ShowWindow",
    "SetWindowPos",
    "SetForegroundWindow",
    "RegisterHotKey",
    "SetActiveWindow",
    "BringWindowToTop",
)


def test_source_has_no_input_or_window_state_apis():
    package = Path(som_window_mcp.__file__).resolve().parent
    pattern = re.compile(r"\b(" + "|".join(map(re.escape, FORBIDDEN)) + r")\b")
    offenders = []

    for path in sorted(package.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for match in pattern.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            offenders.append(f"{path.name}:{line}: {match.group(0)}")

    assert offenders == []

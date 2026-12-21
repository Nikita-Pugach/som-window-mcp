"""wait_for_element polls with a fake clock and worker: no Win32, no sleeping."""

from __future__ import annotations

import pytest

from som_window_mcp import server

WINDOW = {
    "hwnd": 100,
    "title": "Notepad",
    "process": "notepad.exe",
    "pid": 1,
    "class": "Notepad",
    "rect": [0, 0, 800, 600],
    "occluded": False,
    "elevated": False,
    "foreground": True,
}


def node(path="0.1", kind="Button", name="Save"):
    return {
        "path": path,
        "type": kind,
        "name": name,
        "id": "",
        "rect": [10, 20, 90, 28],
        "enabled": True,
    }


class FakeWorker:
    def __init__(self, trees):
        self.trees = list(trees)
        self.calls = 0

    def tree(self, hwnd, **kwargs):
        self.calls += 1
        index = min(self.calls - 1, len(self.trees) - 1)
        nodes = self.trees[index]
        return {
            "nodes": nodes,
            "meta": {
                "visited": len(nodes),
                "emitted": len(nodes),
                "depth_reached": 1,
                "elapsed_ms": 1.0,
                "truncated": False,
                "errors": 0,
            },
        }


class Clock:
    def __init__(self):
        self.now = 100.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(server.win32, "IS_WINDOWS", True)
    monkeypatch.setattr(server.win32, "own_is_elevated", lambda: False)
    monkeypatch.setattr(server.win32, "list_windows", lambda: [WINDOW])
    monkeypatch.setattr(server.time, "monotonic", fake.monotonic)
    monkeypatch.setattr(server.time, "sleep", fake.sleep)
    return fake


def test_wait_returns_when_element_appears_later(clock, monkeypatch):
    worker = FakeWorker([[], [node()]])
    monkeypatch.setattr(server, "_worker", worker)

    text = server.wait_for_element(
        "notepad", name="Save", control_type="Button", timeout=5, interval=1
    )

    assert "found after 1.00s: 1 match(es)" in text
    assert "Save" in text
    assert worker.calls == 2


def test_wait_times_out_and_reports_last_tree(clock, monkeypatch):
    worker = FakeWorker([[]])
    monkeypatch.setattr(server, "_worker", worker)

    text = server.wait_for_element("notepad", name="Save", timeout=2, interval=1)

    assert "timeout after 2.0s" in text
    assert "name~'Save'" in text
    assert worker.calls >= 2


def test_wait_requires_a_filter(clock, monkeypatch):
    text = server.wait_for_element("notepad")
    assert "at least one" in text


def test_wait_reports_missing_window_after_timeout(clock, monkeypatch):
    monkeypatch.setattr(server.win32, "list_windows", lambda: [])

    text = server.wait_for_element("missing", name="Save", timeout=1, interval=1)

    assert "timeout after" in text
    assert "no window matches" in text

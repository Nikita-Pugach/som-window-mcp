"""Tests for the UIA worker's walk optimizations, using fake controls only."""

from __future__ import annotations

import sys
import types

import pytest

from som_window_mcp import uia_worker


class Rect:
    def __init__(self, left: int, top: int, width: int, height: int):
        self.left = left
        self.top = top
        self.right = left + width
        self.bottom = top + height


class FakeControl:
    def __init__(self, kind, name="", rect=(0, 0, 10, 10), children=(), automation_id=""):
        self._kind_name = kind + "Control"
        self._name = name
        self._rect = rect
        self._children = list(children)
        self.AutomationId = automation_id
        self.IsEnabled = True
        self.IsOffscreen = False
        self.ClassName = "Fake"
        self.type_reads = 0
        self.name_reads = 0

    @property
    def ControlTypeName(self):
        self.type_reads += 1
        return self._kind_name

    @property
    def Name(self):
        self.name_reads += 1
        return self._name

    @property
    def BoundingRectangle(self):
        return Rect(*self._rect)

    def GetChildren(self):
        return self._children

    def GetValuePattern(self):
        return None

    def GetTextPattern(self):
        return None

    def GetLegacyIAccessiblePattern(self):
        return None


def install_fake(monkeypatch, root):
    fake = types.SimpleNamespace(ControlFromHandle=lambda hwnd: root)
    monkeypatch.setitem(sys.modules, "uiautomation", fake)


def test_matches_filters_mirrors_inspector_rules():
    node = {"name": "Save As", "type": "Button", "id": "saveBtn"}
    assert uia_worker.matches_filters(node, {"name": "save"})
    assert uia_worker.matches_filters(node, {"control_type": "button"})
    assert uia_worker.matches_filters(node, {"automation_id": "savebtn"})
    assert not uia_worker.matches_filters(node, {"name": "Save", "control_type": "Edit"})
    assert not uia_worker.matches_filters(node, {})


def test_walk_stops_at_first_match(monkeypatch):
    save = FakeControl("Button", "Save", (10, 10, 80, 30), automation_id="save")
    cancel = FakeControl("Button", "Cancel", (100, 10, 80, 30), automation_id="cancel")
    root = FakeControl("Window", "Main", (0, 0, 400, 300), [save, cancel])
    install_fake(monkeypatch, root)

    result = uia_worker.walk(
        1,
        max_depth=8,
        max_nodes=600,
        include_text=False,
        stop_on_match=True,
        filters={"name": "Save", "control_type": "Button"},
    )

    assert result["ok"]
    assert [n["name"] for n in result["nodes"]] == ["Save"]
    assert result["meta"]["stopped_early"] is True
    assert result["meta"]["visited"] == 2
    assert cancel.type_reads == 0
    assert cancel.name_reads == 0


def test_walk_without_match_visits_the_whole_tree(monkeypatch):
    save = FakeControl("Button", "Save", (10, 10, 80, 30))
    cancel = FakeControl("Button", "Cancel", (100, 10, 80, 30))
    root = FakeControl("Window", "Main", (0, 0, 400, 300), [save, cancel])
    install_fake(monkeypatch, root)

    result = uia_worker.walk(
        1, 8, 600, False, stop_on_match=True, filters={"name": "Missing"}
    )

    assert [n["name"] for n in result["nodes"]] == ["Save", "Cancel"]
    assert result["meta"]["stopped_early"] is False
    assert result["meta"]["visited"] == 3


def test_walk_skips_name_and_rect_for_pruned_leaves(monkeypatch):
    text = FakeControl("Text", "Long label", (10, 50, 200, 20))
    button = FakeControl("Button", "OK", (10, 10, 80, 30))
    root = FakeControl("Window", "Main", (0, 0, 400, 300), [button, text])
    install_fake(monkeypatch, root)

    result = uia_worker.walk(1, 8, 600, False)

    assert [n["name"] for n in result["nodes"]] == ["OK"]
    assert result["meta"]["visited"] == 3
    assert text.name_reads == 0
    assert button.type_reads == 1
    assert text.type_reads == 1


def test_walk_include_text_keeps_text_nodes(monkeypatch):
    text = FakeControl("Text", "Label", (10, 50, 200, 20))
    root = FakeControl("Window", "", (0, 0, 400, 300), [text])
    install_fake(monkeypatch, root)

    result = uia_worker.walk(1, 8, 600, True)

    assert [n["name"] for n in result["nodes"]] == ["Label"]


def test_element_still_finds_a_path(monkeypatch):
    save = FakeControl("Button", "Save", (10, 10, 80, 30))
    root = FakeControl("Window", "Main", (0, 0, 400, 300), [save])
    install_fake(monkeypatch, root)

    result = uia_worker.element(1, "0", max_depth=8, max_nodes=600, max_chars=100)

    assert result["ok"]
    assert result["element"]["name"] == "Save"

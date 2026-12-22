"""Tests for the MCP tool surface: names, schemas and the non-Windows path."""

from __future__ import annotations

import asyncio

import pytest

from som_window_mcp import server

EXPECTED_TOOLS = {
    "list_windows",
    "get_ui_tree",
    "wait_for_element",
    "inspect_element",
    "capture_window",
    "capture_som",
}


def list_tools():
    return asyncio.run(server.mcp.list_tools())


def test_registry_exposes_exactly_six_tools():
    tools = list_tools()
    assert len(tools) == 6
    assert {tool.name for tool in tools} == EXPECTED_TOOLS


def test_tool_schemas_have_expected_arguments():
    tools = {tool.name: tool for tool in list_tools()}

    tree_props = set(tools["get_ui_tree"].input_schema["properties"])
    assert {
        "window",
        "max_depth",
        "max_nodes",
        "include_text",
        "include_containers",
    } <= tree_props

    wait = tools["wait_for_element"]
    assert {
        "window",
        "name",
        "control_type",
        "automation_id",
        "timeout",
        "interval",
    } <= set(wait.input_schema["properties"])
    assert set(wait.input_schema.get("required", [])) == {"window"}

    inspect = tools["inspect_element"]
    assert {"window", "path"} <= set(inspect.input_schema.get("required", []))

    for tool in tools.values():
        assert tool.description and tool.description.strip()


@pytest.mark.parametrize(
    "call",
    [
        lambda: server.list_windows(),
        lambda: server.get_ui_tree("Notepad"),
        lambda: server.inspect_element("Notepad", "0"),
        lambda: server.wait_for_element("Notepad", name="Save"),
        lambda: server.capture_window("Notepad"),
        lambda: server.capture_som("Notepad"),
    ],
)
def test_tools_refuse_to_run_off_windows(monkeypatch, call):
    monkeypatch.setattr(server.win32, "IS_WINDOWS", False)

    result = call()

    if isinstance(result, list):
        assert result == [server.WINDOWS_ONLY]
    else:
        assert result == server.WINDOWS_ONLY

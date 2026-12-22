"""MCP server: read-only eyes for Windows desktop windows.

Six tools, no input injection, no clicks. The server can look, not touch.
"""

from __future__ import annotations

import sys
import time

from mcp.server.mcpserver import Image, MCPServer

from . import capture as capture_mod
from . import inspector, overlay, win32
from .worker import UiaWorker, WorkerError

INSTRUCTIONS = """\
Read-only access to Windows desktop windows.

Typical flow:
1. list_windows -> pick a window, get its hwnd.
2. get_ui_tree(hwnd) -> compact list of buttons, edits, tabs with screen rects.
3. inspect_element(hwnd, path) -> full content of one element by path, for
   large documents, tables and lists.
4. capture_window(hwnd) -> pixels of that window only, even if it is covered.
5. capture_som(hwnd) -> the same capture with numbered boxes on every control,
   for when you need to locate something visually or in a dense layout.
6. wait_for_element(hwnd, name=..., control_type=...) -> poll the tree until a
   control appears, for UIs that settle slowly after an action.

Nothing here clicks, types or moves the mouse. Coordinate space is physical
screen pixels, and captures report the screen position of image pixel (0,0).

Known limits: elevated windows need an elevated server; Chromium/Electron apps
expose no UI tree unless started with --force-renderer-accessibility (screenshots
still work); minimised windows and some GPU surfaces capture blank.
"""

mcp = MCPServer(
    "som-window-mcp",
    version="0.4.2",
    instructions=INSTRUCTIONS,
)

_worker = UiaWorker()

WINDOWS_ONLY = (
    "som-window-mcp only works on Windows 10/11: it reads Windows UI Automation "
    "and captures windows through Win32 APIs. Install it on a Windows machine. "
    "(The package still installs and starts elsewhere so registries can list its "
    "tools.)"
)


def _log(message: str) -> None:
    print(f"[som-window-mcp] {message}", file=sys.stderr, flush=True)


def _elevation_problem(window: dict) -> str | None:
    if window["elevated"] and not win32.own_is_elevated():
        return (
            f'window "{window["title"][:80]}" ({window["process"]}) runs elevated, '
            "but this MCP server does not. Windows blocks UI Automation and window "
            "capture across integrity levels, so the window cannot be read. Start the "
            "MCP server elevated (same integrity level) to inspect it."
        )
    return None


def _blank_message(window: dict, info: dict) -> str:
    return (
        f'capture of "{window["title"][:80]}" came back blank '
        f'(size {info["size"][0]}x{info["size"][1]}, stddev {info["stddev"]}). '
        "The window is probably minimised, or it renders through a GPU surface "
        "PrintWindow cannot read (some games, some UWP apps). Restore the window "
        "to the foreground and retry, or fall back to get_ui_tree."
    )


@mcp.tool()
def list_windows(include_desktop: bool = False) -> str:
    """List visible top-level windows, foreground first.

    Returns hwnd, process name, rect in physical screen pixels, whether the
    window is covered by another window (occluded), and whether it can only be
    read by an elevated server (elevated). Titles are localized by Windows.

    Use the hwnd with get_ui_tree and capture_window. hwnds are stable for the
    lifetime of a window but change when the app is restarted.
    """
    if not win32.IS_WINDOWS:
        return WINDOWS_ONLY
    windows = win32.list_windows(include_desktop=include_desktop)
    if not windows:
        return "no visible windows found"
    return inspector.format_window_list(windows, win32.own_is_elevated())


@mcp.tool()
def get_ui_tree(
    window: str,
    max_depth: int = 8,
    max_nodes: int = 600,
    include_text: bool = False,
    include_containers: bool = False,
) -> str:
    """Read the UI Automation tree of one window as a compact text list.

    `window` is an hwnd from list_windows (e.g. "132456") or a unique part of a
    title or process name (e.g. "notepad"). ambiguous matches are an error, not
    a guess.

    Returns one line per interactive element: path, control type, name,
    automation id, screen rect. Invisible and zero-size elements are dropped.

    max_depth defaults to 8 and the walk is breadth-first, because shallow
    depth limits hide real controls (a calculator loses its keypad at depth 4,
    Explorer hides the file list at depth 6). max_nodes caps the walk: dense
    windows cost about 2.5 ms per node, so raise it deliberately.
    include_text also lists static text elements, which is useful for reading
    labels and status messages. include_containers adds List/Tree/Table/DataGrid
    nodes: their paths are what inspect_element expects when you want to read a
    whole table or list instead of numbering every row.

    Read-only. If the window runs elevated while this server does not, Windows
    blocks UIA and the tool reports that instead of returning an empty tree.
    """
    if not win32.IS_WINDOWS:
        return WINDOWS_ONLY
    windows = win32.list_windows()
    match, error = inspector.resolve_window(window, windows)
    if error:
        return error
    assert match is not None

    problem = _elevation_problem(match)
    if problem:
        return problem

    try:
        result = _worker.tree(
            match["hwnd"],
            max_depth=max(0, min(max_depth, 12)),
            max_nodes=max(10, min(max_nodes, 20000)),
            include_text=include_text,
            include_containers=include_containers,
        )
    except WorkerError as exc:
        return f"UI Automation failed: {exc}"

    return inspector.format_tree(match, result)


@mcp.tool()
def wait_for_element(
    window: str,
    name: str = "",
    control_type: str = "",
    automation_id: str = "",
    timeout: float = 10.0,
    interval: float = 0.5,
    max_depth: int = 8,
    max_nodes: int = 600,
    include_text: bool = False,
    include_containers: bool = False,
) -> str:
    """Wait until an element appears in a window's UI Automation tree.

    Use this after an action that makes a dialog, menu or button appear
    asynchronously. It polls get_ui_tree until an element matches all given
    filters, then returns its path, type, name and screen rect. The walk stops
    at the first matching element (breadth-first, so shallow controls first)
    instead of reading the whole tree on every poll.

    name and automation_id are case-insensitive substrings; control_type is an
    exact case-insensitive type ("Button", "Edit", "Tab", ...). At least one
    filter is required. control_type and automation_id are stable across
    languages; name is localized by Windows, so prefer the other two when a
    window changes language. Only elements get_ui_tree would return are
    matched: pass include_text=True to wait for static text.

    timeout is seconds (default 10, max 60); interval is the pause between
    polls (default 0.5, capped 0.05-5). Read-only: it only reads the tree.
    Returns "found after ..." with the first match, or "timeout after ..."
    with the last tree summary.
    """
    if not win32.IS_WINDOWS:
        return WINDOWS_ONLY
    filters = inspector.describe_filters(name, control_type, automation_id)
    if not filters:
        return "give at least one of name, control_type or automation_id"

    timeout = max(0.0, min(float(timeout), 60.0))
    interval = max(0.05, min(float(interval), 5.0))
    depth = max(0, min(max_depth, 12))
    nodes_budget = max(10, min(max_nodes, 20000))

    started = time.monotonic()
    deadline = started + timeout
    last_error: str | None = None
    last_match: dict | None = None
    last_result: dict | None = None

    while True:
        windows = win32.list_windows()
        match, error = inspector.resolve_window(window, windows)
        if error:
            last_error = error
        else:
            assert match is not None
            problem = _elevation_problem(match)
            if problem:
                return problem
            try:
                result = _worker.tree(
                    match["hwnd"],
                    max_depth=depth,
                    max_nodes=nodes_budget,
                    include_text=include_text,
                    include_containers=include_containers,
                    stop_on_match=True,
                    filters={
                        "name": name,
                        "control_type": control_type,
                        "automation_id": automation_id,
                    },
                )
            except WorkerError as exc:
                return f"UI Automation failed: {exc}"
            last_match = match
            last_result = result
            last_error = None
            matches = inspector.find_elements(
                result.get("nodes", []),
                name=name,
                control_type=control_type,
                automation_id=automation_id,
            )
            if matches:
                elapsed = time.monotonic() - started
                return inspector.format_wait_result(match, result, matches, elapsed)

        now = time.monotonic()
        if now >= deadline:
            break
        time.sleep(min(interval, deadline - now))

    elapsed = time.monotonic() - started
    if last_match is not None and last_result is not None:
        return inspector.format_wait_timeout(last_match, last_result, filters, elapsed)
    return f"timeout after {elapsed:.1f}s: {last_error or 'window not found'}"


@mcp.tool()
def inspect_element(window: str, path: str, max_chars: int = 4000) -> str:
    """Read the full content of one element, identified by a path.

    Call get_ui_tree first, then pass the path of the element you care about
    (for example "0.4.0.1"). Use this for elements that hold a lot of content -
    a document, a table, a long list, an edit field - where numbering every row
    would waste the whole mark budget.

    Returns the element's type, name, screen rect, its value or text (up to
    max_chars), and a summary of its immediate children. That child summary is
    usually enough to understand a table without capturing or marking it.

    Paths are positional: if the UI changed between calls, call get_ui_tree
    again. Read-only.
    """
    if not win32.IS_WINDOWS:
        return WINDOWS_ONLY
    windows = win32.list_windows()
    match, error = inspector.resolve_window(window, windows)
    if error:
        return error
    assert match is not None

    problem = _elevation_problem(match)
    if problem:
        return problem

    try:
        result = _worker.element(
            match["hwnd"],
            path,
            max_depth=8,
            max_nodes=600,
            max_chars=max(100, min(max_chars, 50000)),
        )
    except WorkerError as exc:
        return f"UI Automation failed: {exc}"

    return inspector.format_element(match, result)


@mcp.tool(structured_output=False)
def capture_window(window: str, max_side: int = 1600) -> list:
    """Capture one window's pixels, including while it is covered.

    Uses PrintWindow, which asks the window to render itself, so the window does
    not need to be in the foreground: a window hidden behind your terminal still
    captures cleanly and only that window's content is in the image.

    Returns an image plus a text block with the window title, the image size,
    and `origin` - the screen coordinate of image pixel (0,0), so any pixel can
    be mapped back to a screen position.

    max_side downscales large windows to keep image tokens sane (0 disables).
    Read-only. Minimised windows and some GPU-rendered surfaces capture blank,
    which is reported instead of a useless image.
    """
    if not win32.IS_WINDOWS:
        return [WINDOWS_ONLY]
    windows = win32.list_windows()
    match, error = inspector.resolve_window(window, windows)
    if error:
        return [error]
    assert match is not None

    problem = _elevation_problem(match)
    if problem:
        return [problem]

    try:
        shot = win32.capture(match["hwnd"])
    except Exception as exc:
        return [f"capture failed: {exc}"]

    info = capture_mod.analyse(shot.image)
    if info["blank"]:
        return [_blank_message(match, info)]

    data, fmt = capture_mod.encode(shot.image, max_side=max_side)
    origin = shot.origin
    meta = (
        f'window: "{match["title"][:80]}" ({match["process"]}, hwnd={match["hwnd"]})\n'
        f"image: {info['size'][0]}x{info['size'][1]} {fmt}, {len(data) // 1024} KB\n"
        f"origin: {origin[0]},{origin[1]}  (screen position of image pixel 0,0)\n"
        f"screen = origin + pixel_offset\n"
        f"occluded: {'yes' if match['occluded'] else 'no'}"
        f"{'  (win, the window is covered)' if match['occluded'] else ''}\n"
        f"capture: PrintWindow{' (reported failure, image may be stale)' if not shot.printwindow_ok else ''}"
    )
    _log(f"captured hwnd={match['hwnd']} {info['size']} {fmt} {len(data)} bytes")
    return [Image(data=data, format=fmt), meta]


@mcp.tool(structured_output=False)
def capture_som(window: str, max_marks: int = 60, max_side: int = 1600) -> list:
    """Capture a window with numbered marks on every interactive element.

    This is the tool to use when you need to understand *where* things are, not
    just *what* they are. The accessibility tree decides the boxes, so marks are
    pixel-exact and never hallucinated, and every mark in the legend carries a
    real screen rect.

    Prefer this over capture_window when you plan to act on the result: answer
    with a mark number, or use the rect directly and skip vision entirely.

    max_marks caps how many controls are numbered (dense toolbars get crowded);
    the highest-value controls are kept - named ones first, then larger ones.
    max_side downscales the image before drawing, so badges stay sharp.

    Falls back to a plain unmarked capture with an explanation when the window
    exposes no UI tree (Chromium/Electron without --force-renderer-accessibility).
    """
    if not win32.IS_WINDOWS:
        return [WINDOWS_ONLY]
    windows = win32.list_windows()
    match, error = inspector.resolve_window(window, windows)
    if error:
        return [error]
    assert match is not None

    problem = _elevation_problem(match)
    if problem:
        return [problem]

    try:
        shot = win32.capture(match["hwnd"])
    except Exception as exc:
        return [f"capture failed: {exc}"]

    info = capture_mod.analyse(shot.image)
    if info["blank"]:
        return [_blank_message(match, info)]

    tree: dict | None = None
    tree_error: str | None = None
    try:
        tree = _worker.tree(match["hwnd"], max_depth=8, max_nodes=600)
    except WorkerError as exc:
        tree_error = str(exc)

    nodes = tree["nodes"] if tree else []
    image, marks, factor = overlay.render(
        shot.image,
        nodes,
        shot.origin,
        max_marks=max(1, min(max_marks, 200)),
        max_side=max(1, min(max_side, 4000)),
    )
    # Drawing already downscaled, so encode at native size.
    data, fmt = capture_mod.encode(image, max_side=0)

    if marks:
        legend = inspector.format_som(match, marks, tree.get("meta", {}) if tree else {})
    else:
        reason = tree_error or "the UI tree exposed no interactive elements"
        legend = (
            f'window: "{match["title"][:80]}" ({match["process"]}, hwnd={match["hwnd"]})\n'
            f"no numbered marks: {reason}\n"
            "This is a plain capture. Chromium/Electron apps expose no tree unless "
            "relaunched with --force-renderer-accessibility."
        )

    meta = (
        f"image: {image.size[0]}x{image.size[1]} {fmt}, {len(data) // 1024} KB"
        + (f" (downscaled x{factor:.2f})" if factor != 1.0 else "")
        + f"\norigin: {shot.origin[0]},{shot.origin[1]}  (screen position of image pixel 0,0)"
        + "\nscreen = origin + pixel_offset"
    )
    _log(
        f"som hwnd={match['hwnd']} marks={len(marks)} "
        f"{image.size} {fmt} {len(data)} bytes"
    )
    return [Image(data=data, format=fmt), legend + "\n" + meta]


def main() -> None:
    _log("starting (stdio)")
    mcp.run()

if __name__ == "__main__":
    main()

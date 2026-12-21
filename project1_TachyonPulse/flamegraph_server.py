import json
import threading
import time
import webbrowser
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).parent
UI_FILE = HERE / "flamegraph_ui.html"      # single-file fallback UI (no build step)
REACT_DIST = HERE / "frontend" / "dist"    # React UI, created by `npm run build` in frontend/

_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
          ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".json": "application/json",
          ".map": "application/json", ".ico": "image/x-icon", ".png": "image/png"}


#collasped stack-->tree

def parse_frame(part: str) -> tuple[str, str, int]:
    """'file:func:line' -> (display name, file, line). Handles Tachyon's special frames."""
    if part.startswith("tid:"):
        return f"thread {part[4:]}", "", 0
    pieces = part.rsplit(":", 2)  # rsplit so a Windows 'C:\\x.py' still parses
    if len(pieces) == 3 and pieces[2].lstrip("-").isdigit():
        file, func, line = pieces[0], pieces[1], int(pieces[2])
        return func, file, line
    return part, "", 0


def is_idle_leaf(part: str) -> bool:
    """The event loop parked in epoll/select is waiting, not working."""
    name, file, _ = parse_frame(part)
    return file.endswith("selectors.py") and "select" in name.lower()


class _Node:
    __slots__ = ("name", "file", "line", "value", "self_value", "children")

    def __init__(self, name: str, file: str, line: int):
        self.name, self.file, self.line = name, file, line
        self.value = 0
        self.self_value = 0
        self.children: dict[str, _Node] = {}


def build_tree(text: str, hide_idle: bool = True) -> dict:
    """Parse collapsed stacks into a nested dict: {n, f, l, v, s, c:[...]}.

    v = samples in this frame and everything below it, s = samples in this frame only.
    """
    root = _Node("all", "", 0)
    skipped_idle = 0
    bad_lines = 0
    for raw in text.splitlines():
        raw = raw.strip()
        if not raw:
            continue
        stack, _, count_text = raw.rpartition(" ")
        if not stack or not count_text.isdigit():
            bad_lines += 1
            continue
        count = int(count_text)
        parts = stack.split(";")
        if hide_idle and is_idle_leaf(parts[-1]):
            skipped_idle += count
            continue
        node = root
        node.value += count
        for part in parts:
            child = node.children.get(part)
            if child is None:
                name, file, line = parse_frame(part)
                child = node.children[part] = _Node(name, file, line)
            child.value += count
            node = child
        node.self_value += count

    # convert to plain dicts iteratively (deep stacks must not hit the recursion limit)
    out_root: dict = {}
    todo = [(root, out_root)]
    while todo:
        node, out = todo.pop()
        out.update(n=node.name, f=node.file, l=node.line, v=node.value, s=node.self_value, c=[])
        for child in sorted(node.children.values(), key=lambda c: c.name):
            child_out: dict = {}
            out["c"].append(child_out)
            todo.append((child, child_out))
    out_root["_stats"] = {"idle_samples_hidden": skipped_idle, "bad_lines": bad_lines}
    return out_root

    
    #----server----

class FlamegraphData:
    
    def __init__(self, collapsed: Path, blockers: Path | None, interval_ms: float | None):
        self.collapsed = collapsed
        self.blockers = blockers
        self.interval_ms = interval_ms
        self._lock = threading.Lock()
        self._cache: dict[tuple, dict] = {}

    def mtime(self) -> float:
        return self.collapsed.stat().st_mtime

    def tree(self, hide_idle: bool) -> dict:
        key = (self.mtime(), hide_idle)
        with self._lock:
            hit = self._cache.get(key)
            if hit is None:
                text = self.collapsed.read_text(encoding="utf-8", errors="replace")
                hit = build_tree(text, hide_idle)
                self._cache = {key: hit}  # keep only the latest version
            return hit

    def meta(self) -> dict:
        return {
            "source": self.collapsed.name,
            "mtime": self.mtime(),
            "interval_ms": self.interval_ms,
            "has_blockers": bool(self.blockers and self.blockers.exists()),
            "generated": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.mtime())),
        }

    def blocker_report(self) -> dict:
        if self.blockers and self.blockers.exists():
            return json.loads(self.blockers.read_text(encoding="utf-8"))
        return {"blocks": []}


class _Handler(BaseHTTPRequestHandler):
    def __init__(self, data: FlamegraphData, *args, **kwargs):
        self.data = data
        super().__init__(*args, **kwargs)

    def log_message(self, fmt, *args):  # keep the terminal quiet
        pass

    def _send(self, status: int, body: bytes, ctype: str):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status: int = HTTPStatus.OK):
        self._send(status, json.dumps(obj, separators=(",", ":")).encode(), "application/json")

    
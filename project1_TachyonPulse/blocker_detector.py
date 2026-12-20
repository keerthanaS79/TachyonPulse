import os
import time
import sys
import subprocess
from pathlib import Path
from typing import NamedTuple
import json
import re

DEFAULT_THRESHOLD_MS=20.0
DEFAULT_PROFILER=[sys.executable,"-m","profiling.sampling"]

BLOCKING_SHARE=0.5

#----GECKO PROFILE PARSING----

class Frame(NamedTuple):
    func: str
    file: str
    line: int

    @property
    def short(self) -> str:
        return f"{self.func} ({os.path.basename(self.file) or '?'}:{self.line})"

    def as_dict(self) -> dict:
        return {"func": self.func, "file": self.file, "line": self.line}


_STDLIB_RE = re.compile(r"[/\\]lib(?:64)?[/\\]python3(?:\.\d+)?t?[/\\]|[/\\]Lib[/\\]")


def kind_of(file: str) -> str:
    """Classify a source file: task | stdlib | lib (third party) | app (your code)."""
    if file in ("<task>", ""):
        return "task"
    if file.startswith("<frozen"):
        return "stdlib"
    if "site-packages" in file or "dist-packages" in file:
        return "lib"
    if _STDLIB_RE.search(file):
        return "stdlib"
    return "app"


class GeckoThread:
    """One thread track of a Gecko profile, with stacks decoded on demand."""

    def __init__(self, raw: dict, shared_strings: list[str], resolver: dict | None = None):
        self._resolver = resolver or {}
        self.tid = raw.get("tid")
        self.name = raw.get("name") or f"thread-{self.tid}"
        self.is_main = bool(raw.get("isMainThread"))
        strings = raw.get("stringArray") or shared_strings
        self._strings = strings
        self._frame_table = raw["frameTable"]
        self._func_table = raw["funcTable"]
        self._stack_table = raw["stackTable"]
        samples = raw["samples"]
        self.times: list[float] = samples["time"]  # ms since profile start
        self.stacks: list[int | None] = samples["stack"]
        self._cache: dict[int, tuple[Frame, ...]] = {}

    def _string(self, idx) -> str:
        return "" if idx is None else self._strings[idx]

    def frames(self, stack_idx: int | None) -> tuple[Frame, ...]:
        """Root-first tuple of frames for a stack index."""
        if stack_idx is None:
            return ()
        cached = self._cache.get(stack_idx)
        if cached is not None:
            return cached
        st, ft, fu = self._stack_table, self._frame_table, self._func_table
        chain: list[Frame] = []
        i: int | None = stack_idx
        while i is not None:
            f = st["frame"][i]
            func_i = ft["func"][f]
            func = self._string(fu["name"][func_i])
            file = self._string(fu["fileName"][func_i])

            # Gecko only stores the file's basename; recover the full path if we can.

            file = self._resolver.get((func, file), file)
            chain.append(Frame(func, file, ft["line"][f] or 0))
            i = st["prefix"][i]
        result = tuple(reversed(chain))
        self._cache[stack_idx] = result
        return result

    def unique_stacks(self) -> set[int]:
        return {s for s in self.stacks if s is not None}
